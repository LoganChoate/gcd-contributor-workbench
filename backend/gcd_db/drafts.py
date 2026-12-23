"""IssueDraft loading and previous-issue cloning from read-only GCD SQLite dumps."""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from backend.gcd_db.connection import (
    expand_credit_type_roles,
    open_gcd_readonly,
    story_credit_uses_name_detail,
    validate_safe_path,
)
from backend.gcd_db.exceptions import DumpNotFoundError, SchemaCompatibilityError
from backend.gcd_db.schema import get_usable_columns, inspect_connection_schema
from shared.schemas.models import CreditEntry, IssueDraft, SequenceDraft, StoryType

_STORY_TYPE_BY_VALUE: dict[str, StoryType] = {st.value.lower(): st for st in StoryType}
_CREDIT_ROLES: tuple[str, ...] = ("script", "pencils", "inks", "colors", "letters", "editing")
_LEADING_NUM_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)")


def _col(alias: str, cols: set[str], name: str, default_sql: str = "''") -> str:
    if name in cols:
        return f"{alias}.{name}"
    return f"{default_sql} AS {name}"


def _not_deleted(alias: str, cols: set[str]) -> str:
    if "deleted" in cols:
        return f"{alias}.deleted = 0"
    return "1 = 1"


def _map_story_type(name: str | None) -> StoryType:
    if not name:
        return StoryType.OTHER
    return _STORY_TYPE_BY_VALUE.get(name.strip().lower(), StoryType.OTHER)


def _str(val: Any) -> str:
    if val is None:
        return ""
    text = str(val).replace("\x00", "")
    # GCD TSV requires single-line cells without raw tabs or newlines.
    return re.sub(r"[\r\n\t]+", " ", text).strip()


def _bool(val: Any) -> bool:
    return bool(int(val)) if val not in (None, "") else False


def _float_or_none(val: Any) -> float | None:
    if val is None or val == "":
        return None
    return float(val)


def _load_issue_draft_from_conn(
    conn: sqlite3.Connection,
    report: dict[str, Any],
    gcd_issue_id: int,
) -> IssueDraft:
    iss_cols = get_usable_columns(report, "gcd_issue")
    ser_cols = get_usable_columns(report, "gcd_series")
    pub_cols = get_usable_columns(report, "gcd_publisher")
    ip_cols = get_usable_columns(report, "gcd_indicia_publisher")
    brand_cols = get_usable_columns(report, "gcd_brand")

    has_ip = bool(ip_cols) and "indicia_publisher_id" in iss_cols
    has_brand = bool(brand_cols) and "brand_id" in iss_cols

    ip_join = (
        f"LEFT JOIN gcd_indicia_publisher ip ON ip.id = i.indicia_publisher_id AND {_not_deleted('ip', ip_cols)}"
        if has_ip
        else ""
    )
    brand_join = (
        f"LEFT JOIN gcd_brand b ON b.id = i.brand_id AND {_not_deleted('b', brand_cols)}"
        if has_brand
        else ""
    )

    issue_sql = f"""
        SELECT
            i.id AS gcd_issue_id,
            i.series_id AS gcd_series_id,
            s.name AS series_name,
            p.name AS publisher_name,
            i.number AS number,
            {_col("i", iss_cols, "volume", "''")},
            {_col("i", iss_cols, "no_volume", "0")},
            {"COALESCE(ip.name, '') AS indicia_publisher" if has_ip else "'' AS indicia_publisher"},
            {"COALESCE(b.name, '') AS brand" if has_brand else "'' AS brand"},
            {_col("i", iss_cols, "publication_date", "''")},
            {_col("i", iss_cols, "key_date", "''")},
            {_col("i", iss_cols, "indicia_frequency", "''")},
            {_col("i", iss_cols, "price", "''")},
            {_col("i", iss_cols, "page_count", "NULL")},
            {_col("i", iss_cols, "page_count_uncertain", "0")},
            {_col("i", iss_cols, "editing", "''")},
            {_col("i", iss_cols, "no_editing", "0")},
            {_col("i", iss_cols, "barcode", "''")},
            {_col("i", iss_cols, "no_barcode", "0")},
            {_col("i", iss_cols, "isbn", "''")},
            {_col("i", iss_cols, "no_isbn", "0")},
            {_col("i", iss_cols, "on_sale_date", "''")},
            {_col("i", iss_cols, "notes", "''")}
        FROM gcd_issue i
        JOIN gcd_series s ON s.id = i.series_id
        JOIN gcd_publisher p ON p.id = s.publisher_id
        {ip_join}
        {brand_join}
        WHERE i.id = ?
          AND {_not_deleted("i", iss_cols)}
          AND {_not_deleted("s", ser_cols)}
          AND {_not_deleted("p", pub_cols)}
    """
    issue_row = conn.execute(issue_sql, (gcd_issue_id,)).fetchone()
    if issue_row is None:
        raise DumpNotFoundError(f"GCD issue {gcd_issue_id} was not found in dump.")

    brand_name = _str(issue_row["brand"])
    if not brand_name and not has_brand and brand_cols:
        emblem_cols = get_usable_columns(report, "gcd_issue_brand_emblem")
        if emblem_cols:
            brand_rows = conn.execute(
                f"""
                SELECT b.name
                FROM gcd_issue_brand_emblem ibe
                JOIN gcd_brand b ON b.id = ibe.brand_id
                WHERE ibe.issue_id = ? AND {_not_deleted("b", brand_cols)}
                ORDER BY ibe.id ASC
                """,
                (gcd_issue_id,),
            ).fetchall()
            brand_names = [str(r["name"]) for r in brand_rows if r["name"]]
            brand_name = "; ".join(dict.fromkeys(brand_names))

    story_cols = get_usable_columns(report, "gcd_story")
    has_type_id = "type_id" in story_cols
    type_join = "LEFT JOIN gcd_story_type st ON st.id = gs.type_id" if has_type_id else ""
    type_name_expr = "st.name AS story_type_name" if has_type_id else "'other' AS story_type_name"

    story_sql = f"""
        SELECT
            gs.id,
            gs.sequence_number,
            {type_name_expr},
            {_col("gs", story_cols, "title", "''")},
            {_col("gs", story_cols, "title_inferred", "0")},
            {_col("gs", story_cols, "feature", "''")},
            {_col("gs", story_cols, "page_count", "NULL")},
            {_col("gs", story_cols, "page_count_uncertain", "0")},
            {_col("gs", story_cols, "script", "''")},
            {_col("gs", story_cols, "pencils", "''")},
            {_col("gs", story_cols, "inks", "''")},
            {_col("gs", story_cols, "colors", "''")},
            {_col("gs", story_cols, "letters", "''")},
            {_col("gs", story_cols, "editing", "''")},
            {_col("gs", story_cols, "no_script", "0")},
            {_col("gs", story_cols, "no_pencils", "0")},
            {_col("gs", story_cols, "no_inks", "0")},
            {_col("gs", story_cols, "no_colors", "0")},
            {_col("gs", story_cols, "no_letters", "0")},
            {_col("gs", story_cols, "no_editing", "0")},
            {_col("gs", story_cols, "genre", "''")},
            {_col("gs", story_cols, "characters", "''")},
            {_col("gs", story_cols, "job_number", "''")},
            {_col("gs", story_cols, "synopsis", "''")},
            {_col("gs", story_cols, "reprint_notes", "''")},
            {_col("gs", story_cols, "notes", "''")}
        FROM gcd_story gs
        {type_join}
        WHERE gs.issue_id = ?
          AND {_not_deleted("gs", story_cols)}
        ORDER BY gs.sequence_number ASC, gs.id ASC
    """
    story_rows = conn.execute(story_sql, (gcd_issue_id,)).fetchall()

    linked_by_story: dict[int, list[CreditEntry]] = {}
    sc_cols = get_usable_columns(report, "gcd_story_credit")
    ct_cols = get_usable_columns(report, "gcd_credit_type")
    cr_cols = get_usable_columns(report, "gcd_creator")
    nd_cols = get_usable_columns(report, "gcd_creator_name_detail")
    if story_rows and sc_cols and ct_cols and cr_cols:
        story_ids = [int(r["id"]) for r in story_rows]
        placeholders = ", ".join("?" for _ in story_ids)
        uses_name_detail = bool(nd_cols) and story_credit_uses_name_detail(conn)
        if uses_name_detail:
            credit_sql = f"""
                SELECT
                    sc.story_id,
                    COALESCE(c.id, cnd.creator_id) AS creator_id,
                    ct.name AS role_name,
                    COALESCE(cnd.name, c.gcd_official_name, '') AS creator_name,
                    {_col("sc", sc_cols, "is_credited", "1")},
                    {_col("sc", sc_cols, "uncertain", "0")}
                FROM gcd_story_credit sc
                JOIN gcd_credit_type ct ON ct.id = sc.credit_type_id
                JOIN gcd_creator_name_detail cnd ON cnd.id = sc.creator_id
                LEFT JOIN gcd_creator c ON c.id = cnd.creator_id
                WHERE sc.story_id IN ({placeholders})
                  AND {_not_deleted("sc", sc_cols)}
                  AND {_not_deleted("cnd", nd_cols)}
                ORDER BY sc.id ASC
            """
        else:
            credit_sql = f"""
                SELECT
                    sc.story_id,
                    sc.creator_id,
                    ct.name AS role_name,
                    c.gcd_official_name AS creator_name,
                    {_col("sc", sc_cols, "is_credited", "1")},
                    {_col("sc", sc_cols, "uncertain", "0")}
                FROM gcd_story_credit sc
                JOIN gcd_credit_type ct ON ct.id = sc.credit_type_id
                JOIN gcd_creator c ON c.id = sc.creator_id
                WHERE sc.story_id IN ({placeholders})
                  AND {_not_deleted("sc", sc_cols)}
                  AND {_not_deleted("c", cr_cols)}
                ORDER BY sc.id ASC
            """
        for crow in conn.execute(credit_sql, story_ids).fetchall():
            roles = expand_credit_type_roles(_str(crow["role_name"]))
            if not roles:
                continue
            for role in roles:
                linked_by_story.setdefault(int(crow["story_id"]), []).append(
                    CreditEntry(
                        role=role,
                        creator_name=str(crow["creator_name"]),
                        gcd_creator_id=int(crow["creator_id"]),
                        is_credited=_bool(crow["is_credited"]),
                        uncertain=_bool(crow["uncertain"]),
                    )
                )

    sequences: list[SequenceDraft] = []
    for srow in story_rows:
        sid = int(srow["id"])
        linked = linked_by_story.get(sid, [])

        credit_values: dict[str, str] = {}
        no_flags: dict[str, bool] = {}
        for role_name in _CREDIT_ROLES:
            raw_text = _str(srow[role_name]).strip()
            no_flag = _bool(srow[f"no_{role_name}"])
            if not raw_text and not no_flag:
                matched = [
                    c.creator_name for c in linked if c.role.value == role_name
                ]
                if matched:
                    raw_text = "; ".join(matched)
            credit_values[role_name] = raw_text
            no_flags[f"no_{role_name}"] = no_flag

        sequences.append(
            SequenceDraft(
                sequence_number=int(srow["sequence_number"]),
                story_type=_map_story_type(_str(srow["story_type_name"])),
                title=_str(srow["title"]),
                title_inferred=_bool(srow["title_inferred"]),
                feature=_str(srow["feature"]),
                page_count=_float_or_none(srow["page_count"]),
                page_count_uncertain=_bool(srow["page_count_uncertain"]),
                script=credit_values["script"],
                pencils=credit_values["pencils"],
                inks=credit_values["inks"],
                colors=credit_values["colors"],
                letters=credit_values["letters"],
                editing=credit_values["editing"],
                no_script=no_flags["no_script"],
                no_pencils=no_flags["no_pencils"],
                no_inks=no_flags["no_inks"],
                no_colors=no_flags["no_colors"],
                no_letters=no_flags["no_letters"],
                no_editing=no_flags["no_editing"],
                linked_credits=linked,
                genre=_str(srow["genre"]),
                characters=_str(srow["characters"]),
                job_number=_str(srow["job_number"]),
                synopsis=_str(srow["synopsis"]),
                reprint_notes=_str(srow["reprint_notes"]),
                notes=_str(srow["notes"]),
            )
        )

    return IssueDraft(
        draft_id=f"gcd-issue-{gcd_issue_id}",
        gcd_issue_id=int(issue_row["gcd_issue_id"]),
        gcd_series_id=int(issue_row["gcd_series_id"]),
        series_name=_str(issue_row["series_name"]),
        publisher_name=_str(issue_row["publisher_name"]),
        number=_str(issue_row["number"]),
        volume=_str(issue_row["volume"]),
        no_volume=_bool(issue_row["no_volume"]),
        indicia_publisher=_str(issue_row["indicia_publisher"]),
        brand=brand_name,
        publication_date=_str(issue_row["publication_date"]),
        key_date=_str(issue_row["key_date"]),
        indicia_frequency=_str(issue_row["indicia_frequency"]),
        price=_str(issue_row["price"]),
        page_count=_float_or_none(issue_row["page_count"]),
        page_count_uncertain=_bool(issue_row["page_count_uncertain"]),
        editing=_str(issue_row["editing"]),
        no_editing=_bool(issue_row["no_editing"]),
        barcode=_str(issue_row["barcode"]),
        no_barcode=_bool(issue_row["no_barcode"]),
        isbn=_str(issue_row["isbn"]),
        no_isbn=_bool(issue_row["no_isbn"]),
        on_sale_date=_str(issue_row["on_sale_date"]),
        notes=_str(issue_row["notes"]),
        sequences=sequences,
        updated_at=datetime.now(timezone.utc),
    )


def load_issue_draft(
    dump_path: Path | str,
    gcd_issue_id: int,
    *,
    base_dir: Path | str | None = None,
) -> IssueDraft:
    """Load an IssueDraft pre-populated from a read-only GCD SQLite dump."""
    resolved = validate_safe_path(dump_path, base_dir=base_dir, must_exist=True)
    conn = open_gcd_readonly(resolved, base_dir=base_dir)
    try:
        report = inspect_connection_schema(conn, dump_filename=resolved.name)
        if not report["compatible"]:
            raise SchemaCompatibilityError(
                "GCD dump schema is incompatible for loading issue drafts.",
                report=report,
            )
        return _load_issue_draft_from_conn(conn, report, gcd_issue_id)
    finally:
        conn.close()


def _issue_sort_key(number: str, key_date: str, issue_id: int) -> tuple[int, float, str, int]:
    match = _LEADING_NUM_RE.match(number or "")
    if match:
        return (0, float(match.group(1)), key_date or "", issue_id)
    return (1, 0.0, key_date or "", issue_id)


def _is_missing_credit(val: str, no_flag: bool) -> bool:
    if no_flag:
        return False
    stripped = val.strip()
    return stripped == "" or stripped == "?"


def _clone_sequence_template(prev_seq: SequenceDraft) -> SequenceDraft:
    return SequenceDraft(
        sequence_number=prev_seq.sequence_number,
        story_type=prev_seq.story_type,
        title="",
        title_inferred=False,
        feature=prev_seq.feature,
        page_count=prev_seq.page_count,
        page_count_uncertain=prev_seq.page_count_uncertain,
        script=prev_seq.script,
        pencils=prev_seq.pencils,
        inks=prev_seq.inks,
        colors=prev_seq.colors,
        letters=prev_seq.letters,
        editing=prev_seq.editing,
        no_script=prev_seq.no_script,
        no_pencils=prev_seq.no_pencils,
        no_inks=prev_seq.no_inks,
        no_colors=prev_seq.no_colors,
        no_letters=prev_seq.no_letters,
        no_editing=prev_seq.no_editing,
        linked_credits=[c.model_copy() for c in prev_seq.linked_credits],
        genre=prev_seq.genre,
        characters=prev_seq.characters,
        job_number="",
        synopsis="",
        reprint_notes="",
        notes="",
    )


def _merge_sequence_template(target: SequenceDraft, prev: SequenceDraft) -> SequenceDraft:
    updates: dict[str, Any] = {}
    if not target.feature.strip() and prev.feature.strip():
        updates["feature"] = prev.feature
    if target.page_count is None and prev.page_count is not None:
        updates["page_count"] = prev.page_count
        updates["page_count_uncertain"] = prev.page_count_uncertain
    if not target.genre.strip() and prev.genre.strip():
        updates["genre"] = prev.genre
    if not target.characters.strip() and prev.characters.strip():
        updates["characters"] = prev.characters

    for role_name in _CREDIT_ROLES:
        t_val = getattr(target, role_name)
        t_no = getattr(target, f"no_{role_name}")
        p_val = getattr(prev, role_name)
        p_no = getattr(prev, f"no_{role_name}")
        if _is_missing_credit(t_val, t_no):
            if p_no:
                updates[f"no_{role_name}"] = True
                updates[role_name] = ""
            elif not _is_missing_credit(p_val, False):
                updates[role_name] = p_val

    if not target.linked_credits and prev.linked_credits:
        updates["linked_credits"] = [c.model_copy() for c in prev.linked_credits]

    return target.model_copy(update=updates)


def clone_previous_issue_draft(
    dump_path: Path | str,
    gcd_issue_id: int,
    *,
    base_dir: Path | str | None = None,
) -> IssueDraft:
    """Clone recurring credits, features, and issue defaults from the prior issue in the series."""
    resolved = validate_safe_path(dump_path, base_dir=base_dir, must_exist=True)
    conn = open_gcd_readonly(resolved, base_dir=base_dir)
    try:
        report = inspect_connection_schema(conn, dump_filename=resolved.name)
        if not report["compatible"]:
            raise SchemaCompatibilityError(
                "GCD dump schema is incompatible for cloning issue drafts.",
                report=report,
            )

        target = _load_issue_draft_from_conn(conn, report, gcd_issue_id)
        if target.gcd_series_id is None:
            return target

        iss_cols = get_usable_columns(report, "gcd_issue")
        story_cols = get_usable_columns(report, "gcd_story")

        siblings_sql = f"""
            SELECT
                i.id,
                i.number,
                {_col("i", iss_cols, "key_date", "''")},
                (
                    SELECT COUNT(*) FROM gcd_story gs
                    WHERE gs.issue_id = i.id AND {_not_deleted("gs", story_cols)}
                ) AS story_count
            FROM gcd_issue i
            WHERE i.series_id = ?
              AND i.id != ?
              AND {_not_deleted("i", iss_cols)}
        """
        siblings = conn.execute(siblings_sql, (target.gcd_series_id, gcd_issue_id)).fetchall()
        if not siblings:
            return target

        target_key = _issue_sort_key(target.number, target.key_date, gcd_issue_id)
        preceding = [
            s
            for s in siblings
            if _issue_sort_key(_str(s["number"]), _str(s["key_date"]), int(s["id"])) < target_key
        ]
        preceding_with_stories = [s for s in preceding if int(s["story_count"]) > 0]
        pool = preceding_with_stories or preceding
        if not pool:
            return target

        prev_row = max(
            pool,
            key=lambda s: _issue_sort_key(_str(s["number"]), _str(s["key_date"]), int(s["id"])),
        )
        prev = _load_issue_draft_from_conn(conn, report, int(prev_row["id"]))

        issue_updates: dict[str, Any] = {
            "draft_id": f"gcd-issue-{gcd_issue_id}-cloned",
            "updated_at": datetime.now(timezone.utc),
        }
        if not target.volume.strip() and not target.no_volume and prev.volume.strip():
            issue_updates["volume"] = prev.volume
        if not target.indicia_publisher.strip() and prev.indicia_publisher.strip():
            issue_updates["indicia_publisher"] = prev.indicia_publisher
        if not target.brand.strip() and prev.brand.strip():
            issue_updates["brand"] = prev.brand
        if not target.indicia_frequency.strip() and prev.indicia_frequency.strip():
            issue_updates["indicia_frequency"] = prev.indicia_frequency
        if not target.price.strip() and prev.price.strip():
            issue_updates["price"] = prev.price
        if _is_missing_credit(target.editing, target.no_editing):
            if prev.no_editing:
                issue_updates["no_editing"] = True
                issue_updates["editing"] = ""
            elif not _is_missing_credit(prev.editing, False):
                issue_updates["editing"] = prev.editing
        if target.page_count is None and prev.page_count is not None:
            issue_updates["page_count"] = prev.page_count
            issue_updates["page_count_uncertain"] = prev.page_count_uncertain

        if not target.sequences:
            issue_updates["sequences"] = [_clone_sequence_template(s) for s in prev.sequences]
        else:
            prev_by_num = {s.sequence_number: s for s in prev.sequences}
            prev_by_type = {s.story_type: s for s in prev.sequences}
            merged_sequences: list[SequenceDraft] = []
            for t_seq in target.sequences:
                match_prev = prev_by_num.get(t_seq.sequence_number) or prev_by_type.get(
                    t_seq.story_type
                )
                merged_sequences.append(
                    _merge_sequence_template(t_seq, match_prev) if match_prev else t_seq
                )
            issue_updates["sequences"] = merged_sequences

        return target.model_copy(update=issue_updates)
    finally:
        conn.close()


def _not_deleted_fast(alias: str, cols: set[str]) -> str:
    if "deleted" in cols:
        return f"+{alias}.deleted = 0"
    return "1 = 1"


def _extract_year_from_row(row: sqlite3.Row) -> int | None:
    key_date = _str(row["key_date"])
    if len(key_date) >= 4 and key_date[:4].isdigit():
        return int(key_date[:4])
    pub_date = _str(row["publication_date"])
    m = re.search(r"\b(19\d{2}|20\d{2})\b", pub_date)
    if m:
        return int(m.group(1))
    yb = row["year_began"]
    if yb is not None:
        return int(yb)
    return None


def _pick_variant_row(
    rows: list[sqlite3.Row],
    cover_digit: str,
    has_variant_of: bool,
) -> sqlite3.Row:
    if not has_variant_of or len(rows) <= 1:
        return rows[0]
    base_rows = [r for r in rows if r["variant_of_id"] is None]
    variant_rows = [r for r in rows if r["variant_of_id"] is not None]
    if cover_digit == "1" or not cover_digit:
        return base_rows[0] if base_rows else rows[0]
    if cover_digit.isdigit() and int(cover_digit) >= 2 and variant_rows:
        idx = int(cover_digit) - 2
        if 0 <= idx < len(variant_rows):
            return variant_rows[idx]
        return variant_rows[0]
    return base_rows[0] if base_rows else rows[0]


def resolve_gcd_issue_from_signals(
    dump_path: Path | str,
    *,
    barcode: str = "",
    series_name: str = "",
    number: str = "",
    publisher_name: str = "",
    publication_year: int | None = None,
    base_dir: Path | str | None = None,
) -> tuple[int | None, str | None]:
    """Read-only 3-tier auto-inference of gcd_issue_id from barcode or issue signals."""
    resolved = validate_safe_path(dump_path, base_dir=base_dir, must_exist=True)
    conn = open_gcd_readonly(resolved, base_dir=base_dir)
    try:
        report = inspect_connection_schema(conn, dump_filename=resolved.name)
        if not report["compatible"]:
            raise SchemaCompatibilityError(
                "GCD dump schema is incompatible for issue resolution.",
                report=report,
            )

        iss_cols = get_usable_columns(report, "gcd_issue")
        raw_iss_cols = set(report["tables"].get("gcd_issue", {}).get("columns", []))
        ser_cols = get_usable_columns(report, "gcd_series")
        pub_cols = get_usable_columns(report, "gcd_publisher")
        has_variant_of = "variant_of_id" in raw_iss_cols
        variant_order = (
            "CASE WHEN i.variant_of_id IS NULL THEN 0 ELSE 1 END, "
            if has_variant_of
            else ""
        )

        norm_bc = re.sub(r"[\s-]+", "", (barcode or "").strip())

        # Tier 1: Exact barcode match (>= 12 chars)
        if norm_bc and len(norm_bc) >= 12 and "barcode" in iss_cols:
            bc_cands = list(dict.fromkeys([norm_bc, (barcode or "").strip()]))
            placeholders = ", ".join("?" for _ in bc_cands)
            exact_row = conn.execute(
                f"""
                SELECT i.id
                FROM gcd_issue i
                WHERE {_not_deleted_fast('i', iss_cols)}
                  AND i.barcode IN ({placeholders})
                ORDER BY {variant_order}i.id ASC
                LIMIT 1
                """,
                bc_cands,
            ).fetchone()
            if exact_row is None and norm_bc[:4].isdigit():
                p4 = norm_bc[:4]
                upper4 = p4[:-1] + chr(ord(p4[-1]) + 1)
                exact_row = conn.execute(
                    f"""
                    SELECT i.id
                    FROM gcd_issue i
                    WHERE {_not_deleted_fast('i', iss_cols)}
                      AND i.barcode >= ? AND i.barcode < ?
                      AND REPLACE(REPLACE(i.barcode, '-', ''), ' ', '') = ?
                    ORDER BY {variant_order}i.id ASC
                    LIMIT 1
                    """,
                    (p4, upper4, norm_bc),
                ).fetchone()
            if exact_row is None and not norm_bc[:4].isdigit():
                exact_row = conn.execute(
                    f"""
                    SELECT i.id
                    FROM gcd_issue i
                    WHERE {_not_deleted_fast('i', iss_cols)}
                      AND REPLACE(REPLACE(i.barcode, '-', ''), ' ', '') = ?
                    ORDER BY {variant_order}i.id ASC
                    LIMIT 1
                    """,
                    (norm_bc,),
                ).fetchone()
            if exact_row is not None:
                issue_id = int(exact_row["id"])
                return issue_id, f"Auto-matched GCD Issue #{issue_id} by exact barcode."

        # Tier 2: 12-digit US comic UPC series prefix + 5-digit (or 2-digit) add-on
        if norm_bc and len(norm_bc) in (14, 17) and norm_bc.isdigit() and "barcode" in iss_cols:
            prefix12 = norm_bc[:12]
            addon = norm_bc[12:]
            addon_issue_num = ""
            cover_digit = ""
            if len(addon) == 5 and addon[:3].isdigit():
                issue_val = int(addon[:3])
                if issue_val > 0:
                    addon_issue_num = str(issue_val)
                cover_digit = addon[3]
            elif len(addon) == 2 and addon.isdigit():
                issue_val = int(addon)
                if issue_val > 0:
                    addon_issue_num = str(issue_val)

            target_num = (number or "").strip() or addon_issue_num
            if target_num:
                upper12 = prefix12[:-1] + chr(ord(prefix12[-1]) + 1)
                ser_rows = conn.execute(
                    f"""
                    SELECT DISTINCT i.series_id
                    FROM gcd_issue i
                    WHERE {_not_deleted_fast('i', iss_cols)}
                      AND i.barcode >= ? AND i.barcode < ?
                    LIMIT 10
                    """,
                    (prefix12, upper12),
                ).fetchall()
                if not ser_rows:
                    if prefix12[:4].isdigit():
                        p4 = prefix12[:4]
                        upper4 = p4[:-1] + chr(ord(p4[-1]) + 1)
                        ser_rows = conn.execute(
                            f"""
                            SELECT DISTINCT i.series_id
                            FROM gcd_issue i
                            WHERE {_not_deleted_fast('i', iss_cols)}
                              AND i.barcode >= ? AND i.barcode < ?
                              AND REPLACE(REPLACE(i.barcode, '-', ''), ' ', '') LIKE ?
                            LIMIT 10
                            """,
                            (p4, upper4, f"{prefix12}%"),
                        ).fetchall()
                    else:
                        is_large_dump = (
                            conn.execute("SELECT 1 FROM gcd_issue LIMIT 1 OFFSET 50000").fetchone()
                            is not None
                        )
                        if not is_large_dump:
                            ser_rows = conn.execute(
                                f"""
                                SELECT DISTINCT i.series_id
                                FROM gcd_issue i
                                WHERE {_not_deleted_fast('i', iss_cols)}
                                  AND REPLACE(REPLACE(i.barcode, '-', ''), ' ', '') LIKE ?
                                LIMIT 10
                                """,
                                (f"{prefix12}%",),
                            ).fetchall()

                variant_sel = "i.variant_of_id" if has_variant_of else "NULL AS variant_of_id"
                for s_row in ser_rows:
                    sid = int(s_row["series_id"])
                    cand_rows = conn.execute(
                        f"""
                        SELECT i.id, {variant_sel}
                        FROM gcd_issue i
                        WHERE i.series_id = ?
                          AND i.number = ?
                          AND {_not_deleted_fast('i', iss_cols)}
                        ORDER BY i.id ASC
                        """,
                        (sid, target_num),
                    ).fetchall()
                    if cand_rows:
                        chosen = _pick_variant_row(cand_rows, cover_digit, has_variant_of)
                        issue_id = int(chosen["id"])
                        return (
                            issue_id,
                            f"Auto-matched GCD Issue #{issue_id} from UPC prefix {prefix12} + add-on {addon}.",
                        )

        # Tier 3: Title + Number + optional Publisher / Year fallback (strictly unambiguous)
        clean_series = (series_name or "").strip()
        clean_number = (number or "").strip()
        if clean_series and clean_number:
            name_cands = list(dict.fromkeys([clean_series, clean_series.title()]))
            name_placeholders = ", ".join("?" for _ in name_cands)
            t3_select = f"""
                SELECT
                    i.id,
                    s.name AS series_name,
                    p.name AS publisher_name,
                    {_col('s', ser_cols, 'year_began', 'NULL')},
                    {_col('i', iss_cols, 'key_date', "''")},
                    {_col('i', iss_cols, 'publication_date', "''")},
                    {_col('i', raw_iss_cols, 'variant_of_id', 'NULL')}
            """
            t3_rows = conn.execute(
                f"""
                {t3_select}
                FROM gcd_series s
                CROSS JOIN gcd_issue i ON i.series_id = s.id
                LEFT JOIN gcd_publisher p
                    ON p.id = s.publisher_id AND {_not_deleted_fast('p', pub_cols)}
                WHERE s.name IN ({name_placeholders})
                  AND +i.number = ?
                  AND {_not_deleted_fast('s', ser_cols)}
                  AND {_not_deleted_fast('i', iss_cols)}
                ORDER BY i.id ASC
                """,
                [*name_cands, clean_number],
            ).fetchall()
            if not t3_rows:
                t3_rows = conn.execute(
                    f"""
                    {t3_select}
                    FROM gcd_series s
                    JOIN gcd_issue i ON i.series_id = s.id
                    LEFT JOIN gcd_publisher p
                        ON p.id = s.publisher_id AND {_not_deleted_fast('p', pub_cols)}
                    WHERE LOWER(s.name) = LOWER(?)
                      AND i.number = ?
                      AND {_not_deleted_fast('s', ser_cols)}
                      AND {_not_deleted_fast('i', iss_cols)}
                    ORDER BY i.id ASC
                    """,
                    (clean_series, clean_number),
                ).fetchall()

            candidates = list(t3_rows)
            clean_pub = (publisher_name or "").strip().lower()
            if clean_pub and candidates:
                exact_pub = [
                    r for r in candidates if _str(r["publisher_name"]).lower() == clean_pub
                ]
                if exact_pub:
                    candidates = exact_pub
                else:
                    candidates = [
                        r
                        for r in candidates
                        if _str(r["publisher_name"])
                        and (
                            clean_pub in _str(r["publisher_name"]).lower()
                            or _str(r["publisher_name"]).lower() in clean_pub
                        )
                    ]

            if publication_year is not None and len(candidates) > 1:
                year_matched = [
                    r
                    for r in candidates
                    if (
                        _extract_year_from_row(r) == publication_year
                        or (
                            r["year_began"] is not None
                            and int(r["year_began"]) == publication_year
                        )
                    )
                ]
                if year_matched:
                    candidates = year_matched

            if has_variant_of and candidates:
                base_only = [r for r in candidates if r["variant_of_id"] is None]
                if base_only:
                    candidates = base_only

            if len(candidates) == 1:
                issue_id = int(candidates[0]["id"])
                return (
                    issue_id,
                    f"Auto-matched GCD Issue #{issue_id} by series '{clean_series}' #{clean_number}.",
                )

        return None, None
    finally:
        conn.close()
