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
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_benchmark_logs_created
    ON benchmark_logs (created_at DESC);
"""


def _ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(_BENCHMARK_SCHEMA_SQL)


def _row_to_entry(row: sqlite3.Row) -> BenchmarkEntry:
    return BenchmarkEntry(
        benchmark_id=str(row["benchmark_id"]),
        gcd_issue_id=row["gcd_issue_id"],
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
        notes=str(row["notes"] or ""),
        created_at=datetime.fromisoformat(str(row["created_at"])),
    )


def create_benchmark(
    db_path: Path | str,
    payload: BenchmarkCreateRequest,
) -> BenchmarkEntry:
    """Persist a new indexing session benchmark entry in workbench.db."""
    benchmark_id = str(uuid.uuid4())
    created_at = datetime.now(timezone.utc)
    conn = open_workbench_db(db_path)
    try:
        _ensure_schema(conn)
        conn.execute(
            """
            INSERT INTO benchmark_logs (
                benchmark_id, gcd_issue_id, series_name, number, publisher_name,
                photo_count, provider, elapsed_seconds, validation_errors,
                validation_warnings, approval_status, changeset_url, notes, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                benchmark_id,
                payload.gcd_issue_id,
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
        approved_count = sum(1 for r in all_rows if r["approval_status"] == "approved")
        submitted_count = sum(1 for r in all_rows if r["approval_status"] == "submitted")
        revision_requested_count = sum(
            1 for r in all_rows if r["approval_status"] == "revision_requested"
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
    """Update approval_status, changeset_url, or notes for an existing benchmark entry."""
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
        changeset_url = (
            patch.changeset_url
            if patch.changeset_url is not None
            else existing["changeset_url"]
        )
        notes = patch.notes if patch.notes is not None else existing["notes"]

        conn.execute(
            """
            UPDATE benchmark_logs
            SET approval_status = ?, changeset_url = ?, notes = ?
            WHERE benchmark_id = ?
            """,
            (approval_status, changeset_url, notes, benchmark_id),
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
