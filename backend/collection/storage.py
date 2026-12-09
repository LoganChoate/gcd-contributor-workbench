"""SQLite persistence, summary computation, filtered queries, and safe export for collections."""

from __future__ import annotations

import csv
import io
import json
import sqlite3
import uuid
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

from backend.collection.exceptions import (
    CollectionError,
    CollectionNotFoundError,
    UnsupportedFormatError,
)
from backend.collection.matcher import (
    build_manual_override_record,
    build_manual_override_records_batch,
    match_collection_items,
)
from backend.collection.normalizer import normalize_and_deduplicate_rows
from backend.collection.parsers import parse_collection_bytes, sanitize_csv_cell
from backend.gcd_db.connection import list_tables, open_workbench_db, validate_safe_path
from shared.schemas.models import (
    CollectionConfirmSeriesResponse,
    CollectionGapBreakdown,
    CollectionItemRecord,
    CollectionItemsPage,
    CollectionMatchBreakdown,
    CollectionSourceFormat,
    CollectionSummary,
    CollectionSyncResult,
    CompletenessStatus,
    EffortTier,
    GapCategory,
    MatchStatus,
    MatchTier,
)

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS collections (
    collection_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    filename TEXT NOT NULL,
    source_format TEXT NOT NULL,
    ephemeral INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    expires_at TEXT,
    summary_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS collection_items (
    item_id TEXT NOT NULL,
    collection_id TEXT NOT NULL,
    gcd_issue_id INTEGER,
    match_status TEXT NOT NULL,
    match_tier TEXT NOT NULL,
    priority_mode TEXT,
    effort_tier TEXT,
    impact_score REAL,
    publisher_name TEXT NOT NULL,
    search_text TEXT NOT NULL,
    discrepancy_fields_json TEXT NOT NULL,
    record_json TEXT NOT NULL,
    barcode_quick_win INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (collection_id, item_id)
);

CREATE INDEX IF NOT EXISTS idx_col_items_status
    ON collection_items (collection_id, match_status, impact_score DESC);
CREATE INDEX IF NOT EXISTS idx_col_items_gcd_issue
    ON collection_items (collection_id, gcd_issue_id);
CREATE INDEX IF NOT EXISTS idx_col_items_mode
    ON collection_items (collection_id, priority_mode, impact_score DESC);
"""


def _ensure_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(_SCHEMA_SQL)
    cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(collection_items)").fetchall()}
    if "barcode_quick_win" not in cols:
        conn.execute(
            "ALTER TABLE collection_items ADD COLUMN barcode_quick_win INTEGER NOT NULL DEFAULT 0"
        )
    conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_col_items_barcode_qw
            ON collection_items (collection_id, barcode_quick_win, impact_score DESC)
        """
    )


def purge_expired_collections(wb_conn: sqlite3.Connection) -> int:
    """Lazily remove expired ephemeral collections and their items."""
    tables = list_tables(wb_conn)
    if "collections" not in tables:
        return 0
    now_iso = datetime.now(timezone.utc).isoformat()
    expired = wb_conn.execute(
        "SELECT collection_id FROM collections WHERE expires_at IS NOT NULL AND expires_at <= ?",
        (now_iso,),
    ).fetchall()
    if not expired:
        return 0
    expired_ids = [str(r["collection_id"]) for r in expired]
    placeholders = ", ".join("?" for _ in expired_ids)
    if "collection_items" in tables:
        wb_conn.execute(
            f"DELETE FROM collection_items WHERE collection_id IN ({placeholders})",
            expired_ids,
        )
    cur = wb_conn.execute(
        f"DELETE FROM collections WHERE collection_id IN ({placeholders})",
        expired_ids,
    )
    return max(0, int(cur.rowcount))


def _compute_summary(
    *,
    collection_id: str,
    name: str,
    filename: str,
    source_format: CollectionSourceFormat,
    ephemeral: bool,
    created_at: datetime,
    expires_at: datetime | None,
    total_rows: int,
    duplicate_copies: int,
    warnings: list[str],
    records: list[CollectionItemRecord],
) -> CollectionSummary:
    unique_items = len(records)
    matched_items = sum(1 for r in records if r.gcd_issue_id is not None)
    match_rate_pct = round((matched_items / unique_items) * 100.0, 1) if unique_items > 0 else 0.0

    mb = CollectionMatchBreakdown(
        exact_count=sum(1 for r in records if r.match_status == MatchStatus.EXACT),
        likely_verify_count=sum(1 for r in records if r.match_status == MatchStatus.LIKELY_VERIFY),
        ambiguous_count=sum(1 for r in records if r.match_status == MatchStatus.AMBIGUOUS),
        unmatched_count=sum(1 for r in records if r.match_status == MatchStatus.UNMATCHED),
        barcode_isbn_count=sum(1 for r in records if r.match_tier == MatchTier.BARCODE_ISBN),
        structured_exact_count=sum(1 for r in records if r.match_tier == MatchTier.STRUCTURED_EXACT),
        variant_matched_count=sum(1 for r in records if r.match_tier == MatchTier.VARIANT_MATCHED),
        fuzzy_fts_count=sum(1 for r in records if r.match_tier == MatchTier.FUZZY_FTS),
        manual_override_count=sum(1 for r in records if r.match_tier == MatchTier.MANUAL_OVERRIDE),
    )

    matched_recs = [r for r in records if r.gcd_issue_id is not None]
    gb = CollectionGapBreakdown(
        gcd_full_index_10=sum(1 for r in matched_recs if r.gcd_is_indexed == 10),
        gcd_partial_1_2_3=sum(1 for r in matched_recs if r.gcd_is_indexed in (1, 2, 3)),
        gcd_skeleton_0=sum(1 for r in matched_recs if r.gcd_is_indexed == 0),
        workbench_complete=sum(
            1 for r in matched_recs if r.completeness_status == CompletenessStatus.COMPLETE
        ),
        workbench_partial=sum(
            1 for r in matched_recs if r.completeness_status == CompletenessStatus.PARTIAL
        ),
        workbench_skeleton=sum(
            1 for r in matched_recs if r.completeness_status == CompletenessStatus.SKELETON
        ),
        backlog_actionable=sum(1 for r in matched_recs if r.priority_mode == "backlog"),
        precision_actionable=sum(1 for r in matched_recs if r.priority_mode == "precision"),
        quick_win_count=sum(1 for r in matched_recs if r.effort_tier == EffortTier.QUICK_WIN),
        missing_barcode_count=sum(
            1 for r in matched_recs if GapCategory.MISSING_BARCODE_OR_ISBN in r.missing_categories
        ),
        unlinked_creators_count=sum(
            1 for r in matched_recs if GapCategory.UNLINKED_CREATORS in r.missing_categories
        ),
        missing_page_count=sum(
            1 for r in matched_recs if GapCategory.MISSING_PAGE_COUNT in r.missing_categories
        ),
        barcode_quick_win_count=sum(1 for r in matched_recs if r.barcode_quick_win),
    )

    disc_counts: Counter[str] = Counter()
    pub_counts: Counter[str] = Counter()
    fmt_counts: Counter[str] = Counter()
    for r in records:
        for d in r.discrepancies:
            disc_counts[d.field] += 1
        pub_label = r.gcd_publisher_name or r.normalized_publisher or r.publisher_raw or "Unknown"
        pub_counts[pub_label] += 1
        fmt_label = r.format_raw or "Unspecified"
        fmt_counts[fmt_label] += 1

    actionable = [
        r
        for r in matched_recs
        if r.priority_mode is not None or (r.impact_score is not None and r.impact_score > 0.0)
    ]
    actionable.sort(key=lambda r: (-(r.impact_score or 0.0), r.gcd_issue_id or 0))

    return CollectionSummary(
        collection_id=collection_id,
        name=name,
        filename=filename,
        source_format=source_format,
        ephemeral=ephemeral,
        created_at=created_at,
        expires_at=expires_at,
        total_rows=total_rows,
        unique_items=unique_items,
        duplicate_copies=duplicate_copies,
        matched_items=matched_items,
        match_rate_pct=match_rate_pct,
        match_breakdown=mb,
        gap_breakdown=gb,
        discrepancy_counts=dict(disc_counts.most_common()),
        publisher_counts=dict(pub_counts.most_common(25)),
        format_counts=dict(fmt_counts.most_common()),
        warnings=warnings,
        top_actionable_items=actionable[:25],
    )


def _item_row_tuple(r: CollectionItemRecord) -> tuple[object, ...]:
    pub_name = r.gcd_publisher_name or r.normalized_publisher or r.publisher_raw
    search_blob = " ".join(
        x
        for x in (
            r.series_raw,
            r.gcd_series_name,
            r.issue_raw,
            r.gcd_issue_number,
            r.variant_description,
            r.gcd_variant_name,
            pub_name,
            r.barcode_raw,
            r.isbn_raw,
        )
        if x
    ).lower()
    disc_fields = json.dumps(sorted({d.field for d in r.discrepancies}))
    return (
        r.item_id,
        r.collection_id,
        r.gcd_issue_id,
        r.match_status.value,
        r.match_tier.value,
        r.priority_mode,
        r.effort_tier.value if r.effort_tier else None,
        r.impact_score,
        pub_name,
        search_blob,
        disc_fields,
        r.model_dump_json(),
        1 if r.barcode_quick_win else 0,
    )


def import_collection_bytes(
    content: bytes,
    filename: str,
    dump_path: Path | str,
    workbench_db_path: Path | str,
    *,
    name: str | None = None,
    ephemeral: bool = False,
    base_dir: Path | str | None = None,
) -> CollectionSummary:
    """Parse, normalize, deduplicate, match against GCD, and persist a user collection."""
    resolved_dump = validate_safe_path(dump_path, base_dir=base_dir, must_exist=True)
    resolved_wb = validate_safe_path(workbench_db_path, base_dir=base_dir, must_exist=False)

    source_fmt, raw_rows, warnings = parse_collection_bytes(content, filename)
    normalized_items, duplicate_copies = normalize_and_deduplicate_rows(raw_rows)

    collection_id = str(uuid.uuid4())
    created_at = datetime.now(timezone.utc)
    expires_at = (created_at + timedelta(hours=24)) if ephemeral else None
    display_name = (name or "").strip() or Path(filename).stem or "My Comic Collection"

    records = match_collection_items(
        normalized_items,
        collection_id=collection_id,
        dump_path=resolved_dump,
        workbench_db_path=resolved_wb if resolved_wb.is_file() else None,
    )

    summary = _compute_summary(
        collection_id=collection_id,
        name=display_name,
        filename=Path(filename).name,
        source_format=source_fmt,
        ephemeral=ephemeral,
        created_at=created_at,
        expires_at=expires_at,
        total_rows=len(raw_rows),
        duplicate_copies=duplicate_copies,
        warnings=warnings,
        records=records,
    )

    wb_conn = open_workbench_db(resolved_wb, base_dir=base_dir)
    try:
        with wb_conn:
            _ensure_tables(wb_conn)
            purge_expired_collections(wb_conn)
            wb_conn.execute(
                """
                INSERT INTO collections (
                    collection_id, name, filename, source_format,
                    ephemeral, created_at, expires_at, summary_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    collection_id,
                    display_name,
                    Path(filename).name,
                    source_fmt.value,
                    1 if ephemeral else 0,
                    created_at.isoformat(),
                    expires_at.isoformat() if expires_at else None,
                    summary.model_dump_json(),
                ),
            )
            wb_conn.executemany(
                """
                INSERT INTO collection_items (
                    item_id, collection_id, gcd_issue_id, match_status,
                    match_tier, priority_mode, effort_tier, impact_score,
                    publisher_name, search_text, discrepancy_fields_json, record_json,
                    barcode_quick_win
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [_item_row_tuple(r) for r in records],
            )
        return summary
    except sqlite3.Error as exc:
        raise CollectionError(f"Failed to save collection: {exc}") from exc
    finally:
        wb_conn.close()


def _record_fallback_tuple(r: CollectionItemRecord) -> tuple[str, str, str, str, str]:
    return (
        r.series_raw.strip().lower(),
        r.issue_raw.strip().lower(),
        r.variant_description.strip().lower(),
        r.publisher_raw.strip().lower(),
        (r.cover_date_raw or r.release_date_raw).strip().lower(),
    )


def _record_override_tuple(r: CollectionItemRecord) -> tuple[str, str, str, str]:
    return (
        r.series_raw.strip().lower(),
        r.issue_raw.strip().lower(),
        r.variant_description.strip().lower(),
        r.publisher_raw.strip().lower(),
    )


def sync_collection_bytes(
    content: bytes,
    filename: str,
    dump_path: Path | str,
    workbench_db_path: Path | str,
    collection_id: str,
    *,
    base_dir: Path | str | None = None,
) -> CollectionSyncResult:
    """Re-import an updated collection file under an existing collection_id, preserving MANUAL_OVERRIDE items."""
    resolved_dump = validate_safe_path(dump_path, base_dir=base_dir, must_exist=True)
    resolved_wb = validate_safe_path(workbench_db_path, base_dir=base_dir, must_exist=False)
    if not resolved_wb.is_file():
        raise CollectionNotFoundError(f"Collection '{collection_id}' not found.")

    wb_conn = open_workbench_db(resolved_wb, base_dir=base_dir, create_parents=False)
    try:
        tables = list_tables(wb_conn)
        if "collections" not in tables or "collection_items" not in tables:
            raise CollectionNotFoundError(f"Collection '{collection_id}' not found.")
        with wb_conn:
            purge_expired_collections(wb_conn)
        col_row = wb_conn.execute(
            "SELECT ephemeral, summary_json FROM collections WHERE collection_id = ?",
            (collection_id,),
        ).fetchone()
        if col_row is None:
            raise CollectionNotFoundError(f"Collection '{collection_id}' not found.")
        old_summary = CollectionSummary.model_validate_json(str(col_row["summary_json"]))
        ephemeral_flag = bool(col_row["ephemeral"])
        old_item_rows = wb_conn.execute(
            "SELECT record_json FROM collection_items WHERE collection_id = ? ORDER BY rowid ASC",
            (collection_id,),
        ).fetchall()
        old_records = [
            CollectionItemRecord.model_validate_json(str(r["record_json"]))
            for r in old_item_rows
        ]
    except sqlite3.Error as exc:
        raise CollectionError(f"Failed to load existing collection '{collection_id}': {exc}") from exc
    finally:
        wb_conn.close()

    override_by_source_key: dict[str, int] = {}
    override_by_fallback: dict[tuple[str, str, str, str], int] = {}
    old_by_source_key: dict[str, list[int]] = {}
    old_by_fallback: dict[tuple[str, str, str, str, str], list[int]] = {}

    for old_idx, rec in enumerate(old_records):
        if rec.source_item_key:
            old_by_source_key.setdefault(rec.source_item_key, []).append(old_idx)
        old_by_fallback.setdefault(_record_fallback_tuple(rec), []).append(old_idx)
        if rec.match_tier == MatchTier.MANUAL_OVERRIDE and rec.gcd_issue_id is not None:
            if rec.source_item_key:
                override_by_source_key[rec.source_item_key] = rec.gcd_issue_id
            override_by_fallback[_record_override_tuple(rec)] = rec.gcd_issue_id

    source_fmt, raw_rows, warnings = parse_collection_bytes(content, filename)
    normalized_items, duplicate_copies = normalize_and_deduplicate_rows(raw_rows)
    new_records = match_collection_items(
        normalized_items,
        collection_id=collection_id,
        dump_path=resolved_dump,
        workbench_db_path=resolved_wb if resolved_wb.is_file() else None,
    )

    # Restore MANUAL_OVERRIDE mappings from prior snapshot
    overrides_to_apply: list[tuple[int, CollectionItemRecord, int]] = []
    for pos, rec in enumerate(new_records):
        target_gid = override_by_source_key.get(rec.source_item_key)
        if target_gid is None:
            target_gid = override_by_fallback.get(_record_override_tuple(rec))
        if target_gid is not None:
            overrides_to_apply.append((pos, rec, target_gid))

    preserved_overrides_count = 0
    if overrides_to_apply:
        applied_map = build_manual_override_records_batch(
            overrides_to_apply,
            resolved_dump,
            resolved_wb if resolved_wb.is_file() else None,
        )
        for pos, restored_rec in applied_map.items():
            new_records[pos] = restored_rec
            preserved_overrides_count += 1

    # Compute stable 1-to-1 diff counts across old vs new snapshot
    matched_old_indices: set[int] = set()
    matched_new_indices: set[int] = set()
    for pos, rec in enumerate(new_records):
        if not rec.source_item_key:
            continue
        candidates = old_by_source_key.get(rec.source_item_key, [])
        for old_idx in candidates:
            if old_idx not in matched_old_indices:
                matched_old_indices.add(old_idx)
                matched_new_indices.add(pos)
                break

    for pos, rec in enumerate(new_records):
        if pos in matched_new_indices:
            continue
        fb_cands = old_by_fallback.get(_record_fallback_tuple(rec), [])
        for old_idx in fb_cands:
            if old_idx not in matched_old_indices:
                matched_old_indices.add(old_idx)
                matched_new_indices.add(pos)
                break

    unchanged_count = len(matched_new_indices)
    added_count = len(new_records) - unchanged_count
    removed_count = len(old_records) - unchanged_count

    new_summary = _compute_summary(
        collection_id=collection_id,
        name=old_summary.name,
        filename=Path(filename).name,
        source_format=source_fmt,
        ephemeral=ephemeral_flag,
        created_at=old_summary.created_at,
        expires_at=old_summary.expires_at,
        total_rows=len(raw_rows),
        duplicate_copies=duplicate_copies,
        warnings=warnings,
        records=new_records,
    )

    wb_conn = open_workbench_db(resolved_wb, base_dir=base_dir, create_parents=False)
    try:
        with wb_conn:
            _ensure_tables(wb_conn)
            exists_row = wb_conn.execute(
                "SELECT 1 FROM collections WHERE collection_id = ?",
                (collection_id,),
            ).fetchone()
            if exists_row is None:
                raise CollectionNotFoundError(f"Collection '{collection_id}' not found.")
            wb_conn.execute(
                "DELETE FROM collection_items WHERE collection_id = ?",
                (collection_id,),
            )
            wb_conn.executemany(
                """
                INSERT INTO collection_items (
                    item_id, collection_id, gcd_issue_id, match_status,
                    match_tier, priority_mode, effort_tier, impact_score,
                    publisher_name, search_text, discrepancy_fields_json, record_json,
                    barcode_quick_win
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [_item_row_tuple(r) for r in new_records],
            )
            wb_conn.execute(
                """
                UPDATE collections
                SET filename = ?, source_format = ?, summary_json = ?
                WHERE collection_id = ?
                """,
                (
                    Path(filename).name,
                    source_fmt.value,
                    new_summary.model_dump_json(),
                    collection_id,
                ),
            )
        return CollectionSyncResult(
            summary=new_summary,
            added_count=added_count,
            removed_count=removed_count,
            unchanged_count=unchanged_count,
            preserved_overrides_count=preserved_overrides_count,
        )
    except sqlite3.Error as exc:
        raise CollectionError(f"Failed to sync collection '{collection_id}': {exc}") from exc
    finally:
        wb_conn.close()


def list_collections(
    workbench_db_path: Path | str,
    *,
    base_dir: Path | str | None = None,
) -> list[CollectionSummary]:
    """List active (non-expired) collections ordered newest first."""
    resolved_wb = validate_safe_path(workbench_db_path, base_dir=base_dir, must_exist=False)
    if not resolved_wb.is_file():
        return []

    wb_conn = open_workbench_db(resolved_wb, base_dir=base_dir, create_parents=False)
    try:
        if "collections" not in list_tables(wb_conn):
            return []
        with wb_conn:
            purge_expired_collections(wb_conn)
        rows = wb_conn.execute(
            "SELECT summary_json FROM collections ORDER BY created_at DESC, rowid DESC"
        ).fetchall()
        return [CollectionSummary.model_validate_json(str(r["summary_json"])) for r in rows]
    except sqlite3.Error as exc:
        raise CollectionError(f"Failed to list collections: {exc}") from exc
    finally:
        wb_conn.close()


def get_collection_summary(
    workbench_db_path: Path | str,
    collection_id: str,
    *,
    base_dir: Path | str | None = None,
) -> CollectionSummary:
    """Return CollectionSummary for a collection_id, raising CollectionNotFoundError if absent/expired."""
    resolved_wb = validate_safe_path(workbench_db_path, base_dir=base_dir, must_exist=False)
    if not resolved_wb.is_file():
        raise CollectionNotFoundError(f"Collection '{collection_id}' not found.")

    wb_conn = open_workbench_db(resolved_wb, base_dir=base_dir, create_parents=False)
    try:
        if "collections" not in list_tables(wb_conn):
            raise CollectionNotFoundError(f"Collection '{collection_id}' not found.")
        with wb_conn:
            purge_expired_collections(wb_conn)
        row = wb_conn.execute(
            "SELECT summary_json FROM collections WHERE collection_id = ?",
            (collection_id,),
        ).fetchone()
        if row is None:
            raise CollectionNotFoundError(f"Collection '{collection_id}' not found.")
        return CollectionSummary.model_validate_json(str(row["summary_json"]))
    except sqlite3.Error as exc:
        raise CollectionError(f"Failed to load collection: {exc}") from exc
    finally:
        wb_conn.close()


def query_collection_items(
    workbench_db_path: Path | str,
    collection_id: str,
    *,
    match_status: str | None = None,
    priority_mode: str | None = None,
    effort: str | None = None,
    discrepancy_field: str | None = None,
    publisher: str | None = None,
    barcode_ready: bool | None = None,
    q: str | None = None,
    limit: int = 50,
    offset: int = 0,
    base_dir: Path | str | None = None,
) -> CollectionItemsPage:
    """Filter and paginate persisted CollectionItemRecord rows."""
    if offset < 0:
        raise CollectionError("offset must be non-negative.")
    if limit <= 0:
        return CollectionItemsPage(collection_id=collection_id, total=0, limit=1, offset=offset, items=[])
    clamped_limit = min(limit, 500)

    resolved_wb = validate_safe_path(workbench_db_path, base_dir=base_dir, must_exist=False)
    if not resolved_wb.is_file():
        raise CollectionNotFoundError(f"Collection '{collection_id}' not found.")

    wb_conn = open_workbench_db(resolved_wb, base_dir=base_dir, create_parents=False)
    try:
        tables = list_tables(wb_conn)
        if "collections" not in tables or "collection_items" not in tables:
            raise CollectionNotFoundError(f"Collection '{collection_id}' not found.")
        with wb_conn:
            purge_expired_collections(wb_conn)
        exists = wb_conn.execute(
            "SELECT 1 FROM collections WHERE collection_id = ?",
            (collection_id,),
        ).fetchone()
        if exists is None:
            raise CollectionNotFoundError(f"Collection '{collection_id}' not found.")

        where_clauses = ["collection_id = ?"]
        params: list[object] = [collection_id]

        if match_status and match_status.strip().lower() != "all":
            ms = MatchStatus(match_status.strip().lower()).value
            where_clauses.append("match_status = ?")
            params.append(ms)

        if priority_mode and priority_mode.strip().lower() != "all":
            pm = priority_mode.strip().lower()
            if pm not in ("backlog", "precision"):
                raise CollectionError(f"Invalid priority_mode '{priority_mode}'.")
            where_clauses.append("priority_mode = ?")
            params.append(pm)

        if effort and effort.strip().lower() != "all":
            ef = EffortTier(effort.strip().lower()).value
            where_clauses.append("effort_tier = ?")
            params.append(ef)

        if discrepancy_field and discrepancy_field.strip().lower() != "all":
            df = discrepancy_field.strip().lower()
            where_clauses.append("discrepancy_fields_json LIKE ?")
            params.append(f'%"{df}"%')

        if publisher and publisher.strip():
            esc = publisher.strip().lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            where_clauses.append("LOWER(publisher_name) LIKE ? ESCAPE '\\'")
            params.append(f"%{esc}%")

        has_barcode_qw_col = "barcode_quick_win" in {
            str(r[1]) for r in wb_conn.execute("PRAGMA table_info(collection_items)").fetchall()
        }
        if barcode_ready is not None and has_barcode_qw_col:
            where_clauses.append("barcode_quick_win = ?")
            params.append(1 if barcode_ready else 0)

        if q and q.strip():
            esc_q = q.strip().lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            where_clauses.append("search_text LIKE ? ESCAPE '\\'")
            params.append(f"%{esc_q}%")

        where_sql = " AND ".join(where_clauses)
        if barcode_ready is not None and not has_barcode_qw_col:
            all_rows = wb_conn.execute(
                f"""
                SELECT record_json
                FROM collection_items
                WHERE {where_sql}
                ORDER BY COALESCE(impact_score, -1.0) DESC, rowid ASC
                """,
                params,
            ).fetchall()
            filtered = [
                rec
                for rec in (CollectionItemRecord.model_validate_json(str(r["record_json"])) for r in all_rows)
                if rec.barcode_quick_win == barcode_ready
            ]
            return CollectionItemsPage(
                collection_id=collection_id,
                total=len(filtered),
                limit=clamped_limit,
                offset=offset,
                items=filtered[offset : offset + clamped_limit],
            )

        total = int(
            wb_conn.execute(
                f"SELECT COUNT(*) FROM collection_items WHERE {where_sql}",
                params,
            ).fetchone()[0]
        )

        rows = wb_conn.execute(
            f"""
            SELECT record_json
            FROM collection_items
            WHERE {where_sql}
            ORDER BY COALESCE(impact_score, -1.0) DESC, rowid ASC
            LIMIT ? OFFSET ?
            """,
            [*params, clamped_limit, offset],
        ).fetchall()

        return CollectionItemsPage(
            collection_id=collection_id,
            total=total,
            limit=clamped_limit,
            offset=offset,
            items=[CollectionItemRecord.model_validate_json(str(r["record_json"])) for r in rows],
        )
    except ValueError as exc:
        raise CollectionError(f"Invalid collection filter value: {exc}") from exc
    except sqlite3.Error as exc:
        raise CollectionError(f"Failed to query collection items: {exc}") from exc
    finally:
        wb_conn.close()


def confirm_collection_item_match(
    workbench_db_path: Path | str,
    dump_path: Path | str,
    collection_id: str,
    item_id: str,
    gcd_issue_id: int,
    *,
    base_dir: Path | str | None = None,
) -> CollectionItemRecord:
    """Confirm or override a matched gcd_issue_id for a collection item and refresh summary."""
    resolved_wb = validate_safe_path(workbench_db_path, base_dir=base_dir, must_exist=True)
    resolved_dump = validate_safe_path(dump_path, base_dir=base_dir, must_exist=True)

    wb_conn = open_workbench_db(resolved_wb, base_dir=base_dir, create_parents=False)
    try:
        if "collections" not in list_tables(wb_conn):
            raise CollectionNotFoundError(f"Collection '{collection_id}' not found.")
        with wb_conn:
            purge_expired_collections(wb_conn)
        col_row = wb_conn.execute(
            "SELECT summary_json FROM collections WHERE collection_id = ?",
            (collection_id,),
        ).fetchone()
        if col_row is None:
            raise CollectionNotFoundError(f"Collection '{collection_id}' not found.")

        item_row = wb_conn.execute(
            "SELECT record_json FROM collection_items WHERE collection_id = ? AND item_id = ?",
            (collection_id, item_id),
        ).fetchone()
        if item_row is None:
            raise CollectionNotFoundError(
                f"Item '{item_id}' not found in collection '{collection_id}'."
            )

        old_summary = CollectionSummary.model_validate_json(str(col_row["summary_json"]))
        old_record = CollectionItemRecord.model_validate_json(str(item_row["record_json"]))
    finally:
        wb_conn.close()

    updated_record = build_manual_override_record(
        old_record, gcd_issue_id, resolved_dump, resolved_wb
    )

    wb_conn = open_workbench_db(resolved_wb, base_dir=base_dir, create_parents=False)
    try:
        with wb_conn:
            row_tup = _item_row_tuple(updated_record)
            wb_conn.execute(
                """
                UPDATE collection_items
                SET gcd_issue_id = ?, match_status = ?, match_tier = ?,
                    priority_mode = ?, effort_tier = ?, impact_score = ?,
                    publisher_name = ?, search_text = ?,
                    discrepancy_fields_json = ?, record_json = ?,
                    barcode_quick_win = ?
                WHERE collection_id = ? AND item_id = ?
                """,
                (
                    row_tup[2],
                    row_tup[3],
                    row_tup[4],
                    row_tup[5],
                    row_tup[6],
                    row_tup[7],
                    row_tup[8],
                    row_tup[9],
                    row_tup[10],
                    row_tup[11],
                    row_tup[12],
                    collection_id,
                    item_id,
                ),
            )
            all_rows = wb_conn.execute(
                "SELECT record_json FROM collection_items WHERE collection_id = ? ORDER BY rowid ASC",
                (collection_id,),
            ).fetchall()
            all_records = [
                CollectionItemRecord.model_validate_json(str(r["record_json"])) for r in all_rows
            ]
            new_summary = _compute_summary(
                collection_id=old_summary.collection_id,
                name=old_summary.name,
                filename=old_summary.filename,
                source_format=old_summary.source_format,
                ephemeral=old_summary.ephemeral,
                created_at=old_summary.created_at,
                expires_at=old_summary.expires_at,
                total_rows=old_summary.total_rows,
                duplicate_copies=old_summary.duplicate_copies,
                warnings=old_summary.warnings,
                records=all_records,
            )
            wb_conn.execute(
                "UPDATE collections SET summary_json = ? WHERE collection_id = ?",
                (new_summary.model_dump_json(), collection_id),
            )
        return updated_record
    except sqlite3.Error as exc:
        raise CollectionError(f"Failed to confirm collection match: {exc}") from exc
    finally:
        wb_conn.close()


def confirm_series_matches(
    workbench_db_path: Path | str,
    collection_id: str,
    series_raw: str,
    *,
    base_dir: Path | str | None = None,
) -> CollectionConfirmSeriesResponse:
    """Promote all matched 'likely_verify' items in a given series_raw to confirmed EXACT."""
    resolved_wb = validate_safe_path(workbench_db_path, base_dir=base_dir, must_exist=False)
    if not resolved_wb.is_file():
        raise CollectionNotFoundError(f"Collection '{collection_id}' not found.")

    wb_conn = open_workbench_db(resolved_wb, base_dir=base_dir, create_parents=False)
    try:
        if "collections" not in list_tables(wb_conn):
            raise CollectionNotFoundError(f"Collection '{collection_id}' not found.")
        with wb_conn:
            purge_expired_collections(wb_conn)
            col_row = wb_conn.execute(
                "SELECT summary_json FROM collections WHERE collection_id = ?",
                (collection_id,),
            ).fetchone()
            if col_row is None:
                raise CollectionNotFoundError(f"Collection '{collection_id}' not found.")

            old_summary = CollectionSummary.model_validate_json(str(col_row["summary_json"]))
            all_rows = wb_conn.execute(
                "SELECT record_json FROM collection_items WHERE collection_id = ? ORDER BY rowid ASC",
                (collection_id,),
            ).fetchall()

            confirmed_count = 0
            updated_records: list[CollectionItemRecord] = []
            for row in all_rows:
                rec = CollectionItemRecord.model_validate_json(str(row["record_json"]))
                if (
                    rec.series_raw == series_raw
                    and rec.match_status == MatchStatus.LIKELY_VERIFY
                    and rec.gcd_issue_id is not None
                ):
                    reasons = list(rec.match_reasons)
                    if "series batch confirmed by contributor" not in reasons:
                        reasons.append("series batch confirmed by contributor")
                    rec = rec.model_copy(
                        update={
                            "match_status": MatchStatus.EXACT,
                            "match_tier": MatchTier.MANUAL_OVERRIDE,
                            "match_confidence": 1.0,
                            "match_reasons": reasons,
                        }
                    )
                    row_tup = _item_row_tuple(rec)
                    wb_conn.execute(
                        """
                        UPDATE collection_items
                        SET match_status = ?, match_tier = ?, record_json = ?
                        WHERE collection_id = ? AND item_id = ?
                        """,
                        (row_tup[3], row_tup[4], row_tup[11], collection_id, rec.item_id),
                    )
                    confirmed_count += 1
                updated_records.append(rec)

            if confirmed_count > 0:
                new_summary = _compute_summary(
                    collection_id=old_summary.collection_id,
                    name=old_summary.name,
                    filename=old_summary.filename,
                    source_format=old_summary.source_format,
                    ephemeral=old_summary.ephemeral,
                    created_at=old_summary.created_at,
                    expires_at=old_summary.expires_at,
                    total_rows=old_summary.total_rows,
                    duplicate_copies=old_summary.duplicate_copies,
                    warnings=old_summary.warnings,
                    records=updated_records,
                )
                wb_conn.execute(
                    "UPDATE collections SET summary_json = ? WHERE collection_id = ?",
                    (new_summary.model_dump_json(), collection_id),
                )

            return CollectionConfirmSeriesResponse(
                collection_id=collection_id,
                series_raw=series_raw,
                confirmed_count=confirmed_count,
            )
    except sqlite3.Error as exc:
        raise CollectionError(f"Failed to confirm series matches: {exc}") from exc
    finally:
        wb_conn.close()


def export_collection_action_plan(
    workbench_db_path: Path | str,
    collection_id: str,
    *,
    fmt: str = "csv",
    only_actionable: bool = True,
    base_dir: Path | str | None = None,
) -> tuple[str, str, str]:
    """Export collection parity & contribution action plan with CSV formula neutralization."""
    fmt_clean = (fmt or "csv").strip().lower()
    if fmt_clean not in ("csv", "json"):
        raise UnsupportedFormatError(f"Unsupported export format '{fmt}'. Use 'csv' or 'json'.")

    summary = get_collection_summary(workbench_db_path, collection_id, base_dir=base_dir)
    page = query_collection_items(
        workbench_db_path,
        collection_id,
        limit=500,
        offset=0,
        base_dir=base_dir,
    )
    items = list(page.items)
    if page.total > len(items):
        wb_conn = open_workbench_db(workbench_db_path, base_dir=base_dir, create_parents=False)
        try:
            rows = wb_conn.execute(
                "SELECT record_json FROM collection_items WHERE collection_id = ? ORDER BY COALESCE(impact_score, -1.0) DESC, rowid ASC",
                (collection_id,),
            ).fetchall()
            items = [CollectionItemRecord.model_validate_json(str(r["record_json"])) for r in rows]
        finally:
            wb_conn.close()

    if only_actionable:
        items = [
            it
            for it in items
            if it.priority_mode is not None or it.match_status != MatchStatus.EXACT
        ]

    safe_stem = f"collection_{collection_id[:8]}_action_plan"
    if fmt_clean == "json":
        payload = {
            "collection_id": summary.collection_id,
            "name": summary.name,
            "only_actionable": only_actionable,
            "item_count": len(items),
            "items": [it.model_dump(mode="json") for it in items],
        }
        return f"{safe_stem}.json", "application/json", json.dumps(payload, indent=2)

    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(
        [
            "item_id",
            "series_raw",
            "issue_raw",
            "variant_description",
            "publisher_raw",
            "release_date_raw",
            "copy_count",
            "match_status",
            "match_tier",
            "match_confidence",
            "gcd_issue_id",
            "gcd_publisher_name",
            "gcd_series_name",
            "gcd_issue_number",
            "gcd_is_indexed",
            "priority_mode",
            "effort_tier",
            "impact_score",
            "missing_categories",
            "discrepancies",
            "comics_org_url",
        ]
    )
    for it in items:
        writer.writerow(
            [
                sanitize_csv_cell(it.item_id),
                sanitize_csv_cell(it.series_raw),
                sanitize_csv_cell(it.issue_raw),
                sanitize_csv_cell(it.variant_description),
                sanitize_csv_cell(it.publisher_raw),
                sanitize_csv_cell(it.release_date_raw),
                str(it.copy_count),
                sanitize_csv_cell(it.match_status.value),
                sanitize_csv_cell(it.match_tier.value),
                f"{it.match_confidence:.3f}",
                "" if it.gcd_issue_id is None else str(it.gcd_issue_id),
                sanitize_csv_cell(it.gcd_publisher_name),
                sanitize_csv_cell(it.gcd_series_name),
                sanitize_csv_cell(it.gcd_issue_number),
                "" if it.gcd_is_indexed is None else str(it.gcd_is_indexed),
                sanitize_csv_cell(it.priority_mode or ""),
                sanitize_csv_cell(it.effort_tier.value if it.effort_tier else ""),
                "" if it.impact_score is None else f"{it.impact_score:.1f}",
                sanitize_csv_cell("; ".join(c.value for c in it.missing_categories)),
                sanitize_csv_cell(
                    "; ".join(f"{d.field}: {d.explanation}" for d in it.discrepancies)
                ),
                sanitize_csv_cell(it.comics_org_url),
            ]
        )

    return f"{safe_stem}.csv", "text/csv; charset=utf-8", buf.getvalue()


def delete_collection(
    workbench_db_path: Path | str,
    collection_id: str,
    *,
    base_dir: Path | str | None = None,
) -> bool:
    """Delete a persisted collection and all its items."""
    resolved_wb = validate_safe_path(workbench_db_path, base_dir=base_dir, must_exist=False)
    if not resolved_wb.is_file():
        return False

    wb_conn = open_workbench_db(resolved_wb, base_dir=base_dir, create_parents=False)
    try:
        tables = list_tables(wb_conn)
        if "collections" not in tables:
            return False
        with wb_conn:
            purge_expired_collections(wb_conn)
            if "collection_items" in tables:
                wb_conn.execute(
                    "DELETE FROM collection_items WHERE collection_id = ?",
                    (collection_id,),
                )
            cur = wb_conn.execute(
                "DELETE FROM collections WHERE collection_id = ?",
                (collection_id,),
            )
            return cur.rowcount > 0
    except sqlite3.Error as exc:
        raise CollectionError(f"Failed to delete collection: {exc}") from exc
    finally:
        wb_conn.close()
