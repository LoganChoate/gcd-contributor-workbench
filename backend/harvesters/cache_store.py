"""Durable SQLite full-year catalog cache and polite resumable background sync jobs."""

from __future__ import annotations

import json
import math
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from backend.gcd_db.connection import list_tables, open_workbench_db, validate_safe_path
from backend.gcd_db.exceptions import GcdDbError
from backend.harvesters._common import (
    DEFAULT_HTTP_TIMEOUT_SECONDS,
    HarvesterError,
    get_source_label,
    translate_records_safe,
)
from backend.harvesters.bnf_france import harvest_bnf_france
from backend.harvesters.dnb_germany import harvest_dnb_germany
from backend.harvesters.ndl_japan import harvest_ndl_japan
from shared.schemas.models import (
    HarvestCacheEntrySummary,
    HarvestCacheOverview,
    HarvestedComicRecord,
    HarvestJobRequest,
    HarvestJobStatus,
    HarvestRunResult,
    HarvesterSource,
)

_POLITE_DELAY_SECONDS = 1.2

_CACHE_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS harvested_catalog (
    source TEXT NOT NULL,
    year INTEGER NOT NULL,
    month INTEGER,
    source_record_id TEXT NOT NULL,
    source_url TEXT NOT NULL DEFAULT '',
    country_code TEXT NOT NULL DEFAULT '',
    language_code TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL,
    title_transcription TEXT NOT NULL DEFAULT '',
    title_romaji TEXT NOT NULL DEFAULT '',
    title_english TEXT NOT NULL DEFAULT '',
    series_title TEXT NOT NULL DEFAULT '',
    volume_or_number TEXT NOT NULL DEFAULT '',
    publisher TEXT NOT NULL DEFAULT '',
    publication_date TEXT NOT NULL DEFAULT '',
    isbn TEXT NOT NULL DEFAULT '',
    page_count REAL,
    creators_json TEXT NOT NULL DEFAULT '[]',
    in_gcd INTEGER NOT NULL DEFAULT 0,
    matched_gcd_issue_id INTEGER,
    match_method TEXT NOT NULL DEFAULT 'none',
    harvested_at TEXT NOT NULL,
    PRIMARY KEY (source, year, source_record_id)
);

CREATE INDEX IF NOT EXISTS idx_harvested_catalog_source_year
    ON harvested_catalog (source, year);
CREATE INDEX IF NOT EXISTS idx_harvested_catalog_isbn
    ON harvested_catalog (isbn);
CREATE INDEX IF NOT EXISTS idx_harvested_catalog_in_gcd
    ON harvested_catalog (source, year, in_gcd);

CREATE TABLE IF NOT EXISTS harvested_jobs (
    job_id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    year INTEGER NOT NULL,
    status TEXT NOT NULL,
    current_month INTEGER,
    total_estimated INTEGER NOT NULL DEFAULT 0,
    records_fetched INTEGER NOT NULL DEFAULT 0,
    pages_fetched INTEGER NOT NULL DEFAULT 0,
    already_in_gcd_count INTEGER NOT NULL DEFAULT 0,
    missing_from_gcd_count INTEGER NOT NULL DEFAULT 0,
    progress_pct REAL NOT NULL DEFAULT 0.0,
    started_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    completed_at TEXT,
    error_message TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_harvested_jobs_updated
    ON harvested_jobs (updated_at DESC);
"""

_JOB_LOCK = threading.Lock()
_JOB_CANCEL_EVENTS: dict[str, threading.Event] = {}
_JOB_THREADS: dict[str, threading.Thread] = {}


def _ensure_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(_CACHE_SCHEMA_SQL)


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _row_to_job_status(row: sqlite3.Row) -> HarvestJobStatus:
    return HarvestJobStatus(
        job_id=str(row["job_id"]),
        source=str(row["source"]),  # type: ignore[arg-type]
        year=int(row["year"]),
        status=str(row["status"]),  # type: ignore[arg-type]
        current_month=int(row["current_month"]) if row["current_month"] is not None else None,
        total_estimated=int(row["total_estimated"] or 0),
        records_fetched=int(row["records_fetched"] or 0),
        pages_fetched=int(row["pages_fetched"] or 0),
        already_in_gcd_count=int(row["already_in_gcd_count"] or 0),
        missing_from_gcd_count=int(row["missing_from_gcd_count"] or 0),
        progress_pct=float(row["progress_pct"] or 0.0),
        started_at=datetime.fromisoformat(str(row["started_at"])),
        updated_at=datetime.fromisoformat(str(row["updated_at"])),
        completed_at=(
            datetime.fromisoformat(str(row["completed_at"]))
            if row["completed_at"]
            else None
        ),
        error_message=str(row["error_message"] or ""),
    )


def has_cached_records(
    workbench_db_path: Path | str | None,
    *,
    source: HarvesterSource,
    year: int,
    base_dir: Path | str | None = None,
) -> bool:
    """Return True if at least one cached record exists for (source, year)."""
    if workbench_db_path is None:
        return False
    try:
        resolved = validate_safe_path(workbench_db_path, base_dir=base_dir, must_exist=False)
    except GcdDbError:
        return False
    if not resolved.is_file():
        return False
    conn = open_workbench_db(resolved, base_dir=base_dir, create_parents=False)
    try:
        if "harvested_catalog" not in list_tables(conn):
            return False
        row = conn.execute(
            "SELECT 1 FROM harvested_catalog WHERE source = ? AND year = ? LIMIT 1",
            (source, year),
        ).fetchone()
        return row is not None
    finally:
        conn.close()


def upsert_harvested_records(
    workbench_db_path: Path | str,
    records: list[HarvestedComicRecord],
    *,
    source: HarvesterSource,
    year: int,
    month: int | None = None,
    harvested_at: datetime | None = None,
    base_dir: Path | str | None = None,
) -> int:
    """Upsert a batch of HarvestedComicRecord entries into harvested_catalog."""
    if not records:
        return 0
    now_iso = (harvested_at or datetime.now(timezone.utc)).isoformat()
    conn = open_workbench_db(workbench_db_path, base_dir=base_dir)
    try:
        with conn:
            _ensure_tables(conn)
            conn.executemany(
                """
                INSERT INTO harvested_catalog (
                    source, year, month, source_record_id, source_url,
                    country_code, language_code, title, title_transcription,
                    title_romaji, title_english, series_title, volume_or_number,
                    publisher, publication_date, isbn, page_count, creators_json,
                    in_gcd, matched_gcd_issue_id, match_method, harvested_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(source, year, source_record_id) DO UPDATE SET
                    month = COALESCE(excluded.month, harvested_catalog.month),
                    source_url = CASE WHEN excluded.source_url != '' THEN excluded.source_url ELSE harvested_catalog.source_url END,
                    title = excluded.title,
                    title_transcription = CASE WHEN excluded.title_transcription != '' THEN excluded.title_transcription ELSE harvested_catalog.title_transcription END,
                    title_romaji = CASE WHEN excluded.title_romaji != '' THEN excluded.title_romaji ELSE harvested_catalog.title_romaji END,
                    title_english = CASE WHEN excluded.title_english != '' THEN excluded.title_english ELSE harvested_catalog.title_english END,
                    series_title = excluded.series_title,
                    volume_or_number = excluded.volume_or_number,
                    publisher = excluded.publisher,
                    publication_date = excluded.publication_date,
                    isbn = CASE WHEN excluded.isbn != '' THEN excluded.isbn ELSE harvested_catalog.isbn END,
                    page_count = COALESCE(excluded.page_count, harvested_catalog.page_count),
                    creators_json = excluded.creators_json,
                    in_gcd = excluded.in_gcd,
                    matched_gcd_issue_id = excluded.matched_gcd_issue_id,
                    match_method = excluded.match_method,
                    harvested_at = excluded.harvested_at
                """,
                [
                    (
                        source,
                        year,
                        month,
                        r.source_record_id,
                        r.source_url,
                        r.country_code,
                        r.language_code,
                        r.title,
                        r.title_transcription,
                        r.title_romaji,
                        r.title_english,
                        r.series_title,
                        r.volume_or_number,
                        r.publisher,
                        r.publication_date,
                        r.isbn,
                        r.page_count,
                        json.dumps(r.creators, ensure_ascii=False),
                        1 if r.in_gcd else 0,
                        r.matched_gcd_issue_id,
                        r.match_method,
                        now_iso,
                    )
                    for r in records
                ],
            )
        return len(records)
    finally:
        conn.close()


def get_cache_overview(
    workbench_db_path: Path | str,
    *,
    base_dir: Path | str | None = None,
) -> HarvestCacheOverview:
    """Return cached (source, year) summaries joined with translation counts plus active/recent jobs."""
    try:
        resolved = validate_safe_path(workbench_db_path, base_dir=base_dir, must_exist=False)
    except GcdDbError as exc:
        raise HarvesterError(str(exc), code="HARVESTER_CACHE_ERROR") from exc

    if not resolved.is_file():
        return HarvestCacheOverview(entries=[], active_jobs=[])

    conn = open_workbench_db(resolved, base_dir=base_dir, create_parents=False)
    try:
        tables = list_tables(conn)
        entries: list[HarvestCacheEntrySummary] = []
        if "harvested_catalog" in tables:
            has_trans = "harvested_title_translations" in tables
            if has_trans:
                rows = conn.execute(
                    """
                    SELECT
                        c.source,
                        c.year,
                        COUNT(*) AS total_cached,
                        COALESCE(SUM(CASE WHEN c.in_gcd = 1 THEN 1 ELSE 0 END), 0) AS already_in_gcd_count,
                        COALESCE(SUM(CASE WHEN c.in_gcd = 0 THEN 1 ELSE 0 END), 0) AS missing_from_gcd_count,
                        COALESCE(
                            SUM(
                                CASE
                                    WHEN COALESCE(NULLIF(t.title_english, ''), c.title_english, '') != '' THEN 1
                                    ELSE 0
                                END
                            ),
                            0
                        ) AS translated_count,
                        MAX(c.harvested_at) AS last_harvested_at
                    FROM harvested_catalog c
                    LEFT JOIN harvested_title_translations t
                        ON t.source = c.source AND t.source_record_id = c.source_record_id
                    GROUP BY c.source, c.year
                    ORDER BY c.year DESC, c.source ASC
                    """
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT
                        c.source,
                        c.year,
                        COUNT(*) AS total_cached,
                        COALESCE(SUM(CASE WHEN c.in_gcd = 1 THEN 1 ELSE 0 END), 0) AS already_in_gcd_count,
                        COALESCE(SUM(CASE WHEN c.in_gcd = 0 THEN 1 ELSE 0 END), 0) AS missing_from_gcd_count,
                        COALESCE(SUM(CASE WHEN c.title_english != '' THEN 1 ELSE 0 END), 0) AS translated_count,
                        MAX(c.harvested_at) AS last_harvested_at
                    FROM harvested_catalog c
                    GROUP BY c.source, c.year
                    ORDER BY c.year DESC, c.source ASC
                    """
                ).fetchall()

            for r in rows:
                total_c = int(r["total_cached"] or 0)
                in_gcd_c = int(r["already_in_gcd_count"] or 0)
                miss_c = int(r["missing_from_gcd_count"] or 0)
                entries.append(
                    HarvestCacheEntrySummary(
                        source=str(r["source"]),  # type: ignore[arg-type]
                        year=int(r["year"]),
                        total_cached=total_c,
                        already_in_gcd_count=in_gcd_c,
                        missing_from_gcd_count=miss_c,
                        missing_pct=round((miss_c / total_c) * 100.0, 1) if total_c else 0.0,
                        translated_count=int(r["translated_count"] or 0),
                        last_harvested_at=(
                            datetime.fromisoformat(str(r["last_harvested_at"]))
                            if r["last_harvested_at"]
                            else None
                        ),
                    )
                )

        jobs: list[HarvestJobStatus] = []
        if "harvested_jobs" in tables:
            job_rows = conn.execute(
                "SELECT * FROM harvested_jobs ORDER BY updated_at DESC, rowid DESC LIMIT 20"
            ).fetchall()
            jobs = [_row_to_job_status(jr) for jr in job_rows]

        return HarvestCacheOverview(entries=entries, active_jobs=jobs)
    except sqlite3.Error as exc:
        raise HarvesterError(f"Failed to read harvester cache overview: {exc}") from exc
    finally:
        conn.close()


def browse_cached_harvest(
    workbench_db_path: Path | str,
    *,
    source: HarvesterSource,
    year: int = 2025,
    page: int = 1,
    limit: int = 25,
    query: str = "",
    only_missing: bool = False,
    translate_titles: bool = False,
    dump_path: Path | str | None = None,
    api_key: str = "",
    model_name: str = "gemini-3.5-flash",
    generate_fn: Callable[[str], str] | None = None,
    base_dir: Path | str | None = None,
) -> HarvestRunResult:
    """Instant offline search & pagination over cached harvested_catalog rows."""
    safe_page = max(1, page)
    safe_limit = max(1, min(100, limit))
    clean_q = (query or "").strip()
    source_label = get_source_label(source)

    def _empty_result() -> HarvestRunResult:
        return HarvestRunResult(
            source=source,
            source_label=source_label,
            query_description=f"Local Cache · {source} · {year}",
            total_available_at_source=0,
            fetched_count=0,
            already_in_gcd_count=0,
            missing_from_gcd_count=0,
            missing_pct=0.0,
            gcd_dump_loaded=bool(dump_path and Path(dump_path).is_file()),
            harvested_at=datetime.now(timezone.utc),
            page=safe_page,
            page_size=safe_limit,
            total_pages=1,
            has_next_page=False,
            has_prev_page=safe_page > 1,
            query=clean_q,
            from_cache=True,
            warnings=["No cached records found for this source and year yet."],
            records=[],
        )

    try:
        resolved = validate_safe_path(workbench_db_path, base_dir=base_dir, must_exist=False)
    except GcdDbError as exc:
        raise HarvesterError(str(exc), code="HARVESTER_CACHE_ERROR") from exc

    if not resolved.is_file():
        return _empty_result()

    conn = open_workbench_db(resolved, base_dir=base_dir, create_parents=False)
    try:
        tables = list_tables(conn)
        if "harvested_catalog" not in tables:
            return _empty_result()

        has_trans = "harvested_title_translations" in tables
        trans_join = (
            "LEFT JOIN harvested_title_translations t "
            "ON t.source = c.source AND t.source_record_id = c.source_record_id"
            if has_trans
            else ""
        )

        where_base = ["c.source = ?", "c.year = ?"]
        params_base: list[Any] = [source, year]

        if clean_q:
            esc = _escape_like(clean_q.lower())
            pat = f"%{esc}%"
            trans_cond = (
                " OR LOWER(COALESCE(t.title_english, '')) LIKE ? ESCAPE '\\'"
                " OR LOWER(COALESCE(t.title_romaji, '')) LIKE ? ESCAPE '\\'"
                if has_trans
                else ""
            )
            where_base.append(
                "("
                "LOWER(c.title) LIKE ? ESCAPE '\\' "
                "OR LOWER(c.title_transcription) LIKE ? ESCAPE '\\' "
                "OR LOWER(c.title_romaji) LIKE ? ESCAPE '\\' "
                "OR LOWER(c.title_english) LIKE ? ESCAPE '\\' "
                "OR LOWER(c.series_title) LIKE ? ESCAPE '\\' "
                "OR LOWER(c.publisher) LIKE ? ESCAPE '\\' "
                "OR LOWER(c.creators_json) LIKE ? ESCAPE '\\' "
                "OR c.isbn LIKE ? ESCAPE '\\'"
                f"{trans_cond}"
                ")"
            )
            params_base.extend([pat] * (10 if has_trans else 8))

        base_sql_where = " AND ".join(where_base)
        counts_row = conn.execute(
            f"""
            SELECT
                COUNT(*) AS total_cnt,
                COALESCE(SUM(CASE WHEN c.in_gcd = 1 THEN 1 ELSE 0 END), 0) AS in_gcd_cnt,
                COALESCE(SUM(CASE WHEN c.in_gcd = 0 THEN 1 ELSE 0 END), 0) AS missing_cnt
            FROM harvested_catalog c
            {trans_join}
            WHERE {base_sql_where}
            """,
            params_base,
        ).fetchone()

        total_matching_q = int(counts_row["total_cnt"] or 0)
        already_in_gcd = int(counts_row["in_gcd_cnt"] or 0)
        missing_from_gcd = int(counts_row["missing_cnt"] or 0)
        missing_pct = round((missing_from_gcd / total_matching_q) * 100.0, 1) if total_matching_q else 0.0

        where_page = list(where_base)
        if only_missing:
            where_page.append("c.in_gcd = 0")
        page_sql_where = " AND ".join(where_page)

        filtered_total = missing_from_gcd if only_missing else total_matching_q
        total_pages = max(1, math.ceil(filtered_total / safe_limit)) if filtered_total > 0 else 1
        offset = (safe_page - 1) * safe_limit

        trans_select = (
            "COALESCE(NULLIF(t.title_romaji, ''), c.title_romaji) AS eff_romaji, "
            "COALESCE(NULLIF(t.title_english, ''), c.title_english) AS eff_english, "
            "COALESCE(t.provider, '') AS trans_provider"
            if has_trans
            else "c.title_romaji AS eff_romaji, c.title_english AS eff_english, '' AS trans_provider"
        )

        rows = conn.execute(
            f"""
            SELECT
                c.*,
                {trans_select}
            FROM harvested_catalog c
            {trans_join}
            WHERE {page_sql_where}
            ORDER BY COALESCE(c.month, 0) ASC, c.rowid ASC
            LIMIT ? OFFSET ?
            """,
            [*params_base, safe_limit, offset],
        ).fetchall()

        records: list[HarvestedComicRecord] = []
        for r in rows:
            eff_romaji = str(r["eff_romaji"] or "")
            eff_english = str(r["eff_english"] or "")
            if eff_english:
                tsrc = "cache"
            elif eff_romaji:
                tsrc = "romaji_only"
            else:
                tsrc = "none"

            creators_raw = json.loads(str(r["creators_json"] or "[]"))
            records.append(
                HarvestedComicRecord(
                    source=str(r["source"]),  # type: ignore[arg-type]
                    source_record_id=str(r["source_record_id"]),
                    source_url=str(r["source_url"] or ""),
                    country_code=str(r["country_code"] or ""),
                    language_code=str(r["language_code"] or ""),
                    title=str(r["title"] or ""),
                    title_transcription=str(r["title_transcription"] or ""),
                    title_romaji=eff_romaji,
                    title_english=eff_english,
                    translation_source=tsrc,  # type: ignore[arg-type]
                    series_title=str(r["series_title"] or ""),
                    volume_or_number=str(r["volume_or_number"] or ""),
                    publisher=str(r["publisher"] or ""),
                    publication_date=str(r["publication_date"] or ""),
                    isbn=str(r["isbn"] or ""),
                    page_count=float(r["page_count"]) if r["page_count"] is not None else None,
                    creators=[str(c) for c in creators_raw],
                    in_gcd=bool(r["in_gcd"]),
                    matched_gcd_issue_id=(
                        int(r["matched_gcd_issue_id"])
                        if r["matched_gcd_issue_id"] is not None
                        else None
                    ),
                    match_method=str(r["match_method"] or "none"),  # type: ignore[arg-type]
                )
            )
    finally:
        conn.close()

    # Always run $0 Romaji & optional AI English translation cleanly outside DB lock
    translated_records, trans_count, trans_provider = translate_records_safe(
        records,
        workbench_db_path=resolved,
        api_key=api_key,
        model_name=model_name,
        enable_ai=translate_titles,
        generate_fn=generate_fn,
    )

    q_desc = f"Local Cache · {source} · {year} · page={safe_page}/{total_pages}"
    if clean_q:
        q_desc += f" · q='{clean_q}'"

    return HarvestRunResult(
        source=source,
        source_label=source_label,
        query_description=q_desc,
        total_available_at_source=total_matching_q,
        fetched_count=len(translated_records),
        already_in_gcd_count=already_in_gcd,
        missing_from_gcd_count=missing_from_gcd,
        missing_pct=missing_pct,
        gcd_dump_loaded=bool(dump_path and Path(dump_path).is_file()),
        harvested_at=datetime.now(timezone.utc),
        page=safe_page,
        page_size=safe_limit,
        total_pages=total_pages,
        has_next_page=safe_page < total_pages,
        has_prev_page=safe_page > 1,
        query=clean_q,
        from_cache=True,
        translations_applied=trans_count,
        translation_provider=trans_provider,
        warnings=[],
        records=translated_records,
    )


def get_harvest_job(
    workbench_db_path: Path | str,
    job_id: str,
    *,
    base_dir: Path | str | None = None,
) -> HarvestJobStatus | None:
    """Fetch a durable background harvest job status by job_id."""
    try:
        resolved = validate_safe_path(workbench_db_path, base_dir=base_dir, must_exist=False)
    except GcdDbError as exc:
        raise HarvesterError(str(exc), code="HARVESTER_CACHE_ERROR") from exc
    if not resolved.is_file():
        return None
    conn = open_workbench_db(resolved, base_dir=base_dir, create_parents=False)
    try:
        if "harvested_jobs" not in list_tables(conn):
            return None
        row = conn.execute(
            "SELECT * FROM harvested_jobs WHERE job_id = ?",
            (job_id,),
        ).fetchone()
        return _row_to_job_status(row) if row is not None else None
    finally:
        conn.close()


def cancel_harvest_job(
    workbench_db_path: Path | str,
    job_id: str,
    *,
    base_dir: Path | str | None = None,
) -> HarvestJobStatus | None:
    """Request cancellation of a running/queued harvest job and persist status."""
    with _JOB_LOCK:
        ev = _JOB_CANCEL_EVENTS.get(job_id)
        if ev is not None:
            ev.set()

    try:
        resolved = validate_safe_path(workbench_db_path, base_dir=base_dir, must_exist=False)
    except GcdDbError as exc:
        raise HarvesterError(str(exc), code="HARVESTER_CACHE_ERROR") from exc
    if not resolved.is_file():
        return None

    conn = open_workbench_db(resolved, base_dir=base_dir, create_parents=False)
    try:
        if "harvested_jobs" not in list_tables(conn):
            return None
        now_iso = datetime.now(timezone.utc).isoformat()
        with conn:
            row = conn.execute(
                "SELECT * FROM harvested_jobs WHERE job_id = ?",
                (job_id,),
            ).fetchone()
            if row is None:
                return None
            cur_status = str(row["status"])
            if cur_status in ("queued", "running"):
                conn.execute(
                    """
                    UPDATE harvested_jobs
                    SET status = 'cancelled', updated_at = ?, completed_at = ?
                    WHERE job_id = ?
                    """,
                    (now_iso, now_iso, job_id),
                )
            updated = conn.execute(
                "SELECT * FROM harvested_jobs WHERE job_id = ?",
                (job_id,),
            ).fetchone()
            return _row_to_job_status(updated) if updated is not None else None
    finally:
        conn.close()


def _update_job_row(
    wb_path: Path,
    job_id: str,
    *,
    base_dir: Path | str | None = None,
    **fields: Any,
) -> None:
    if not fields:
        return
    fields["updated_at"] = datetime.now(timezone.utc).isoformat()
    cols = ", ".join(f"{k} = ?" for k in fields)
    vals = list(fields.values()) + [job_id]
    conn = open_workbench_db(wb_path, base_dir=base_dir)
    try:
        with conn:
            conn.execute(f"UPDATE harvested_jobs SET {cols} WHERE job_id = ?", vals)
    finally:
        conn.close()


def _catalog_counts_for_year(
    wb_path: Path,
    source: HarvesterSource,
    year: int,
    *,
    base_dir: Path | str | None = None,
) -> tuple[int, int, int]:
    conn = open_workbench_db(wb_path, base_dir=base_dir, create_parents=False)
    try:
        row = conn.execute(
            """
            SELECT
                COUNT(*) AS total_cnt,
                COALESCE(SUM(CASE WHEN in_gcd = 1 THEN 1 ELSE 0 END), 0) AS in_gcd_cnt,
                COALESCE(SUM(CASE WHEN in_gcd = 0 THEN 1 ELSE 0 END), 0) AS missing_cnt
            FROM harvested_catalog
            WHERE source = ? AND year = ?
            """,
            (source, year),
        ).fetchone()
        return (
            int(row["total_cnt"] or 0),
            int(row["in_gcd_cnt"] or 0),
            int(row["missing_cnt"] or 0),
        )
    finally:
        conn.close()


def _is_job_cancelled(
    wb_path: Path,
    job_id: str,
    cancel_event: threading.Event,
    *,
    base_dir: Path | str | None = None,
) -> bool:
    if cancel_event.is_set():
        return True
    job = get_harvest_job(wb_path, job_id, base_dir=base_dir)
    return job is not None and job.status == "cancelled"


def _polite_wait(
    sleep_fn: Callable[[float], None] | None,
    cancel_event: threading.Event,
) -> None:
    if sleep_fn is not None:
        sleep_fn(_POLITE_DELAY_SECONDS)
    else:
        cancel_event.wait(_POLITE_DELAY_SECONDS)


def _fetch_page_with_retry(
    fetch_fn: Callable[[], tuple[int, list[HarvestedComicRecord], str]],
    sleep_fn: Callable[[float], None] | None,
    cancel_event: threading.Event,
) -> tuple[int, list[HarvestedComicRecord], str]:
    last_exc: Exception | None = None
    for attempt in (0, 1):
        try:
            return fetch_fn()
        except HarvesterError as exc:
            last_exc = exc
            if attempt == 0 and not cancel_event.is_set():
                _polite_wait(sleep_fn, cancel_event)
    assert last_exc is not None
    raise last_exc


def _run_harvest_job_worker(
    job_id: str,
    request: HarvestJobRequest,
    wb_path: Path,
    dump_path: Path | str | None,
    cancel_event: threading.Event,
    *,
    sleep_fn: Callable[[float], None] | None = None,
    urlopen_fn: Callable[..., object] | None = None,
    base_dir: Path | str | None = None,
) -> None:
    from backend.harvesters.matcher import cross_match_harvested_with_gcd

    try:
        _update_job_row(wb_path, job_id, base_dir=base_dir, status="running")

        months: list[int | None] = (
            list(range(1, 13)) if request.source == "ndl_japan" else [None]
        )
        pages_fetched = 0
        consecutive_failures = 0
        month_estimates: dict[int, int] = {}
        total_estimated = 0
        errors_seen: list[str] = []
        session_fetched = 0

        for m_idx, month_val in enumerate(months, start=1):
            if _is_job_cancelled(wb_path, job_id, cancel_event, base_dir=base_dir):
                now_iso = datetime.now(timezone.utc).isoformat()
                _update_job_row(
                    wb_path, job_id, base_dir=base_dir, status="cancelled", completed_at=now_iso
                )
                return

            if request.max_records is not None and session_fetched >= request.max_records:
                break

            _update_job_row(wb_path, job_id, base_dir=base_dir, current_month=month_val)

            page = 1
            while True:
                if _is_job_cancelled(wb_path, job_id, cancel_event, base_dir=base_dir):
                    now_iso = datetime.now(timezone.utc).isoformat()
                    _update_job_row(
                        wb_path, job_id, base_dir=base_dir, status="cancelled", completed_at=now_iso
                    )
                    return

                if pages_fetched > 0:
                    _polite_wait(sleep_fn, cancel_event)
                    if _is_job_cancelled(wb_path, job_id, cancel_event, base_dir=base_dir):
                        now_iso = datetime.now(timezone.utc).isoformat()
                        _update_job_row(
                            wb_path,
                            job_id,
                            base_dir=base_dir,
                            status="cancelled",
                            completed_at=now_iso,
                        )
                        return

                try:
                    eff_sleep = sleep_fn if sleep_fn is not None else cancel_event.wait
                    if request.source == "ndl_japan":
                        src_total, raw_records, _ = _fetch_page_with_retry(
                            lambda m=month_val, p=page: harvest_ndl_japan(
                                year=request.year,
                                month=m,
                                limit=request.page_size,
                                page=p,
                                timeout=DEFAULT_HTTP_TIMEOUT_SECONDS,
                                urlopen_fn=urlopen_fn,
                                sleep_fn=eff_sleep,
                            ),
                            sleep_fn,
                            cancel_event,
                        )
                        if month_val is not None and src_total > 0:
                            month_estimates[month_val] = src_total
                            total_estimated = sum(month_estimates.values())
                    elif request.source == "bnf_france":
                        src_total, raw_records, _ = _fetch_page_with_retry(
                            lambda p=page: harvest_bnf_france(
                                year=request.year,
                                limit=request.page_size,
                                page=p,
                                timeout=DEFAULT_HTTP_TIMEOUT_SECONDS,
                                urlopen_fn=urlopen_fn,
                                sleep_fn=eff_sleep,
                            ),
                            sleep_fn,
                            cancel_event,
                        )
                        total_estimated = max(total_estimated, src_total)
                    elif request.source == "dnb_germany":
                        src_total, raw_records, _ = _fetch_page_with_retry(
                            lambda p=page: harvest_dnb_germany(
                                year=request.year,
                                limit=request.page_size,
                                page=p,
                                timeout=DEFAULT_HTTP_TIMEOUT_SECONDS,
                                urlopen_fn=urlopen_fn,
                                sleep_fn=eff_sleep,
                            ),
                            sleep_fn,
                            cancel_event,
                        )
                        total_estimated = max(total_estimated, src_total)
                    else:
                        raise HarvesterError(
                            f"Unsupported harvester source '{request.source}'."
                        )
                    consecutive_failures = 0
                except HarvesterError as exc:
                    consecutive_failures += 1
                    errors_seen.append(str(exc))
                    if consecutive_failures >= 3:
                        now_iso = datetime.now(timezone.utc).isoformat()
                        _update_job_row(
                            wb_path,
                            job_id,
                            base_dir=base_dir,
                            status="failed",
                            completed_at=now_iso,
                            error_message="; ".join(errors_seen[-3:]),
                        )
                        return
                    break

                if not raw_records:
                    break

                if request.max_records is not None:
                    remaining = max(0, request.max_records - session_fetched)
                    if remaining == 0:
                        break
                    raw_records = raw_records[:remaining]

                matched, _ = cross_match_harvested_with_gcd(
                    raw_records, dump_path, base_dir=base_dir
                )
                matched, _, _ = translate_records_safe(
                    matched,
                    workbench_db_path=wb_path,
                    enable_ai=False,
                )
                upsert_harvested_records(
                    wb_path,
                    matched,
                    source=request.source,
                    year=request.year,
                    month=month_val,
                    base_dir=base_dir,
                )

                pages_fetched += 1
                session_fetched += len(matched)
                cat_total, in_gcd_c, missing_c = _catalog_counts_for_year(
                    wb_path, request.source, request.year, base_dir=base_dir
                )

                if request.max_records is not None:
                    pct = min(99.0, round((session_fetched / request.max_records) * 100.0, 1))
                elif request.source == "ndl_japan":
                    month_frac = ((m_idx - 1) + min(1.0, (page * request.page_size) / max(1, src_total))) / 12.0
                    pct = min(99.0, round(month_frac * 100.0, 1))
                else:
                    pct = (
                        min(99.0, round((session_fetched / max(1, total_estimated)) * 100.0, 1))
                        if total_estimated > 0
                        else 50.0
                    )

                _update_job_row(
                    wb_path,
                    job_id,
                    base_dir=base_dir,
                    total_estimated=max(total_estimated, cat_total),
                    records_fetched=cat_total,
                    pages_fetched=pages_fetched,
                    already_in_gcd_count=in_gcd_c,
                    missing_from_gcd_count=missing_c,
                    progress_pct=pct,
                )

                if request.max_records is not None and session_fetched >= request.max_records:
                    break
                if len(raw_records) < request.page_size:
                    break
                if page * request.page_size >= src_total:
                    break
                page += 1

        if _is_job_cancelled(wb_path, job_id, cancel_event, base_dir=base_dir):
            now_iso = datetime.now(timezone.utc).isoformat()
            _update_job_row(
                wb_path, job_id, base_dir=base_dir, status="cancelled", completed_at=now_iso
            )
            return

        cat_total, in_gcd_c, missing_c = _catalog_counts_for_year(
            wb_path, request.source, request.year, base_dir=base_dir
        )
        now_iso = datetime.now(timezone.utc).isoformat()
        _update_job_row(
            wb_path,
            job_id,
            base_dir=base_dir,
            status="completed",
            current_month=None,
            total_estimated=max(total_estimated, cat_total),
            records_fetched=cat_total,
            pages_fetched=pages_fetched,
            already_in_gcd_count=in_gcd_c,
            missing_from_gcd_count=missing_c,
            progress_pct=100.0,
            completed_at=now_iso,
            error_message="; ".join(errors_seen[-2:]) if errors_seen else "",
        )
    except Exception as exc:
        now_iso = datetime.now(timezone.utc).isoformat()
        _update_job_row(
            wb_path,
            job_id,
            base_dir=base_dir,
            status="failed",
            completed_at=now_iso,
            error_message=str(exc),
        )
    finally:
        with _JOB_LOCK:
            _JOB_THREADS.pop(job_id, None)
            _JOB_CANCEL_EVENTS.pop(job_id, None)


def start_harvest_job(
    request: HarvestJobRequest,
    *,
    workbench_db_path: Path | str,
    dump_path: Path | str | None = None,
    sleep_fn: Callable[[float], None] | None = None,
    urlopen_fn: Callable[..., object] | None = None,
    base_dir: Path | str | None = None,
) -> HarvestJobStatus:
    """Start (or reuse active) resumable background full-year cache sync job."""
    try:
        resolved_wb = validate_safe_path(workbench_db_path, base_dir=base_dir, must_exist=False)
    except GcdDbError as exc:
        raise HarvesterError(str(exc), code="HARVESTER_CACHE_ERROR") from exc

    conn = open_workbench_db(resolved_wb, base_dir=base_dir)
    try:
        with conn:
            _ensure_tables(conn)
            existing = conn.execute(
                """
                SELECT * FROM harvested_jobs
                WHERE source = ? AND year = ? AND status IN ('queued', 'running')
                ORDER BY started_at DESC, rowid DESC
                LIMIT 1
                """,
                (request.source, request.year),
            ).fetchone()
            if existing is not None:
                existing_id = str(existing["job_id"])
                with _JOB_LOCK:
                    t = _JOB_THREADS.get(existing_id)
                    if t is not None and t.is_alive():
                        return _row_to_job_status(existing)
                # Mark orphaned job from a dead process/restart as failed before queuing fresh job
                now_iso = datetime.now(timezone.utc).isoformat()
                conn.execute(
                    """
                    UPDATE harvested_jobs
                    SET status = 'failed', updated_at = ?, completed_at = ?,
                        error_message = 'Interrupted by server restart'
                    WHERE job_id = ?
                    """,
                    (now_iso, now_iso, existing_id),
                )

            job_id = f"harvest-{uuid.uuid4().hex[:12]}"
            now_iso = datetime.now(timezone.utc).isoformat()
            conn.execute(
                """
                INSERT INTO harvested_jobs (
                    job_id, source, year, status, current_month,
                    total_estimated, records_fetched, pages_fetched,
                    already_in_gcd_count, missing_from_gcd_count,
                    progress_pct, started_at, updated_at, completed_at, error_message
                )
                VALUES (?, ?, ?, 'queued', ?, 0, 0, 0, 0, 0, 0.0, ?, ?, NULL, '')
                """,
                (
                    job_id,
                    request.source,
                    request.year,
                    1 if request.source == "ndl_japan" else None,
                    now_iso,
                    now_iso,
                ),
            )
            created_row = conn.execute(
                "SELECT * FROM harvested_jobs WHERE job_id = ?",
                (job_id,),
            ).fetchone()
            assert created_row is not None
            initial_status = _row_to_job_status(created_row)
    finally:
        conn.close()

    cancel_event = threading.Event()
    worker = threading.Thread(
        target=_run_harvest_job_worker,
        args=(job_id, request, resolved_wb, dump_path, cancel_event),
        kwargs={
            "sleep_fn": sleep_fn,
            "urlopen_fn": urlopen_fn,
            "base_dir": base_dir,
        },
        name=f"harvest-{job_id}",
        daemon=True,
    )
    with _JOB_LOCK:
        _JOB_CANCEL_EVENTS[job_id] = cancel_event
        _JOB_THREADS[job_id] = worker
    worker.start()
    return initial_status
