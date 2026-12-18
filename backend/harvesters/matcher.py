"""Cross-matching against read-only GCD dumps and draft seeding for harvested records."""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from backend.gcd_db.connection import (
    get_table_columns,
    list_tables,
    open_gcd_readonly,
    validate_safe_path,
)
from backend.gcd_db.exceptions import GcdDbError
from backend.harvesters._common import (
    DEFAULT_HTTP_TIMEOUT_SECONDS,
    HarvesterError,
    normalize_isbn_digits,
)
from backend.harvesters.bnf_france import harvest_bnf_france
from backend.harvesters.ndl_japan import harvest_ndl_japan
from shared.schemas.models import (
    HarvestedComicRecord,
    HarvestRequest,
    HarvestRunResult,
    IssueDraft,
    SequenceDraft,
    StoryType,
)

_BATCH_SIZE = 200


def _lookup_isbns_on_conn(
    conn: sqlite3.Connection,
    isbns: list[str],
    iss_cols: set[str],
) -> dict[str, int]:
    """Batch-match normalized ISBNs against gcd_issue with B-tree index fast paths."""
    if not isbns:
        return {}

    has_valid = "valid_isbn" in iss_cols
    has_isbn = "isbn" in iss_cols
    has_barcode = "barcode" in iss_cols
    has_deleted = "deleted" in iss_cols
    has_variant_of = "variant_of_id" in iss_cols
    del_clause = " AND +deleted = 0" if has_deleted else ""
    order_clause = (
        "CASE WHEN variant_of_id IS NULL THEN 0 ELSE 1 END, id ASC"
        if has_variant_of
        else "id ASC"
    )

    matched: dict[str, int] = {}
    for col_name in (
        *(["valid_isbn"] if has_valid else []),
        *(["isbn"] if has_isbn else []),
        *(["barcode"] if has_barcode else []),
    ):
        remaining = [code for code in isbns if code not in matched]
        if not remaining:
            break
        for idx in range(0, len(remaining), _BATCH_SIZE):
            chunk = remaining[idx : idx + _BATCH_SIZE]
            placeholders = ", ".join("?" for _ in chunk)
            rows = conn.execute(
                f"""
                SELECT id, {col_name}
                FROM gcd_issue
                WHERE {col_name} IN ({placeholders}){del_clause}
                ORDER BY {order_clause}
                """,
                chunk,
            ).fetchall()
            for r in rows:
                norm = normalize_isbn_digits(str(r[col_name] or ""))
                if norm and norm not in matched:
                    matched[norm] = int(r["id"])

    # For small local/test dumps where ISBNs may contain hyphens, also normalize via REPLACE
    still_missing = [code for code in isbns if code not in matched]
    if still_missing and (has_valid or has_isbn):
        is_large_dump = (
            conn.execute("SELECT 1 FROM gcd_issue LIMIT 1 OFFSET 50000").fetchone()
            is not None
        )
        if not is_large_dump:
            for col_name in (
                *(["valid_isbn"] if has_valid else []),
                *(["isbn"] if has_isbn else []),
            ):
                remaining = [code for code in isbns if code not in matched]
                if not remaining:
                    break
                placeholders = ", ".join("?" for _ in remaining)
                rows = conn.execute(
                    f"""
                    SELECT id, {col_name}
                    FROM gcd_issue
                    WHERE REPLACE(REPLACE({col_name}, '-', ''), ' ', '') IN ({placeholders}){del_clause}
                    ORDER BY {order_clause}
                    """,
                    remaining,
                ).fetchall()
                for r in rows:
                    norm = normalize_isbn_digits(str(r[col_name] or ""))
                    if norm and norm not in matched:
                        matched[norm] = int(r["id"])

    return matched


def cross_match_harvested_with_gcd(
    records: list[HarvestedComicRecord],
    dump_path: Path | str | None,
    *,
    base_dir: Path | str | None = None,
) -> tuple[list[HarvestedComicRecord], bool]:
    """Cross-match harvested records by ISBN against a strictly read-only GCD SQLite dump."""
    if dump_path is None:
        return list(records), False

    try:
        resolved = validate_safe_path(dump_path, base_dir=base_dir, must_exist=True)
    except GcdDbError:
        return list(records), False

    if not resolved.is_file():
        return list(records), False

    try:
        conn = open_gcd_readonly(resolved, base_dir=base_dir)
    except GcdDbError:
        return list(records), False

    try:
        if "gcd_issue" not in list_tables(conn):
            return list(records), False
        iss_cols = set(get_table_columns(conn, "gcd_issue"))
        if "id" not in iss_cols:
            return list(records), False

        isbns = sorted(
            {
                norm
                for rec in records
                if (norm := normalize_isbn_digits(rec.isbn))
            }
        )
        isbn_map = _lookup_isbns_on_conn(conn, isbns, iss_cols)
        updated: list[HarvestedComicRecord] = []
        for rec in records:
            norm = normalize_isbn_digits(rec.isbn)
            issue_id = isbn_map.get(norm) if norm else None
            if issue_id is not None:
                updated.append(
                    rec.model_copy(
                        update={
                            "in_gcd": True,
                            "matched_gcd_issue_id": issue_id,
                            "match_method": "isbn",
                        }
                    )
                )
            else:
                updated.append(rec)
        return updated, True
    finally:
        conn.close()


def _parse_key_date(publication_date: str) -> str:
    text = (publication_date or "").strip()
    m_ym = re.search(r"\b((?:19|20)\d{2})[-/](\d{1,2})\b", text)
    if m_ym:
        yr = int(m_ym.group(1))
        mo = int(m_ym.group(2))
        if 1 <= mo <= 12:
            return f"{yr:04d}-{mo:02d}-00"
    m_yr = re.search(r"\b((?:19|20)\d{2})\b", text)
    if m_yr:
        return f"{int(m_yr.group(1)):04d}-00-00"
    return ""


def harvested_record_to_issue_draft(record: HarvestedComicRecord) -> IssueDraft:
    """Convert a HarvestedComicRecord into a conservative IssueDraft skeleton."""
    series_name = (record.series_title or record.title).strip()
    number = record.volume_or_number.strip() or "1"
    publisher_name = record.publisher.strip()
    publication_date = record.publication_date.strip()
    key_date = _parse_key_date(publication_date)
    isbn = normalize_isbn_digits(record.isbn) or record.isbn.strip()

    note_ref = record.source_url or record.source_record_id
    notes = (
        f"Seeded from {record.source} legal-deposit record ({note_ref}). "
        "Verify all credits and details with physical comic in hand before submitting to comics.org."
    )

    creators = [c.strip() for c in record.creators if c.strip()]
    if len(creators) == 1:
        story_script = creators[0]
        story_pencils = creators[0]
        story_notes = ""
    elif len(creators) >= 2:
        story_script = creators[0]
        story_pencils = "; ".join(creators[1:])
        story_notes = f"Catalog creators (verify exact roles in hand): {'; '.join(creators)}"
    else:
        story_script = ""
        story_pencils = ""
        story_notes = ""

    sequences = [
        SequenceDraft(
            sequence_number=0,
            story_type=StoryType.COVER,
            title="",
            page_count=1.0,
            no_script=True,
            no_letters=True,
            no_editing=True,
        ),
        SequenceDraft(
            sequence_number=1,
            story_type=StoryType.COMIC_STORY,
            title=record.title.strip(),
            feature=series_name,
            script=story_script,
            pencils=story_pencils,
            notes=story_notes,
        ),
    ]

    return IssueDraft(
        gcd_issue_id=record.matched_gcd_issue_id,
        series_name=series_name,
        publisher_name=publisher_name,
        number=number,
        publication_date=publication_date,
        key_date=key_date,
        isbn=isbn,
        page_count=record.page_count,
        notes=notes,
        sequences=sequences,
    )


def run_harvester(
    req: HarvestRequest,
    *,
    dump_path: Path | str | None = None,
    urlopen_fn: Callable[..., object] | None = None,
    timeout: float = DEFAULT_HTTP_TIMEOUT_SECONDS,
    base_dir: Path | str | None = None,
) -> HarvestRunResult:
    """Run the requested national legal-deposit harvester and cross-match against GCD."""
    warnings: list[str] = []
    if req.source == "ndl_japan":
        source_label = "NDL Japan (National Diet Library · NDC 726.1)"
        total_available, raw_records, query_desc = harvest_ndl_japan(
            year=req.year,
            month=req.month,
            limit=req.limit,
            timeout=timeout,
            urlopen_fn=urlopen_fn,
        )
    elif req.source == "bnf_france":
        source_label = "BnF France (Bibliothèque nationale · Dépôt Légal)"
        total_available, raw_records, query_desc = harvest_bnf_france(
            year=req.year,
            limit=req.limit,
            timeout=timeout,
            urlopen_fn=urlopen_fn,
        )
    else:
        raise HarvesterError(f"Unsupported harvester source '{req.source}'.")

    matched_records, gcd_loaded = cross_match_harvested_with_gcd(
        raw_records, dump_path, base_dir=base_dir
    )
    if not gcd_loaded:
        warnings.append("No GCD SQLite dump mounted — ISBN cross-matching skipped.")

    fetched_count = len(matched_records)
    already_in_gcd = sum(1 for r in matched_records if r.in_gcd)
    missing_from_gcd = fetched_count - already_in_gcd
    missing_pct = round((missing_from_gcd / fetched_count) * 100.0, 1) if fetched_count else 0.0

    return HarvestRunResult(
        source=req.source,
        source_label=source_label,
        query_description=query_desc,
        total_available_at_source=total_available,
        fetched_count=fetched_count,
        already_in_gcd_count=already_in_gcd,
        missing_from_gcd_count=missing_from_gcd,
        missing_pct=missing_pct,
        gcd_dump_loaded=gcd_loaded,
        harvested_at=datetime.now(timezone.utc),
        warnings=warnings,
        records=matched_records,
    )
