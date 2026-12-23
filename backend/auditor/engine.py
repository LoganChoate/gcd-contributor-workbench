"""Database completeness audit runner, aggregation, and impact target ranking."""

from __future__ import annotations

import heapq
import json
import sqlite3
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Literal
from uuid import uuid4

from backend.auditor.exceptions import AuditError
from backend.auditor.rules import (
    GAP_CATEGORY_LABELS,
    GAP_ORDER,
    STATUS_COMPLETE,
    STATUS_FROM_CODE,
    STATUS_PARTIAL,
    STATUS_SKELETON,
    decade_label,
    evaluate_issue_fast,
    mask_to_categories,
    score_backlog_fast,
    score_impact_fast,
)
from backend.auditor.storage import save_audit_snapshot
from backend.gcd_db.connection import (
    expand_credit_type_mask,
    open_gcd_readonly,
    validate_safe_path,
)
from backend.gcd_db.exceptions import SchemaCompatibilityError
from backend.gcd_db.publisher_names import format_publisher_display_name
from backend.gcd_db.schema import get_usable_columns, inspect_connection_schema
from shared.schemas.models import (
    AuditSnapshotSummary,
    DimensionBreakdown,
    FieldGapMetric,
    GapCategory,
    GcdIndexStatusBreakdown,
    ImpactTarget,
)

_BATCH_SIZE = 50_000
_CREDIT_BATCH_SIZE = 100_000
_MAX_BYTEARRAY_STORY_ID = 50_000_000


def _col_expr(alias: str, cols: set[str], name: str, default_sql: str) -> str:
    if name in cols:
        return f"{alias}.{name}"
    return default_sql


def _not_deleted(alias: str, cols: set[str]) -> str:
    if "deleted" in cols:
        return f"{alias}.deleted = 0"
    return "1 = 1"


def _build_dimension_breakdowns(
    dimension: str,
    buckets: dict[str, dict[str, Any]],
) -> list[DimensionBreakdown]:
    items: list[DimensionBreakdown] = []
    for key, stats in buckets.items():
        total = int(stats["total"])
        complete = int(stats["complete"])
        partial = int(stats["partial"])
        skeleton = int(stats["skeleton"])
        pct = round((complete / total) * 100.0, 1) if total > 0 else 0.0
        gap_counts: Counter[GapCategory] = stats["gaps"]
        top_gap = gap_counts.most_common(1)[0][0] if gap_counts else None
        items.append(
            DimensionBreakdown(
                dimension=dimension,  # type: ignore[arg-type]
                key=key,
                label=str(stats["label"]),
                total_issues=total,
                complete_issues=complete,
                partial_issues=partial,
                skeleton_issues=skeleton,
                completeness_pct=pct,
                top_missing_category=top_gap,
            )
        )

    if dimension == "decade":
        items.sort(key=lambda d: (d.key == "Unknown", d.key))
    else:
        items.sort(key=lambda d: (-d.total_issues, d.label.lower()))
    return items


def _load_credit_masks(
    conn: sqlite3.Connection,
    sc_cols: set[str],
    ct_cols: set[str],
    story_cols: set[str],
) -> tuple[bytearray | dict[int, int], int]:
    """Stream gcd_story_credit into a compact 6-bit role mask per story_id."""
    ct_masks: dict[int, int] = {}
    for ct_id, ct_name in conn.execute("SELECT id, name FROM gcd_credit_type").fetchall():
        mask = expand_credit_type_mask(str(ct_name or ""))
        if mask:
            ct_masks[int(ct_id)] = mask

    max_row = conn.execute("SELECT MAX(id) FROM gcd_story").fetchone()
    max_story_id = int(max_row[0]) if max_row and max_row[0] is not None else 0

    if 0 <= max_story_id <= _MAX_BYTEARRAY_STORY_ID:
        credit_masks: bytearray | dict[int, int] = bytearray(max_story_id + 1)
        is_array = True
        arr_len = max_story_id + 1
    else:
        credit_masks = {}
        is_array = False
        arr_len = 0

    if not ct_masks:
        return credit_masks, arr_len

    cur = conn.cursor()
    cur.row_factory = None
    cur.execute(
        f"""
        SELECT sc.story_id, sc.credit_type_id
        FROM gcd_story_credit sc
        WHERE {"+sc.deleted = 0" if "deleted" in sc_cols else "1 = 1"}
        """
    )
    while True:
        batch = cur.fetchmany(_CREDIT_BATCH_SIZE)
        if not batch:
            break
        if is_array:
            arr = credit_masks  # type: ignore[assignment]
            for sid, ctid in batch:
                m = ct_masks.get(int(ctid), 0)
                if m and 0 <= sid < arr_len:
                    arr[sid] |= m
        else:
            d = credit_masks  # type: ignore[assignment]
            for sid, ctid in batch:
                m = ct_masks.get(int(ctid), 0)
                if m:
                    sid_i = int(sid)
                    d[sid_i] = d.get(sid_i, 0) | m

    return credit_masks, arr_len


def _iter_tuple_batches(
    cursor: sqlite3.Cursor,
    batch_size: int = _BATCH_SIZE,
) -> Iterator[tuple[Any, ...]]:
    while True:
        batch = cursor.fetchmany(batch_size)
        if not batch:
            break
        for row in batch:
            yield row


def _push_top_heap(
    heap: list[tuple[float, int, ImpactTarget]],
    score: float,
    iid: int,
    target_obj: ImpactTarget,
    max_size: int = 50,
) -> None:
    heap_key = (score, -iid)
    if len(heap) < max_size:
        heapq.heappush(heap, (score, -iid, target_obj))
    elif heap_key > (heap[0][0], heap[0][1]):
        heapq.heapreplace(heap, (score, -iid, target_obj))


def run_audit_snapshot(
    dump_path: Path | str,
    workbench_db_path: Path | str,
    dump_date: str | None = None,
    *,
    base_dir: Path | str | None = None,
) -> AuditSnapshotSummary:
    """Analyze a read-only GCD SQLite dump and persist completeness snapshot + impact targets."""
    resolved_dump = validate_safe_path(dump_path, base_dir=base_dir, must_exist=True)
    resolved_wb = validate_safe_path(workbench_db_path, base_dir=base_dir, must_exist=False)

    conn = open_gcd_readonly(resolved_dump, base_dir=base_dir)
    try:
        report = inspect_connection_schema(conn, dump_filename=resolved_dump.name)
        if not report["compatible"]:
            raise SchemaCompatibilityError(
                "Cannot run audit: GCD dump schema is incompatible.",
                report=report,
            )

        pub_cols = get_usable_columns(report, "gcd_publisher")
        ser_cols = get_usable_columns(report, "gcd_series")
        iss_cols = get_usable_columns(report, "gcd_issue")
        story_cols = get_usable_columns(report, "gcd_story")
        country_cols = get_usable_columns(report, "stddata_country")
        sc_cols = get_usable_columns(report, "gcd_story_credit")
        ct_cols = get_usable_columns(report, "gcd_credit_type")

        countries: dict[int, tuple[str, str]] = {}
        if country_cols:
            for cid, code, cname in conn.execute(
                "SELECT id, code, name FROM stddata_country"
            ).fetchall():
                countries[int(cid)] = (str(code or "unknown").lower(), str(cname or "Unknown"))

        publishers: dict[int, tuple[str, int | None]] = {}
        pub_country_expr = "p.country_id" if "country_id" in pub_cols else "NULL"
        pub_notes_expr = (
            "COALESCE(p.notes, '')"
            if "notes" in set(report["tables"].get("gcd_publisher", {}).get("columns", []))
            else "''"
        )
        for pid, pname, p_cid, p_notes in conn.execute(
            f"SELECT p.id, p.name, {pub_country_expr}, {pub_notes_expr} FROM gcd_publisher p WHERE {_not_deleted('p', pub_cols)}"
        ).fetchall():
            cid_int = int(p_cid) if p_cid is not None else None
            ctry_code = countries[cid_int][0] if cid_int is not None and cid_int in countries else ""
            formatted_name = format_publisher_display_name(
                str(pname),
                notes=str(p_notes or ""),
                country_code=ctry_code,
            )
            publishers[int(pid)] = (formatted_name, cid_int)
        total_publishers = len(publishers)

        series_info: dict[int, tuple[str, int, int | None, str, str]] = {}
        ser_yb_expr = "s.year_began" if "year_began" in ser_cols else "NULL"
        ser_cid_expr = "s.country_id" if "country_id" in ser_cols else "NULL"
        for sid, sname, pid, yb, s_cid in conn.execute(
            f"""
            SELECT s.id, s.name, s.publisher_id, {ser_yb_expr}, {ser_cid_expr}
            FROM gcd_series s
            WHERE {_not_deleted('s', ser_cols)}
            """
        ).fetchall():
            pid_int = int(pid)
            pub = publishers.get(pid_int)
            if pub is None:
                continue
            ctry_id = int(s_cid) if s_cid is not None else pub[1]
            ctry_key, ctry_name = (
                countries.get(ctry_id, ("unknown", "Unknown"))
                if ctry_id is not None
                else ("unknown", "Unknown")
            )
            series_info[int(sid)] = (
                str(sname),
                pid_int,
                int(yb) if yb is not None else None,
                ctry_key,
                ctry_name,
            )
        total_series = len(series_info)

        story_types: dict[int, str] = {}
        for st_id, st_name in conn.execute("SELECT id, name FROM gcd_story_type").fetchall():
            story_types[int(st_id)] = str(st_name or "other").strip().lower()

        has_story_credit_table = bool(sc_cols and ct_cols)
        if has_story_credit_table:
            credit_masks, credit_masks_len = _load_credit_masks(conn, sc_cols, ct_cols, story_cols)
        else:
            credit_masks, credit_masks_len = {}, 0

        issue_cur = conn.cursor()
        issue_cur.row_factory = None
        issue_cur.execute(
            f"""
            SELECT
                i.id,
                i.series_id,
                i.number,
                {_col_expr("i", iss_cols, "publication_date", "''")},
                {_col_expr("i", iss_cols, "key_date", "''")},
                {_col_expr("i", iss_cols, "price", "''")},
                {_col_expr("i", iss_cols, "page_count", "NULL")},
                {_col_expr("i", iss_cols, "page_count_uncertain", "0")},
                {_col_expr("i", iss_cols, "indicia_publisher_id", "NULL")},
                {_col_expr("i", iss_cols, "barcode", "''")},
                {_col_expr("i", iss_cols, "no_barcode", "0")},
                {_col_expr("i", iss_cols, "isbn", "''")},
                {_col_expr("i", iss_cols, "no_isbn", "0")},
                {_col_expr("i", iss_cols, "is_indexed", "NULL")}
            FROM gcd_issue i
            WHERE {_not_deleted("i", iss_cols)}
            ORDER BY i.id ASC
            """
        )

        story_cur = conn.cursor()
        story_cur.row_factory = None
        story_cur.execute(
            f"""
            SELECT
                gs.id,
                gs.issue_id,
                {_col_expr("gs", story_cols, "type_id", "NULL")},
                {_col_expr("gs", story_cols, "page_count", "NULL")},
                {_col_expr("gs", story_cols, "page_count_uncertain", "0")},
                {_col_expr("gs", story_cols, "script", "''")},
                {_col_expr("gs", story_cols, "pencils", "''")},
                {_col_expr("gs", story_cols, "inks", "''")},
                {_col_expr("gs", story_cols, "colors", "''")},
                {_col_expr("gs", story_cols, "letters", "''")},
                {_col_expr("gs", story_cols, "editing", "''")},
                {_col_expr("gs", story_cols, "no_script", "0")},
                {_col_expr("gs", story_cols, "no_pencils", "0")},
                {_col_expr("gs", story_cols, "no_inks", "0")},
                {_col_expr("gs", story_cols, "no_colors", "0")},
                {_col_expr("gs", story_cols, "no_letters", "0")},
                {_col_expr("gs", story_cols, "no_editing", "0")},
                {_col_expr("gs", story_cols, "genre", "''")},
                {_col_expr("gs", story_cols, "characters", "''")},
                {_col_expr("gs", story_cols, "synopsis", "''")}
            FROM gcd_story gs
            WHERE {_not_deleted("gs", story_cols)}
            ORDER BY gs.issue_id ASC
            """
        )

        story_iter = _iter_tuple_batches(story_cur)
        curr_story = next(story_iter, None)

        has_indicia_col = "indicia_publisher_id" in iss_cols
        has_barcode_col = "barcode" in iss_cols
        has_isbn_col = "isbn" in iss_cols

        total_stories = 0
        total_issues = 0
        complete_issues = 0
        partial_issues = 0
        skeleton_issues = 0
        gcd_idx_counts: dict[int, int] = {0: 0, 1: 0, 2: 0, 3: 0, 10: 0}
        gap_missing_counts = [0] * len(GAP_ORDER)
        gap_applicable_counts = [0] * len(GAP_ORDER)

        series_totals: Counter[int] = Counter()
        series_completes: Counter[int] = Counter()
        series_full_10: Counter[int] = Counter()

        def _new_bucket(label: str) -> dict[str, Any]:
            return {
                "label": label,
                "total": 0,
                "complete": 0,
                "partial": 0,
                "skeleton": 0,
                "gaps": Counter(),
            }

        pub_buckets: dict[str, dict[str, Any]] = {}
        dec_buckets: dict[str, dict[str, Any]] = {}
        country_buckets: dict[str, dict[str, Any]] = {}

        # Compact incomplete records for Pass 2:
        # (iid, sid, pid, number_s, pub_date_s, year, status_code, missing_mask, gcd_is_indexed, head_flags)
        incomplete_records: list[tuple[int, int, int, str, str, int | None, int, int, int, int]] = []
        issue_stories: list[tuple[Any, ...]] = []

        for irow in _iter_tuple_batches(issue_cur):
            iid = int(irow[0])
            sid = int(irow[1])

            while curr_story is not None and int(curr_story[1]) < iid:
                curr_story = next(story_iter, None)

            issue_stories.clear()
            while curr_story is not None and int(curr_story[1]) == iid:
                total_stories += 1
                type_id = curr_story[2]
                stype = story_types.get(int(type_id), "other") if type_id is not None else "other"
                issue_stories.append(
                    (
                        int(curr_story[0]),
                        stype,
                        curr_story[3],
                        bool(int(curr_story[4] or 0)),
                        curr_story[5],
                        curr_story[6],
                        curr_story[7],
                        curr_story[8],
                        curr_story[9],
                        curr_story[10],
                        bool(int(curr_story[11] or 0)),
                        bool(int(curr_story[12] or 0)),
                        bool(int(curr_story[13] or 0)),
                        bool(int(curr_story[14] or 0)),
                        bool(int(curr_story[15] or 0)),
                        bool(int(curr_story[16] or 0)),
                        curr_story[17],
                        curr_story[18],
                        curr_story[19],
                    )
                )
                curr_story = next(story_iter, None)

            s_info = series_info.get(sid)
            if s_info is None:
                continue

            _, pid, ser_yb, ctry_key, ctry_name = s_info
            pub_name = publishers[pid][0]

            status_code, missing_mask, applicable_mask, year, _, _, _ = evaluate_issue_fast(
                is_indexed=irow[13],
                page_count=irow[6],
                page_count_uncertain=irow[7],
                publication_date=irow[3],
                key_date=irow[4],
                price=irow[5],
                indicia_publisher_id=irow[8],
                barcode=irow[9],
                no_barcode=irow[10],
                isbn=irow[11],
                no_isbn=irow[12],
                series_year_began=ser_yb,
                stories=issue_stories,
                credit_masks=credit_masks,
                credit_masks_len=credit_masks_len,
                has_story_credit_table=has_story_credit_table,
                has_indicia_col=has_indicia_col,
                has_barcode_col=has_barcode_col,
                has_isbn_col=has_isbn_col,
            )

            raw_idx = irow[13]
            if raw_idx is not None:
                gcd_idx = int(raw_idx)
            else:
                gcd_idx = 0 if status_code == STATUS_SKELETON else 2

            if gcd_idx in gcd_idx_counts:
                gcd_idx_counts[gcd_idx] += 1
            else:
                # Unknown non-zero status code falls into partial bucket
                gcd_idx_counts[2] += 1

            total_issues += 1
            series_totals[sid] += 1
            if gcd_idx == 10:
                series_full_10[sid] += 1

            if status_code == STATUS_COMPLETE:
                complete_issues += 1
                series_completes[sid] += 1
            elif status_code == STATUS_PARTIAL:
                partial_issues += 1
            else:
                skeleton_issues += 1

            for idx in range(len(GAP_ORDER)):
                bit = 1 << idx
                if applicable_mask & bit:
                    gap_applicable_counts[idx] += 1
                if missing_mask & bit:
                    gap_missing_counts[idx] += 1

            pub_key = str(pid)
            if pub_key not in pub_buckets:
                pub_buckets[pub_key] = _new_bucket(pub_name)

            dec_key = decade_label(year)
            if dec_key not in dec_buckets:
                dec_buckets[dec_key] = _new_bucket(dec_key)

            if ctry_key not in country_buckets:
                country_buckets[ctry_key] = _new_bucket(ctry_name)

            missing_cats = mask_to_categories(missing_mask) if missing_mask else []
            for bucket in (pub_buckets[pub_key], dec_buckets[dec_key], country_buckets[ctry_key]):
                bucket["total"] += 1
                if status_code == STATUS_COMPLETE:
                    bucket["complete"] += 1
                elif status_code == STATUS_PARTIAL:
                    bucket["partial"] += 1
                else:
                    bucket["skeleton"] += 1
                for cat in missing_cats:
                    bucket["gaps"][cat] += 1

            if status_code != STATUS_COMPLETE:
                head_flags = (
                    (1 if (irow[3] and str(irow[3]).strip()) else 0)
                    | (2 if (irow[5] and str(irow[5]).strip()) else 0)
                    | (4 if irow[6] is not None else 0)
                    | (8 if irow[8] is not None else 0)
                )
                incomplete_records.append(
                    (
                        iid,
                        sid,
                        pid,
                        str(irow[2] or ""),
                        str(irow[3] or ""),
                        year,
                        status_code,
                        missing_mask,
                        gcd_idx,
                        head_flags,
                    )
                )

        del credit_masks

        overall_pct = (
            round((complete_issues / total_issues) * 100.0, 1) if total_issues > 0 else 0.0
        )

        full_10 = gcd_idx_counts[10]
        part_2 = gcd_idx_counts[2]
        part_3 = gcd_idx_counts[3]
        cover_1 = gcd_idx_counts[1]
        skel_0 = gcd_idx_counts[0]
        has_official_10 = full_10 > 0

        gcd_official_status = GcdIndexStatusBreakdown(
            full_index_10=full_10,
            partial_no_pages_2=part_2,
            partial_ten_percent_3=part_3,
            cover_only_1=cover_1,
            skeleton_0=skel_0,
            gcd_full_index_pct=round((full_10 / total_issues) * 100.0, 1)
            if total_issues > 0
            else 0.0,
            gcd_partial_pct=round(((part_2 + part_3 + cover_1) / total_issues) * 100.0, 1)
            if total_issues > 0
            else 0.0,
            gcd_skeleton_pct=round((skel_0 / total_issues) * 100.0, 1)
            if total_issues > 0
            else 0.0,
        )

        field_gaps: list[FieldGapMetric] = []
        for idx, cat in enumerate(GAP_ORDER):
            app_total = gap_applicable_counts[idx]
            miss_count = gap_missing_counts[idx]
            if app_total == 0 and miss_count == 0:
                continue
            miss_pct = round((miss_count / app_total) * 100.0, 1) if app_total > 0 else 0.0
            field_gaps.append(
                FieldGapMetric(
                    category=cat,
                    label=GAP_CATEGORY_LABELS.get(cat, cat.value),
                    missing_count=miss_count,
                    applicable_total=app_total,
                    missing_pct=min(100.0, miss_pct),
                )
            )
        field_gaps.sort(key=lambda g: (-g.missing_pct, -g.missing_count, g.category.value))

        analyzed_at = datetime.now(timezone.utc)
        snapshot_id = f"snap-{analyzed_at.strftime('%Y%m%dT%H%M%SZ')}-{uuid4().hex[:6]}"

        top_heap: list[tuple[float, int, ImpactTarget]] = []
        backlog_heap: list[tuple[float, int, ImpactTarget]] = []
        precision_heap: list[tuple[float, int, ImpactTarget]] = []
        cat_json_cache: dict[int, str] = {}

        def _get_cat_json(mask: int) -> str:
            cached = cat_json_cache.get(mask)
            if cached is None:
                cached = json.dumps([c.value for c in mask_to_categories(mask)])
                cat_json_cache[mask] = cached
            return cached

        def _generate_target_batches() -> Iterator[list[tuple[object, ...]]]:
            batch: list[tuple[object, ...]] = []
            for (
                iid,
                sid,
                pid,
                number_s,
                pub_date_s,
                yr,
                st_code,
                m_mask,
                gcd_idx,
                head_flags,
            ) in incomplete_records:
                s_total = series_totals[sid]
                s_comp = series_completes[sid]
                s_pct = round((s_comp / s_total) * 100.0, 1) if s_total > 0 else 0.0

                if has_official_10:
                    p_mode: Literal["backlog", "precision"] = (
                        "precision" if gcd_idx == 10 else "backlog"
                    )
                else:
                    p_mode = (
                        "precision"
                        if (gcd_idx == 1 and st_code != STATUS_SKELETON)
                        else "backlog"
                    )

                if p_mode == "precision":
                    score, effort, rationale = score_impact_fast(
                        st_code,
                        m_mask,
                        series_completeness_pct=s_pct,
                        series_total_issues=s_total,
                        series_complete_issues=s_comp,
                    )
                    effective_series_pct = s_pct
                else:
                    s_full10 = series_full_10[sid]
                    s_full10_pct = (
                        round((s_full10 / s_total) * 100.0, 1) if s_total > 0 else 0.0
                    )
                    score, effort, rationale = score_backlog_fast(
                        st_code,
                        m_mask,
                        gcd_idx,
                        series_full_10_pct=s_full10_pct,
                        series_total_issues=s_total,
                        series_full_10_issues=s_full10,
                        year=yr,
                        has_pub_date=bool(head_flags & 1),
                        has_price=bool(head_flags & 2),
                        has_page_count=bool(head_flags & 4),
                        has_indicia=bool(head_flags & 8),
                    )
                    effective_series_pct = s_full10_pct if has_official_10 else s_pct

                series_name, pid, _, ctry_key, ctry_name = series_info[sid]
                pub_name = publishers[pid][0]
                url = f"https://www.comics.org/issue/{iid}/"
                dec = decade_label(yr)
                status_val = STATUS_FROM_CODE[st_code]

                def _make_target() -> ImpactTarget:
                    return ImpactTarget(
                        gcd_issue_id=iid,
                        gcd_series_id=sid,
                        publisher_name=pub_name,
                        country_code=ctry_key,
                        country_name=ctry_name,
                        series_name=series_name,
                        issue_number=number_s,
                        publication_date=pub_date_s,
                        year=yr,
                        completeness_status=status_val,
                        gcd_is_indexed=gcd_idx,
                        priority_mode=p_mode,
                        missing_categories=mask_to_categories(m_mask),
                        series_completeness_pct=effective_series_pct,
                        series_total_issues=s_total,
                        impact_score=score,
                        effort_tier=effort,
                        rationale=rationale,
                        comics_org_url=url,
                    )

                needs_obj = (
                    len(top_heap) < 50
                    or (score, -iid) > (top_heap[0][0], top_heap[0][1])
                    or (
                        p_mode == "backlog"
                        and (
                            len(backlog_heap) < 50
                            or (score, -iid) > (backlog_heap[0][0], backlog_heap[0][1])
                        )
                    )
                    or (
                        p_mode == "precision"
                        and (
                            len(precision_heap) < 50
                            or (score, -iid) > (precision_heap[0][0], precision_heap[0][1])
                        )
                    )
                )
                if needs_obj:
                    target_obj = _make_target()
                    _push_top_heap(top_heap, score, iid, target_obj)
                    if p_mode == "backlog":
                        _push_top_heap(backlog_heap, score, iid, target_obj)
                    else:
                        _push_top_heap(precision_heap, score, iid, target_obj)

                batch.append(
                    (
                        snapshot_id,
                        iid,
                        sid,
                        pid,
                        pub_name,
                        ctry_key,
                        ctry_name,
                        series_name,
                        number_s,
                        pub_date_s,
                        yr,
                        dec,
                        status_val.value,
                        gcd_idx,
                        p_mode,
                        _get_cat_json(m_mask),
                        effective_series_pct,
                        s_total,
                        score,
                        effort.value,
                        rationale,
                        url,
                    )
                )
                if len(batch) >= _BATCH_SIZE:
                    yield batch
                    batch = []
            if batch:
                yield batch

        summary_placeholder = AuditSnapshotSummary(
            snapshot_id=snapshot_id,
            dump_filename=resolved_dump.name,
            dump_date=dump_date,
            analyzed_at=analyzed_at,
            total_publishers=total_publishers,
            total_series=total_series,
            total_issues=total_issues,
            total_stories=total_stories,
            complete_issues=complete_issues,
            partial_issues=partial_issues,
            skeleton_issues=skeleton_issues,
            overall_completeness_pct=overall_pct,
            gcd_official_status=gcd_official_status,
            field_gaps=field_gaps,
            by_publisher=_build_dimension_breakdowns("publisher", pub_buckets),
            by_decade=_build_dimension_breakdowns("decade", dec_buckets),
            by_country=_build_dimension_breakdowns("country", country_buckets),
            top_impact_targets=[],
            top_backlog_targets=[],
            top_precision_targets=[],
        )

        def _build_final_summary() -> AuditSnapshotSummary:
            return summary_placeholder.model_copy(
                update={
                    "top_impact_targets": [
                        item[2] for item in sorted(top_heap, key=lambda x: (-x[0], -x[1]))
                    ],
                    "top_backlog_targets": [
                        item[2] for item in sorted(backlog_heap, key=lambda x: (-x[0], -x[1]))
                    ],
                    "top_precision_targets": [
                        item[2] for item in sorted(precision_heap, key=lambda x: (-x[0], -x[1]))
                    ],
                }
            )

        return save_audit_snapshot(
            resolved_wb,
            _build_final_summary,
            _generate_target_batches(),
            base_dir=base_dir,
        )
    except sqlite3.Error as exc:
        raise AuditError(f"Failed while auditing GCD dump: {exc}") from exc
    finally:
        conn.close()
