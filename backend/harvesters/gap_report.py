"""Global Legal-Deposit Coverage Gap Report aggregator and CSV/JSON/Markdown exporter."""

from __future__ import annotations

import csv
import io
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from backend.gcd_db.connection import list_tables, open_workbench_db, validate_safe_path
from backend.gcd_db.exceptions import GcdDbError
from backend.harvesters._common import (
    SOURCE_COUNTRY_CODES,
    HarvesterError,
    get_source_label,
    normalize_isbn_digits,
)
from shared.schemas.models import (
    GapReportPublisherRow,
    GapReportSourceSummary,
    GlobalGapReport,
    HarvesterSource,
)

_FORMULA_CHARS = ("=", "+", "-", "@")


def _safe_csv_cell(value: object) -> str:
    text = "" if value is None else str(value)
    if not text:
        return ""
    stripped = text.lstrip("\t\r\n ")
    if (stripped and stripped[0] in _FORMULA_CHARS) or text[0] in _FORMULA_CHARS:
        return "'" + text
    return text


def _load_owned_collection_isbns(
    conn: sqlite3.Connection,
    collection_id: str | None,
) -> set[str]:
    if not collection_id or "collection_items" not in list_tables(conn):
        return set()
    rows = conn.execute(
        "SELECT record_json FROM collection_items WHERE collection_id = ?",
        (collection_id,),
    ).fetchall()
    owned: set[str] = set()
    for row in rows:
        try:
            rec = json.loads(str(row["record_json"]))
        except json.JSONDecodeError:
            continue
        for field in ("isbn_raw", "barcode_raw"):
            norm = normalize_isbn_digits(str(rec.get(field) or ""))
            if norm:
                owned.add(norm)
    return owned


def generate_global_gap_report(
    workbench_db_path: Path | str,
    *,
    year: int | None = None,
    collection_id: str | None = None,
    dump_path: Path | str | None = None,
    top_publishers_limit: int = 15,
    base_dir: Path | str | None = None,
) -> GlobalGapReport:
    """Aggregate cached national legal-deposit coverage gaps across sources and publishers."""
    now = datetime.now(timezone.utc)
    gcd_loaded = False
    if dump_path is not None:
        try:
            gcd_loaded = validate_safe_path(dump_path, base_dir=base_dir, must_exist=False).is_file()
        except GcdDbError:
            gcd_loaded = False

    try:
        resolved_wb = validate_safe_path(workbench_db_path, base_dir=base_dir, must_exist=False)
    except GcdDbError as exc:
        raise HarvesterError(str(exc), code="HARVESTER_CACHE_ERROR") from exc

    if not resolved_wb.is_file():
        return GlobalGapReport(
            generated_at=now,
            year=year,
            gcd_dump_loaded=gcd_loaded,
            collection_id=collection_id,
        )

    conn = open_workbench_db(resolved_wb, base_dir=base_dir, create_parents=False)
    try:
        tables = list_tables(conn)
        if "harvested_catalog" not in tables:
            return GlobalGapReport(
                generated_at=now,
                year=year,
                gcd_dump_loaded=gcd_loaded,
                collection_id=collection_id,
            )

        owned_isbns = _load_owned_collection_isbns(conn, collection_id)
        where_yr = "WHERE year = ?" if year is not None else ""
        yr_params: tuple[object, ...] = (year,) if year is not None else ()

        group_rows = conn.execute(
            f"""
            SELECT
                source,
                year,
                COALESCE(MAX(NULLIF(country_code, '')), '') AS country_code,
                COUNT(*) AS total_cached,
                COALESCE(SUM(CASE WHEN in_gcd = 1 THEN 1 ELSE 0 END), 0) AS in_gcd_count,
                COALESCE(SUM(CASE WHEN in_gcd = 0 THEN 1 ELSE 0 END), 0) AS missing_count
            FROM harvested_catalog
            {where_yr}
            GROUP BY source, year
            ORDER BY year DESC, missing_count DESC, source ASC
            """,
            yr_params,
        ).fetchall()

        source_summaries: list[GapReportSourceSummary] = []
        unique_owned_missing_keys: set[str] = set()
        total_cached_all = 0
        total_in_gcd_all = 0
        total_missing_all = 0

        for gr in group_rows:
            src: HarvesterSource = str(gr["source"])  # type: ignore[assignment]
            yr_val = int(gr["year"])
            c_code = str(gr["country_code"] or SOURCE_COUNTRY_CODES.get(src, ""))
            t_cached = int(gr["total_cached"] or 0)
            t_in_gcd = int(gr["in_gcd_count"] or 0)
            t_missing = int(gr["missing_count"] or 0)
            m_pct = round((t_missing / t_cached) * 100.0, 1) if t_cached else 0.0

            pub_rows = conn.execute(
                """
                SELECT
                    COALESCE(NULLIF(TRIM(publisher), ''), 'Unknown Publisher') AS pub_name,
                    COUNT(*) AS total_cached,
                    COALESCE(SUM(CASE WHEN in_gcd = 1 THEN 1 ELSE 0 END), 0) AS in_gcd_count,
                    COALESCE(SUM(CASE WHEN in_gcd = 0 THEN 1 ELSE 0 END), 0) AS missing_count
                FROM harvested_catalog
                WHERE source = ? AND year = ?
                GROUP BY pub_name
                ORDER BY missing_count DESC, total_cached DESC, pub_name ASC
                LIMIT ?
                """,
                (src, yr_val, max(1, top_publishers_limit)),
            ).fetchall()

            top_pubs = []
            for pr in pub_rows:
                p_tot = int(pr["total_cached"] or 0)
                p_in = int(pr["in_gcd_count"] or 0)
                p_miss = int(pr["missing_count"] or 0)
                top_pubs.append(
                    GapReportPublisherRow(
                        publisher=str(pr["pub_name"]),
                        total_cached=p_tot,
                        in_gcd_count=p_in,
                        missing_count=p_miss,
                        missing_pct=round((p_miss / p_tot) * 100.0, 1) if p_tot else 0.0,
                    )
                )

            owned_src_count = 0
            if owned_isbns:
                miss_isbn_rows = conn.execute(
                    """
                    SELECT isbn, source_record_id
                    FROM harvested_catalog
                    WHERE source = ? AND year = ? AND in_gcd = 0 AND isbn != ''
                    """,
                    (src, yr_val),
                ).fetchall()
                seen_src_keys: set[str] = set()
                for mr in miss_isbn_rows:
                    norm = normalize_isbn_digits(str(mr["isbn"] or ""))
                    if norm and norm in owned_isbns:
                        if norm not in seen_src_keys:
                            seen_src_keys.add(norm)
                            owned_src_count += 1
                        unique_owned_missing_keys.add(norm)

            total_cached_all += t_cached
            total_in_gcd_all += t_in_gcd
            total_missing_all += t_missing

            source_summaries.append(
                GapReportSourceSummary(
                    source=src,
                    source_label=get_source_label(src),
                    country_code=c_code,
                    year=yr_val,
                    total_cached=t_cached,
                    in_gcd_count=t_in_gcd,
                    missing_count=t_missing,
                    missing_pct=m_pct,
                    owned_in_collection_count=owned_src_count,
                    top_publishers=top_pubs,
                )
            )

        overall_pct = (
            round((total_missing_all / total_cached_all) * 100.0, 1)
            if total_cached_all
            else 0.0
        )

        return GlobalGapReport(
            generated_at=now,
            year=year,
            gcd_dump_loaded=gcd_loaded,
            collection_id=collection_id,
            total_cached_records=total_cached_all,
            total_in_gcd=total_in_gcd_all,
            total_missing=total_missing_all,
            overall_missing_pct=overall_pct,
            owned_missing_overlap_count=len(unique_owned_missing_keys),
            sources=source_summaries,
        )
    except sqlite3.Error as exc:
        raise HarvesterError(f"Failed to generate global gap report: {exc}") from exc
    finally:
        conn.close()


def export_global_gap_report(
    workbench_db_path: Path | str,
    *,
    fmt: str = "csv",
    year: int | None = None,
    collection_id: str | None = None,
    dump_path: Path | str | None = None,
    base_dir: Path | str | None = None,
) -> tuple[str, str, str]:
    """Export GlobalGapReport as downloadable CSV, JSON, or gcd-tech Markdown."""
    fmt_clean = (fmt or "csv").strip().lower()
    if fmt_clean not in ("csv", "json", "markdown"):
        raise HarvesterError(
            f"Unsupported gap report export format '{fmt}'. Use 'csv', 'json', or 'markdown'.",
            code="INVALID_EXPORT_FORMAT",
        )

    report = generate_global_gap_report(
        workbench_db_path,
        year=year,
        collection_id=collection_id,
        dump_path=dump_path,
        base_dir=base_dir,
    )
    yr_suffix = f"_{year}" if year is not None else ""

    if fmt_clean == "json":
        return (
            f"gcd_global_gap_report{yr_suffix}.json",
            "application/json; charset=utf-8",
            report.model_dump_json(indent=2),
        )

    if fmt_clean == "markdown":
        lines: list[str] = [
            "# Global Legal-Deposit GCD Coverage Gap Report",
            "",
            f"- **Generated:** {report.generated_at.strftime('%Y-%m-%d %H:%M UTC')}",
            f"- **Year Scope:** {report.year if report.year is not None else 'All Cached Years'}",
            f"- **Total Cached Legal-Deposit Volumes:** {report.total_cached_records:,}",
            f"- **Already in GCD (ISBN):** {report.total_in_gcd:,}",
            f"- **Missing from GCD:** {report.total_missing:,} ({report.overall_missing_pct}%)",
        ]
        if report.collection_id:
            lines.append(
                f"- **Owned Collection Overlap (Missing in GCD):** {report.owned_missing_overlap_count:,}"
            )
        lines.extend(
            [
                "",
                "## National Library Summary",
                "",
                "| Source | Country | Year | Cached | In GCD | Missing | Missing % | Owned Overlap |",
                "| --- | :---: | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for s in report.sources:
            lines.append(
                f"| {s.source_label} | {s.country_code.upper()} | {s.year} | "
                f"{s.total_cached:,} | {s.in_gcd_count:,} | {s.missing_count:,} | "
                f"{s.missing_pct}% | {s.owned_in_collection_count:,} |"
            )

        for s in report.sources:
            if not s.top_publishers:
                continue
            lines.extend(
                [
                    "",
                    f"### Top Missing Publishers — {s.source_label} ({s.year})",
                    "",
                    "| Publisher | Total | In GCD | Missing | Missing % |",
                    "| --- | ---: | ---: | ---: | ---: |",
                ]
            )
            for p in s.top_publishers:
                lines.append(
                    f"| {p.publisher.replace('|', '/')} | {p.total_cached:,} | "
                    f"{p.in_gcd_count:,} | {p.missing_count:,} | {p.missing_pct}% |"
                )

        lines.extend(
            [
                "",
                "## Sources & Attribution",
                "",
                "- **Grand Comics Database (GCD):** CC BY-SA 4.0 — https://www.comics.org/download/",
                "- **NDL Japan (National Diet Library OpenSearch):** CC0",
                "- **DNB Germany (Deutsche Nationalbibliothek SRU, DDC 741.5):** CC0",
                "- **BnF France (Bibliothèque nationale de France SRU):** Licence Ouverte 2.0",
            ]
        )

        return (
            f"gcd_global_gap_report{yr_suffix}.md",
            "text/markdown; charset=utf-8",
            "\n".join(lines) + "\n",
        )

    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(
        [
            "source",
            "source_label",
            "country_code",
            "year",
            "publisher",
            "total_cached",
            "in_gcd_count",
            "missing_count",
            "missing_pct",
            "source_owned_in_collection_count",
        ]
    )
    for s in report.sources:
        if not s.top_publishers:
            writer.writerow(
                [
                    _safe_csv_cell(s.source),
                    _safe_csv_cell(s.source_label),
                    _safe_csv_cell(s.country_code),
                    str(s.year),
                    "(All Publishers)",
                    str(s.total_cached),
                    str(s.in_gcd_count),
                    str(s.missing_count),
                    f"{s.missing_pct:.1f}",
                    str(s.owned_in_collection_count),
                ]
            )
            continue
        for p in s.top_publishers:
            writer.writerow(
                [
                    _safe_csv_cell(s.source),
                    _safe_csv_cell(s.source_label),
                    _safe_csv_cell(s.country_code),
                    str(s.year),
                    _safe_csv_cell(p.publisher),
                    str(p.total_cached),
                    str(p.in_gcd_count),
                    str(p.missing_count),
                    f"{p.missing_pct:.1f}",
                    str(s.owned_in_collection_count),
                ]
            )

    return (
        f"gcd_global_gap_report{yr_suffix}.csv",
        "text/csv; charset=utf-8",
        buf.getvalue(),
    )
