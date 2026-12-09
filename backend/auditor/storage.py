"""SQLite persistence and filtered querying for audit snapshots and impact targets."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

from backend.auditor.exceptions import AuditError
from backend.auditor.rules import normalize_decade_filter
from backend.gcd_db.connection import (
    get_table_columns,
    list_tables,
    open_workbench_db,
    validate_safe_path,
)
from shared.schemas.models import (
    AuditSnapshotHistoryPoint,
    AuditSnapshotSummary,
    CompletenessStatus,
    EffortTier,
    GapCategory,
    ImpactTarget,
)

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS audit_snapshots (
    snapshot_id TEXT PRIMARY KEY,
    dump_filename TEXT NOT NULL,
    dump_date TEXT,
    analyzed_at TEXT NOT NULL,
    total_publishers INTEGER NOT NULL,
    total_series INTEGER NOT NULL,
    total_issues INTEGER NOT NULL,
    total_stories INTEGER NOT NULL,
    complete_issues INTEGER NOT NULL,
    partial_issues INTEGER NOT NULL,
    skeleton_issues INTEGER NOT NULL,
    overall_completeness_pct REAL NOT NULL,
    summary_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_impact_targets (
    snapshot_id TEXT NOT NULL,
    gcd_issue_id INTEGER NOT NULL,
    gcd_series_id INTEGER NOT NULL,
    publisher_id INTEGER NOT NULL DEFAULT 0,
    publisher_name TEXT NOT NULL,
    country_code TEXT NOT NULL DEFAULT '',
    country_name TEXT NOT NULL DEFAULT '',
    series_name TEXT NOT NULL,
    issue_number TEXT NOT NULL,
    publication_date TEXT NOT NULL,
    year INTEGER,
    decade TEXT NOT NULL,
    completeness_status TEXT NOT NULL,
    gcd_is_indexed INTEGER NOT NULL DEFAULT 0,
    priority_mode TEXT NOT NULL DEFAULT 'precision',
    missing_categories_json TEXT NOT NULL,
    series_completeness_pct REAL NOT NULL,
    series_total_issues INTEGER NOT NULL,
    impact_score REAL NOT NULL,
    effort_tier TEXT NOT NULL,
    rationale TEXT NOT NULL,
    comics_org_url TEXT NOT NULL,
    PRIMARY KEY (snapshot_id, gcd_issue_id)
);

CREATE INDEX IF NOT EXISTS idx_audit_targets_rank
    ON audit_impact_targets (snapshot_id, impact_score DESC, gcd_issue_id ASC);
CREATE INDEX IF NOT EXISTS idx_audit_targets_filters
    ON audit_impact_targets (snapshot_id, publisher_name, decade, effort_tier);
"""

_INSERT_TARGET_SQL = """
INSERT INTO audit_impact_targets (
    snapshot_id, gcd_issue_id, gcd_series_id, publisher_id, publisher_name,
    country_code, country_name,
    series_name, issue_number, publication_date, year, decade,
    completeness_status, gcd_is_indexed, priority_mode,
    missing_categories_json, series_completeness_pct, series_total_issues,
    impact_score, effort_tier, rationale, comics_org_url
)
VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""


def _ensure_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(_SCHEMA_SQL)
    existing_cols = set(get_table_columns(conn, "audit_impact_targets"))
    if "publisher_id" not in existing_cols:
        conn.execute(
            "ALTER TABLE audit_impact_targets ADD COLUMN publisher_id INTEGER NOT NULL DEFAULT 0"
        )
    if "gcd_is_indexed" not in existing_cols:
        conn.execute(
            "ALTER TABLE audit_impact_targets ADD COLUMN gcd_is_indexed INTEGER NOT NULL DEFAULT 0"
        )
    if "priority_mode" not in existing_cols:
        conn.execute(
            "ALTER TABLE audit_impact_targets ADD COLUMN priority_mode TEXT NOT NULL DEFAULT 'precision'"
        )
    if "country_code" not in existing_cols:
        conn.execute(
            "ALTER TABLE audit_impact_targets ADD COLUMN country_code TEXT NOT NULL DEFAULT ''"
        )
    if "country_name" not in existing_cols:
        conn.execute(
            "ALTER TABLE audit_impact_targets ADD COLUMN country_name TEXT NOT NULL DEFAULT ''"
        )
    conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_audit_targets_mode_rank
            ON audit_impact_targets (snapshot_id, priority_mode, impact_score DESC, gcd_issue_id ASC)
        """
    )
    conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_audit_targets_country
            ON audit_impact_targets (snapshot_id, country_code)
        """
    )
    conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_audit_targets_publisher_id
            ON audit_impact_targets (snapshot_id, publisher_id)
        """
    )


def save_audit_snapshot(
    workbench_db_path: Path | str,
    summary_or_builder: AuditSnapshotSummary | Callable[[], AuditSnapshotSummary],
    target_row_batches: Iterable[list[tuple[object, ...]]],
    *,
    base_dir: Path | str | None = None,
) -> AuditSnapshotSummary:
    """Persist batched impact-target rows and audit snapshot summary in workbench_db_path."""
    wb_conn = open_workbench_db(workbench_db_path, base_dir=base_dir)
    try:
        with wb_conn:
            _ensure_tables(wb_conn)
            for batch in target_row_batches:
                if batch:
                    wb_conn.executemany(_INSERT_TARGET_SQL, batch)
            summary = (
                summary_or_builder()
                if callable(summary_or_builder)
                else summary_or_builder
            )
            wb_conn.execute(
                """
                INSERT INTO audit_snapshots (
                    snapshot_id, dump_filename, dump_date, analyzed_at,
                    total_publishers, total_series, total_issues, total_stories,
                    complete_issues, partial_issues, skeleton_issues,
                    overall_completeness_pct, summary_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    summary.snapshot_id,
                    summary.dump_filename,
                    summary.dump_date,
                    summary.analyzed_at.isoformat(),
                    summary.total_publishers,
                    summary.total_series,
                    summary.total_issues,
                    summary.total_stories,
                    summary.complete_issues,
                    summary.partial_issues,
                    summary.skeleton_issues,
                    summary.overall_completeness_pct,
                    summary.model_dump_json(),
                ),
            )
            _prune_targets_in_conn(wb_conn, keep_latest=1)
            return summary
    except sqlite3.Error as exc:
        raise AuditError(f"Failed to persist audit snapshot: {exc}") from exc
    finally:
        wb_conn.close()


def _prune_targets_in_conn(
    wb_conn: sqlite3.Connection,
    *,
    keep_latest: int = 1,
) -> tuple[int, list[str]]:
    """Delete audit_impact_targets rows for superseded snapshots while keeping audit_snapshots."""
    tables = list_tables(wb_conn)
    if "audit_snapshots" not in tables or "audit_impact_targets" not in tables:
        return 0, []

    if keep_latest > 0:
        kept_rows = wb_conn.execute(
            """
            SELECT snapshot_id
            FROM audit_snapshots
            ORDER BY analyzed_at DESC, rowid DESC
            LIMIT ?
            """,
            (keep_latest,),
        ).fetchall()
        kept_ids = [str(r["snapshot_id"]) for r in kept_rows]
    else:
        kept_ids = []

    if kept_ids:
        placeholders = ", ".join("?" for _ in kept_ids)
        cur = wb_conn.execute(
            f"DELETE FROM audit_impact_targets WHERE snapshot_id NOT IN ({placeholders})",
            kept_ids,
        )
    else:
        cur = wb_conn.execute("DELETE FROM audit_impact_targets")

    return max(0, int(cur.rowcount)), kept_ids


def prune_old_snapshot_targets(
    workbench_db_path: Path | str,
    keep_latest: int = 1,
    vacuum: bool = True,
    base_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Prune old audit_impact_targets rows while preserving all audit_snapshots history."""
    if keep_latest < 0:
        raise AuditError("keep_latest must be non-negative.")

    resolved = validate_safe_path(workbench_db_path, base_dir=base_dir, must_exist=False)
    if not resolved.is_file():
        return {
            "deleted_rows": 0,
            "kept_snapshot_ids": [],
            "size_before_bytes": 0,
            "size_after_bytes": 0,
        }

    size_before_bytes = resolved.stat().st_size
    wb_conn = open_workbench_db(resolved, base_dir=base_dir, create_parents=False)
    try:
        with wb_conn:
            deleted_rows, kept_ids = _prune_targets_in_conn(wb_conn, keep_latest=keep_latest)
        if vacuum:
            wb_conn.isolation_level = None
            wb_conn.execute("VACUUM")
            wb_conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
    except sqlite3.Error as exc:
        raise AuditError(f"Failed to prune snapshot targets: {exc}") from exc
    finally:
        wb_conn.close()

    size_after_bytes = resolved.stat().st_size
    return {
        "deleted_rows": deleted_rows,
        "kept_snapshot_ids": kept_ids,
        "size_before_bytes": size_before_bytes,
        "size_after_bytes": size_after_bytes,
    }


def get_latest_snapshot(
    workbench_db_path: Path | str,
    *,
    base_dir: Path | str | None = None,
) -> AuditSnapshotSummary | None:
    """Load the most recent AuditSnapshotSummary from workbench_db_path, or None if absent."""
    resolved = validate_safe_path(workbench_db_path, base_dir=base_dir, must_exist=False)
    if not resolved.is_file():
        return None

    wb_conn = open_workbench_db(resolved, base_dir=base_dir, create_parents=False)
    try:
        if "audit_snapshots" not in list_tables(wb_conn):
            return None
        row = wb_conn.execute(
            """
            SELECT summary_json
            FROM audit_snapshots
            ORDER BY analyzed_at DESC, rowid DESC
            LIMIT 1
            """
        ).fetchone()
        if row is None:
            return None
        return AuditSnapshotSummary.model_validate_json(str(row["summary_json"]))
    except sqlite3.Error as exc:
        raise AuditError(f"Failed to read latest audit snapshot: {exc}") from exc
    finally:
        wb_conn.close()


def get_snapshot_history(
    workbench_db_path: Path | str,
    *,
    base_dir: Path | str | None = None,
) -> list[AuditSnapshotHistoryPoint]:
    """Return chronological snapshot history points from workbench_db_path."""
    resolved = validate_safe_path(workbench_db_path, base_dir=base_dir, must_exist=False)
    if not resolved.is_file():
        return []

    wb_conn = open_workbench_db(resolved, base_dir=base_dir, create_parents=False)
    try:
        if "audit_snapshots" not in list_tables(wb_conn):
            return []
        rows = wb_conn.execute(
            """
            SELECT
                snapshot_id, dump_date, analyzed_at,
                total_issues, complete_issues, overall_completeness_pct
            FROM audit_snapshots
            ORDER BY analyzed_at ASC, rowid ASC
            """
        ).fetchall()
        return [
            AuditSnapshotHistoryPoint(
                snapshot_id=str(row["snapshot_id"]),
                dump_date=row["dump_date"],
                analyzed_at=row["analyzed_at"],
                total_issues=int(row["total_issues"]),
                complete_issues=int(row["complete_issues"]),
                overall_completeness_pct=float(row["overall_completeness_pct"]),
            )
            for row in rows
        ]
    except sqlite3.Error as exc:
        raise AuditError(f"Failed to read snapshot history: {exc}") from exc
    finally:
        wb_conn.close()


def query_impact_targets(
    workbench_db_path: Path | str,
    publisher: str | None = None,
    decade: str | None = None,
    category: str | None = None,
    effort: str | None = None,
    mode: str | None = None,
    country: str | None = None,
    collection_id: str | None = None,
    limit: int = 50,
    offset: int = 0,
    *,
    base_dir: Path | str | None = None,
) -> list[ImpactTarget]:
    """Query ranked impact targets from the latest persisted snapshot with optional filters."""
    if offset < 0:
        raise AuditError("offset must be non-negative.")
    if limit <= 0:
        return []
    clamped_limit = min(limit, 500)

    cat_filter: str | None = None
    if category is not None and category.strip():
        try:
            cat_filter = GapCategory(category.strip()).value
        except ValueError as exc:
            raise AuditError(f"Invalid gap category filter '{category}'.") from exc

    if effort is not None and effort.strip():
        try:
            EffortTier(effort.strip())
        except ValueError as exc:
            raise AuditError(f"Invalid effort filter '{effort}'.") from exc

    mode_filter: str | None = None
    if mode is not None and mode.strip():
        mode_norm = mode.strip().lower()
        if mode_norm not in ("all", "backlog", "precision"):
            raise AuditError(f"Invalid mode filter '{mode}'.")
        if mode_norm != "all":
            mode_filter = mode_norm

    resolved = validate_safe_path(workbench_db_path, base_dir=base_dir, must_exist=False)
    if not resolved.is_file():
        return []

    wb_conn = open_workbench_db(resolved, base_dir=base_dir, create_parents=False)
    try:
        tables = list_tables(wb_conn)
        if "audit_snapshots" not in tables or "audit_impact_targets" not in tables:
            return []

        snap_row = wb_conn.execute(
            "SELECT snapshot_id FROM audit_snapshots ORDER BY analyzed_at DESC, rowid DESC LIMIT 1"
        ).fetchone()
        if snap_row is None:
            return []
        snapshot_id = str(snap_row["snapshot_id"])

        cols = set(get_table_columns(wb_conn, "audit_impact_targets"))
        where_clauses = ["snapshot_id = ?"]
        params: list[object] = [snapshot_id]

        if publisher is not None and publisher.strip():
            pub_clean = publisher.strip()
            escaped = (
                pub_clean.lower()
                .replace("\\", "\\\\")
                .replace("%", "\\%")
                .replace("_", "\\_")
            )
            if pub_clean.isdigit() and "publisher_id" in cols:
                where_clauses.append(
                    "(publisher_id = ? OR LOWER(publisher_name) LIKE ? ESCAPE '\\')"
                )
                params.extend([int(pub_clean), f"%{escaped}%"])
            else:
                where_clauses.append("LOWER(publisher_name) LIKE ? ESCAPE '\\'")
                params.append(f"%{escaped}%")

        if decade is not None and decade.strip():
            where_clauses.append("decade = ?")
            params.append(normalize_decade_filter(decade))

        if cat_filter is not None:
            where_clauses.append("missing_categories_json LIKE ?")
            params.append(f'%"{cat_filter}"%')

        if effort is not None and effort.strip():
            where_clauses.append("LOWER(effort_tier) = LOWER(?)")
            params.append(effort.strip())

        if mode_filter is not None and "priority_mode" in cols:
            where_clauses.append("priority_mode = ?")
            params.append(mode_filter)

        if country is not None and country.strip() and "country_code" in cols and "country_name" in cols:
            c_clean = country.strip()
            where_clauses.append("(LOWER(country_code) = LOWER(?) OR LOWER(country_name) = LOWER(?))")
            params.extend([c_clean, c_clean])

        if collection_id is not None and collection_id.strip():
            cid_clean = collection_id.strip()
            if "collection_items" not in tables:
                return []
            if "collections" in tables:
                now_iso = datetime.now(timezone.utc).isoformat()
                col_row = wb_conn.execute(
                    "SELECT expires_at FROM collections WHERE collection_id = ?",
                    (cid_clean,),
                ).fetchone()
                if col_row is None:
                    return []
                exp = col_row["expires_at"]
                if exp is not None and str(exp) <= now_iso:
                    return []
            where_clauses.append(
                "gcd_issue_id IN ("
                "SELECT DISTINCT gcd_issue_id FROM collection_items "
                "WHERE collection_id = ? AND gcd_issue_id IS NOT NULL"
                ")"
            )
            params.append(cid_clean)

        params.extend([clamped_limit, offset])
        sql = f"""
            SELECT *
            FROM audit_impact_targets
            WHERE {' AND '.join(where_clauses)}
            ORDER BY impact_score DESC, gcd_issue_id ASC
            LIMIT ? OFFSET ?
        """
        rows = wb_conn.execute(sql, params).fetchall()

        return [
            ImpactTarget(
                gcd_issue_id=int(row["gcd_issue_id"]),
                gcd_series_id=int(row["gcd_series_id"]),
                publisher_name=str(row["publisher_name"]),
                country_code=str(row["country_code"] or "") if "country_code" in cols else "",
                country_name=str(row["country_name"] or "") if "country_name" in cols else "",
                series_name=str(row["series_name"]),
                issue_number=str(row["issue_number"]),
                publication_date=str(row["publication_date"] or ""),
                year=int(row["year"]) if row["year"] is not None else None,
                completeness_status=CompletenessStatus(str(row["completeness_status"])),
                gcd_is_indexed=int(row["gcd_is_indexed"]) if "gcd_is_indexed" in cols else 0,
                priority_mode=(
                    str(row["priority_mode"])  # type: ignore[arg-type]
                    if "priority_mode" in cols and row["priority_mode"] in ("backlog", "precision")
                    else "precision"
                ),
                missing_categories=[
                    GapCategory(c) for c in json.loads(str(row["missing_categories_json"]))
                ],
                series_completeness_pct=float(row["series_completeness_pct"]),
                series_total_issues=int(row["series_total_issues"]),
                impact_score=float(row["impact_score"]),
                effort_tier=EffortTier(str(row["effort_tier"])),
                rationale=str(row["rationale"]),
                comics_org_url=str(row["comics_org_url"]),
            )
            for row in rows
        ]
    except sqlite3.Error as exc:
        raise AuditError(f"Failed to query impact targets: {exc}") from exc
    finally:
        wb_conn.close()
