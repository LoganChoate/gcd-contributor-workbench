"""Forum and community verification request generator for incomplete GCD issues."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from backend.auditor.exceptions import AuditError
from backend.auditor.rules import evaluate_issue_completeness
from backend.gcd_db.connection import (
    expand_credit_type_roles,
    open_gcd_readonly,
    validate_safe_path,
)
from backend.gcd_db.exceptions import DumpNotFoundError, SchemaCompatibilityError
from backend.gcd_db.schema import get_usable_columns, inspect_connection_schema
from shared.schemas.models import ForumVerificationRequest


def _col_or(
    alias: str,
    cols: set[str],
    name: str,
    default_sql: str,
    alias_as: str | None = None,
) -> str:
    out_name = alias_as or name
    if name in cols:
        return f"{alias}.{name} AS {out_name}"
    return f"{default_sql} AS {out_name}"


def _not_deleted(alias: str, cols: set[str]) -> str:
    if "deleted" in cols:
        return f"{alias}.deleted = 0"
    return "1 = 1"


def generate_forum_verification_request(
    dump_path: Path | str,
    gcd_issue_id: int,
    workbench_db_path: Path | str | None = None,
    *,
    base_dir: Path | str | None = None,
) -> ForumVerificationRequest:
    """Generate copyable Markdown & plain-text verification posts for a GCD issue."""
    resolved_dump = validate_safe_path(dump_path, base_dir=base_dir, must_exist=True)
    if workbench_db_path is not None:
        validate_safe_path(workbench_db_path, base_dir=base_dir, must_exist=False)

    conn = open_gcd_readonly(resolved_dump, base_dir=base_dir)
    try:
        report = inspect_connection_schema(conn, dump_filename=resolved_dump.name)
        if not report["compatible"]:
            raise SchemaCompatibilityError(
                "GCD dump schema is incompatible for verification request generation.",
                report=report,
            )

        iss_cols = get_usable_columns(report, "gcd_issue")
        ser_cols = get_usable_columns(report, "gcd_series")
        pub_cols = get_usable_columns(report, "gcd_publisher")
        story_cols = get_usable_columns(report, "gcd_story")
        sc_cols = get_usable_columns(report, "gcd_story_credit")
        ct_cols = get_usable_columns(report, "gcd_credit_type")

        issue_sql = f"""
            SELECT
                i.id,
                i.series_id,
                i.number,
                {_col_or("i", iss_cols, "publication_date", "''")},
                {_col_or("i", iss_cols, "key_date", "''")},
                {_col_or("i", iss_cols, "price", "''")},
                {_col_or("i", iss_cols, "page_count", "NULL")},
                {_col_or("i", iss_cols, "page_count_uncertain", "0")},
                {_col_or("i", iss_cols, "indicia_publisher_id", "NULL")},
                {_col_or("i", iss_cols, "barcode", "''")},
                {_col_or("i", iss_cols, "no_barcode", "0")},
                {_col_or("i", iss_cols, "isbn", "''")},
                {_col_or("i", iss_cols, "no_isbn", "0")},
                {_col_or("i", iss_cols, "is_indexed", "NULL")},
                s.name AS series_name,
                {_col_or("s", ser_cols, "year_began", "NULL", "series_year_began")},
                p.name AS publisher_name
            FROM gcd_issue i
            JOIN gcd_series s ON s.id = i.series_id
            JOIN gcd_publisher p ON p.id = s.publisher_id
            WHERE i.id = ?
              AND {_not_deleted("i", iss_cols)}
              AND {_not_deleted("s", ser_cols)}
              AND {_not_deleted("p", pub_cols)}
        """
        issue_row = conn.execute(issue_sql, (gcd_issue_id,)).fetchone()
        if issue_row is None:
            raise DumpNotFoundError(f"GCD issue {gcd_issue_id} was not found.")
        issue_dict = dict(issue_row)

        has_type_id = "type_id" in story_cols
        type_join = "LEFT JOIN gcd_story_type st ON st.id = gs.type_id" if has_type_id else ""
        type_expr = (
            "COALESCE(st.name, 'other') AS story_type_name"
            if has_type_id
            else "'other' AS story_type_name"
        )

        stories_sql = f"""
            SELECT
                gs.id,
                gs.issue_id,
                {type_expr},
                {_col_or("gs", story_cols, "page_count", "NULL")},
                {_col_or("gs", story_cols, "page_count_uncertain", "0")},
                {_col_or("gs", story_cols, "script", "''")},
                {_col_or("gs", story_cols, "pencils", "''")},
                {_col_or("gs", story_cols, "inks", "''")},
                {_col_or("gs", story_cols, "colors", "''")},
                {_col_or("gs", story_cols, "letters", "''")},
                {_col_or("gs", story_cols, "editing", "''")},
                {_col_or("gs", story_cols, "no_script", "0")},
                {_col_or("gs", story_cols, "no_pencils", "0")},
                {_col_or("gs", story_cols, "no_inks", "0")},
                {_col_or("gs", story_cols, "no_colors", "0")},
                {_col_or("gs", story_cols, "no_letters", "0")},
                {_col_or("gs", story_cols, "no_editing", "0")},
                {_col_or("gs", story_cols, "genre", "''")},
                {_col_or("gs", story_cols, "characters", "''")},
                {_col_or("gs", story_cols, "synopsis", "''")}
            FROM gcd_story gs
            {type_join}
            WHERE gs.issue_id = ?
              AND {_not_deleted("gs", story_cols)}
            ORDER BY gs.sequence_number ASC, gs.id ASC
        """
        stories: list[dict[str, Any]] = [
            dict(r) for r in conn.execute(stories_sql, (gcd_issue_id,)).fetchall()
        ]

        has_story_credit_table = bool(sc_cols and ct_cols)
        linked_roles_by_story: dict[int, set[str]] = {}
        if has_story_credit_table and stories:
            story_ids = [int(s["id"]) for s in stories]
            placeholders = ", ".join("?" for _ in story_ids)
            credit_sql = f"""
                SELECT sc.story_id, LOWER(ct.name) AS role_name
                FROM gcd_story_credit sc
                JOIN gcd_credit_type ct ON ct.id = sc.credit_type_id
                WHERE sc.story_id IN ({placeholders})
                  AND {_not_deleted("sc", sc_cols)}
            """
            for crow in conn.execute(credit_sql, story_ids).fetchall():
                sid = int(crow["story_id"])
                role_set = linked_roles_by_story.setdefault(sid, set())
                for role in expand_credit_type_roles(str(crow["role_name"] or "")):
                    role_set.add(role.value)

        evaluation = evaluate_issue_completeness(
            issue_dict,
            stories,
            linked_roles_by_story,
            has_story_credit_table=has_story_credit_table,
            has_indicia_col="indicia_publisher_id" in iss_cols,
            has_barcode_col="barcode" in iss_cols,
            has_isbn_col="isbn" in iss_cols,
            series_year_began=issue_dict.get("series_year_began"),
        )
    except sqlite3.Error as exc:
        raise AuditError(f"Failed generating forum verification request: {exc}") from exc
    finally:
        conn.close()

    series_name = str(issue_dict["series_name"])
    issue_number = str(issue_dict["number"])
    publisher_name = str(issue_dict["publisher_name"])
    pub_date = str(issue_dict.get("publication_date") or "").strip() or "Unknown date"
    comics_org_url = f"https://www.comics.org/issue/{gcd_issue_id}/"
    missing_fields = evaluation.missing_field_descriptions

    if missing_fields:
        md_bullets = "\n".join(f"- [ ] {item}" for item in missing_fields)
        txt_bullets = "\n".join(f"* {item}" for item in missing_fields)
    else:
        md_bullets = "- [ ] Spot-check existing metadata against a physical copy"
        txt_bullets = "* Spot-check existing metadata against a physical copy"

    markdown_post = (
        f"### Verification Request: {series_name} #{issue_number} ({publisher_name})\n\n"
        f"- **Publication Date:** {pub_date}\n"
        f"- **GCD Issue Link:** [{comics_org_url}]({comics_org_url})\n\n"
        f"Hi everyone — does anyone have a physical copy of **{series_name} #{issue_number}** "
        f"on hand to confirm the following missing/unverified details for the Grand Comics Database?\n\n"
        f"{md_bullets}\n\n"
        f"_Notes from physical indicia, credits box, cover price, and page count (including covers) "
        f"are greatly appreciated!_"
    )

    plain_text_post = (
        f"Verification Request: {series_name} #{issue_number} ({publisher_name})\n"
        f"Publication Date: {pub_date}\n"
        f"GCD Link: {comics_org_url}\n\n"
        f"Does anyone have a physical copy of {series_name} #{issue_number} on hand to confirm "
        f"these missing/unverified details for GCD?\n"
        f"{txt_bullets}\n\n"
        f"Details from the physical indicia, credits box, cover price, and total page count "
        f"(including covers) are greatly appreciated."
    )

    return ForumVerificationRequest(
        gcd_issue_id=gcd_issue_id,
        series_name=series_name,
        issue_number=issue_number,
        publisher_name=publisher_name,
        missing_fields=missing_fields,
        comics_org_url=comics_org_url,
        markdown_post=markdown_post,
        plain_text_post=plain_text_post,
    )
