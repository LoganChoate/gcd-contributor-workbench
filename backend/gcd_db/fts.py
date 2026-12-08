"""FTS5 sidecar builder and prefix/full-text search over GCD entities."""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from backend.gcd_db.connection import (
    list_tables,
    open_gcd_readonly,
    open_workbench_db,
    validate_safe_path,
)
from backend.gcd_db.exceptions import GcdDbError, SchemaCompatibilityError
from backend.gcd_db.schema import get_usable_columns, inspect_connection_schema
from shared.schemas.models import GcdSearchResult

ENTITY_TO_TABLE: dict[str, str] = {
    "publisher": "fts_publisher",
    "series": "fts_series",
    "issue": "fts_issue",
    "creator": "fts_creator",
    "indicia_publisher": "fts_indicia_publisher",
    "brand": "fts_brand",
}

_TOKEN_RE = re.compile(r"[\w]+", flags=re.UNICODE)
_BATCH_SIZE = 50_000


def _col_expr(alias: str, cols: set[str], col_name: str, default_sql: str = "''") -> str:
    if col_name in cols:
        return f"COALESCE({alias}.{col_name}, {default_sql})"
    return default_sql


def _not_deleted(alias: str, cols: set[str]) -> str:
    if "deleted" in cols:
        return f"{alias}.deleted = 0"
    return "1 = 1"


def _format_year_span(year_began: Any, year_ended: Any, is_current: Any = 0) -> str:
    began = str(year_began) if year_began not in (None, "") else "?"
    if year_ended not in (None, ""):
        ended = str(year_ended)
    elif is_current:
        ended = "present"
    else:
        ended = "?"
    if began == "?" and ended == "?":
        return ""
    return f"{began}–{ended}"


def _recreate_fts_tables(wb_conn: sqlite3.Connection) -> None:
    for table in ENTITY_TO_TABLE.values():
        wb_conn.execute(f'DROP TABLE IF EXISTS "{table}"')
        wb_conn.execute(
            f"""
            CREATE VIRTUAL TABLE "{table}" USING fts5(
                gcd_id UNINDEXED,
                label,
                subtitle,
                search_text,
                tokenize='unicode61 remove_diacritics 2'
            )
            """
        )
    wb_conn.execute(
        """
        CREATE TABLE IF NOT EXISTS fts_sidecar_meta (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            dump_filename TEXT NOT NULL,
            built_at TEXT NOT NULL,
            counts_json TEXT NOT NULL,
            warnings_json TEXT NOT NULL
        )
        """
    )


def _populate_publishers(
    gcd_conn: sqlite3.Connection,
    wb_conn: sqlite3.Connection,
    report: dict[str, Any],
) -> tuple[int, dict[int, str]]:
    pub_cols = get_usable_columns(report, "gcd_publisher")
    country_cols = get_usable_columns(report, "stddata_country")
    has_country = bool(country_cols) and "country_id" in pub_cols

    join_sql = "LEFT JOIN stddata_country c ON c.id = p.country_id" if has_country else ""
    country_name_expr = "COALESCE(c.name, '')" if has_country else "''"
    country_code_expr = "COALESCE(c.code, '')" if has_country else "''"

    sql = f"""
        SELECT
            p.id,
            p.name,
            {_col_expr("p", pub_cols, "year_began", "NULL")},
            {_col_expr("p", pub_cols, "year_ended", "NULL")},
            {country_name_expr},
            {country_code_expr}
        FROM gcd_publisher p
        {join_sql}
        WHERE {_not_deleted("p", pub_cols)}
    """
    cur = gcd_conn.cursor()
    cur.row_factory = None
    cur.execute(sql)

    pub_names: dict[int, str] = {}
    total = 0
    while True:
        batch = cur.fetchmany(_BATCH_SIZE)
        if not batch:
            break
        payload = []
        for pid, name, yb, ye, cname, ccode in batch:
            pid_int = int(pid)
            name_str = str(name)
            pub_names[pid_int] = name_str
            span = _format_year_span(yb, ye, is_current=0)
            parts = [p for p in (cname, span) if p]
            subtitle = " · ".join(parts)
            search_text = " ".join(x for x in (name_str, cname, ccode, span) if x)
            payload.append((pid_int, name_str, subtitle, search_text))
        wb_conn.executemany(
            'INSERT INTO "fts_publisher" (gcd_id, label, subtitle, search_text) VALUES (?, ?, ?, ?)',
            payload,
        )
        total += len(payload)
    return total, pub_names


def _populate_series(
    gcd_conn: sqlite3.Connection,
    wb_conn: sqlite3.Connection,
    report: dict[str, Any],
    pub_names: dict[int, str],
) -> tuple[int, dict[int, tuple[str, int]]]:
    ser_cols = get_usable_columns(report, "gcd_series")
    sql = f"""
        SELECT
            s.id,
            s.name,
            {_col_expr("s", ser_cols, "sort_name")},
            {_col_expr("s", ser_cols, "year_began", "NULL")},
            {_col_expr("s", ser_cols, "year_ended", "NULL")},
            {_col_expr("s", ser_cols, "is_current", "0")},
            s.publisher_id
        FROM gcd_series s
        WHERE {_not_deleted("s", ser_cols)}
    """
    cur = gcd_conn.cursor()
    cur.row_factory = None
    cur.execute(sql)

    series_map: dict[int, tuple[str, int]] = {}
    total = 0
    while True:
        batch = cur.fetchmany(_BATCH_SIZE)
        if not batch:
            break
        payload = []
        for sid, sname, sort_name, yb, ye, is_curr, pid in batch:
            pid_int = int(pid)
            pub_name = pub_names.get(pid_int)
            if pub_name is None:
                continue
            sid_int = int(sid)
            sname_str = str(sname)
            series_map[sid_int] = (sname_str, pid_int)
            span = _format_year_span(yb, ye, is_curr)
            subtitle = f"{pub_name} ({span})" if span else pub_name
            search_text = " ".join(x for x in (sname_str, sort_name, pub_name, span) if x)
            payload.append((sid_int, sname_str, subtitle, search_text))
        if payload:
            wb_conn.executemany(
                'INSERT INTO "fts_series" (gcd_id, label, subtitle, search_text) VALUES (?, ?, ?, ?)',
                payload,
            )
            total += len(payload)
    return total, series_map


def _populate_issues(
    gcd_conn: sqlite3.Connection,
    wb_conn: sqlite3.Connection,
    report: dict[str, Any],
    pub_names: dict[int, str],
    series_map: dict[int, tuple[str, int]],
) -> int:
    iss_cols = get_usable_columns(report, "gcd_issue")
    sql = f"""
        SELECT
            i.id,
            i.series_id,
            i.number,
            {_col_expr("i", iss_cols, "publication_date")},
            {_col_expr("i", iss_cols, "key_date")},
            {_col_expr("i", iss_cols, "barcode")},
            {_col_expr("i", iss_cols, "isbn")}
        FROM gcd_issue i
        WHERE {_not_deleted("i", iss_cols)}
    """
    cur = gcd_conn.cursor()
    cur.row_factory = None
    cur.execute(sql)

    total = 0
    while True:
        batch = cur.fetchmany(_BATCH_SIZE)
        if not batch:
            break
        payload = []
        for iid, sid, number, pub_date, key_date, barcode, isbn in batch:
            s_info = series_map.get(int(sid))
            if s_info is None:
                continue
            series_name, pid = s_info
            pub_name = pub_names.get(pid, "")
            num = str(number or "").strip()
            label = f"{series_name} #{num}" if num else series_name
            pub_date_clean = str(pub_date or "").strip()
            subtitle_parts = [pub_name, pub_date_clean or "No date"]
            if barcode:
                subtitle_parts.append(f"UPC {barcode}")
            subtitle = " · ".join(p for p in subtitle_parts if p)
            search_text = " ".join(
                x
                for x in (label, series_name, num, pub_name, pub_date, key_date, barcode, isbn)
                if x
            )
            payload.append((int(iid), label, subtitle, search_text))
        if payload:
            wb_conn.executemany(
                'INSERT INTO "fts_issue" (gcd_id, label, subtitle, search_text) VALUES (?, ?, ?, ?)',
                payload,
            )
            total += len(payload)
    return total


def _populate_creators(
    gcd_conn: sqlite3.Connection,
    wb_conn: sqlite3.Connection,
    report: dict[str, Any],
) -> int:
    creator_cols = get_usable_columns(report, "gcd_creator")
    if not creator_cols:
        return 0

    detail_cols = get_usable_columns(report, "gcd_creator_name_detail")
    aliases_by_creator: dict[int, list[str]] = {}
    if detail_cols:
        detail_sql = f"""
            SELECT creator_id, name
            FROM gcd_creator_name_detail d
            WHERE {_not_deleted("d", detail_cols)}
        """
        dcur = gcd_conn.cursor()
        dcur.row_factory = None
        dcur.execute(detail_sql)
        while True:
            dbatch = dcur.fetchmany(_BATCH_SIZE)
            if not dbatch:
                break
            for cid, alias_raw in dbatch:
                alias = str(alias_raw or "").strip()
                if alias:
                    aliases_by_creator.setdefault(int(cid), []).append(alias)

    sql = f"""
        SELECT
            c.id,
            c.gcd_official_name,
            {_col_expr("c", creator_cols, "sort_name")}
        FROM gcd_creator c
        WHERE {_not_deleted("c", creator_cols)}
    """
    cur = gcd_conn.cursor()
    cur.row_factory = None
    cur.execute(sql)

    total = 0
    while True:
        batch = cur.fetchmany(_BATCH_SIZE)
        if not batch:
            break
        payload = []
        for cid, official_raw, sort_raw in batch:
            cid_int = int(cid)
            official = str(official_raw)
            sort_name = str(sort_raw or "")
            extra_aliases = [
                a for a in dict.fromkeys(aliases_by_creator.get(cid_int, [])) if a != official
            ]
            subtitle = sort_name
            if extra_aliases:
                aka = ", ".join(extra_aliases[:3])
                subtitle = f"{sort_name} · aka {aka}" if sort_name else f"aka {aka}"
            search_text = " ".join([official, sort_name, *extra_aliases]).strip()
            payload.append((cid_int, official, subtitle, search_text))
        if payload:
            wb_conn.executemany(
                'INSERT INTO "fts_creator" (gcd_id, label, subtitle, search_text) VALUES (?, ?, ?, ?)',
                payload,
            )
            total += len(payload)
    return total


def _populate_indicia_publishers(
    gcd_conn: sqlite3.Connection,
    wb_conn: sqlite3.Connection,
    report: dict[str, Any],
    pub_names: dict[int, str],
) -> int:
    ip_cols = get_usable_columns(report, "gcd_indicia_publisher")
    if not ip_cols:
        return 0

    parent_expr = "ip.parent_id" if "parent_id" in ip_cols else "NULL"
    sql = f"""
        SELECT ip.id, ip.name, {parent_expr}
        FROM gcd_indicia_publisher ip
        WHERE {_not_deleted("ip", ip_cols)}
    """
    cur = gcd_conn.cursor()
    cur.row_factory = None
    cur.execute(sql)

    total = 0
    while True:
        batch = cur.fetchmany(_BATCH_SIZE)
        if not batch:
            break
        payload = []
        for ip_id, name, parent_id in batch:
            parent = pub_names.get(int(parent_id), "") if parent_id is not None else ""
            subtitle = f"Indicia under {parent}" if parent else "Indicia publisher"
            search_text = " ".join(x for x in (str(name), parent) if x)
            payload.append((int(ip_id), str(name), subtitle, search_text))
        if payload:
            wb_conn.executemany(
                'INSERT INTO "fts_indicia_publisher" (gcd_id, label, subtitle, search_text) VALUES (?, ?, ?, ?)',
                payload,
            )
            total += len(payload)
    return total


def _populate_brands(
    gcd_conn: sqlite3.Connection,
    wb_conn: sqlite3.Connection,
    report: dict[str, Any],
) -> int:
    brand_cols = get_usable_columns(report, "gcd_brand")
    if not brand_cols:
        return 0

    sql = f"""
        SELECT b.id, b.name
        FROM gcd_brand b
        WHERE {_not_deleted("b", brand_cols)}
    """
    cur = gcd_conn.cursor()
    cur.row_factory = None
    cur.execute(sql)

    total = 0
    while True:
        batch = cur.fetchmany(_BATCH_SIZE)
        if not batch:
            break
        payload = [
            (int(bid), str(bname), "Brand emblem", str(bname))
            for bid, bname in batch
        ]
        wb_conn.executemany(
            'INSERT INTO "fts_brand" (gcd_id, label, subtitle, search_text) VALUES (?, ?, ?, ?)',
            payload,
        )
        total += len(payload)
    return total


def build_fts_sidecar(
    dump_path: Path | str,
    workbench_db_path: Path | str,
    *,
    base_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Build FTS5 search tables in workbench_db_path without mutating dump_path."""
    resolved_dump = validate_safe_path(dump_path, base_dir=base_dir, must_exist=True)
    resolved_wb = validate_safe_path(workbench_db_path, base_dir=base_dir, must_exist=False)

    gcd_conn = open_gcd_readonly(resolved_dump, base_dir=base_dir)
    wb_conn = open_workbench_db(resolved_wb, base_dir=base_dir)
    try:
        report = inspect_connection_schema(gcd_conn, dump_filename=resolved_dump.name)
        if not report["compatible"]:
            raise SchemaCompatibilityError(
                "Cannot build FTS5 sidecar: GCD dump schema is incompatible.",
                report=report,
            )

        with wb_conn:
            _recreate_fts_tables(wb_conn)
            pub_count, pub_names = _populate_publishers(gcd_conn, wb_conn, report)
            series_count, series_map = _populate_series(gcd_conn, wb_conn, report, pub_names)
            issue_count = _populate_issues(gcd_conn, wb_conn, report, pub_names, series_map)
            del series_map
            creator_count = _populate_creators(gcd_conn, wb_conn, report)
            indicia_count = _populate_indicia_publishers(gcd_conn, wb_conn, report, pub_names)
            brand_count = _populate_brands(gcd_conn, wb_conn, report)
            counts = {
                "publisher": pub_count,
                "series": series_count,
                "issue": issue_count,
                "creator": creator_count,
                "indicia_publisher": indicia_count,
                "brand": brand_count,
            }
            built_at = datetime.now(timezone.utc).isoformat()
            wb_conn.execute(
                """
                INSERT INTO fts_sidecar_meta (id, dump_filename, built_at, counts_json, warnings_json)
                VALUES (1, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    dump_filename = excluded.dump_filename,
                    built_at = excluded.built_at,
                    counts_json = excluded.counts_json,
                    warnings_json = excluded.warnings_json
                """,
                (
                    resolved_dump.name,
                    built_at,
                    json.dumps(counts),
                    json.dumps(report["warnings"]),
                ),
            )

        return {
            "dump_filename": resolved_dump.name,
            "workbench_db_path": str(resolved_wb),
            "built_at": built_at,
            "counts": counts,
            "total_indexed": sum(counts.values()),
            "schema_warnings": report["warnings"],
        }
    finally:
        gcd_conn.close()
        wb_conn.close()


def _build_fts_match_expression(query: str) -> str:
    tokens = _TOKEN_RE.findall(query)
    if not tokens:
        return ""
    return " ".join(f'"{tok}"*' for tok in tokens)


def search_gcd(
    query: str,
    workbench_db_path: Path | str,
    entity_type: str | None = None,
    limit: int = 20,
    *,
    base_dir: Path | str | None = None,
) -> list[GcdSearchResult]:
    """Search prebuilt FTS5 sidecar tables for autocomplete and lookups."""
    if entity_type is not None and entity_type not in ENTITY_TO_TABLE:
        raise GcdDbError(f"Unsupported entity_type '{entity_type}'.")

    if limit <= 0:
        return []
    clamped_limit = min(limit, 200)

    match_expr = _build_fts_match_expression(query or "")
    if not match_expr:
        return []

    resolved_wb = validate_safe_path(workbench_db_path, base_dir=base_dir, must_exist=True)
    wb_conn = open_workbench_db(resolved_wb, base_dir=base_dir, create_parents=False)
    try:
        existing_tables = list_tables(wb_conn)
        targets = (
            [(entity_type, ENTITY_TO_TABLE[entity_type])]
            if entity_type is not None
            else list(ENTITY_TO_TABLE.items())
        )
        results: list[GcdSearchResult] = []
        for etype, table_name in targets:
            if table_name not in existing_tables:
                continue
            rows = wb_conn.execute(
                f"""
                SELECT
                    gcd_id,
                    label,
                    subtitle,
                    bm25("{table_name}", 0.0, 2.0, 1.0, 1.0) AS raw_rank
                FROM "{table_name}"
                WHERE "{table_name}" MATCH ?
                ORDER BY raw_rank ASC
                LIMIT ?
                """,
                (match_expr, clamped_limit),
            ).fetchall()
            for row in rows:
                raw_rank = float(row["raw_rank"]) if row["raw_rank"] is not None else 0.0
                score = round(max(0.01, -raw_rank), 4)
                results.append(
                    GcdSearchResult(
                        entity_type=etype,  # type: ignore[arg-type]
                        gcd_id=int(row["gcd_id"]),
                        label=str(row["label"]),
                        subtitle=str(row["subtitle"] or ""),
                        score=score,
                    )
                )

        results.sort(key=lambda item: (-item.score, item.label.lower(), item.gcd_id))
        return results[:clamped_limit]
    except sqlite3.Error as exc:
        raise GcdDbError(f"FTS5 search failed: {exc}") from exc
    finally:
        wb_conn.close()
