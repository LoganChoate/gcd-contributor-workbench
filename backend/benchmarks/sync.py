"""GCD notification email parser and read-only dump reconciler for benchmarks."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from backend.benchmarks.store import _ensure_schema, _row_to_entry, create_benchmark
from backend.gcd_db.connection import open_gcd_readonly, open_workbench_db
from backend.gcd_db.drafts import resolve_gcd_issue_from_signals
from shared.schemas.models import (
    BenchmarkApprovalStatus,
    BenchmarkCreateRequest,
    DumpReconcileResult,
    GcdEmailSyncRequest,
    GcdEmailSyncResult,
)

_CHANGESET_RE = re.compile(
    r"https?://(?:www\.)?comics\.org/changeset/(\d+)[^\s]*",
    re.IGNORECASE,
)
_APPROVED_BY_RE = re.compile(
    r"(?:was\s+)?approved\s+by\s+(?:GCD\s+editor\s+)?([^.\n]+?)"
    r"(?:\s+with\s+the\s+comment|$)",
    re.IGNORECASE,
)
_SENT_BACK_BY_RE = re.compile(
    r"(?:was\s+)?(?:sent\s+back|returned)(?:\s+to\s+you)?\s+by\s+"
    r"(?:GCD\s+editor\s+)?([^.\n]+?)(?:\s+with\s+the\s+comment|$)",
    re.IGNORECASE,
)
_UNDER_REVIEW_BY_RE = re.compile(
    r"(?:under\s+review|assigned\s+to|claimed\s+by)\s+"
    r"(?:GCD\s+editor\s+)?([^.\n]+?)(?:\s+with\s+the\s+comment|$)",
    re.IGNORECASE,
)
_COMMENT_BY_RE = re.compile(
    r"comment(?:ed)?\s+by\s+(?:GCD\s+editor\s+)?([^.\n:]+?)(?:\s*:|\s+with|$)",
    re.IGNORECASE,
)
_ISSUE_DESC_RE = re.compile(
    r'"([^"\n]+?)\s*(?:\(\d{4}\s+series\))?\s*#([^\s\[\]"\n]+)'
    r'(?:\s*\[([^\]\n]+)\])?"'
)
_QUOTED_COMMENT_RE = re.compile(
    r'with\s+the\s+comment\s*:\s*\n*\s*"([^"]+)"',
    re.IGNORECASE | re.DOTALL,
)
_UNQUOTED_COMMENT_RE = re.compile(
    r"with\s+the\s+comment\s*:\s*\n*\s*(.+?)(?:\n\s*\n|$)",
    re.IGNORECASE | re.DOTALL,
)


@dataclass(frozen=True)
class ParsedGcdNotification:
    parsed_status: BenchmarkApprovalStatus | None = None
    changeset_id: int | None = None
    changeset_url: str = ""
    approver_name: str = ""
    series_name: str = ""
    number: str = ""
    variant_name: str = ""
    editor_comment: str = ""


def parse_gcd_notification_email(
    subject: str,
    body: str,
    sender: str = "",
) -> ParsedGcdNotification:
    """Parse a comics.org notification email into structured lifecycle fields."""
    _ = sender
    combined = f"{subject}\n{body}"

    changeset_id: int | None = None
    changeset_url = ""
    cs_match = _CHANGESET_RE.search(combined)
    if cs_match:
        changeset_id = int(cs_match.group(1))
        changeset_url = cs_match.group(0).rstrip(".,;)")

    parsed_status: BenchmarkApprovalStatus | None = None
    approver_name = ""

    app_match = _APPROVED_BY_RE.search(body)
    sb_match = _SENT_BACK_BY_RE.search(body)
    ur_match = _UNDER_REVIEW_BY_RE.search(body)
    cm_match = _COMMENT_BY_RE.search(body)

    lower_combined = combined.lower()
    if app_match:
        parsed_status = "approved"
        approver_name = app_match.group(1).strip()
    elif sb_match:
        parsed_status = "revision_requested"
        approver_name = sb_match.group(1).strip()
    elif ur_match:
        parsed_status = "under_review"
        approver_name = ur_match.group(1).strip()
    elif "approved" in lower_combined:
        parsed_status = "approved"
    elif "sent back" in lower_combined or "returned" in lower_combined:
        parsed_status = "revision_requested"
    elif (
        "under review" in lower_combined
        or "assigned" in lower_combined
        or "claimed" in lower_combined
    ):
        parsed_status = "under_review"
    elif "comment" in lower_combined:
        parsed_status = "under_review"
        if cm_match:
            approver_name = cm_match.group(1).strip()

    series_name = ""
    number = ""
    variant_name = ""
    issue_match = _ISSUE_DESC_RE.search(body)
    if issue_match:
        series_name = issue_match.group(1).strip()
        number = issue_match.group(2).strip()
        variant_name = (issue_match.group(3) or "").strip()

    editor_comment = ""
    q_comment = _QUOTED_COMMENT_RE.search(body)
    if q_comment:
        editor_comment = q_comment.group(1).strip()
    else:
        u_comment = _UNQUOTED_COMMENT_RE.search(body)
        if u_comment:
            editor_comment = u_comment.group(1).strip()

    return ParsedGcdNotification(
        parsed_status=parsed_status,
        changeset_id=changeset_id,
        changeset_url=changeset_url,
        approver_name=approver_name,
        series_name=series_name,
        number=number,
        variant_name=variant_name,
        editor_comment=editor_comment,
    )


def sync_gcd_email_notification(
    db_path: Path | str,
    payload: GcdEmailSyncRequest,
    *,
    gcd_dump_path: Path | str | None = None,
) -> GcdEmailSyncResult:
    """Sync a pasted comics.org notification email into benchmark_logs."""
    parsed = parse_gcd_notification_email(
        payload.subject, payload.body, payload.sender
    )
    now_iso = datetime.now(timezone.utc).isoformat()

    conn = open_workbench_db(db_path)
    try:
        _ensure_schema(conn)
        existing = None
        if parsed.changeset_id is not None:
            existing = conn.execute(
                "SELECT * FROM benchmark_logs WHERE changeset_id = ? "
                "ORDER BY created_at DESC, rowid DESC LIMIT 1",
                (parsed.changeset_id,),
            ).fetchone()
        if existing is None and parsed.series_name and parsed.number:
            existing = conn.execute(
                "SELECT * FROM benchmark_logs "
                "WHERE LOWER(TRIM(series_name)) = LOWER(?) "
                "AND LOWER(TRIM(number)) = LOWER(?) "
                "ORDER BY created_at DESC, rowid DESC LIMIT 1",
                (parsed.series_name, parsed.number),
            ).fetchone()

        if existing is not None:
            next_status = parsed.parsed_status or existing["approval_status"]
            next_cs_id = (
                parsed.changeset_id
                if parsed.changeset_id is not None
                else existing["changeset_id"]
            )
            next_cs_url = parsed.changeset_url or str(existing["changeset_url"] or "")
            next_approver = parsed.approver_name or str(
                existing["approver_name"] or ""
            )
            next_comment = parsed.editor_comment or str(
                existing["latest_editor_comment"] or ""
            )

            conn.execute(
                """
                UPDATE benchmark_logs
                SET approval_status = ?,
                    changeset_id = ?,
                    changeset_url = ?,
                    approver_name = ?,
                    latest_editor_comment = ?,
                    status_source = 'email_sync',
                    last_synced_at = ?
                WHERE benchmark_id = ?
                """,
                (
                    next_status,
                    next_cs_id,
                    next_cs_url,
                    next_approver,
                    next_comment,
                    now_iso,
                    existing["benchmark_id"],
                ),
            )
            conn.commit()
            updated = conn.execute(
                "SELECT * FROM benchmark_logs WHERE benchmark_id = ?",
                (existing["benchmark_id"],),
            ).fetchone()
            assert updated is not None
            entry = _row_to_entry(updated)
            return GcdEmailSyncResult(
                matched=True,
                created_new=False,
                parsed_status=parsed.parsed_status,
                changeset_id=parsed.changeset_id,
                changeset_url=parsed.changeset_url,
                approver_name=parsed.approver_name,
                series_name=parsed.series_name,
                number=parsed.number,
                variant_name=parsed.variant_name,
                editor_comment=parsed.editor_comment,
                entry=entry,
                message=f"Updated benchmark '{entry.series_name} #{entry.number}' to {entry.approval_status}.",
            )
    finally:
        conn.close()

    if parsed.changeset_id is None and not (
        parsed.series_name and parsed.parsed_status
    ):
        return GcdEmailSyncResult(
            matched=False,
            created_new=False,
            parsed_status=parsed.parsed_status,
            changeset_id=parsed.changeset_id,
            changeset_url=parsed.changeset_url,
            approver_name=parsed.approver_name,
            series_name=parsed.series_name,
            number=parsed.number,
            variant_name=parsed.variant_name,
            editor_comment=parsed.editor_comment,
            entry=None,
            message="Could not identify a matching benchmark or changeset from the email.",
        )

    resolved_issue_id: int | None = None
    if gcd_dump_path is not None and Path(gcd_dump_path).is_file():
        try:
            resolved_issue_id, _ = resolve_gcd_issue_from_signals(
                gcd_dump_path,
                series_name=parsed.series_name,
                number=parsed.number,
            )
        except Exception:
            resolved_issue_id = None

    created = create_benchmark(
        db_path,
        BenchmarkCreateRequest(
            gcd_issue_id=resolved_issue_id,
            changeset_id=parsed.changeset_id,
            series_name=parsed.series_name,
            number=parsed.number,
            elapsed_seconds=0.0,
            approval_status=parsed.parsed_status or "under_review",
            changeset_url=parsed.changeset_url,
            approver_name=parsed.approver_name,
            latest_editor_comment=parsed.editor_comment,
            status_source="email_sync",
        ),
    )
    # Stamp last_synced_at on the newly created email_sync row
    conn2 = open_workbench_db(db_path)
    try:
        conn2.execute(
            "UPDATE benchmark_logs SET last_synced_at = ? WHERE benchmark_id = ?",
            (now_iso, created.benchmark_id),
        )
        conn2.commit()
        refreshed = conn2.execute(
            "SELECT * FROM benchmark_logs WHERE benchmark_id = ?",
            (created.benchmark_id,),
        ).fetchone()
        if refreshed is not None:
            created = _row_to_entry(refreshed)
    finally:
        conn2.close()

    return GcdEmailSyncResult(
        matched=False,
        created_new=True,
        parsed_status=parsed.parsed_status,
        changeset_id=parsed.changeset_id,
        changeset_url=parsed.changeset_url,
        approver_name=parsed.approver_name,
        series_name=parsed.series_name,
        number=parsed.number,
        variant_name=parsed.variant_name,
        editor_comment=parsed.editor_comment,
        entry=created,
        message=f"Created new benchmark entry for '{parsed.series_name} #{parsed.number}'.",
    )


def _parse_iso_dt(raw: str | None) -> datetime | None:
    if not raw or not str(raw).strip():
        return None
    text = str(raw).strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def reconcile_benchmarks_with_dump(
    db_path: Path | str,
    dump_path: Path | str,
) -> DumpReconcileResult:
    """Promote non-approved benchmarks whose gcd_issue_id is now is_indexed == 10.

    When gcd_issue.modified is available, requires modified >= benchmark.created_at
    so Precision edits on already-indexed issues are not falsely promoted by an older dump.
    """
    wb_path = Path(db_path)
    gcd_path = Path(dump_path)
    if not wb_path.is_file() or not gcd_path.is_file():
        return DumpReconcileResult(
            message="Workbench DB or GCD SQLite dump not found."
        )

    wb_conn = open_workbench_db(wb_path)
    try:
        _ensure_schema(wb_conn)
        pending_rows = wb_conn.execute(
            """
            SELECT benchmark_id, gcd_issue_id, created_at
            FROM benchmark_logs
            WHERE gcd_issue_id IS NOT NULL
              AND approval_status != 'approved'
            """
        ).fetchall()
    finally:
        wb_conn.close()

    if not pending_rows:
        return DumpReconcileResult(
            checked_count=0,
            reconciled_approved_count=0,
            updated_benchmark_ids=[],
            message="No non-approved benchmarks with gcd_issue_id to reconcile.",
        )

    gcd_conn = open_gcd_readonly(gcd_path)
    try:
        cols = {
            str(r["name"])
            for r in gcd_conn.execute("PRAGMA table_info(gcd_issue)").fetchall()
        }
        if "is_indexed" not in cols:
            return DumpReconcileResult(
                checked_count=len(pending_rows),
                reconciled_approved_count=0,
                updated_benchmark_ids=[],
                message="gcd_issue.is_indexed column not present in dump.",
            )

        has_modified = "modified" in cols
        issue_ids = sorted({int(r["gcd_issue_id"]) for r in pending_rows})
        indexed_modified: dict[int, datetime | None] = {}
        select_cols = "id, modified" if has_modified else "id"
        for start in range(0, len(issue_ids), 500):
            chunk = issue_ids[start : start + 500]
            placeholders = ",".join("?" for _ in chunk)
            rows = gcd_conn.execute(
                f"SELECT {select_cols} FROM gcd_issue WHERE id IN ({placeholders}) AND is_indexed = 10",
                chunk,
            ).fetchall()
            for r in rows:
                mod_dt = _parse_iso_dt(r["modified"]) if has_modified else None
                indexed_modified[int(r["id"])] = mod_dt
    finally:
        gcd_conn.close()

    to_update: list[str] = []
    for r in pending_rows:
        iss_id = int(r["gcd_issue_id"])
        if iss_id not in indexed_modified:
            continue
        mod_dt = indexed_modified[iss_id]
        created_dt = _parse_iso_dt(r["created_at"])
        if mod_dt is not None and created_dt is not None and mod_dt < created_dt:
            # Older dump snapshot pre-dates this benchmark; wait for a newer dump.
            continue
        to_update.append(str(r["benchmark_id"]))

    if to_update:
        now_iso = datetime.now(timezone.utc).isoformat()
        wb_conn2 = open_workbench_db(wb_path)
        try:
            wb_conn2.executemany(
                """
                UPDATE benchmark_logs
                SET approval_status = 'approved',
                    status_source = 'dump_reconcile',
                    last_synced_at = ?
                WHERE benchmark_id = ?
                """,
                [(now_iso, bid) for bid in to_update],
            )
            wb_conn2.commit()
        finally:
            wb_conn2.close()

    return DumpReconcileResult(
        checked_count=len(pending_rows),
        reconciled_approved_count=len(to_update),
        updated_benchmark_ids=to_update,
        message=(
            f"Checked {len(pending_rows)} benchmarks; promoted {len(to_update)} to approved."
        ),
    )
