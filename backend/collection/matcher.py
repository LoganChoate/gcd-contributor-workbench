"""Fast 4-tier read-only GCD matcher, discrepancy analyzer, and audit-target joiner."""

from __future__ import annotations

import json
import re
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
    parse_price_float,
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
_BRACKET_TEXT_RE = re.compile(r"\[([^\]]+)\]")
_PAREN_DECIMAL_RE = re.compile(r"\((\d+\.\d+)\)")
_BRACKET_NUM_RE = re.compile(r"^\[(\d+[A-Za-z]?)\]$")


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
    price_num: float | None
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
        return f"+{alias}.deleted = 0"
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
        self.story_cols = get_usable_columns(self.report, "gcd_story")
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

        self.cover_story_type_ids: set[int] = set()
        if "gcd_story_type" in self.all_tables:
            for tid, tname in gcd_conn.execute("SELECT id, name FROM gcd_story_type").fetchall():
                if str(tname or "").strip().lower() == "cover":
                    self.cover_story_type_ids.add(int(tid))
        if not self.cover_story_type_ids:
            self.cover_story_type_ids = {6}

        self.publishers: dict[int, _PubEntry] = {}
        self.pub_lookup: dict[str, set[int]] = defaultdict(set)
        self._load_publishers()

        self.series_by_id: dict[int, _SeriesEntry] = {}
        self.series_by_folded: dict[str, list[_SeriesEntry]] = defaultdict(list)
        self.series_by_pub: dict[int, list[_SeriesEntry]] = defaultdict(list)
        self._load_series()

        self.issues_by_series_cache: dict[int, list[_IssueRow]] = {}
        self.story_titles_cache: dict[int, list[str]] = {}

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
            self.series_by_pub[pid_i].append(entry)

            indexed_keys: set[str] = set()
            if folded:
                indexed_keys.add(folded)
            # Bilingual [English] extraction e.g. "ベルセルク [Berserk]" -> index "berserk"
            for bracket_seg in _BRACKET_TEXT_RE.findall(name_s):
                bf = fold_series_key(bracket_seg)
                if bf:
                    indexed_keys.add(bf)
            for ik in indexed_keys:
                self.series_by_folded[ik].append(entry)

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
                {_col("i", self.iss_cols, "price", "''")},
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
            price_num=parse_price_float(str(row[5] or "")),
            barcode=re.sub(r"[\s-]+", "", str(row[6] or "").strip()),
            isbn=re.sub(r"[\s-]+", "", str(row[7] or "").strip()).upper(),
            variant_of_id=int(row[8]) if row[8] is not None else None,
            variant_name=str(row[9] or "").strip(),
            is_indexed=int(row[10]) if row[10] is not None else 0,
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
        exact_barcodes: set[str],
        base_12_prefixes: set[str],
        isbns: set[str],
    ) -> tuple[dict[str, list[_IssueRow]], dict[str, list[_IssueRow]], dict[str, list[_IssueRow]]]:
        by_exact_bc: dict[str, list[_IssueRow]] = defaultdict(list)
        by_base_12: dict[str, list[_IssueRow]] = defaultdict(list)
        by_isbn: dict[str, list[_IssueRow]] = defaultdict(list)
        raw_iss_cols = set(self.report["tables"].get("gcd_issue", {}).get("columns", []))

        cur = self.conn.cursor()
        cur.row_factory = None

        all_bc_lookup = sorted(exact_barcodes | base_12_prefixes)
        if all_bc_lookup and "barcode" in self.iss_cols:
            for idx in range(0, len(all_bc_lookup), _ISSUE_BATCH_SIZE):
                chunk = all_bc_lookup[idx : idx + _ISSUE_BATCH_SIZE]
                placeholders = ", ".join("?" for _ in chunk)
                sql = self._issue_select_sql(f"i.barcode IN ({placeholders})")
                for row in cur.execute(sql, chunk).fetchall():
                    irow = self._row_to_issue(row)
                    if irow.barcode:
                        by_exact_bc[irow.barcode].append(irow)
                        if len(irow.barcode) >= 12:
                            by_base_12[irow.barcode[:12]].append(irow)

            # Check 12-digit prefix range via B-tree index so sibling issues sharing a base UPC are also loaded
            for pfx in sorted(p for p in base_12_prefixes if len(p) == 12 and p.isdigit()):
                upper = pfx[:-1] + chr(ord(pfx[-1]) + 1)
                sql = self._issue_select_sql("i.barcode >= ? AND i.barcode < ?")
                for row in cur.execute(sql, (pfx, upper)).fetchall():
                    irow = self._row_to_issue(row)
                    if irow.barcode:
                        by_exact_bc[irow.barcode].append(irow)
                        by_base_12[pfx].append(irow)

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
                        by_isbn[irow.isbn].append(irow)

        return by_exact_bc, by_base_12, by_isbn

    def load_single_issue(self, gcd_issue_id: int) -> _IssueRow | None:
        cur = self.conn.cursor()
        cur.row_factory = None
        sql = self._issue_select_sql("i.id = ?")
        row = cur.execute(sql, (gcd_issue_id,)).fetchone()
        return self._row_to_issue(row) if row is not None else None

    def batch_fetch_story_titles(self, issue_ids: set[int]) -> dict[int, list[str]]:
        """Batch-fetch non-cover gcd_story titles for tie-breaking candidate issues."""
        missing = [iid for iid in sorted(issue_ids) if iid not in self.story_titles_cache]
        if missing:
            for iid in missing:
                self.story_titles_cache[iid] = []
            if (
                self.story_cols
                and "issue_id" in self.story_cols
                and "title" in self.story_cols
            ):
                type_filter = ""
                if "type_id" in self.story_cols and self.cover_story_type_ids:
                    cov_ids = ", ".join(str(x) for x in sorted(self.cover_story_type_ids))
                    type_filter = f" AND gs.type_id NOT IN ({cov_ids})"
                del_filter = f" AND {_not_deleted('gs', self.story_cols)}" if "deleted" in self.story_cols else ""
                cur = self.conn.cursor()
                cur.row_factory = None
                for idx in range(0, len(missing), _ISSUE_BATCH_SIZE):
                    chunk = missing[idx : idx + _ISSUE_BATCH_SIZE]
                    placeholders = ", ".join("?" for _ in chunk)
                    sql = f"""
                        SELECT gs.issue_id, gs.title
                        FROM gcd_story gs
                        WHERE gs.issue_id IN ({placeholders})
                          AND gs.title IS NOT NULL
                          AND TRIM(gs.title) != ''
                          {type_filter}
                          {del_filter}
                    """
                    for iid_val, title_val in cur.execute(sql, chunk).fetchall():
                        t_clean = str(title_val or "").strip()
                        if t_clean:
                            self.story_titles_cache[int(iid_val)].append(t_clean)
        return {iid: self.story_titles_cache.get(iid, []) for iid in issue_ids}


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
            score -= 25.0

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
            score -= 40.0 if dist >= 3 else dist * 8.0

    if s_info.volume_hint is not None:
        if entry.volume_rank == s_info.volume_hint:
            score += 20.0
            reasons.append(f"volume {s_info.volume_hint} rank matched")
        else:
            score -= 6.0

    # Country/language affinity (using explicit XML country when available!)
    if item.country_code:
        if entry.country_code == item.country_code:
            score += 18.0
            reasons.append(f"country '{item.country_code}' matched")
        elif entry.country_code and entry.country_code != item.country_code:
            score -= 15.0
    else:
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
    is_book_item = fmt_low in (
        "trade paperback",
        "tp",
        "tpb",
        "graphic novel",
        "gn",
        "softcover",
        "hardcover",
        "hc",
    )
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


def _gcd_issue_number_tokens(num: str) -> set[str]:
    """Extract comparable normalized issue tokens from gcd_issue.number (including [1], [nn], 1 (1.2))."""
    cleaned = (num or "").strip().lower()
    tokens: set[str] = set()
    if not cleaned:
        return tokens
    tokens.add(cleaned)
    if cleaned.isdigit():
        tokens.add(str(int(cleaned)))
    # Strip bracketed single token: "[1]" -> "1", "[nn]" -> "nn"
    bm = _BRACKET_NUM_RE.match(cleaned)
    if bm:
        inner = bm.group(1)
        tokens.add(inner)
        if inner.isdigit():
            tokens.add(str(int(inner)))
    if cleaned in ("[nn]", "nn"):
        tokens.update({"[nn]", "nn"})
    # Extract parenthesized decimal token: "1 (1.2)" -> "1.2"
    for dec in _PAREN_DECIMAL_RE.findall(cleaned):
        tokens.add(dec)
    return tokens


def _norm_issue_token(num: str) -> str:
    cleaned = (num or "").strip().lower()
    if cleaned.isdigit():
        return str(int(cleaned))
    return cleaned


def _score_issue_candidates_in_series(
    item: NormalizedCollectionItem,
    series_entry: _SeriesEntry,
    issues: list[_IssueRow],
) -> list[tuple[_IssueRow, float, bool, bool, list[str]]]:
    """Score all candidate issues inside a series, descending by score."""
    if not issues:
        return []

    cand_norms = {_norm_issue_token(c) for c in item.issue_info.candidate_numbers if c}
    is_split_annual = item.series_info.is_annual and any(
        tok in series_entry.name.lower()
        for tok in ("'97", "'98", "'99", "'00", "'01", "1997", "1998", "1999", "2000", "2001")
    )
    if is_split_annual:
        cand_norms.update({"[nn]", "nn", "1", "0"})

    # One-shot / bracketed [nn] / [1] parity for 1-issue GCD series or book formats
    if len(issues) == 1 and item.issue_info.is_oneshot_candidate:
        only_tokens = _gcd_issue_number_tokens(issues[0].number)
        if only_tokens & {"[nn]", "nn", "[1]", "1", ""}:
            cand_norms.update(only_tokens)

    matched_issues = [i for i in issues if (_gcd_issue_number_tokens(i.number) & cand_norms)]

    if not matched_issues and item.issue_info.base_issue_number:
        base_low = item.issue_info.base_issue_number.lower()
        matched_issues = [
            i
            for i in issues
            if i.number.lower().startswith(base_low + " ") or i.number.lower() == base_low
        ]

    if not matched_issues:
        return []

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

    scored: list[tuple[_IssueRow, float, bool, bool, list[str]]] = []
    for irow in matched_issues:
        sc = 0.0
        reasons: list[str] = []
        vflag = False
        diverged = False

        gcd_toks = _gcd_issue_number_tokens(irow.number)
        base_tok = _norm_issue_token(item.issue_info.base_issue_number)
        if base_tok in gcd_toks:
            sc += 15.0
        elif item.issue_info.legacy_number and _norm_issue_token(item.issue_info.legacy_number) in gcd_toks:
            sc += 10.0
            reasons.append("matched via legacy number")
        elif len(issues) == 1 and item.issue_info.is_oneshot_candidate:
            sc += 14.0
            reasons.append("one-shot [nn]/[1] matched")

        # Strict date-divergence guard
        if item.parsed_year is not None and irow.year is not None:
            delta = abs(item.parsed_year - irow.year)
            if delta == 0:
                sc += 25.0
                reasons.append(f"year {irow.year} matched")
            elif delta == 1:
                sc += 15.0
                reasons.append(f"year {irow.year} within ±1 yr window")
            elif delta == 2:
                sc -= 12.0
            else:
                diverged = True
                sc -= 40.0
                reasons.append(f"date diverged ({item.parsed_year} vs {irow.year})")

        # Cover price bonus & severe divergence penalty
        if item.cover_price_num is not None and irow.price_num is not None:
            if abs(item.cover_price_num - irow.price_num) <= 0.01:
                sc += 12.0
                reasons.append("cover price matched")
            elif item.cover_price_num > 0.0 and irow.price_num > 0.0:
                price_ratio = max(item.cover_price_num, irow.price_num) / min(
                    item.cover_price_num, irow.price_num
                )
                if price_ratio > 2.0:
                    sc -= 25.0
                    reasons.append("cover price diverged")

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
                if var_code and vname_low and (
                    f" {var_code.lower()}" in f" {vname_low}"
                    or f"[{var_code.lower()}]" in vname_low
                ):
                    sc += 15.0
                    vflag = True
                    reasons.append(f"variant code {var_code} matched")
                if irow.variant_of_id is None and not vflag:
                    sc += 8.0

        scored.append((irow, sc, vflag, diverged, reasons))

    scored.sort(key=lambda x: (-x[1], x[0].issue_id))
    return scored


def _pick_best_issue_in_series(
    item: NormalizedCollectionItem,
    series_entry: _SeriesEntry,
    issues: list[_IssueRow],
) -> tuple[_IssueRow | None, float, bool, bool, list[str]]:
    """Find best matching issue & variant inside a series.

    Returns (best_issue, score_bonus, variant_matched_flag, date_diverged_flag, reasons).
    """
    scored = _score_issue_candidates_in_series(item, series_entry, issues)
    if not scored:
        return None, 0.0, False, False, []
    return scored[0]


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
            expl = f"Listed as '{item.raw.publisher}' in file vs '{pub_entry.display_name}' in GCD."
            if item.is_imprint_mapped:
                expl = f"Imprint '{item.raw.publisher}' maps to parent publisher '{pub_entry.display_name}' in GCD."
            discrepancies.append(
                ParityDiscrepancy(
                    field="publisher",
                    collection_value=item.raw.publisher,
                    gcd_value=pub_entry.display_name,
                    severity=DiscrepancySeverity.INFO,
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

    # Publication / cover date discrepancy
    if item.parsed_year is not None and issue_row.year is not None and abs(item.parsed_year - issue_row.year) >= 1:
        sev = DiscrepancySeverity.WARNING if abs(item.parsed_year - issue_row.year) >= 3 else DiscrepancySeverity.INFO
        discrepancies.append(
            ParityDiscrepancy(
                field="publication_date",
                collection_value=(item.raw.cover_date or item.raw.release_date or str(item.parsed_year)),
                gcd_value=issue_row.publication_date or str(issue_row.year),
                severity=sev,
                explanation="Cover/release year differs from GCD cover date year.",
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


def _compute_barcode_quick_win(record: CollectionItemRecord) -> bool:
    return bool(
        record.gcd_issue_id is not None
        and GapCategory.MISSING_BARCODE_OR_ISBN in record.missing_categories
        and (record.barcode_raw.strip() or record.isbn_raw.strip())
    )


def apply_audit_metadata_to_record(
    record: CollectionItemRecord,
    audit_row: dict[str, Any] | None,
) -> CollectionItemRecord:
    """Attach live Backlog/Precision audit target metadata onto a matched CollectionItemRecord."""
    if record.gcd_issue_id is None:
        return record.model_copy(update={"barcode_quick_win": False}) if record.barcode_quick_win else record

    url = f"https://www.comics.org/issue/{record.gcd_issue_id}/"
    if audit_row is not None:
        raw_cats = json.loads(str(audit_row["missing_categories_json"]))
        missing_cats = [GapCategory(c) for c in raw_cats]
        updated = record.model_copy(
            update={
                "completeness_status": CompletenessStatus(str(audit_row["completeness_status"])),
                "priority_mode": (
                    str(audit_row["priority_mode"])  # type: ignore[arg-type]
                    if audit_row.get("priority_mode") in ("backlog", "precision")
                    else "precision"
                ),
                "missing_categories": missing_cats,
                "impact_score": float(audit_row["impact_score"]),
                "effort_tier": EffortTier(str(audit_row["effort_tier"])),
                "series_completeness_pct": float(audit_row["series_completeness_pct"]),
                "series_total_issues": int(audit_row["series_total_issues"]),
                "rationale": str(audit_row["rationale"]),
                "comics_org_url": str(audit_row["comics_org_url"] or url),
            }
        )
        return updated.model_copy(
            update={"barcode_quick_win": _compute_barcode_quick_win(updated)}
        )

    return record.model_copy(
        update={
            "completeness_status": CompletenessStatus.COMPLETE,
            "priority_mode": None,
            "missing_categories": [],
            "impact_score": 0.0,
            "effort_tier": None,
            "comics_org_url": url,
            "barcode_quick_win": False,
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
    return ser.publisher_id in pub_ids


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


def _resolve_tier1_barcode(
    it: NormalizedCollectionItem,
    idx: GcdMatcherIndex,
    by_exact_bc: dict[str, list[_IssueRow]],
    by_base_12: dict[str, list[_IssueRow]],
    by_isbn: dict[str, list[_IssueRow]],
    pub_ids: set[int],
) -> tuple[_IssueRow | None, MatchStatus, MatchTier, float, list[str]]:
    """Evaluate Tier 1 barcode/ISBN matches with collision & add-on guards."""
    # 1. ISBN exact match (Books / TPBs / Graphic Novels)
    if it.isbn_clean and it.isbn_clean in by_isbn:
        rows = by_isbn[it.isbn_clean]
        compat = [r for r in rows if _is_publisher_compatible(it, idx.series_by_id[r.series_id], pub_ids)] or rows
        return compat[0], MatchStatus.EXACT, MatchTier.BARCODE_ISBN, 0.99, ["ISBN exact match"]

    # 2. Full exact barcode match (14-18 digits with add-on or exact 12/13)
    exact_rows: list[_IssueRow] = []
    for var_bc in it.barcode_variants:
        exact_rows.extend(by_exact_bc.get(var_bc, ()))
    if exact_rows:
        dedup = list({r.issue_id: r for r in exact_rows}.values())
        compat = [r for r in dedup if _is_publisher_compatible(it, idx.series_by_id[r.series_id], pub_ids)] or dedup
        # Guard against 12-digit exact match colliding with multi-issue series
        if len(it.barcode_full) >= 14:
            # Exact 14-17 digit barcode: confirm year isn't wildly off if year is known
            good = [
                r
                for r in compat
                if it.parsed_year is None or r.year is None or abs(it.parsed_year - r.year) <= 3
            ]
            if good:
                if len(good) == 1:
                    return good[0], MatchStatus.EXACT, MatchTier.BARCODE_ISBN, 0.99, ["barcode exact match"]
                # Disambiguate variants sharing exact barcode
                best, _, _, _, rsn = _pick_best_issue_in_series(it, idx.series_by_id[good[0].series_id], good)
                chosen = best or good[0]
                return chosen, MatchStatus.EXACT, MatchTier.BARCODE_ISBN, 0.98, ["barcode exact match", *rsn]

    # 3. 12-digit base UPC prefix match (MUST verify issue number + publisher/series/year!)
    if it.barcode_prefix and it.barcode_prefix in by_base_12:
        base_rows = list({r.issue_id: r for r in by_base_12[it.barcode_prefix]}.values())
        cand_norms = {_norm_issue_token(c) for c in it.issue_info.candidate_numbers if c}
        verified: list[tuple[float, _IssueRow]] = []
        for r in base_rows:
            ser = idx.series_by_id.get(r.series_id)
            if ser is None or not _is_publisher_compatible(it, ser, pub_ids):
                continue
            if it.parsed_year is not None and r.year is not None and abs(it.parsed_year - r.year) >= 3:
                continue
            num_match = bool(_gcd_issue_number_tokens(r.number) & cand_norms)
            title_ratio = fuzz.token_sort_ratio(it.series_info.folded_key, ser.folded_key) if it.series_info.folded_key else 100.0
            if num_match and title_ratio >= 55.0:
                verified.append((title_ratio, r))
        if verified:
            verified.sort(key=lambda x: -x[0])
            return (
                verified[0][1],
                MatchStatus.EXACT,
                MatchTier.BARCODE_ISBN,
                0.98,
                ["UPC 12-digit prefix + issue number verified"],
            )

    return None, MatchStatus.UNMATCHED, MatchTier.UNMATCHED, 0.0, []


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
        exact_bcs: set[str] = set()
        base_12s: set[str] = set()
        isbns: set[str] = set()
        for it in items:
            for vb in it.barcode_variants:
                exact_bcs.add(vb)
            if it.barcode_prefix:
                base_12s.add(it.barcode_prefix)
            if it.isbn_clean:
                isbns.add(it.isbn_clean)
        by_exact_bc, by_base_12, by_isbn = idx.lookup_issues_by_barcodes_isbns(
            exact_bcs, base_12s, isbns
        )

        item_pub_ids: dict[str, set[int]] = {}
        item_series_cands: dict[str, list[_SeriesEntry]] = {}
        needed_series_ids: set[int] = set()
        results_by_id: dict[
            str,
            tuple[MatchStatus, MatchTier, float, _IssueRow | None, list[str], list[MatchCandidate]],
        ] = {}
        tier2_items: list[NormalizedCollectionItem] = []

        for it in items:
            pub_ids = idx.resolve_pub_ids(it.publisher_candidates)
            item_pub_ids[it.item_id] = pub_ids

            t1_row, t1_st, t1_tier, t1_conf, t1_reasons = _resolve_tier1_barcode(
                it, idx, by_exact_bc, by_base_12, by_isbn, pub_ids
            )
            if t1_row is not None:
                results_by_id[it.item_id] = (t1_st, t1_tier, t1_conf, t1_row, t1_reasons, [])
                continue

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
            tier2_items.append(it)

        idx.batch_load_issues_for_series(needed_series_ids)

        # Tier 2 evaluation + batched story-title tie-breaking
        tier2_5_and_3_items: list[NormalizedCollectionItem] = []
        tier2_scored_map: dict[
            str,
            tuple[NormalizedCollectionItem, list[tuple[float, _IssueRow, _SeriesEntry, bool, bool, list[str]]]],
        ] = {}
        tier2_story_tie_issue_ids: set[int] = set()

        for it in tier2_items:
            cands = item_series_cands[it.item_id]
            pub_ids = item_pub_ids[it.item_id]
            if not cands:
                tier2_5_and_3_items.append(it)
                continue

            scored_hits: list[tuple[float, _IssueRow, _SeriesEntry, bool, bool, list[str]]] = []
            has_story_hint = bool(it.raw.story_title.strip())
            for ser in cands:
                if not _is_publisher_compatible(it, ser, pub_ids):
                    continue
                ser_score, ser_reasons = _score_series_candidate(it, ser, pub_ids)
                issues = idx.issues_by_series_cache.get(ser.series_id, [])
                cand_issue_scores = _score_issue_candidates_in_series(it, ser, issues)
                if not cand_issue_scores:
                    continue
                keep_rows = cand_issue_scores[:2] if has_story_hint else cand_issue_scores[:1]
                top_iss_sc = keep_rows[0][1]
                for irow, iss_score, vflag, diverged, iss_reasons in keep_rows:
                    if irow is not keep_rows[0][0] and (top_iss_sc - iss_score) > 16.0:
                        continue
                    scored_hits.append(
                        (
                            ser_score + iss_score,
                            irow,
                            ser,
                            vflag,
                            diverged,
                            [*ser_reasons, *iss_reasons],
                        )
                    )

            if not scored_hits:
                # Fall through cleanly (e.g. Uncanny X-Men #94 not in 1981 run -> alias/fuzzy)
                tier2_5_and_3_items.append(it)
                continue

            scored_hits.sort(key=lambda x: (-x[0], x[1].issue_id))
            tier2_scored_map[it.item_id] = (it, scored_hits)
            if has_story_hint and len(scored_hits) >= 2 and (scored_hits[0][0] - scored_hits[1][0]) <= 16.0:
                for hit in scored_hits[:5]:
                    tier2_story_tie_issue_ids.add(hit[1].issue_id)

        story_titles_map = (
            idx.batch_fetch_story_titles(tier2_story_tie_issue_ids)
            if tier2_story_tie_issue_ids
            else {}
        )

        for it, scored_hits in tier2_scored_map.values():
            st_low = it.raw.story_title.strip().lower()
            if st_low and len(scored_hits) >= 2 and (scored_hits[0][0] - scored_hits[1][0]) <= 16.0:
                corroborated: list[tuple[float, _IssueRow, _SeriesEntry, bool, bool, list[str]]] = []
                for sc, ir, se, vf, div, rs in scored_hits:
                    titles = story_titles_map.get(ir.issue_id, ())
                    if any(fuzz.token_set_ratio(st_low, t.lower()) >= 75.0 for t in titles):
                        corroborated.append((sc + 16.0, ir, se, vf, div, [*rs, "story title corroborated"]))
                    else:
                        corroborated.append((sc, ir, se, vf, div, rs))
                corroborated.sort(key=lambda x: (-x[0], x[1].issue_id))
                scored_hits = corroborated

            top_score, top_issue, top_ser, top_vflag, top_diverged, top_reasons = scored_hits[0]
            second_score = scored_hits[1][0] if len(scored_hits) > 1 else -999.0

            tier = MatchTier.VARIANT_MATCHED if top_vflag else MatchTier.STRUCTURED_EXACT
            alt_cands = [
                _build_candidate(idx, ir, se, min(0.95, max(0.3, 0.5 + sc / 200.0)), rs, it)
                for sc, ir, se, _, _, rs in scored_hits[:3]
            ]

            if top_diverged:
                # Strict date-divergence guard: NEVER promote >=3 yr diverged match to EXACT/LIKELY_VERIFY
                if top_score >= 30.0:
                    results_by_id[it.item_id] = (
                        MatchStatus.AMBIGUOUS,
                        tier,
                        0.52,
                        top_issue,
                        top_reasons,
                        alt_cands,
                    )
                else:
                    results_by_id[it.item_id] = (
                        MatchStatus.UNMATCHED,
                        MatchTier.UNMATCHED,
                        0.0,
                        None,
                        ["date diverged >= 3 yrs; preserving candidates only", *top_reasons],
                        alt_cands,
                    )
                continue

            if top_score >= 60.0 and (top_score - second_score >= 8.0 or len(scored_hits) == 1):
                conf = min(0.98, 0.86 + max(0.0, top_score - 60.0) / 300.0)
                status = MatchStatus.EXACT
            elif top_score >= 35.0:
                conf = max(0.65, min(0.84, 0.65 + (top_score - 35.0) / 130.0))
                status = MatchStatus.LIKELY_VERIFY
            else:
                conf = 0.55
                status = MatchStatus.AMBIGUOUS

            results_by_id[it.item_id] = (
                status,
                tier,
                round(conf, 3),
                top_issue,
                top_reasons,
                alt_cands,
            )

        # Tier 2.5 (colon-prefix & split-crossover annuals) + Tier 3 (FTS5 + RapidFuzz)
        fts_series_cache: dict[str, list[int]] = {}
        has_fts = False
        if workbench_db_path is not None and workbench_db_path.is_file():
            wb_check = open_workbench_db(workbench_db_path, create_parents=False)
            try:
                has_fts = "fts_series" in list_tables(wb_check)
            finally:
                wb_check.close()

        for it in tier2_5_and_3_items:
            pub_ids = item_pub_ids.get(it.item_id, set())
            fuzzy_sids: list[tuple[int, float, str]] = []
            seen_fuzzy: set[int] = set()

            # 2.5a Colon-subtitle fallback constrained strictly by pub_id + year window
            if it.series_info.colon_prefix and pub_ids:
                pfx_fk = fold_series_key(it.series_info.colon_prefix)
                for ser in idx.series_by_folded.get(pfx_fk, ()):
                    if ser.publisher_id in pub_ids and ser.series_id not in seen_fuzzy:
                        if it.parsed_year is None or ser.year_began is None or (
                            (ser.year_began - 1) <= it.parsed_year <= ((ser.year_ended or 2100) + 1)
                        ):
                            seen_fuzzy.add(ser.series_id)
                            fuzzy_sids.append((ser.series_id, 88.0, "colon-prefix constrained match"))

            # 2.5b Split-title crossover annuals e.g. "Captain America / Citizen V '98"
            if it.series_info.is_annual and pub_ids:
                yr = it.parsed_year
                if yr is None and it.issue_info.base_issue_number.isdigit() and len(it.issue_info.base_issue_number) == 4:
                    yr = int(it.issue_info.base_issue_number)
                if yr is not None and 1995 <= yr <= 2005:
                    base_no_ann = it.series_info.base_series.replace("Annual", "").replace("annual", "").strip()
                    base_fk = fold_series_key(base_no_ann)
                    yy = str(yr)[2:]
                    for pid in pub_ids:
                        for ser in idx.series_by_pub.get(pid, ()):
                            if ser.series_id in seen_fuzzy:
                                continue
                            name_low = ser.name.lower()
                            if (
                                base_fk
                                and ser.folded_key.startswith(base_fk + " ")
                                and (f"'{yy}" in name_low or str(yr) in name_low)
                            ):
                                seen_fuzzy.add(ser.series_id)
                                fuzzy_sids.append((ser.series_id, 90.0, "split-title crossover annual"))

            # 3a FTS5 lookup
            query_title = it.series_info.base_series or it.raw.series
            if has_fts and workbench_db_path is not None and query_title.strip():
                cache_key = query_title.lower().strip()
                if cache_key not in fts_series_cache:
                    try:
                        fts_hits = search_gcd(
                            query_title, workbench_db_path, entity_type="series", limit=12
                        )
                        fts_series_cache[cache_key] = [h.gcd_id for h in fts_hits]
                    except Exception:
                        fts_series_cache[cache_key] = []
                for sid in fts_series_cache[cache_key]:
                    if sid in seen_fuzzy:
                        continue
                    ser = idx.series_by_id.get(sid)
                    if ser is not None:
                        ratio = fuzz.token_sort_ratio(it.series_info.folded_key, ser.folded_key)
                        if ratio >= 55.0:
                            seen_fuzzy.add(sid)
                            fuzzy_sids.append((sid, ratio, f"fuzzy title {ratio:.0f}%"))

            # 3b Publisher-scoped RapidFuzz fallback
            if pub_ids and it.series_info.folded_key:
                rf_cands: list[tuple[int, float, str]] = []
                for pid in pub_ids:
                    for ser in idx.series_by_pub.get(pid, ()):
                        if ser.series_id in seen_fuzzy:
                            continue
                        ratio = fuzz.token_sort_ratio(it.series_info.folded_key, ser.folded_key)
                        if ratio >= 72.0:
                            rf_cands.append((ser.series_id, ratio, f"fuzzy title {ratio:.0f}%"))
                rf_cands.sort(key=lambda x: -x[1])
                for sid, ratio, tag in rf_cands[:8]:
                    seen_fuzzy.add(sid)
                    fuzzy_sids.append((sid, ratio, tag))

            if fuzzy_sids:
                idx.batch_load_issues_for_series({sid for sid, _, _ in fuzzy_sids})
                fuzzy_hits: list[tuple[float, float, bool, _IssueRow, _SeriesEntry, bool, list[str]]] = []
                for sid, ratio, tag in fuzzy_sids:
                    ser = idx.series_by_id[sid]
                    ser_score, ser_reasons = _score_series_candidate(it, ser, pub_ids)
                    issues = idx.issues_by_series_cache.get(sid, [])
                    irow, iss_score, _, diverged, iss_reasons = _pick_best_issue_in_series(
                        it, ser, issues
                    )
                    if irow is not None:
                        total = (ratio * 0.7) + (ser_score * 0.4) + iss_score
                        fuzzy_hits.append(
                            (total, ratio, True, irow, ser, diverged, [tag, *ser_reasons, *iss_reasons])
                        )
                    elif issues:
                        fuzzy_hits.append(
                            (
                                ratio * 0.4 + ser_score * 0.2,
                                ratio,
                                False,
                                issues[0],
                                ser,
                                False,
                                [f"series candidate ({ratio:.0f}%)"],
                            )
                        )

                if fuzzy_hits:
                    fuzzy_hits.sort(key=lambda x: (-x[0], x[3].issue_id))
                    compat_hits = [
                        h for h in fuzzy_hits if _is_publisher_compatible(it, h[4], pub_ids)
                    ]
                    if (
                        compat_hits
                        and len(compat_hits) >= 2
                        and it.raw.story_title.strip()
                        and (compat_hits[0][0] - compat_hits[1][0]) <= 16.0
                    ):
                        st_low = it.raw.story_title.strip().lower()
                        st_map = idx.batch_fetch_story_titles({h[3].issue_id for h in compat_hits[:5]})
                        boosted_compat = []
                        for tot, rat, im, ir, se, div, rs in compat_hits:
                            if im and any(
                                fuzz.token_set_ratio(st_low, t.lower()) >= 75.0
                                for t in st_map.get(ir.issue_id, ())
                            ):
                                boosted_compat.append(
                                    (tot + 16.0, rat, im, ir, se, div, [*rs, "story title corroborated"])
                                )
                            else:
                                boosted_compat.append((tot, rat, im, ir, se, div, rs))
                        boosted_compat.sort(key=lambda x: (-x[0], x[3].issue_id))
                        compat_hits = boosted_compat

                    cands_pool = compat_hits or fuzzy_hits
                    cands_out = [
                        _build_candidate(idx, ir, se, min(0.84, max(0.3, sc / 130.0)), rs, it)
                        for sc, _, _, ir, se, _, rs in cands_pool[:3]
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

                    top_total, top_ratio, issue_matched, top_irow, top_ser, top_diverged, top_reasons = compat_hits[0]
                    if top_diverged:
                        if top_total >= 45.0 and issue_matched:
                            results_by_id[it.item_id] = (
                                MatchStatus.AMBIGUOUS,
                                MatchTier.FUZZY_FTS,
                                0.52,
                                top_irow,
                                top_reasons,
                                cands_out,
                            )
                        else:
                            results_by_id[it.item_id] = (
                                MatchStatus.UNMATCHED,
                                MatchTier.UNMATCHED,
                                0.0,
                                None,
                                ["date diverged >= 3 yrs; preserving candidates only", *top_reasons],
                                cands_out,
                            )
                        continue

                    # Confidence calibration: publisher + exact issue + <=1 yr + strong title (>=85% / alias) -> EXACT (>=0.86)
                    year_close = (
                        it.parsed_year is None
                        or top_irow.year is None
                        or abs(it.parsed_year - top_irow.year) <= 1
                    )
                    if issue_matched and year_close and top_ratio >= 85.0 and top_total >= 88.0:
                        conf = round(min(0.92, max(0.86, top_total / 125.0)), 3)
                        results_by_id[it.item_id] = (
                            MatchStatus.EXACT,
                            MatchTier.FUZZY_FTS,
                            conf,
                            top_irow,
                            top_reasons,
                            cands_out,
                        )
                        continue
                    if top_total >= 72.0 and issue_matched:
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
                    if top_total >= 55.0:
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

        # Pass 2: Series-cohesion consensus voting via source_series_id (<bpseriesid>)
        by_source_series: dict[str, list[NormalizedCollectionItem]] = defaultdict(list)
        for it in items:
            sid_key = it.raw.source_series_id.strip()
            if sid_key:
                by_source_series[sid_key].append(it)

        cohesion_target_sids: set[int] = set()
        cohesion_promotions: list[tuple[NormalizedCollectionItem, _SeriesEntry]] = []
        for sid_key, group_items in by_source_series.items():
            if len(group_items) < 2:
                continue
            votes: dict[int, int] = defaultdict(int)
            strong_anchor: dict[int, bool] = defaultdict(bool)
            conf_sum: dict[int, float] = defaultdict(float)
            for it in group_items:
                st, tier, conf, ir, _, _ = results_by_id[it.item_id]
                if ir is not None and (
                    st == MatchStatus.EXACT
                    or tier == MatchTier.BARCODE_ISBN
                    or conf >= 0.90
                ):
                    votes[ir.series_id] += 1
                    conf_sum[ir.series_id] += conf
                    if tier == MatchTier.BARCODE_ISBN or conf >= 0.90:
                        strong_anchor[ir.series_id] = True
            if not votes:
                continue
            ranked_sids = sorted(
                votes.keys(),
                key=lambda s: (-votes[s], -int(strong_anchor[s]), -conf_sum[s], s),
            )
            best_sid = ranked_sids[0]
            top_votes = votes[best_sid]
            second_votes = votes[ranked_sids[1]] if len(ranked_sids) > 1 else 0
            consensus_ok = top_votes > second_votes and (
                top_votes >= 2
                or (strong_anchor[best_sid] and (top_votes / len(group_items)) >= 0.5)
            )
            if not consensus_ok:
                continue
            consensus_ser = idx.series_by_id.get(best_sid)
            if consensus_ser is None:
                continue
            for it in group_items:
                st, _, _, _, _, _ = results_by_id[it.item_id]
                if st in (
                    MatchStatus.LIKELY_VERIFY,
                    MatchStatus.AMBIGUOUS,
                    MatchStatus.UNMATCHED,
                ):
                    cohesion_target_sids.add(best_sid)
                    cohesion_promotions.append((it, consensus_ser))

        if cohesion_target_sids:
            idx.batch_load_issues_for_series(cohesion_target_sids)
            for it, consensus_ser in cohesion_promotions:
                old_st, old_tier, old_conf, old_ir, old_reasons, old_alts = results_by_id[it.item_id]
                issues = idx.issues_by_series_cache.get(consensus_ser.series_id, [])
                irow, _, vflag, diverged, iss_reasons = _pick_best_issue_in_series(
                    it, consensus_ser, issues
                )
                if irow is None or diverged:
                    continue
                if it.parsed_year is not None and irow.year is None and consensus_ser.year_began is not None:
                    end_bound = (consensus_ser.year_ended or 2100) + 1
                    if not ((consensus_ser.year_began - 1) <= it.parsed_year <= end_bound):
                        continue
                new_tier = MatchTier.VARIANT_MATCHED if vflag else MatchTier.STRUCTURED_EXACT
                new_conf = round(max(0.92, old_conf), 3)
                merged_reasons = list(
                    dict.fromkeys([*iss_reasons, "series cohesion consensus (bpseriesid)"])
                )
                top_cand = _build_candidate(idx, irow, consensus_ser, new_conf, merged_reasons, it)
                merged_alts = [top_cand] + [
                    c for c in old_alts if c.gcd_issue_id != irow.issue_id
                ][:2]
                results_by_id[it.item_id] = (
                    MatchStatus.EXACT,
                    new_tier,
                    new_conf,
                    irow,
                    merged_reasons,
                    merged_alts,
                )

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
                source_item_key=it.source_item_key,
                source_series_id=it.raw.source_series_id,
                story_title_raw=it.raw.story_title,
                series_raw=it.raw.series,
                issue_raw=it.raw.issue,
                variant_description=it.raw.variant_description,
                publisher_raw=it.raw.publisher,
                cover_date_raw=it.raw.cover_date,
                release_date_raw=it.raw.release_date,
                format_raw=it.raw.format,
                added_date_raw=it.raw.added_date,
                barcode_raw=it.raw.barcode,
                isbn_raw=it.raw.isbn,
                country_raw=it.raw.country,
                language_raw=it.raw.language,
                imprint_raw=it.raw.imprint,
                cover_price_raw=it.raw.cover_price,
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


def _apply_override_with_index(
    idx: GcdMatcherIndex,
    existing_record: CollectionItemRecord,
    irow: _IssueRow,
    audit_row: dict[str, Any] | None,
) -> CollectionItemRecord:
    ser = idx.series_by_id.get(irow.series_id)
    pub = idx.publishers.get(ser.publisher_id) if ser else None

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
        cover_date=existing_record.cover_date_raw,
        release_date=existing_record.release_date_raw,
        format=existing_record.format_raw,
        barcode=existing_record.barcode_raw,
        isbn=existing_record.isbn_raw,
        country=existing_record.country_raw,
        language=existing_record.language_raw,
        imprint=existing_record.imprint_raw,
        cover_price=existing_record.cover_price_raw,
        source_item_key=existing_record.source_item_key,
        source_series_id=existing_record.source_series_id,
        story_title=existing_record.story_title_raw,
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
        source_item_key=existing_record.source_item_key,
    )
    discrepancies = compute_discrepancies(norm_item, ser, pub, irow)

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
    return apply_audit_metadata_to_record(updated, audit_row)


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
        audit_map = _fetch_audit_target_map(workbench_db_path, {irow.issue_id})
        return _apply_override_with_index(
            idx, existing_record, irow, audit_map.get(irow.issue_id)
        )
    finally:
        gcd_conn.close()


def build_manual_override_records_batch(
    overrides: list[tuple[int, CollectionItemRecord, int]],
    dump_path: Path,
    workbench_db_path: Path | None,
) -> dict[int, CollectionItemRecord]:
    """Re-apply preserved manual overrides in a single read-only GCD dump session."""
    if not overrides:
        return {}
    gcd_conn = open_gcd_readonly(dump_path)
    try:
        idx = GcdMatcherIndex(gcd_conn, workbench_db_path)
        target_ids = sorted({gid for _, _, gid in overrides})
        issue_map: dict[int, _IssueRow] = {}
        cur = gcd_conn.cursor()
        cur.row_factory = None
        for i in range(0, len(target_ids), _ISSUE_BATCH_SIZE):
            chunk = target_ids[i : i + _ISSUE_BATCH_SIZE]
            placeholders = ", ".join("?" for _ in chunk)
            for row in cur.execute(
                idx._issue_select_sql(f"i.id IN ({placeholders})"), chunk
            ).fetchall():
                ir = idx._row_to_issue(row)
                issue_map[ir.issue_id] = ir

        audit_map = _fetch_audit_target_map(workbench_db_path, set(issue_map.keys()))
        results: dict[int, CollectionItemRecord] = {}
        for pos, rec, gid in overrides:
            ir = issue_map.get(gid)
            if ir is not None:
                results[pos] = _apply_override_with_index(
                    idx, rec, ir, audit_map.get(ir.issue_id)
                )
        return results
    finally:
        gcd_conn.close()
