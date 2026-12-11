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
