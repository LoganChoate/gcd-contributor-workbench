"""Schema inspection via PRAGMA table_info for version-tolerant GCD dump loading."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from backend.gcd_db.connection import (
    get_table_columns,
    list_tables,
    open_gcd_readonly,
    validate_safe_path,
)
from backend.gcd_db.exceptions import SchemaCompatibilityError


@dataclass(frozen=True)
class TableSpec:
    required: bool
    required_columns: tuple[str, ...]
    optional_columns: tuple[str, ...]


EXPECTED_SCHEMA: dict[str, TableSpec] = {
    "gcd_publisher": TableSpec(
        required=True,
        required_columns=("id", "name"),
        optional_columns=("country_id", "year_began", "year_ended", "deleted"),
    ),
    "gcd_series": TableSpec(
        required=True,
        required_columns=("id", "name", "publisher_id"),
        optional_columns=(
            "sort_name",
            "year_began",
            "year_ended",
            "country_id",
            "language_id",
            "is_current",
            "issue_count",
            "deleted",
        ),
    ),
    "gcd_issue": TableSpec(
        required=True,
        required_columns=("id", "series_id", "number"),
        optional_columns=(
            "volume",
            "no_volume",
            "publication_date",
            "key_date",
            "price",
            "page_count",
            "page_count_uncertain",
            "indicia_publisher_id",
            "brand_id",
            "indicia_frequency",
            "editing",
            "no_editing",
            "barcode",
            "no_barcode",
            "isbn",
            "no_isbn",
            "on_sale_date",
            "notes",
            "is_indexed",
            "deleted",
        ),
    ),
    "gcd_story": TableSpec(
        required=True,
        required_columns=("id", "issue_id", "sequence_number"),
        optional_columns=(
            "type_id",
            "title",
            "title_inferred",
            "feature",
            "page_count",
            "page_count_uncertain",
            "script",
            "pencils",
            "inks",
            "colors",
            "letters",
            "editing",
            "no_script",
            "no_pencils",
            "no_inks",
            "no_colors",
            "no_letters",
            "no_editing",
            "genre",
            "characters",
            "job_number",
            "synopsis",
            "reprint_notes",
            "notes",
            "deleted",
        ),
    ),
    "gcd_story_type": TableSpec(
        required=True,
        required_columns=("id", "name"),
        optional_columns=(),
    ),
    "gcd_indicia_publisher": TableSpec(
        required=False,
        required_columns=("id", "name"),
        optional_columns=("parent_id", "country_id", "deleted"),
    ),
    "gcd_brand": TableSpec(
        required=False,
        required_columns=("id", "name"),
        optional_columns=("group_id", "deleted"),
    ),
    "gcd_issue_brand_emblem": TableSpec(
        required=False,
        required_columns=("id", "issue_id", "brand_id"),
        optional_columns=(),
    ),
    "gcd_creator": TableSpec(
        required=False,
        required_columns=("id", "gcd_official_name"),
        optional_columns=("sort_name", "deleted"),
    ),
    "gcd_creator_name_detail": TableSpec(
        required=False,
        required_columns=("id", "creator_id", "name"),
        optional_columns=("sort_name", "is_official_name", "deleted"),
    ),
    "gcd_story_credit": TableSpec(
        required=False,
        required_columns=("id", "story_id", "creator_id", "credit_type_id"),
        optional_columns=("is_credited", "uncertain", "deleted"),
    ),
    "gcd_credit_type": TableSpec(
        required=False,
        required_columns=("id", "name"),
        optional_columns=(),
    ),
    "stddata_country": TableSpec(
        required=False,
        required_columns=("id", "code", "name"),
        optional_columns=(),
    ),
    "stddata_language": TableSpec(
        required=False,
        required_columns=("id", "code", "name"),
        optional_columns=(),
    ),
}


def inspect_connection_schema(conn: sqlite3.Connection, dump_filename: str = "") -> dict[str, Any]:
    """Inspect an already-open read-only GCD connection via PRAGMA table_info."""
    existing_tables = list_tables(conn)
    table_reports: dict[str, dict[str, Any]] = {}
    missing_required_tables: list[str] = []
    missing_optional_tables: list[str] = []
    warnings: list[str] = []
    counts: dict[str, int] = {}

    for table_name, spec in EXPECTED_SCHEMA.items():
        if table_name not in existing_tables:
            if spec.required:
                missing_required_tables.append(table_name)
            else:
                missing_optional_tables.append(table_name)
                warnings.append(f"Optional table '{table_name}' is absent; degraded mode enabled.")
            table_reports[table_name] = {
                "present": False,
                "columns": [],
                "missing_required_columns": list(spec.required_columns),
                "missing_optional_columns": list(spec.optional_columns),
            }
            continue

        cols = get_table_columns(conn, table_name)
        col_set = set(cols)
        missing_req_cols = [c for c in spec.required_columns if c not in col_set]
        missing_opt_cols = [c for c in spec.optional_columns if c not in col_set]

        if missing_req_cols and not spec.required:
            warnings.append(
                f"Optional table '{table_name}' lacks key columns {missing_req_cols}; ignoring table."
            )
        elif missing_opt_cols:
            warnings.append(
                f"Table '{table_name}' lacks optional columns {missing_opt_cols}; using defaults."
            )

        table_reports[table_name] = {
            "present": True,
            "columns": cols,
            "missing_required_columns": missing_req_cols,
            "missing_optional_columns": missing_opt_cols,
        }

        if not missing_req_cols and table_name in (
            "gcd_publisher",
            "gcd_series",
            "gcd_issue",
            "gcd_story",
        ):
            where_clause = "WHERE deleted = 0" if "deleted" in col_set else ""
            row = conn.execute(f'SELECT COUNT(*) FROM "{table_name}" {where_clause}').fetchone()
            counts[table_name] = int(row[0]) if row else 0

    compatible = not missing_required_tables and all(
        not table_reports[name]["missing_required_columns"]
        for name, spec in EXPECTED_SCHEMA.items()
        if spec.required
    )

    return {
        "compatible": compatible,
        "dump_filename": dump_filename,
        "tables": table_reports,
        "missing_required_tables": missing_required_tables,
        "missing_optional_tables": missing_optional_tables,
        "warnings": warnings,
        "counts": counts,
    }


def get_usable_columns(report: dict[str, Any], table_name: str) -> set[str]:
    """Return set of columns for a table if present and possessing its required columns."""
    info = report.get("tables", {}).get(table_name)
    if not info or not info.get("present") or info.get("missing_required_columns"):
        return set()
    return set(info.get("columns", []))


def inspect_dump_schema(
    dump_path: Path | str,
    *,
    strict: bool = True,
    base_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Mount dump read-only and validate tables/columns via PRAGMA table_info."""
    resolved = validate_safe_path(dump_path, base_dir=base_dir, must_exist=True)
    conn = open_gcd_readonly(resolved, base_dir=base_dir)
    try:
        report = inspect_connection_schema(conn, dump_filename=resolved.name)
    finally:
        conn.close()

    if strict and not report["compatible"]:
        missing_tables = report["missing_required_tables"]
        bad_cols = {
            t: info["missing_required_columns"]
            for t, info in report["tables"].items()
            if info["present"] and info["missing_required_columns"]
        }
        raise SchemaCompatibilityError(
            f"GCD dump schema incompatible (missing_tables={missing_tables}, missing_columns={bad_cols}).",
            report=report,
        )

    return report
