"""Read-only creator name resolution & accent-folding preview for GCD drafts."""

from __future__ import annotations

import re
import sqlite3
import unicodedata
from pathlib import Path
from typing import Any

from backend.gcd_db.connection import (
    get_table_columns,
    list_tables,
    open_gcd_readonly,
    validate_safe_path,
)
from backend.gcd_db.exceptions import SchemaCompatibilityError
from shared.schemas.models import (
    CreatorLinkCandidate,
    CreatorLinkPreviewResponse,
    CreatorLookupEntry,
    IssueDraft,
)

_CREDIT_ROLES: tuple[str, ...] = ("script", "pencils", "inks", "colors", "letters", "editing")
_SKIP_TOKENS = frozenset(
    {"", "?", "none", "typeset", "various", "unknown", "uncredited", "computer"}
)
_TRAILING_QUALIFIER_RE = re.compile(r"^(?P<name>.+?)\s*\((?P<qual>[^()]+)\)\s*$")


def _fold_accents(text: str) -> str:
    return "".join(
        ch for ch in unicodedata.normalize("NFKD", text or "") if not unicodedata.combining(ch)
    )


def _split_credit_token(token: str) -> tuple[str, str]:
    cleaned = token.strip()
    m = _TRAILING_QUALIFIER_RE.match(cleaned)
    if m:
        return m.group("name").strip(), m.group("qual").strip()
    return cleaned, ""


def _parse_birth_year(raw: Any) -> int | None:
    if raw is None:
        return None
    text = str(raw).strip()
    if len(text) == 4 and text.isdigit():
        return int(text)
    m = re.match(r"^(\d{4})$", text)
    return int(m.group(1)) if m else None


def _build_candidate_select_sql(
    *,
    has_deleted: bool,
    has_creator: bool,
    has_creator_deleted: bool,
    has_birth_date: bool,
    where_sql: str,
) -> str:
    nd_del = " AND +nd.deleted = 0" if has_deleted else ""
    if has_birth_date and has_creator:
        c_del = " AND +c.deleted = 0" if has_creator_deleted else ""
        join_sql = (
            f"LEFT JOIN gcd_creator c ON c.id = nd.creator_id{c_del} "
            "LEFT JOIN stddata_date bd ON bd.id = c.birth_date_id"
        )
        year_expr = "bd.year AS birth_year"
    elif has_creator:
        c_del = " AND +c.deleted = 0" if has_creator_deleted else ""
        join_sql = f"LEFT JOIN gcd_creator c ON c.id = nd.creator_id{c_del}"
        year_expr = "NULL AS birth_year"
    else:
        join_sql = ""
        year_expr = "NULL AS birth_year"

    return f"""
        SELECT nd.id, nd.creator_id, nd.name, {year_expr}
        FROM gcd_creator_name_detail nd
        {join_sql}
        WHERE {where_sql}{nd_del}
        ORDER BY nd.id ASC
        LIMIT ?
    """


def _row_to_candidate(row: sqlite3.Row, *, exact: bool) -> CreatorLinkCandidate:
    return CreatorLinkCandidate(
        creator_name_detail_id=int(row["id"]),
        creator_id=int(row["creator_id"]),
        name=str(row["name"] or ""),
        birth_year=_parse_birth_year(row["birth_year"]),
        exact=exact,
    )


def _lookup_creator_name(
    conn: sqlite3.Connection,
    parsed_name: str,
    *,
    has_deleted: bool,
    has_creator: bool,
    has_creator_deleted: bool,
    has_birth_date: bool,
) -> tuple[str, list[CreatorLinkCandidate], str]:
    """Return (status, candidates, suggested_name) for a single parsed creator name."""
    # Step A: Exact case-insensitive match (fast B-tree probe first, then LOWER fallback)
    exact_cands_list = list(dict.fromkeys([parsed_name, parsed_name.title()]))
    placeholders = ", ".join("?" for _ in exact_cands_list)
    sql_fast = _build_candidate_select_sql(
        has_deleted=has_deleted,
        has_creator=has_creator,
        has_creator_deleted=has_creator_deleted,
        has_birth_date=has_birth_date,
        where_sql=f"nd.name IN ({placeholders})",
    )
    rows = conn.execute(sql_fast, [*exact_cands_list, 6]).fetchall()
    if not rows:
        sql_lower = _build_candidate_select_sql(
            has_deleted=has_deleted,
            has_creator=has_creator,
            has_creator_deleted=has_creator_deleted,
            has_birth_date=has_birth_date,
            where_sql="LOWER(nd.name) = LOWER(?)",
        )
        rows = conn.execute(sql_lower, (parsed_name, 6)).fetchall()

    if rows:
        cands = [_row_to_candidate(r, exact=True) for r in rows[:5]]
        if len(rows) == 1:
            return "exact", cands, ""
        return "ambiguous", cands, ""

    # Step B: Bounded accent-folded / diacritic suggestion (e.g. "Jerome Opena" -> "Jerome Opeña")
    # Scan only (nd.id, nd.name) without ORDER BY temp B-tree before Python accent folding,
    # then hydrate full creator/birth-date rows only for the <=5 matched IDs.
    _ACCENT_SCAN_LIMIT = 10000
    folded_target = _fold_accents(parsed_name).strip().lower()
    words = [w for w in re.split(r"\s+", parsed_name.strip()) if w]
    nd_del = " AND +nd.deleted = 0" if has_deleted else ""
    matched_ids: list[int] = []
    seen_ids: set[int] = set()

    def _collect_folded_matches(rows_iter: list[sqlite3.Row]) -> None:
        for row in rows_iter:
            nd_id = int(row["id"])
            if nd_id in seen_ids:
                continue
            nd_name = str(row["name"] or "")
            if _fold_accents(nd_name).strip().lower() == folded_target:
                seen_ids.add(nd_id)
                matched_ids.append(nd_id)
                if len(matched_ids) >= 5:
                    return

    if words:
        first_tok = words[0]
        folded_first = _fold_accents(first_tok).strip()
        pfx_cands = list(
            dict.fromkeys(
                [p for p in (first_tok, first_tok.capitalize(), folded_first, folded_first.capitalize()) if p]
            )
        )
        # Prefer token-boundary range ("Jose " .. "Jose!") when multi-word to avoid
        # sweeping unrelated prefixes like "Joseph*"; fall back to broader prefix range.
        range_probes: list[tuple[str, str]] = []
        if len(words) > 1:
            for pfx in pfx_cands:
                range_probes.append((f"{pfx} ", f"{pfx}!"))
        for pfx in pfx_cands:
            upper = pfx[:-1] + chr(ord(pfx[-1]) + 1)
            range_probes.append((pfx, upper))

        seen_probes: set[tuple[str, str]] = set()
        any_range_rows = False
        for lo, hi in range_probes:
            if (lo, hi) in seen_probes:
                continue
            seen_probes.add((lo, hi))
            range_rows = conn.execute(
                f"""
                SELECT nd.id, nd.name
                FROM gcd_creator_name_detail nd
                WHERE nd.name >= ? AND nd.name < ?{nd_del}
                LIMIT ?
                """,
                (lo, hi, _ACCENT_SCAN_LIMIT),
            ).fetchall()
            if range_rows:
                any_range_rows = True
                _collect_folded_matches(range_rows)
                if len(matched_ids) >= 5:
                    break

        if not matched_ids and not any_range_rows and len(folded_first) >= 2:
            like_pat = f"{folded_first} %" if len(words) > 1 else f"{folded_first[:3]}%"
            like_rows = conn.execute(
                f"""
                SELECT nd.id, nd.name
                FROM gcd_creator_name_detail nd
                WHERE nd.name LIKE ?{nd_del}
                LIMIT ?
                """,
                (like_pat, _ACCENT_SCAN_LIMIT),
            ).fetchall()
            _collect_folded_matches(like_rows)

    suggested_cands: list[CreatorLinkCandidate] = []
    if matched_ids:
        id_placeholders = ", ".join("?" for _ in matched_ids)
        sql_hydrate = _build_candidate_select_sql(
            has_deleted=has_deleted,
            has_creator=has_creator,
            has_creator_deleted=has_creator_deleted,
            has_birth_date=has_birth_date,
            where_sql=f"nd.id IN ({id_placeholders})",
        )
        hydrated = conn.execute(sql_hydrate, [*matched_ids, 5]).fetchall()
        suggested_cands = [_row_to_candidate(row, exact=False) for row in hydrated]

    suggested_name = suggested_cands[0].name if suggested_cands else ""
    return "unmatched", suggested_cands, suggested_name


def preview_creator_links(
    dump_path: Path | str,
    draft: IssueDraft,
    *,
    base_dir: Path | str | None = None,
) -> CreatorLinkPreviewResponse:
    """Preview how contributor-entered credit strings resolve against gcd_creator_name_detail."""
    resolved = validate_safe_path(dump_path, base_dir=base_dir, must_exist=True)
    conn = open_gcd_readonly(resolved, base_dir=base_dir)
    try:
        tables = list_tables(conn)
        if "gcd_creator_name_detail" not in tables:
            raise SchemaCompatibilityError(
                "GCD dump is missing required gcd_creator_name_detail table."
            )
        nd_cols = set(get_table_columns(conn, "gcd_creator_name_detail"))
        if not {"id", "creator_id", "name"}.issubset(nd_cols):
            raise SchemaCompatibilityError(
                "gcd_creator_name_detail is missing required id/creator_id/name columns."
            )

        has_deleted = "deleted" in nd_cols
        has_creator = "gcd_creator" in tables
        creator_cols = set(get_table_columns(conn, "gcd_creator")) if has_creator else set()
        has_creator_deleted = "deleted" in creator_cols
        date_cols = set(get_table_columns(conn, "stddata_date")) if "stddata_date" in tables else set()
        has_birth_date = (
            has_creator
            and "birth_date_id" in creator_cols
            and "stddata_date" in tables
            and {"id", "year"}.issubset(date_cols)
        )

        credit_fields: list[tuple[str, str]] = []
        if not draft.no_editing and draft.editing.strip():
            credit_fields.append(("issue.editing", draft.editing))
        for idx, seq in enumerate(draft.sequences):
            for role in _CREDIT_ROLES:
                if getattr(seq, f"no_{role}"):
                    continue
                val = str(getattr(seq, role) or "").strip()
                if val:
                    credit_fields.append((f"sequences[{idx}].{role}", val))

        cache: dict[str, tuple[str, list[CreatorLinkCandidate], str]] = {}
        entries: list[CreatorLookupEntry] = []
        exact_matches = 0
        ambiguous_matches = 0
        unmatched_count = 0

        for field_path, raw_value in credit_fields:
            for raw_tok in raw_value.split(";"):
                cleaned_tok = raw_tok.strip()
                if not cleaned_tok:
                    continue
                parsed_name, role_qualifier = _split_credit_token(cleaned_tok)
                if parsed_name.strip().lower() in _SKIP_TOKENS:
                    entries.append(
                        CreatorLookupEntry(
                            field_path=field_path,
                            raw_credit=cleaned_tok,
                            parsed_name=parsed_name,
                            role_qualifier=role_qualifier,
                            status="skipped",
                            candidates=[],
                            suggested_name="",
                        )
                    )
                    continue

                cache_key = parsed_name.lower()
                if cache_key not in cache:
                    cache[cache_key] = _lookup_creator_name(
                        conn,
                        parsed_name,
                        has_deleted=has_deleted,
                        has_creator=has_creator,
                        has_creator_deleted=has_creator_deleted,
                        has_birth_date=has_birth_date,
                    )

                status, cands, suggested_name = cache[cache_key]
                if status == "exact":
                    exact_matches += 1
                elif status == "ambiguous":
                    ambiguous_matches += 1
                else:
                    unmatched_count += 1

                entries.append(
                    CreatorLookupEntry(
                        field_path=field_path,
                        raw_credit=cleaned_tok,
                        parsed_name=parsed_name,
                        role_qualifier=role_qualifier,
                        status=status,  # type: ignore[arg-type]
                        candidates=cands,
                        suggested_name=suggested_name,
                    )
                )

        return CreatorLinkPreviewResponse(
            dump_loaded=True,
            total_credits=exact_matches + ambiguous_matches + unmatched_count,
            exact_matches=exact_matches,
            ambiguous_matches=ambiguous_matches,
            unmatched_count=unmatched_count,
            entries=entries,
        )
    finally:
        conn.close()
