"""Fast 4-tier read-only GCD matcher, discrepancy analyzer, and audit-target joiner."""

from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from rapidfuzz import fuzz

from backend.auditor.rules import extract_issue_year
from backend.collection.aliases import SERIES_CONTINUITY_ALIASES
from backend.collection.normalizer import (
    NormalizedCollectionItem,
    fold_series_key,
    fold_series_lookup_keys,
)
from backend.gcd_db.connection import list_tables, open_gcd_readonly, open_workbench_db
from backend.gcd_db.exceptions import SchemaCompatibilityError
from backend.gcd_db.fts import search_gcd
from backend.gcd_db.publisher_names import format_publisher_display_name
from backend.gcd_db.schema import get_usable_columns, inspect_connection_schema
from shared.schemas.models import (
    CollectionItemRecord,
    CompletenessStatus,
    DiscrepancySeverity,
    EffortTier,
    GapCategory,
    MatchCandidate,
    MatchStatus,
    MatchTier,
    ParityDiscrepancy,
)

_ISSUE_BATCH_SIZE = 400


@dataclass(frozen=True)
class _PubEntry:
    pub_id: int
    raw_name: str
    display_name: str
    country_code: str


@dataclass(frozen=True)
class _SeriesEntry:
    series_id: int
    name: str
    folded_key: str
    year_began: int | None
    year_ended: int | None
    publisher_id: int
    country_code: str
    language_code: str
    pub_type_name: str
    binding: str
    volume_rank: int


@dataclass(frozen=True)
class _IssueRow:
    issue_id: int
    series_id: int
    number: str
    publication_date: str
    key_date: str
    year: int | None
    barcode: str
    isbn: str
    variant_of_id: int | None
    variant_name: str
    is_indexed: int


def _col(alias: str, cols: set[str], name: str, default_sql: str = "''") -> str:
    if name in cols:
        return f"{alias}.{name}"
    return f"{default_sql} AS {name}"


def _not_deleted(alias: str, cols: set[str]) -> str:
    if "deleted" in cols:
        return f"{alias}.deleted = 0"
    return "1 = 1"


class GcdMatcherIndex:
    """In-memory publisher & series index over a strictly read-only GCD SQLite dump."""

    def __init__(self, gcd_conn: sqlite3.Connection, wb_path: Path | None) -> None:
        self.conn = gcd_conn
        self.wb_path = wb_path
        self.report = inspect_connection_schema(gcd_conn)
        if not self.report["compatible"]:
            raise SchemaCompatibilityError(
                "GCD dump schema is incompatible for collection matching.",
                report=self.report,
            )

        self.pub_cols = get_usable_columns(self.report, "gcd_publisher")
        self.ser_cols = get_usable_columns(self.report, "gcd_series")
        self.iss_cols = get_usable_columns(self.report, "gcd_issue")
        self.all_tables = list_tables(gcd_conn)

        self.countries: dict[int, str] = {}
        if get_usable_columns(self.report, "stddata_country"):
            for cid, code in gcd_conn.execute("SELECT id, code FROM stddata_country").fetchall():
                self.countries[int(cid)] = str(code or "").lower()

        self.languages: dict[int, str] = {}
        if get_usable_columns(self.report, "stddata_language"):
            for lid, code in gcd_conn.execute("SELECT id, code FROM stddata_language").fetchall():
                self.languages[int(lid)] = str(code or "").lower()

        self.pub_types: dict[int, str] = {}
        if "gcd_series_publication_type" in self.all_tables:
            for ptid, ptname in gcd_conn.execute(
                "SELECT id, name FROM gcd_series_publication_type"
            ).fetchall():
                self.pub_types[int(ptid)] = str(ptname or "").lower()

        self.publishers: dict[int, _PubEntry] = {}
        self.pub_lookup: dict[str, set[int]] = defaultdict(set)
        self._load_publishers()

        self.series_by_id: dict[int, _SeriesEntry] = {}
        self.series_by_folded: dict[str, list[_SeriesEntry]] = defaultdict(list)
        self._load_series()

        self.issues_by_series_cache: dict[int, list[_IssueRow]] = {}

    def _load_publishers(self) -> None:
        raw_cols = set(self.report["tables"].get("gcd_publisher", {}).get("columns", []))
        cid_expr = "p.country_id" if "country_id" in self.pub_cols else "NULL"
        notes_expr = "COALESCE(p.notes, '')" if "notes" in raw_cols else "''"
        cur = self.conn.cursor()
        cur.row_factory = None
        cur.execute(
            f"SELECT p.id, p.name, {cid_expr}, {notes_expr} FROM gcd_publisher p WHERE {_not_deleted('p', self.pub_cols)}"
        )
        for pid, pname, p_cid, p_notes in cur.fetchall():
            pid_i = int(pid)
            raw = str(pname or "").strip()
            ccode = self.countries.get(int(p_cid), "") if p_cid is not None else ""
            disp = format_publisher_display_name(raw, notes=str(p_notes or ""), country_code=ccode)
            entry = _PubEntry(pub_id=pid_i, raw_name=raw, display_name=disp, country_code=ccode)
            self.publishers[pid_i] = entry

            keys = {raw.lower(), disp.lower()}
            if " [" in disp:
                native_part, bracket_part = disp.split(" [", 1)
                keys.add(native_part.strip().lower())
                keys.add(bracket_part.rstrip("]").strip().lower())
            for k in list(keys):
                if k:
                    self.pub_lookup[k].add(pid_i)
                    folded = fold_series_key(k)
                    if folded:
                        self.pub_lookup[folded].add(pid_i)

    def _load_series(self) -> None:
        raw_ser_cols = set(self.report["tables"].get("gcd_series", {}).get("columns", []))
        yb_expr = "s.year_began" if "year_began" in self.ser_cols else "NULL"
        ye_expr = "s.year_ended" if "year_ended" in self.ser_cols else "NULL"
        cid_expr = "s.country_id" if "country_id" in self.ser_cols else "NULL"
        lid_expr = "s.language_id" if "language_id" in self.ser_cols else "NULL"
        pt_expr = "s.publication_type_id" if "publication_type_id" in raw_ser_cols else "NULL"
        bind_expr = "COALESCE(s.binding, '')" if "binding" in raw_ser_cols else "''"

        cur = self.conn.cursor()
        cur.row_factory = None
        cur.execute(
            f"""
            SELECT s.id, s.name, {yb_expr}, {ye_expr}, s.publisher_id,
                   {cid_expr}, {lid_expr}, {pt_expr}, {bind_expr}
            FROM gcd_series s
            WHERE {_not_deleted('s', self.ser_cols)}
            """
        )
        raw_entries: list[tuple[int, str, str, int | None, int | None, int, str, str, str, str]] = []
        by_pub_title: dict[tuple[int, str], list[tuple[int, int]]] = defaultdict(list)

        for sid, sname, yb, ye, pid, cid, lid, ptid, binding in cur.fetchall():
            pid_i = int(pid)
            pub = self.publishers.get(pid_i)
            if pub is None:
                continue
            sid_i = int(sid)
            name_s = str(sname or "").strip()
            folded = fold_series_key(name_s)
            yb_i = int(yb) if yb is not None else None
            ye_i = int(ye) if ye is not None else None
            ccode = self.countries.get(int(cid), pub.country_code) if cid is not None else pub.country_code
            lcode = self.languages.get(int(lid), "") if lid is not None else ""
            ptname = self.pub_types.get(int(ptid), "") if ptid is not None else ""
            bind_s = str(binding or "").lower()

            raw_entries.append((sid_i, name_s, folded, yb_i, ye_i, pid_i, ccode, lcode, ptname, bind_s))
            by_pub_title[(pid_i, folded)].append((yb_i if yb_i is not None else 9999, sid_i))

        vol_ranks: dict[int, int] = {}
        for _, group in by_pub_title.items():
            group.sort()
            for rank, (_, sid_i) in enumerate(group, start=1):
                vol_ranks[sid_i] = rank

        for sid_i, name_s, folded, yb_i, ye_i, pid_i, ccode, lcode, ptname, bind_s in raw_entries:
            entry = _SeriesEntry(
                series_id=sid_i,
                name=name_s,
                folded_key=folded,
                year_began=yb_i,
                year_ended=ye_i,
                publisher_id=pid_i,
                country_code=ccode,
                language_code=lcode,
                pub_type_name=ptname,
                binding=bind_s,
                volume_rank=vol_ranks.get(sid_i, 1),
            )
            self.series_by_id[sid_i] = entry
            if folded:
                self.series_by_folded[folded].append(entry)

    def resolve_pub_ids(self, candidates: list[str]) -> set[int]:
        ids: set[int] = set()
        for cand in candidates:
            low = cand.strip().lower()
            if not low:
                continue
            ids.update(self.pub_lookup.get(low, set()))
            folded = fold_series_key(low)
            if folded:
                ids.update(self.pub_lookup.get(folded, set()))
        return ids

    def _issue_select_sql(self, where_sql: str) -> str:
        raw_iss_cols = set(self.report["tables"].get("gcd_issue", {}).get("columns", []))
        if "valid_isbn" in raw_iss_cols and "isbn" in self.iss_cols:
            isbn_expr = "COALESCE(NULLIF(i.valid_isbn, ''), i.isbn, '') AS isbn"
        elif "valid_isbn" in raw_iss_cols:
            isbn_expr = "COALESCE(i.valid_isbn, '') AS isbn"
        else:
            isbn_expr = _col("i", self.iss_cols, "isbn", "''")
        return f"""
            SELECT
                i.id,
                i.series_id,
                i.number,
                {_col("i", self.iss_cols, "publication_date", "''")},
                {_col("i", self.iss_cols, "key_date", "''")},
                {_col("i", self.iss_cols, "barcode", "''")},
                {isbn_expr},
                {_col("i", raw_iss_cols, "variant_of_id", "NULL")},
                {_col("i", raw_iss_cols, "variant_name", "''")},
                {_col("i", self.iss_cols, "is_indexed", "0")}
            FROM gcd_issue i
            WHERE ({where_sql}) AND {_not_deleted("i", self.iss_cols)}
        """

    def _row_to_issue(self, row: tuple[Any, ...]) -> _IssueRow:
        sid = int(row[1])
        ser = self.series_by_id.get(sid)
        yb = ser.year_began if ser else None
        yr = extract_issue_year(row[4], row[3], series_year_began=yb)
        return _IssueRow(
            issue_id=int(row[0]),
            series_id=sid,
            number=str(row[2] or "").strip(),
            publication_date=str(row[3] or "").strip(),
            key_date=str(row[4] or "").strip(),
            year=yr,
            barcode=str(row[5] or "").strip(),
            isbn=str(row[6] or "").strip(),
            variant_of_id=int(row[7]) if row[7] is not None else None,
            variant_name=str(row[8] or "").strip(),
            is_indexed=int(row[9]) if row[9] is not None else 0,
        )

    def batch_load_issues_for_series(self, series_ids: set[int]) -> None:
        missing = [sid for sid in series_ids if sid not in self.issues_by_series_cache]
        if not missing:
            return
        for sid in missing:
            self.issues_by_series_cache[sid] = []

        cur = self.conn.cursor()
        cur.row_factory = None
        for idx in range(0, len(missing), _ISSUE_BATCH_SIZE):
            chunk = missing[idx : idx + _ISSUE_BATCH_SIZE]
            placeholders = ", ".join("?" for _ in chunk)
            sql = self._issue_select_sql(f"i.series_id IN ({placeholders})")
            for row in cur.execute(sql, chunk).fetchall():
                irow = self._row_to_issue(row)
                self.issues_by_series_cache[irow.series_id].append(irow)

    def lookup_issues_by_barcodes_isbns(
        self,
        barcodes: set[str],
        isbns: set[str],
    ) -> tuple[dict[str, _IssueRow], dict[str, _IssueRow]]:
        by_barcode: dict[str, _IssueRow] = {}
        by_isbn: dict[str, _IssueRow] = {}
        raw_iss_cols = set(self.report["tables"].get("gcd_issue", {}).get("columns", []))

        cur = self.conn.cursor()
        cur.row_factory = None

        if barcodes and "barcode" in self.iss_cols:
            bc_list = sorted(barcodes)
            for idx in range(0, len(bc_list), _ISSUE_BATCH_SIZE):
                chunk = bc_list[idx : idx + _ISSUE_BATCH_SIZE]
                placeholders = ", ".join("?" for _ in chunk)
                sql = self._issue_select_sql(f"i.barcode IN ({placeholders})")
                for row in cur.execute(sql, chunk).fetchall():
                    irow = self._row_to_issue(row)
                    if irow.barcode:
                        by_barcode.setdefault(irow.barcode, irow)
                        if len(irow.barcode) >= 12:
                            by_barcode.setdefault(irow.barcode[:12], irow)

        if isbns and ("isbn" in self.iss_cols or "valid_isbn" in raw_iss_cols):
            isbn_list = sorted(isbns)
            has_valid = "valid_isbn" in raw_iss_cols
            has_isbn = "isbn" in self.iss_cols
            for idx in range(0, len(isbn_list), _ISSUE_BATCH_SIZE):
                chunk = isbn_list[idx : idx + _ISSUE_BATCH_SIZE]
                placeholders = ", ".join("?" for _ in chunk)
                clauses = []
                params: list[str] = []
                if has_valid:
                    clauses.append(f"i.valid_isbn IN ({placeholders})")
                    params.extend(chunk)
                if has_isbn:
                    clauses.append(f"i.isbn IN ({placeholders})")
                    params.extend(chunk)
                sql = self._issue_select_sql(" OR ".join(clauses))
                for row in cur.execute(sql, params).fetchall():
                    irow = self._row_to_issue(row)
                    if irow.isbn:
                        clean = irow.isbn.replace("-", "").replace(" ", "").upper()
                        by_isbn.setdefault(clean, irow)

        return by_barcode, by_isbn

    def load_single_issue(self, gcd_issue_id: int) -> _IssueRow | None:
        cur = self.conn.cursor()
        cur.row_factory = None
        sql = self._issue_select_sql("i.id = ?")
        row = cur.execute(sql, (gcd_issue_id,)).fetchone()
        return self._row_to_issue(row) if row is not None else None


def _score_series_candidate(
    item: NormalizedCollectionItem,
    entry: _SeriesEntry,
    matched_pub_ids: set[int],
) -> tuple[float, list[str]]:
    score = 0.0
    reasons: list[str] = []

    if matched_pub_ids:
        if entry.publisher_id in matched_pub_ids:
            score += 45.0
            reasons.append("publisher matched")
        else:
            score -= 35.0

    s_info = item.series_info
    if s_info.hint_start_year is not None and entry.year_began is not None:
        if entry.year_began == s_info.hint_start_year:
            score += 40.0
            reasons.append(f"series start year {entry.year_began} matched")
        elif abs(entry.year_began - s_info.hint_start_year) <= 1:
            score += 24.0
            reasons.append(f"series start year ~{entry.year_began}")
        else:
            score -= 20.0

    if item.parsed_year is not None and entry.year_began is not None:
        end_bound = (entry.year_ended or 2100) + 1
        if (entry.year_began - 1) <= item.parsed_year <= end_bound:
            score += 35.0
            reasons.append("release year within series run")
        else:
            dist = min(
                abs(item.parsed_year - entry.year_began),
                abs(item.parsed_year - (entry.year_ended or entry.year_began)),
            )
            score -= min(35.0, dist * 5.0)

    if s_info.volume_hint is not None:
        if entry.volume_rank == s_info.volume_hint:
            score += 20.0
            reasons.append(f"volume {s_info.volume_hint} rank matched")
        else:
            score -= 6.0

    # Country/language affinity
    is_jp_imprint = any(
        "hakusensha" in c.lower() or "jets" in c.lower()
        for c in item.publisher_candidates
    )
    if is_jp_imprint:
        if entry.country_code == "jp":
            score += 20.0
    else:
        if entry.country_code == "us":
            score += 15.0
        elif entry.country_code in ("ca", "gb", "uk"):
            score += 8.0
        elif entry.country_code and entry.country_code != "us":
            score -= 10.0
        if entry.language_code == "en":
            score += 10.0
        elif entry.language_code and entry.language_code != "en":
            score -= 10.0

    # Format affinity
    fmt_low = (item.raw.format or s_info.format_hint or "").strip().lower()
    is_book_item = fmt_low in ("trade paperback", "tp", "tpb", "graphic novel", "gn", "softcover", "hardcover", "hc")
    is_book_series = (
        "book" in entry.pub_type_name
        or "trade" in entry.binding
        or "hardcover" in entry.binding
        or any(tok in entry.name.lower() for tok in ("tpb", "graphic novel", "omnibus", "guidebook"))
    )
    if fmt_low:
        if is_book_item == is_book_series:
            score += 10.0
        else:
            score -= 8.0

    return score, reasons


def _norm_issue_token(num: str) -> str:
    cleaned = (num or "").strip().lower()
    if cleaned.isdigit():
        return str(int(cleaned))
    return cleaned


def _pick_best_issue_in_series(
    item: NormalizedCollectionItem,
    series_entry: _SeriesEntry,
    issues: list[_IssueRow],
) -> tuple[_IssueRow | None, float, bool, list[str]]:
    """Find best matching issue & variant inside a series.

    Returns (best_issue, date_and_variant_bonus, variant_matched_flag, reasons).
    """
    if not issues:
        return None, 0.0, False, []

    cand_norms = {_norm_issue_token(c) for c in item.issue_info.candidate_numbers if c}
    if item.series_info.is_annual and any(
        tok in series_entry.name.lower() for tok in ("'97", "'98", "'99", "'00", "'01", "1997", "1998", "1999", "2000", "2001")
    ):
        cand_norms.update({"[nn]", "nn", "1"})
    matched_issues = [i for i in issues if _norm_issue_token(i.number) in cand_norms]

    if not matched_issues and item.issue_info.base_issue_number:
        base_low = item.issue_info.base_issue_number.lower()
        matched_issues = [
            i for i in issues if i.number.lower().startswith(base_low + " ") or i.number.lower() == base_low
        ]

    if not matched_issues:
        return None, 0.0, False, []

    var_desc = item.raw.variant_description.strip().lower()
    var_code = item.issue_info.variant_code.upper()
    wants_base = (
        (not var_desc and (not var_code or var_code == "A"))
        or any(
            k in var_desc
            for k in ("direct edition", "first printing", "regular edition", "regular cover")
        )
    )
    wants_newsstand = "newsstand" in var_desc

    best_row: _IssueRow | None = None
    best_score = -999.0
    best_reasons: list[str] = []
    best_var_flag = False

    for irow in matched_issues:
        sc = 0.0
        reasons: list[str] = []
        vflag = False

        # Exact base vs legacy preference
        if _norm_issue_token(irow.number) == _norm_issue_token(item.issue_info.base_issue_number):
            sc += 15.0
        elif item.issue_info.legacy_number and _norm_issue_token(irow.number) == _norm_issue_token(
            item.issue_info.legacy_number
        ):
            sc += 10.0
            reasons.append("matched via legacy number")

        # Date tolerance (±1 yr for on-sale vs cover date)
        if item.parsed_year is not None and irow.year is not None:
            delta = abs(item.parsed_year - irow.year)
            if delta == 0:
                sc += 25.0
                reasons.append(f"year {irow.year} matched")
            elif delta == 1:
                sc += 15.0
                reasons.append(f"year {irow.year} within ±1 yr on-sale window")
            else:
                sc -= min(35.0, delta * 8.0)

        # Variant disambiguation
        vname_low = irow.variant_name.lower()
        if len(matched_issues) > 1 or irow.variant_of_id is not None or var_desc or var_code:
            if wants_base:
                if irow.variant_of_id is None:
                    sc += 20.0
                    reasons.append("base/direct issue selected")
                elif "direct" in vname_low or "regular" in vname_low:
                    sc += 18.0
                    vflag = True
                    reasons.append(f"variant '{irow.variant_name}' matched")
                else:
                    sc -= 10.0
            elif wants_newsstand:
                if "newsstand" in vname_low:
                    sc += 24.0
                    vflag = True
                    reasons.append("newsstand variant matched")
                elif irow.variant_of_id is None:
                    sc += 5.0
            else:
                if var_desc and vname_low:
                    ratio = fuzz.token_sort_ratio(var_desc, vname_low)
                    if ratio >= 60:
                        sc += 20.0 + (ratio / 10.0)
                        vflag = True
                        reasons.append(f"variant '{irow.variant_name}' matched ({ratio:.0f}%)")
                if var_code and vname_low and (f" {var_code.lower()}" in f" {vname_low}" or f"[{var_code.lower()}]" in vname_low):
                    sc += 15.0
                    vflag = True
                    reasons.append(f"variant code {var_code} matched")
                if irow.variant_of_id is None and not vflag:
                    sc += 8.0

        if sc > best_score:
            best_score = sc
            best_row = irow
            best_reasons = reasons
            best_var_flag = vflag

    return best_row, best_score, best_var_flag, best_reasons


def compute_discrepancies(
    item: NormalizedCollectionItem,
    series_entry: _SeriesEntry | None,
    pub_entry: _PubEntry | None,
    issue_row: _IssueRow | None,
) -> list[ParityDiscrepancy]:
    """Compute explicit user-file-vs-GCD discrepancies for a collection item."""
    discrepancies: list[ParityDiscrepancy] = []

    if item.copy_count > 1:
        row_list = ", ".join(str(r) for r in item.source_rows[:8])
        if len(item.source_rows) > 8:
            row_list += f" (+{len(item.source_rows) - 8} more)"
        discrepancies.append(
            ParityDiscrepancy(
                field="duplicate",
                collection_value=f"{item.copy_count} copies",
                gcd_value="1 canonical issue",
                severity=DiscrepancySeverity.INFO,
                explanation=f"{item.copy_count} copies consolidated from source rows {row_list}.",
            )
        )

    if issue_row is None or series_entry is None or pub_entry is None:
        return discrepancies

    # Publisher discrepancy
    if item.raw.publisher.strip():
        raw_p_low = item.raw.publisher.strip().lower()
        gcd_p_low = pub_entry.raw_name.lower()
        if raw_p_low != gcd_p_low:
            sev = DiscrepancySeverity.INFO
            expl = f"Listed as '{item.raw.publisher}' in file vs '{pub_entry.display_name}' in GCD."
            if item.is_imprint_mapped:
                expl = f"Imprint '{item.raw.publisher}' maps to parent publisher '{pub_entry.display_name}' in GCD."
            discrepancies.append(
                ParityDiscrepancy(
                    field="publisher",
                    collection_value=item.raw.publisher,
                    gcd_value=pub_entry.display_name,
                    severity=sev,
                    explanation=expl,
                )
            )

    # Series discrepancy
    if item.raw.series.strip() and item.raw.series.strip().lower() != series_entry.name.lower():
        alias_targets = {
            fold_series_key(a)
            for a in SERIES_CONTINUITY_ALIASES.get(item.series_info.folded_key, ())
        }
        if series_entry.folded_key in alias_targets:
            expl = (
                f"Series continuity rename in GCD: '{item.raw.series}' maps to "
                f"'{series_entry.name} ({series_entry.year_began or '?'})'."
            )
        else:
            expl = "Series title formatting, volume, or year suffix differs from GCD."
        discrepancies.append(
            ParityDiscrepancy(
                field="series",
                collection_value=item.raw.series,
                gcd_value=f"{series_entry.name} ({series_entry.year_began or '?'})",
                severity=DiscrepancySeverity.INFO,
                explanation=expl,
            )
        )

    # Issue number discrepancy (dual/legacy, variant suffix, blank recovered)
    if item.raw.issue.strip() != issue_row.number:
        discrepancies.append(
            ParityDiscrepancy(
                field="issue_number",
                collection_value=item.raw.issue or "(blank)",
                gcd_value=issue_row.number,
                severity=DiscrepancySeverity.INFO,
                explanation=f"Issue number '{item.raw.issue or '(blank)'}' maps to GCD '#{issue_row.number}'.",
            )
        )

    # Variant discrepancy
    var_desc = item.raw.variant_description.strip()
    var_code = item.issue_info.variant_code
    is_nonbase_user_variant = bool(
        (var_code and var_code != "A")
        or (
            var_desc
            and not any(
                k in var_desc.lower()
                for k in ("direct edition", "first printing", "regular edition", "regular cover")
            )
        )
    )
    if is_nonbase_user_variant and not issue_row.variant_name:
        discrepancies.append(
            ParityDiscrepancy(
                field="variant",
                collection_value=var_desc or f"Variant {var_code}",
                gcd_value="(Base issue)",
                severity=DiscrepancySeverity.WARNING,
                explanation="Matched to GCD base issue; specific variant may be unrecorded in GCD.",
            )
        )
    elif var_desc and issue_row.variant_name and var_desc.lower() != issue_row.variant_name.lower():
        discrepancies.append(
            ParityDiscrepancy(
                field="variant",
                collection_value=var_desc,
                gcd_value=issue_row.variant_name,
                severity=DiscrepancySeverity.INFO,
                explanation="Variant wording differs from GCD variant_name.",
            )
        )

    # Publication / on-sale date discrepancy
    if item.parsed_year is not None and issue_row.year is not None and abs(item.parsed_year - issue_row.year) >= 1:
        discrepancies.append(
            ParityDiscrepancy(
                field="publication_date",
                collection_value=item.raw.release_date or str(item.parsed_year),
                gcd_value=issue_row.publication_date or str(issue_row.year),
                severity=DiscrepancySeverity.INFO,
                explanation="Release/on-sale year differs from GCD cover date year.",
            )
        )

    # Barcode / ISBN hint
    if not item.barcode_full and not item.isbn_clean and not issue_row.barcode and not issue_row.isbn:
        discrepancies.append(
            ParityDiscrepancy(
                field="barcode_isbn",
                collection_value="(none in file)",
                gcd_value="(missing in GCD)",
                severity=DiscrepancySeverity.INFO,
                explanation="Neither your file nor GCD has a barcode/ISBN for this issue (quick-win scan opportunity!).",
            )
        )

    return discrepancies


def _build_candidate(
    idx: GcdMatcherIndex,
    irow: _IssueRow,
    ser: _SeriesEntry,
    confidence: float,
    reasons: list[str],
    item: NormalizedCollectionItem,
) -> MatchCandidate:
    pub = idx.publishers[ser.publisher_id]
    return MatchCandidate(
        gcd_issue_id=irow.issue_id,
        gcd_series_id=ser.series_id,
        publisher_name=pub.display_name,
        country_code=ser.country_code,
        series_name=ser.name,
        series_year_began=ser.year_began,
        issue_number=irow.number,
        variant_name=irow.variant_name,
        publication_date=irow.publication_date,
        gcd_is_indexed=irow.is_indexed,
        confidence=round(max(0.0, min(1.0, confidence)), 3),
        match_reasons=reasons,
        discrepancies=compute_discrepancies(item, ser, pub, irow),
        comics_org_url=f"https://www.comics.org/issue/{irow.issue_id}/",
    )


def _fetch_audit_target_map(
    wb_path: Path | None,
    issue_ids: set[int],
) -> dict[int, dict[str, Any]]:
    if wb_path is None or not wb_path.is_file() or not issue_ids:
        return {}
    wb_conn = open_workbench_db(wb_path, create_parents=False)
    try:
        tables = list_tables(wb_conn)
        if "audit_snapshots" not in tables or "audit_impact_targets" not in tables:
            return {}
        snap_row = wb_conn.execute(
            "SELECT snapshot_id FROM audit_snapshots ORDER BY analyzed_at DESC, rowid DESC LIMIT 1"
        ).fetchone()
        if snap_row is None:
            return {}
        snapshot_id = str(snap_row["snapshot_id"])
        cols = set(get_usable_columns({"tables": {"t": {"present": True, "columns": [r[1] for r in wb_conn.execute('PRAGMA table_info("audit_impact_targets")').fetchall()]}}}, "t"))
        if not cols:
            cols = {str(r[1]) for r in wb_conn.execute('PRAGMA table_info("audit_impact_targets")').fetchall()}

        id_list = sorted(issue_ids)
        out: dict[int, dict[str, Any]] = {}
        for i in range(0, len(id_list), _ISSUE_BATCH_SIZE):
            chunk = id_list[i : i + _ISSUE_BATCH_SIZE]
            placeholders = ", ".join("?" for _ in chunk)
            rows = wb_conn.execute(
                f"""
                SELECT *
                FROM audit_impact_targets
                WHERE snapshot_id = ? AND gcd_issue_id IN ({placeholders})
                """,
                [snapshot_id, *chunk],
            ).fetchall()
            for r in rows:
                out[int(r["gcd_issue_id"])] = dict(r)
        return out
    finally:
        wb_conn.close()


def apply_audit_metadata_to_record(
    record: CollectionItemRecord,
    audit_row: dict[str, Any] | None,
) -> CollectionItemRecord:
    """Attach live Backlog/Precision audit target metadata onto a matched CollectionItemRecord."""
    if record.gcd_issue_id is None:
        return record

    url = f"https://www.comics.org/issue/{record.gcd_issue_id}/"
    if audit_row is not None:
        raw_cats = json.loads(str(audit_row["missing_categories_json"]))
        return record.model_copy(
            update={
                "completeness_status": CompletenessStatus(str(audit_row["completeness_status"])),
                "priority_mode": (
                    str(audit_row["priority_mode"])  # type: ignore[arg-type]
                    if audit_row.get("priority_mode") in ("backlog", "precision")
                    else "precision"
                ),
                "missing_categories": [GapCategory(c) for c in raw_cats],
                "impact_score": float(audit_row["impact_score"]),
                "effort_tier": EffortTier(str(audit_row["effort_tier"])),
                "series_completeness_pct": float(audit_row["series_completeness_pct"]),
                "series_total_issues": int(audit_row["series_total_issues"]),
                "rationale": str(audit_row["rationale"]),
                "comics_org_url": str(audit_row["comics_org_url"] or url),
            }
        )

    # Not in audit_impact_targets -> Complete in latest snapshot (or no snapshot loaded yet)
    return record.model_copy(
        update={
            "completeness_status": CompletenessStatus.COMPLETE,
            "priority_mode": None,
            "missing_categories": [],
            "impact_score": 0.0,
            "effort_tier": None,
            "comics_org_url": url,
        }
    )


def _is_publisher_compatible(
    item: NormalizedCollectionItem,
    ser: _SeriesEntry,
    pub_ids: set[int],
) -> bool:
    """Reject cross-publisher and foreign-reprint false positives when publisher is known."""
    if not pub_ids:
        return True
    if ser.publisher_id in pub_ids:
        return True
    # Allow English/US co-imprints only when user didn't match a known publisher
    return False


def _annual_series_lookup_keys(it: NormalizedCollectionItem) -> list[str]:
    if not it.series_info.is_annual:
        return []
    yr = it.parsed_year
    if yr is None and it.issue_info.base_issue_number.isdigit() and len(it.issue_info.base_issue_number) == 4:
        yr = int(it.issue_info.base_issue_number)
    if yr is None or not (1995 <= yr <= 2005):
        return []

    base = it.series_info.base_series
    base_no_ann = base.replace("Annual", "").replace("annual", "").strip()
    if not base_no_ann:
        return []
    yy = str(yr)[2:]
    candidates = [
        f"{base_no_ann} '{yy}",
        f"{base_no_ann} {yr}",
        f"{base_no_ann} Annual '{yy}",
        f"{base_no_ann} Annual {yr}",
    ]
    out: list[str] = []
    for c in candidates:
        fk = fold_series_key(c)
        if fk and fk not in out:
            out.append(fk)
    return out


def match_collection_items(
    items: list[NormalizedCollectionItem],
    collection_id: str,
    dump_path: Path,
    workbench_db_path: Path | None,
) -> list[CollectionItemRecord]:
    """Match normalized collection items against read-only GCD dump and live audit targets."""
    gcd_conn = open_gcd_readonly(dump_path)
    try:
        idx = GcdMatcherIndex(gcd_conn, workbench_db_path)

        # Tier 1: Batch Barcode / ISBN lookup
        barcodes: set[str] = set()
        isbns: set[str] = set()
        for it in items:
            if it.barcode_full:
                barcodes.add(it.barcode_full)
            if it.barcode_prefix:
                barcodes.add(it.barcode_prefix)
            if it.isbn_clean:
                isbns.add(it.isbn_clean)
        bc_map, isbn_map = idx.lookup_issues_by_barcodes_isbns(barcodes, isbns)

        # Resolve publisher IDs & candidate series IDs upfront so we batch-load gcd_issue once
        item_pub_ids: dict[str, set[int]] = {}
        item_series_cands: dict[str, list[_SeriesEntry]] = {}
        needed_series_ids: set[int] = set()

        tier1_matches: dict[str, _IssueRow] = {}
        for it in items:
            matched_t1 = (
                bc_map.get(it.barcode_full)
                or bc_map.get(it.barcode_prefix)
                or isbn_map.get(it.isbn_clean)
            )
            if matched_t1 is not None:
                tier1_matches[it.item_id] = matched_t1
                continue

            pub_ids = idx.resolve_pub_ids(it.publisher_candidates)
            item_pub_ids[it.item_id] = pub_ids

            keys: list[str] = []
            for candidate_title in [it.series_info.base_series, *it.series_info.alt_series]:
                for fk in fold_series_lookup_keys(candidate_title):
                    if fk not in keys:
                        keys.append(fk)
            for fk in _annual_series_lookup_keys(it):
                if fk not in keys:
                    keys.append(fk)

            cands: list[_SeriesEntry] = []
            seen_sids: set[int] = set()
            for k in keys:
                for ser in idx.series_by_folded.get(k, ()):
                    if ser.series_id not in seen_sids:
                        seen_sids.add(ser.series_id)
                        cands.append(ser)
            item_series_cands[it.item_id] = cands
            for ser in cands:
                needed_series_ids.add(ser.series_id)

        idx.batch_load_issues_for_series(needed_series_ids)

        # Evaluate Tier 1 & Tier 2; collect Tier 3 unresolved items
        results_by_id: dict[str, tuple[MatchStatus, MatchTier, float, _IssueRow | None, list[str], list[MatchCandidate]]] = {}
        tier3_items: list[NormalizedCollectionItem] = []

        for it in items:
            if it.item_id in tier1_matches:
                irow = tier1_matches[it.item_id]
                results_by_id[it.item_id] = (
                    MatchStatus.EXACT,
                    MatchTier.BARCODE_ISBN,
                    0.99,
                    irow,
                    ["barcode/ISBN exact match"],
                    [],
                )
                continue

            cands = item_series_cands[it.item_id]
            pub_ids = item_pub_ids[it.item_id]
            if not cands:
                tier3_items.append(it)
                continue

            scored_hits: list[tuple[float, _IssueRow, _SeriesEntry, bool, list[str]]] = []
            mismatched_hits: list[tuple[float, _IssueRow, _SeriesEntry, bool, list[str]]] = []
            for ser in cands:
                ser_score, ser_reasons = _score_series_candidate(it, ser, pub_ids)
                issues = idx.issues_by_series_cache.get(ser.series_id, [])
                irow, iss_score, vflag, iss_reasons = _pick_best_issue_in_series(it, ser, issues)
                if irow is not None:
                    hit = (ser_score + iss_score, irow, ser, vflag, [*ser_reasons, *iss_reasons])
                    if _is_publisher_compatible(it, ser, pub_ids):
                        scored_hits.append(hit)
                    else:
                        mismatched_hits.append(hit)

            if not scored_hits:
                # Don't stop on mismatched-publisher / foreign-reprint series; fall through to Tier 3
                tier3_items.append(it)
                continue

            scored_hits.sort(key=lambda x: (-x[0], x[1].issue_id))
            top_score, top_issue, top_ser, top_vflag, top_reasons = scored_hits[0]
            second_score = scored_hits[1][0] if len(scored_hits) > 1 else -999.0

            tier = MatchTier.VARIANT_MATCHED if top_vflag else MatchTier.STRUCTURED_EXACT

            if top_score >= 60.0 and (top_score - second_score >= 8.0 or len(scored_hits) == 1):
                conf = min(0.98, 0.85 + max(0.0, top_score - 60.0) / 300.0)
                status = MatchStatus.EXACT
            elif top_score >= 35.0:
                conf = max(0.65, min(0.84, 0.65 + (top_score - 35.0) / 130.0))
                status = MatchStatus.LIKELY_VERIFY
            else:
                conf = 0.55
                status = MatchStatus.AMBIGUOUS

            alt_cands = [
                _build_candidate(idx, ir, se, min(0.95, max(0.3, 0.5 + sc / 200.0)), rs, it)
                for sc, ir, se, _, rs in scored_hits[:3]
            ]
            results_by_id[it.item_id] = (status, tier, round(conf, 3), top_issue, top_reasons, alt_cands)

        # Tier 3: FTS5 + RapidFuzz fallback (cached per unique (folded_key, publisher_key))
        fts_series_cache: dict[str, list[int]] = {}
        has_fts = False
        if workbench_db_path is not None and workbench_db_path.is_file():
            wb_check = open_workbench_db(workbench_db_path, create_parents=False)
            try:
                has_fts = "fts_series" in list_tables(wb_check)
            finally:
                wb_check.close()

        # Precompute publisher-scoped series lists for fast RapidFuzz fallback
        series_by_pub: dict[int, list[_SeriesEntry]] = defaultdict(list)
        if tier3_items:
            for ser in idx.series_by_id.values():
                series_by_pub[ser.publisher_id].append(ser)

        for it in tier3_items:
            pub_ids = item_pub_ids.get(it.item_id, set())
            fuzzy_sids: list[tuple[int, float]] = []

            query_title = it.series_info.base_series or it.raw.series
            if has_fts and workbench_db_path is not None and query_title.strip():
                cache_key = query_title.lower().strip()
                if cache_key not in fts_series_cache:
                    try:
                        fts_hits = search_gcd(query_title, workbench_db_path, entity_type="series", limit=12)
                        fts_series_cache[cache_key] = [h.gcd_id for h in fts_hits]
                    except Exception:
                        fts_series_cache[cache_key] = []
                for sid in fts_series_cache[cache_key]:
                    ser = idx.series_by_id.get(sid)
                    if ser is not None:
                        ratio = fuzz.token_sort_ratio(it.series_info.folded_key, ser.folded_key)
                        if ratio >= 55.0:
                            fuzzy_sids.append((sid, ratio))

            # Publisher-scoped RapidFuzz fallback if FTS returned nothing strong
            if not fuzzy_sids and pub_ids and it.series_info.folded_key:
                for pid in pub_ids:
                    for ser in series_by_pub.get(pid, ()):
                        ratio = fuzz.token_sort_ratio(it.series_info.folded_key, ser.folded_key)
                        if ratio >= 72.0:
                            fuzzy_sids.append((ser.series_id, ratio))
                fuzzy_sids.sort(key=lambda x: -x[1])
                fuzzy_sids = fuzzy_sids[:8]

            if fuzzy_sids:
                idx.batch_load_issues_for_series({sid for sid, _ in fuzzy_sids})
                fuzzy_hits: list[tuple[float, _IssueRow, _SeriesEntry, list[str]]] = []
                for sid, ratio in fuzzy_sids:
                    ser = idx.series_by_id[sid]
                    ser_score, ser_reasons = _score_series_candidate(it, ser, pub_ids)
                    issues = idx.issues_by_series_cache.get(sid, [])
                    irow, iss_score, _, iss_reasons = _pick_best_issue_in_series(it, ser, issues)
                    if irow is not None:
                        total = (ratio * 0.7) + (ser_score * 0.4) + iss_score
                        fuzzy_hits.append(
                            (total, irow, ser, [f"fuzzy title {ratio:.0f}%", *ser_reasons, *iss_reasons])
                        )
                    elif issues:
                        fuzzy_hits.append(
                            (ratio * 0.4 + ser_score * 0.2, issues[0], ser, [f"series candidate ({ratio:.0f}%)"])
                        )

                if fuzzy_hits:
                    fuzzy_hits.sort(key=lambda x: (-x[0], x[1].issue_id))
                    compat_hits = [h for h in fuzzy_hits if _is_publisher_compatible(it, h[2], pub_ids)]
                    cands_pool = compat_hits or fuzzy_hits
                    cands_out = [
                        _build_candidate(idx, ir, se, min(0.84, max(0.3, sc / 130.0)), rs, it)
                        for sc, ir, se, rs in cands_pool[:3]
                    ]
                    if not compat_hits:
                        results_by_id[it.item_id] = (
                            MatchStatus.UNMATCHED,
                            MatchTier.UNMATCHED,
                            0.0,
                            None,
                            ["publisher mismatch: preserving closest candidates only"],
                            cands_out,
                        )
                        continue
                    top_total, top_irow, top_ser, top_reasons = compat_hits[0]
                    if top_total >= 78.0 and _norm_issue_token(top_irow.number) in {
                        _norm_issue_token(c) for c in it.issue_info.candidate_numbers if c
                    }:
                        conf = round(min(0.84, max(0.65, top_total / 120.0)), 3)
                        results_by_id[it.item_id] = (
                            MatchStatus.LIKELY_VERIFY,
                            MatchTier.FUZZY_FTS,
                            conf,
                            top_irow,
                            top_reasons,
                            cands_out,
                        )
                        continue
                    elif top_total >= 55.0:
                        conf = round(min(0.64, max(0.50, top_total / 120.0)), 3)
                        results_by_id[it.item_id] = (
                            MatchStatus.AMBIGUOUS,
                            MatchTier.FUZZY_FTS,
                            conf,
                            top_irow,
                            top_reasons,
                            cands_out,
                        )
                        continue
                    else:
                        results_by_id[it.item_id] = (
                            MatchStatus.UNMATCHED,
                            MatchTier.UNMATCHED,
                            0.0,
                            None,
                            ["no confident issue match found"],
                            cands_out,
                        )
                        continue

            results_by_id[it.item_id] = (
                MatchStatus.UNMATCHED,
                MatchTier.UNMATCHED,
                0.0,
                None,
                ["no matching GCD series or issue found"],
                [],
            )

        # Build CollectionItemRecord objects & join live audit_impact_targets
        matched_issue_ids = {
            res[3].issue_id
            for res in results_by_id.values()
            if res[3] is not None and res[0] != MatchStatus.UNMATCHED
        }
        audit_map = _fetch_audit_target_map(workbench_db_path, matched_issue_ids)

        records: list[CollectionItemRecord] = []
        for it in items:
            status, tier, conf, irow, reasons, alt_cands = results_by_id[it.item_id]
            ser = idx.series_by_id.get(irow.series_id) if irow is not None else None
            pub = idx.publishers.get(ser.publisher_id) if ser is not None else None
            discrepancies = compute_discrepancies(
                it,
                ser if status != MatchStatus.UNMATCHED else None,
                pub if status != MatchStatus.UNMATCHED else None,
                irow if status != MatchStatus.UNMATCHED else None,
            )
            matched_row = irow if status != MatchStatus.UNMATCHED else None

            rec = CollectionItemRecord(
                item_id=it.item_id,
                collection_id=collection_id,
                source_rows=it.source_rows,
                copy_count=it.copy_count,
                series_raw=it.raw.series,
                issue_raw=it.raw.issue,
                variant_description=it.raw.variant_description,
                publisher_raw=it.raw.publisher,
                release_date_raw=it.raw.release_date,
                format_raw=it.raw.format,
                added_date_raw=it.raw.added_date,
                barcode_raw=it.raw.barcode,
                isbn_raw=it.raw.isbn,
                storage_box=it.raw.storage_box,
                grade=it.raw.grade,
                base_series=it.series_info.base_series,
                volume_hint=it.series_info.volume_hint,
                year_range_hint=it.series_info.year_range_hint,
                base_issue_number=it.issue_info.base_issue_number,
                variant_code=it.issue_info.variant_code,
                legacy_number=it.issue_info.legacy_number,
                parsed_year=it.parsed_year,
                normalized_publisher=it.normalized_publisher,
                match_status=status,
                match_tier=tier,
                match_confidence=conf,
                match_reasons=reasons,
                discrepancies=discrepancies,
                candidate_matches=alt_cands,
                gcd_issue_id=matched_row.issue_id if matched_row else None,
                gcd_series_id=ser.series_id if (matched_row and ser) else None,
                gcd_publisher_name=pub.display_name if (matched_row and pub) else "",
                gcd_country_code=ser.country_code if (matched_row and ser) else "",
                gcd_series_name=ser.name if (matched_row and ser) else "",
                gcd_series_year_began=ser.year_began if (matched_row and ser) else None,
                gcd_issue_number=matched_row.number if matched_row else "",
                gcd_variant_name=matched_row.variant_name if matched_row else "",
                gcd_publication_date=matched_row.publication_date if matched_row else "",
                gcd_is_indexed=matched_row.is_indexed if matched_row else None,
            )
            if matched_row is not None:
                rec = apply_audit_metadata_to_record(rec, audit_map.get(matched_row.issue_id))
            records.append(rec)

        return records
    finally:
        gcd_conn.close()


def build_manual_override_record(
    existing_record: CollectionItemRecord,
    gcd_issue_id: int,
    dump_path: Path,
    workbench_db_path: Path | None,
) -> CollectionItemRecord:
    """Confirm a candidate gcd_issue_id for an existing CollectionItemRecord."""
    gcd_conn = open_gcd_readonly(dump_path)
    try:
        idx = GcdMatcherIndex(gcd_conn, workbench_db_path)
        irow = idx.load_single_issue(gcd_issue_id)
        if irow is None:
            from backend.collection.exceptions import CollectionNotFoundError

            raise CollectionNotFoundError(
                f"GCD issue {gcd_issue_id} was not found in the active GCD dump."
            )
        ser = idx.series_by_id.get(irow.series_id)
        pub = idx.publishers.get(ser.publisher_id) if ser else None

        # Reconstruct minimal NormalizedCollectionItem to compute clean discrepancies
        from backend.collection.normalizer import (
            NormalizedCollectionItem,
            normalize_issue_number,
            normalize_series_title,
        )
        from backend.collection.parsers import RawCollectionRow

        raw = RawCollectionRow(
            row_number=existing_record.source_rows[0] if existing_record.source_rows else 1,
            series=existing_record.series_raw,
            issue=existing_record.issue_raw,
            variant_description=existing_record.variant_description,
            publisher=existing_record.publisher_raw,
            release_date=existing_record.release_date_raw,
            format=existing_record.format_raw,
            barcode=existing_record.barcode_raw,
            isbn=existing_record.isbn_raw,
        )
        s_info = normalize_series_title(raw.series)
        i_info = normalize_issue_number(
            raw.issue,
            raw.variant_description,
            existing_record.parsed_year,
            raw.format or s_info.format_hint,
            s_info.is_annual,
        )
        norm_item = NormalizedCollectionItem(
            item_id=existing_record.item_id,
            source_rows=existing_record.source_rows,
            copy_count=existing_record.copy_count,
            raw=raw,
            series_info=s_info,
            issue_info=i_info,
            parsed_year=existing_record.parsed_year,
            normalized_publisher=existing_record.normalized_publisher,
            barcode_full=existing_record.barcode_raw.strip(),
            isbn_clean=existing_record.isbn_raw.strip(),
        )
        discrepancies = compute_discrepancies(norm_item, ser, pub, irow)
        audit_map = _fetch_audit_target_map(workbench_db_path, {irow.issue_id})

        updated = existing_record.model_copy(
            update={
                "match_status": MatchStatus.EXACT,
                "match_tier": MatchTier.MANUAL_OVERRIDE,
                "match_confidence": 1.0,
                "match_reasons": ["manually confirmed by contributor"],
                "discrepancies": discrepancies,
                "gcd_issue_id": irow.issue_id,
                "gcd_series_id": ser.series_id if ser else None,
                "gcd_publisher_name": pub.display_name if pub else "",
                "gcd_country_code": ser.country_code if ser else "",
                "gcd_series_name": ser.name if ser else "",
                "gcd_series_year_began": ser.year_began if ser else None,
                "gcd_issue_number": irow.number,
                "gcd_variant_name": irow.variant_name,
                "gcd_publication_date": irow.publication_date,
                "gcd_is_indexed": irow.is_indexed,
            }
        )
        return apply_audit_metadata_to_record(updated, audit_map.get(irow.issue_id))
    finally:
        gcd_conn.close()
