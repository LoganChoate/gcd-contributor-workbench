"""SQLite-backed session benchmark logger stored in workbench.db."""

from __future__ import annotations

import sqlite3
import statistics
import uuid
from datetime import datetime, timezone
from pathlib import Path

from backend.gcd_db.connection import open_workbench_db
from shared.schemas.models import (
    BenchmarkCreateRequest,
    BenchmarkEntry,
    BenchmarkSummary,
    BenchmarkUpdateRequest,
)

_BENCHMARK_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS benchmark_logs (
    benchmark_id TEXT PRIMARY KEY,
    gcd_issue_id INTEGER,
    changeset_id INTEGER,
    series_name TEXT NOT NULL DEFAULT '',
    number TEXT NOT NULL DEFAULT '',
    publisher_name TEXT NOT NULL DEFAULT '',
    photo_count INTEGER NOT NULL DEFAULT 0,
    provider TEXT NOT NULL DEFAULT '',
    elapsed_seconds REAL NOT NULL DEFAULT 0.0,
    validation_errors INTEGER NOT NULL DEFAULT 0,
    validation_warnings INTEGER NOT NULL DEFAULT 0,
    approval_status TEXT NOT NULL DEFAULT 'draft',
    changeset_url TEXT NOT NULL DEFAULT '',
    approver_name TEXT NOT NULL DEFAULT '',
    latest_editor_comment TEXT NOT NULL DEFAULT '',
    status_source TEXT NOT NULL DEFAULT 'manual',
    last_synced_at TEXT,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_benchmark_logs_created
    ON benchmark_logs (created_at DESC);
"""

_MIGRATION_COLUMNS: tuple[tuple[str, str], ...] = (
    ("changeset_id", "INTEGER"),
    ("approver_name", "TEXT NOT NULL DEFAULT ''"),
    ("latest_editor_comment", "TEXT NOT NULL DEFAULT ''"),
    ("status_source", "TEXT NOT NULL DEFAULT 'manual'"),
    ("last_synced_at", "TEXT"),
)


def _ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(_BENCHMARK_SCHEMA_SQL)
    existing_cols = {
        str(row["name"])
        for row in conn.execute("PRAGMA table_info(benchmark_logs)").fetchall()
    }
    for col_name, col_def in _MIGRATION_COLUMNS:
        if col_name not in existing_cols:
            conn.execute(
                f"ALTER TABLE benchmark_logs ADD COLUMN {col_name} {col_def}"
            )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_benchmark_logs_changeset "
        "ON benchmark_logs (changeset_id)"
    )


def _row_to_entry(row: sqlite3.Row) -> BenchmarkEntry:
    last_synced_raw = row["last_synced_at"]
    return BenchmarkEntry(
        benchmark_id=str(row["benchmark_id"]),
        gcd_issue_id=row["gcd_issue_id"],
        changeset_id=row["changeset_id"],
        series_name=str(row["series_name"] or ""),
        number=str(row["number"] or ""),
        publisher_name=str(row["publisher_name"] or ""),
        photo_count=int(row["photo_count"] or 0),
        provider=str(row["provider"] or ""),
        elapsed_seconds=float(row["elapsed_seconds"] or 0.0),
        validation_errors=int(row["validation_errors"] or 0),
        validation_warnings=int(row["validation_warnings"] or 0),
        approval_status=row["approval_status"],
        changeset_url=str(row["changeset_url"] or ""),
        approver_name=str(row["approver_name"] or ""),
        latest_editor_comment=str(row["latest_editor_comment"] or ""),
        status_source=row["status_source"] or "manual",
        last_synced_at=(
            datetime.fromisoformat(str(last_synced_raw))
            if last_synced_raw
            else None
        ),
        notes=str(row["notes"] or ""),
        created_at=datetime.fromisoformat(str(row["created_at"])),
    )


def _find_upsert_target(
    conn: sqlite3.Connection, payload: BenchmarkCreateRequest
) -> sqlite3.Row | None:
    if payload.changeset_id is not None:
        row = conn.execute(
            "SELECT * FROM benchmark_logs WHERE changeset_id = ? "
            "ORDER BY created_at DESC, rowid DESC LIMIT 1",
            (payload.changeset_id,),
        ).fetchone()
        if row is not None:
            return row
    if payload.gcd_issue_id is not None:
        return conn.execute(
            "SELECT * FROM benchmark_logs WHERE gcd_issue_id = ? "
            "ORDER BY created_at DESC, rowid DESC LIMIT 1",
            (payload.gcd_issue_id,),
        ).fetchone()
    return None


def create_benchmark(
    db_path: Path | str,
    payload: BenchmarkCreateRequest,
) -> BenchmarkEntry:
    """Persist or upsert an indexing session benchmark entry in workbench.db."""
    conn = open_workbench_db(db_path)
    try:
        _ensure_schema(conn)
        if payload.upsert_by_issue:
            existing = _find_upsert_target(conn, payload)
            if existing is not None:
                existing_status = str(existing["approval_status"] or "draft")
                next_status = payload.approval_status
                if existing_status == "approved" and next_status in {
                    "draft",
                    "exported",
                }:
                    next_status = existing_status

                changeset_id = (
                    payload.changeset_id
                    if payload.changeset_id is not None
                    else existing["changeset_id"]
                )
                changeset_url = (
                    payload.changeset_url
                    if payload.changeset_url
                    else str(existing["changeset_url"] or "")
                )
                approver_name = (
                    payload.approver_name
                    if payload.approver_name
                    else str(existing["approver_name"] or "")
                )
                latest_editor_comment = (
                    payload.latest_editor_comment
                    if payload.latest_editor_comment
                    else str(existing["latest_editor_comment"] or "")
                )
                notes = payload.notes if payload.notes else str(existing["notes"] or "")
                elapsed = (
                    payload.elapsed_seconds
                    if payload.elapsed_seconds > 0.0
                    else float(existing["elapsed_seconds"] or 0.0)
                )
                series_name = (
                    payload.series_name
                    if payload.series_name
                    else str(existing["series_name"] or "")
                )
                number = payload.number if payload.number else str(existing["number"] or "")
                publisher_name = (
                    payload.publisher_name
                    if payload.publisher_name
                    else str(existing["publisher_name"] or "")
                )
                photo_count = max(payload.photo_count, int(existing["photo_count"] or 0))
                provider = (
                    payload.provider
                    if payload.provider
                    else str(existing["provider"] or "")
                )

                conn.execute(
                    """
                    UPDATE benchmark_logs
                    SET changeset_id = ?,
                        series_name = ?,
                        number = ?,
                        publisher_name = ?,
                        photo_count = ?,
                        provider = ?,
                        elapsed_seconds = ?,
                        validation_errors = ?,
                        validation_warnings = ?,
                        approval_status = ?,
                        changeset_url = ?,
                        approver_name = ?,
                        latest_editor_comment = ?,
                        status_source = ?,
                        notes = ?
                    WHERE benchmark_id = ?
                    """,
                    (
                        changeset_id,
                        series_name,
                        number,
                        publisher_name,
                        photo_count,
                        provider,
                        elapsed,
                        payload.validation_errors,
                        payload.validation_warnings,
                        next_status,
                        changeset_url,
                        approver_name,
                        latest_editor_comment,
                        payload.status_source,
                        notes,
                        existing["benchmark_id"],
                    ),
                )
                conn.commit()
                updated = conn.execute(
                    "SELECT * FROM benchmark_logs WHERE benchmark_id = ?",
                    (existing["benchmark_id"],),
                ).fetchone()
                assert updated is not None
                return _row_to_entry(updated)

        benchmark_id = str(uuid.uuid4())
        created_at = datetime.now(timezone.utc)
        conn.execute(
            """
            INSERT INTO benchmark_logs (
                benchmark_id, gcd_issue_id, changeset_id, series_name, number,
                publisher_name, photo_count, provider, elapsed_seconds,
                validation_errors, validation_warnings, approval_status,
                changeset_url, approver_name, latest_editor_comment,
                status_source, last_synced_at, notes, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                benchmark_id,
                payload.gcd_issue_id,
                payload.changeset_id,
                payload.series_name,
                payload.number,
                payload.publisher_name,
                payload.photo_count,
                payload.provider,
                payload.elapsed_seconds,
                payload.validation_errors,
                payload.validation_warnings,
                payload.approval_status,
                payload.changeset_url,
                payload.approver_name,
                payload.latest_editor_comment,
                payload.status_source,
                None,
                payload.notes,
                created_at.isoformat(),
            ),
        )
        conn.commit()
    finally:
        conn.close()

    return BenchmarkEntry(
        benchmark_id=benchmark_id,
        gcd_issue_id=payload.gcd_issue_id,
        changeset_id=payload.changeset_id,
        series_name=payload.series_name,
        number=payload.number,
        publisher_name=payload.publisher_name,
        photo_count=payload.photo_count,
        provider=payload.provider,
        elapsed_seconds=payload.elapsed_seconds,
        validation_errors=payload.validation_errors,
        validation_warnings=payload.validation_warnings,
        approval_status=payload.approval_status,
        changeset_url=payload.changeset_url,
        approver_name=payload.approver_name,
        latest_editor_comment=payload.latest_editor_comment,
        status_source=payload.status_source,
        last_synced_at=None,
        notes=payload.notes,
        created_at=created_at,
    )


def list_benchmarks(db_path: Path | str, limit: int = 100) -> BenchmarkSummary:
    """Return aggregate session benchmark metrics and recent entries."""
    resolved = Path(db_path)
    if not resolved.is_file():
        return BenchmarkSummary()

    conn = open_workbench_db(resolved)
    try:
        _ensure_schema(conn)
        all_rows = conn.execute(
            """
            SELECT elapsed_seconds, approval_status
            FROM benchmark_logs
            """
        ).fetchall()

        total_logged = len(all_rows)
        if total_logged == 0:
            return BenchmarkSummary()

        durations = [float(r["elapsed_seconds"] or 0.0) for r in all_rows]
        statuses = [str(r["approval_status"] or "draft") for r in all_rows]
        draft_count = sum(1 for s in statuses if s == "draft")
        exported_count = sum(1 for s in statuses if s == "exported")
        pending_review_count = sum(1 for s in statuses if s == "pending_review")
        under_review_count = sum(1 for s in statuses if s == "under_review")
        approved_count = sum(1 for s in statuses if s == "approved")
        submitted_count = sum(
            1
            for s in statuses
            if s in {"submitted", "exported", "pending_review", "under_review"}
        )
        revision_requested_count = sum(
            1 for s in statuses if s == "revision_requested"
        )

        avg_seconds = round(sum(durations) / total_logged, 2)
        median_seconds = round(float(statistics.median(durations)), 2)
        decided = approved_count + revision_requested_count
        approval_rate = (
            round((approved_count / decided) * 100.0, 2) if decided > 0 else 0.0
        )

        entry_rows = conn.execute(
            """
            SELECT *
            FROM benchmark_logs
            ORDER BY created_at DESC, rowid DESC
            LIMIT ?
            """,
            (max(1, limit),),
        ).fetchall()
        entries = [_row_to_entry(r) for r in entry_rows]
    finally:
        conn.close()

    return BenchmarkSummary(
        total_logged=total_logged,
        draft_count=draft_count,
        exported_count=exported_count,
        pending_review_count=pending_review_count,
        under_review_count=under_review_count,
        approved_count=approved_count,
        submitted_count=submitted_count,
        revision_requested_count=revision_requested_count,
        avg_seconds_per_issue=avg_seconds,
        median_seconds_per_issue=median_seconds,
        first_pass_approval_rate_pct=approval_rate,
        entries=entries,
    )


def update_benchmark(
    db_path: Path | str,
    benchmark_id: str,
    patch: BenchmarkUpdateRequest,
) -> BenchmarkEntry | None:
    """Update lifecycle fields for an existing benchmark entry."""
    resolved = Path(db_path)
    if not resolved.is_file():
        return None

    conn = open_workbench_db(resolved)
    try:
        _ensure_schema(conn)
        existing = conn.execute(
            "SELECT * FROM benchmark_logs WHERE benchmark_id = ?",
            (benchmark_id,),
        ).fetchone()
        if existing is None:
            return None

        approval_status = (
            patch.approval_status
            if patch.approval_status is not None
            else existing["approval_status"]
        )
        changeset_id = (
            patch.changeset_id
            if patch.changeset_id is not None
            else existing["changeset_id"]
        )
        changeset_url = (
            patch.changeset_url
            if patch.changeset_url is not None
            else existing["changeset_url"]
        )
        approver_name = (
            patch.approver_name
            if patch.approver_name is not None
            else existing["approver_name"]
        )
        latest_editor_comment = (
            patch.latest_editor_comment
            if patch.latest_editor_comment is not None
            else existing["latest_editor_comment"]
        )
        status_source = (
            patch.status_source
            if patch.status_source is not None
            else existing["status_source"]
        )
        last_synced_at = (
            datetime.now(timezone.utc).isoformat()
            if status_source in {"email_sync", "dump_reconcile", "gcd_api"}
            else existing["last_synced_at"]
        )
        notes = patch.notes if patch.notes is not None else existing["notes"]

        conn.execute(
            """
            UPDATE benchmark_logs
            SET approval_status = ?,
                changeset_id = ?,
                changeset_url = ?,
                approver_name = ?,
                latest_editor_comment = ?,
                status_source = ?,
                last_synced_at = ?,
                notes = ?
            WHERE benchmark_id = ?
            """,
            (
                approval_status,
                changeset_id,
                changeset_url,
                approver_name,
                latest_editor_comment,
                status_source,
                last_synced_at,
                notes,
                benchmark_id,
            ),
        )
        conn.commit()
        updated = conn.execute(
            "SELECT * FROM benchmark_logs WHERE benchmark_id = ?",
            (benchmark_id,),
        ).fetchone()
        return _row_to_entry(updated) if updated is not None else None
    finally:
        conn.close()


def delete_benchmark(db_path: Path | str, benchmark_id: str) -> bool:
    """Delete a benchmark entry by ID, returning True if a row was removed."""
    resolved = Path(db_path)
    if not resolved.is_file():
        return False

    conn = open_workbench_db(resolved)
    try:
        _ensure_schema(conn)
        cur = conn.execute(
            "DELETE FROM benchmark_logs WHERE benchmark_id = ?",
            (benchmark_id,),
        )
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()
