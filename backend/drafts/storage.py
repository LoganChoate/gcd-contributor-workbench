"""SQLite persistence for work-in-progress IssueDraft records in workbench.db."""

from __future__ import annotations

import re
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path

from backend.drafts.exceptions import DraftError, DraftNotFoundError
from backend.gcd_db.connection import list_tables, open_workbench_db, validate_safe_path
from backend.gcd_db.exceptions import GcdDbError
from backend.validator import validate_issue_draft
from shared.schemas.models import IssueDraft, SavedDraftSummary

_SAFE_DRAFT_ID_RE = re.compile(r"^[A-Za-z0-9._:@-]{1,128}$")

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS saved_drafts (
    draft_id TEXT PRIMARY KEY,
    gcd_issue_id INTEGER,
    gcd_series_id INTEGER,
    series_name TEXT NOT NULL DEFAULT '',
    publisher_name TEXT NOT NULL DEFAULT '',
    number TEXT NOT NULL DEFAULT '',
    publication_date TEXT NOT NULL DEFAULT '',
    sequence_count INTEGER NOT NULL DEFAULT 0,
    error_count INTEGER NOT NULL DEFAULT 0,
    warning_count INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    draft_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_saved_drafts_updated
    ON saved_drafts (updated_at DESC);
"""


def _ensure_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(_SCHEMA_SQL)


def _normalize_draft_id(raw_id: str | None, *, generate_if_missing: bool) -> str:
    if raw_id is None:
        if generate_if_missing:
            return str(uuid.uuid4())
        raise DraftError("Draft ID must not be empty.", code="INVALID_DRAFT_ID")

    cleaned = str(raw_id).strip()
    if not cleaned:
        raise DraftError("Draft ID must not be empty.", code="INVALID_DRAFT_ID")
    if len(cleaned) > 128:
        raise DraftError(
            "Draft ID must not exceed 128 characters.",
            code="INVALID_DRAFT_ID",
        )
    if (
        "/" in cleaned
        or "\\" in cleaned
        or "\x00" in cleaned
        or ".." in cleaned
        or not _SAFE_DRAFT_ID_RE.fullmatch(cleaned)
    ):
        raise DraftError(
            "Draft ID contains unsafe or unsupported characters.",
            code="INVALID_DRAFT_ID",
        )
    return cleaned


def save_draft(
    workbench_db_path: Path | str,
    draft: IssueDraft,
    *,
    draft_id: str | None = None,
    base_dir: Path | str | None = None,
) -> IssueDraft:
    """Validate and upsert an IssueDraft into workbench.db, returning the saved copy."""
    candidate_id = draft_id if draft_id is not None else draft.draft_id
    resolved_id = _normalize_draft_id(
        candidate_id, generate_if_missing=(candidate_id is None)
    )
    updated_at = datetime.now(timezone.utc)
    saved_draft = draft.model_copy(
        update={"draft_id": resolved_id, "updated_at": updated_at}
    )

    report = validate_issue_draft(saved_draft)

    try:
        wb_conn = open_workbench_db(workbench_db_path, base_dir=base_dir)
    except GcdDbError as exc:
        raise DraftError(str(exc), code="DRAFT_DB_ERROR") from exc

    try:
        with wb_conn:
            _ensure_tables(wb_conn)
            wb_conn.execute(
                """
                INSERT INTO saved_drafts (
                    draft_id,
                    gcd_issue_id,
                    gcd_series_id,
                    series_name,
                    publisher_name,
                    number,
                    publication_date,
                    sequence_count,
                    error_count,
                    warning_count,
                    updated_at,
                    draft_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(draft_id) DO UPDATE SET
                    gcd_issue_id = excluded.gcd_issue_id,
                    gcd_series_id = excluded.gcd_series_id,
                    series_name = excluded.series_name,
                    publisher_name = excluded.publisher_name,
                    number = excluded.number,
                    publication_date = excluded.publication_date,
                    sequence_count = excluded.sequence_count,
                    error_count = excluded.error_count,
                    warning_count = excluded.warning_count,
                    updated_at = excluded.updated_at,
                    draft_json = excluded.draft_json
                """,
                (
                    resolved_id,
                    saved_draft.gcd_issue_id,
                    saved_draft.gcd_series_id,
                    saved_draft.series_name,
                    saved_draft.publisher_name,
                    saved_draft.number,
                    saved_draft.publication_date,
                    len(saved_draft.sequences),
                    report.error_count,
                    report.warning_count,
                    updated_at.isoformat(),
                    saved_draft.model_dump_json(),
                ),
            )
        return saved_draft
    except sqlite3.Error as exc:
        raise DraftError(f"Failed to save draft '{resolved_id}': {exc}", code="DRAFT_DB_ERROR") from exc
    finally:
        wb_conn.close()


def _open_existing_wb_for_drafts(
    workbench_db_path: Path | str,
    *,
    base_dir: Path | str | None = None,
) -> sqlite3.Connection | None:
    try:
        resolved_wb = validate_safe_path(
            workbench_db_path, base_dir=base_dir, must_exist=False
        )
    except GcdDbError as exc:
        raise DraftError(str(exc), code="DRAFT_DB_ERROR") from exc

    if not resolved_wb.is_file():
        return None

    try:
        wb_conn = open_workbench_db(
            resolved_wb, base_dir=base_dir, create_parents=False
        )
    except GcdDbError as exc:
        raise DraftError(str(exc), code="DRAFT_DB_ERROR") from exc

    if "saved_drafts" not in list_tables(wb_conn):
        wb_conn.close()
        return None
    return wb_conn


def list_drafts(
    workbench_db_path: Path | str,
    *,
    limit: int = 50,
    offset: int = 0,
    base_dir: Path | str | None = None,
) -> list[SavedDraftSummary]:
    """List saved draft summaries ordered newest first."""
    if offset < 0:
        raise DraftError("offset must be non-negative.", code="INVALID_PAGINATION")
    if limit <= 0:
        return []
    clamped_limit = min(limit, 500)

    wb_conn = _open_existing_wb_for_drafts(workbench_db_path, base_dir=base_dir)
    if wb_conn is None:
        return []

    try:
        rows = wb_conn.execute(
            """
            SELECT
                draft_id,
                gcd_issue_id,
                gcd_series_id,
                series_name,
                publisher_name,
                number,
                publication_date,
                sequence_count,
                error_count,
                warning_count,
                updated_at
            FROM saved_drafts
            ORDER BY updated_at DESC, rowid DESC
            LIMIT ? OFFSET ?
            """,
            (clamped_limit, offset),
        ).fetchall()
        return [
            SavedDraftSummary(
                draft_id=str(r["draft_id"]),
                gcd_issue_id=int(r["gcd_issue_id"]) if r["gcd_issue_id"] is not None else None,
                gcd_series_id=int(r["gcd_series_id"]) if r["gcd_series_id"] is not None else None,
                series_name=str(r["series_name"] or ""),
                publisher_name=str(r["publisher_name"] or ""),
                number=str(r["number"] or ""),
                publication_date=str(r["publication_date"] or ""),
                sequence_count=int(r["sequence_count"] or 0),
                error_count=int(r["error_count"] or 0),
                warning_count=int(r["warning_count"] or 0),
                updated_at=datetime.fromisoformat(str(r["updated_at"])),
            )
            for r in rows
        ]
    except sqlite3.Error as exc:
        raise DraftError(f"Failed to list saved drafts: {exc}", code="DRAFT_DB_ERROR") from exc
    finally:
        wb_conn.close()


def get_draft(
    workbench_db_path: Path | str,
    draft_id: str,
    *,
    base_dir: Path | str | None = None,
) -> IssueDraft:
    """Load a persisted IssueDraft by draft_id or raise DraftNotFoundError."""
    resolved_id = _normalize_draft_id(draft_id, generate_if_missing=False)
    wb_conn = _open_existing_wb_for_drafts(workbench_db_path, base_dir=base_dir)
    if wb_conn is None:
        raise DraftNotFoundError(f"Draft '{resolved_id}' not found.")

    try:
        row = wb_conn.execute(
            "SELECT draft_json FROM saved_drafts WHERE draft_id = ?",
            (resolved_id,),
        ).fetchone()
        if row is None:
            raise DraftNotFoundError(f"Draft '{resolved_id}' not found.")
        return IssueDraft.model_validate_json(str(row["draft_json"]))
    except sqlite3.Error as exc:
        raise DraftError(f"Failed to load draft '{resolved_id}': {exc}", code="DRAFT_DB_ERROR") from exc
    finally:
        wb_conn.close()


def delete_draft(
    workbench_db_path: Path | str,
    draft_id: str,
    *,
    base_dir: Path | str | None = None,
) -> bool:
    """Delete a persisted draft by draft_id, returning True or raising DraftNotFoundError."""
    resolved_id = _normalize_draft_id(draft_id, generate_if_missing=False)
    wb_conn = _open_existing_wb_for_drafts(workbench_db_path, base_dir=base_dir)
    if wb_conn is None:
        raise DraftNotFoundError(f"Draft '{resolved_id}' not found.")

    try:
        with wb_conn:
            cur = wb_conn.execute(
                "DELETE FROM saved_drafts WHERE draft_id = ?",
                (resolved_id,),
            )
            if cur.rowcount == 0:
                raise DraftNotFoundError(f"Draft '{resolved_id}' not found.")
        return True
    except sqlite3.Error as exc:
        raise DraftError(f"Failed to delete draft '{resolved_id}': {exc}", code="DRAFT_DB_ERROR") from exc
    finally:
        wb_conn.close()
