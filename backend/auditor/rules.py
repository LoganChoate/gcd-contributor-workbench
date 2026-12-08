"""Completeness classification, gap detection, and impact scoring rules."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from backend.gcd_db.connection import CREDIT_ROLE_BITS
from shared.schemas.models import CompletenessStatus, EffortTier, GapCategory

_YEAR_RE = re.compile(r"\b(18\d{2}|19\d{2}|20\d{2})\b")
_CREDIT_ROLES: tuple[str, ...] = ("script", "pencils", "inks", "colors", "letters", "editing")

GAP_CATEGORY_LABELS: dict[GapCategory, str] = {
    GapCategory.UNINDEXED: "Unindexed / Skeleton Issues",
    GapCategory.MISSING_PAGE_COUNT: "Missing Page Count",
    GapCategory.MISSING_BARCODE_OR_ISBN: "Missing Barcode / ISBN",
    GapCategory.MISSING_PUBLICATION_DATE: "Missing Publication Date",
    GapCategory.MISSING_PRICE: "Missing Cover Price",
    GapCategory.MISSING_INDICIA_PUBLISHER: "Missing Indicia Publisher",
    GapCategory.UNLINKED_CREATORS: "Unlinked Plain-Text Creators",
    GapCategory.MISSING_STORY_CREDITS: "Missing Story Credits",
    GapCategory.MISSING_SYNOPSIS: "Missing Story Synopsis",
    GapCategory.MISSING_CHARACTERS_OR_GENRE: "Missing Characters or Genre",
    GapCategory.PAGE_TOTAL_MISMATCH: "Sequence vs Issue Page Mismatch",
}

GAP_ORDER: tuple[GapCategory, ...] = tuple(GapCategory)
GAP_BIT: dict[GapCategory, int] = {cat: (1 << idx) for idx, cat in enumerate(GAP_ORDER)}
STATUS_COMPLETE = 0
STATUS_PARTIAL = 1
STATUS_SKELETON = 2
STATUS_FROM_CODE: dict[int, CompletenessStatus] = {
    STATUS_COMPLETE: CompletenessStatus.COMPLETE,
    STATUS_PARTIAL: CompletenessStatus.PARTIAL,
    STATUS_SKELETON: CompletenessStatus.SKELETON,
}


@dataclass(frozen=True)
class IssueEvaluation:
    status: CompletenessStatus
    missing_categories: list[GapCategory]
    missing_field_descriptions: list[str]
    applicable_categories: set[GapCategory]
    year: int | None
    decade: str


def extract_issue_year(
    key_date: str | None,
    publication_date: str | None,
    series_year_began: int | None = None,
) -> int | None:
    """Extract a 4-digit publication year from key_date, publication_date, or series fallback."""
    for candidate in (key_date or "", publication_date or ""):
        stripped = candidate.strip()
        if len(stripped) >= 4 and stripped[:4].isdigit():
            yr = int(stripped[:4])
            if 1800 <= yr <= 2100:
                return yr
        match = _YEAR_RE.search(stripped)
        if match:
            return int(match.group(1))
    if series_year_began is not None and 1800 <= int(series_year_began) <= 2100:
        return int(series_year_began)
    return None


def decade_label(year: int | None) -> str:
    """Format a publication year into a decade bucket label (e.g. '1980s')."""
    if year is None:
        return "Unknown"
    return f"{(year // 10) * 10}s"


def normalize_decade_filter(decade: str) -> str:
    """Normalize decade query inputs like '1980' or '1980s' to '1980s'."""
    cleaned = decade.strip()
    if cleaned.lower() == "unknown":
        return "Unknown"
    if cleaned.isdigit() and len(cleaned) == 4:
        return f"{(int(cleaned) // 10) * 10}s"
    if cleaned.lower().endswith("s") and cleaned[:-1].isdigit() and len(cleaned[:-1]) == 4:
        return f"{(int(cleaned[:-1]) // 10) * 10}s"
    return cleaned


def _has_real_credit_text(value: Any) -> bool:
    if not value:
        return False
    cleaned = str(value).strip()
    return bool(cleaned) and cleaned != "?" and cleaned.lower() != "none"


def mask_to_categories(mask: int) -> list[GapCategory]:
    """Decode a bitmask of GapCategory flags into an ordered list."""
    return [cat for idx, cat in enumerate(GAP_ORDER) if mask & (1 << idx)]


def evaluate_issue_fast(
    *,
    is_indexed: Any,
    page_count: Any,
    page_count_uncertain: Any,
    publication_date: Any,
    key_date: Any,
    price: Any,
    indicia_publisher_id: Any,
    barcode: Any,
    no_barcode: Any,
    isbn: Any,
    no_isbn: Any,
    series_year_began: int | None,
    stories: Sequence[tuple[Any, ...]],
    credit_masks: bytearray | Mapping[int, int],
    credit_masks_len: int,
    has_story_credit_table: bool,
    has_indicia_col: bool,
    has_barcode_col: bool,
    has_isbn_col: bool,
) -> tuple[int, int, int, int | None, int, float, float]:
    """Fast zero-dict evaluation returning (status_code, missing_mask, applicable_mask, year, missing_role_mask, story_sum, issue_pages_f).

    Each tuple in `stories` must have layout:
    (story_id, story_type_lower, page_count, page_count_uncertain,
     script, pencils, inks, colors, letters, editing,
     no_script, no_pencils, no_inks, no_colors, no_letters, no_editing,
     genre, characters, synopsis)
    """
    year = extract_issue_year(key_date, publication_date, series_year_began=series_year_began)

    missing_mask = 0
    applicable_mask = (
        GAP_BIT[GapCategory.UNINDEXED]
        | GAP_BIT[GapCategory.MISSING_PAGE_COUNT]
        | GAP_BIT[GapCategory.MISSING_PUBLICATION_DATE]
        | GAP_BIT[GapCategory.MISSING_PRICE]
    )
    if has_indicia_col:
        applicable_mask |= GAP_BIT[GapCategory.MISSING_INDICIA_PUBLISHER]

    has_stories = len(stories) > 0
    is_skeleton = (is_indexed is not None and int(is_indexed) == 0) or not has_stories
    if is_skeleton:
        missing_mask |= GAP_BIT[GapCategory.UNINDEXED]

    page_uncertain = bool(int(page_count_uncertain or 0))
    if page_count is None and not page_uncertain:
        missing_mask |= GAP_BIT[GapCategory.MISSING_PAGE_COUNT]

    if has_barcode_col or has_isbn_col:
        if year is None or year >= 1976:
            applicable_mask |= GAP_BIT[GapCategory.MISSING_BARCODE_OR_ISBN]
            has_barcode = bool(barcode and str(barcode).strip()) or bool(int(no_barcode or 0))
            has_isbn = bool(isbn and str(isbn).strip()) or bool(int(no_isbn or 0))
            if not has_barcode and not has_isbn:
                missing_mask |= GAP_BIT[GapCategory.MISSING_BARCODE_OR_ISBN]

    if not (publication_date and str(publication_date).strip()):
        missing_mask |= GAP_BIT[GapCategory.MISSING_PUBLICATION_DATE]

    if not (price and str(price).strip()):
        missing_mask |= GAP_BIT[GapCategory.MISSING_PRICE]

    if has_indicia_col and indicia_publisher_id is None:
        missing_mask |= GAP_BIT[GapCategory.MISSING_INDICIA_PUBLISHER]

    missing_role_mask = 0
    story_sum = 0.0
    issue_pages_f = float(page_count) if page_count is not None else 0.0

    if has_stories:
        has_relevant = False
        has_narrative = False
        has_unlinked_text = False
        missing_synopsis = False
        missing_char_or_genre = False

        story_pages_count = 0
        any_story_uncertain = False
        is_array = isinstance(credit_masks, bytearray)

        for st in stories:
            sid = int(st[0])
            stype = st[1]
            spages = st[2]
            if spages is not None:
                story_sum += float(spages)
                story_pages_count += 1
            if st[3]:
                any_story_uncertain = True

            if stype in ("comic story", "cover", "text story"):
                has_relevant = True
                if is_array:
                    linked_mask = credit_masks[sid] if sid < credit_masks_len else 0
                else:
                    linked_mask = credit_masks.get(sid, 0)  # type: ignore[union-attr]

                has_named_text = False
                for r_idx in range(6):
                    text_val = st[4 + r_idx]
                    no_flag = bool(st[10 + r_idx])
                    role_bit = 1 << r_idx
                    has_text = _has_real_credit_text(text_val)
                    if has_text:
                        has_named_text = True
                    if not no_flag and not (linked_mask & role_bit) and not has_text:
                        missing_role_mask |= role_bit

                if has_story_credit_table and has_named_text and linked_mask == 0:
                    has_unlinked_text = True

                if stype in ("comic story", "text story"):
                    has_narrative = True
                    if not (st[18] and str(st[18]).strip()):
                        missing_synopsis = True
                    if not (st[16] and str(st[16]).strip()) or not (
                        st[17] and str(st[17]).strip()
                    ):
                        missing_char_or_genre = True

        if has_relevant:
            applicable_mask |= GAP_BIT[GapCategory.MISSING_STORY_CREDITS]
            if has_story_credit_table:
                applicable_mask |= GAP_BIT[GapCategory.UNLINKED_CREATORS]
        if has_narrative:
            applicable_mask |= GAP_BIT[GapCategory.MISSING_SYNOPSIS]
            applicable_mask |= GAP_BIT[GapCategory.MISSING_CHARACTERS_OR_GENRE]

        if has_unlinked_text:
            missing_mask |= GAP_BIT[GapCategory.UNLINKED_CREATORS]
        if missing_role_mask:
            missing_mask |= GAP_BIT[GapCategory.MISSING_STORY_CREDITS]
        if missing_synopsis:
            missing_mask |= GAP_BIT[GapCategory.MISSING_SYNOPSIS]
        if missing_char_or_genre:
            missing_mask |= GAP_BIT[GapCategory.MISSING_CHARACTERS_OR_GENRE]

        if page_count is not None and not page_uncertain and story_pages_count > 0:
            applicable_mask |= GAP_BIT[GapCategory.PAGE_TOTAL_MISMATCH]
            all_have_pages = story_pages_count == len(stories)
            if (
                all_have_pages
                and not any_story_uncertain
                and abs(story_sum - issue_pages_f) > 0.01
            ) or (story_sum > issue_pages_f + 0.01):
                missing_mask |= GAP_BIT[GapCategory.PAGE_TOTAL_MISMATCH]

    if is_skeleton:
        status_code = STATUS_SKELETON
    elif missing_mask == 0:
        status_code = STATUS_COMPLETE
    else:
        status_code = STATUS_PARTIAL

    return (
        status_code,
        missing_mask,
        applicable_mask,
        year,
        missing_role_mask,
        story_sum,
        issue_pages_f,
    )


def evaluate_issue_completeness(
    issue: dict[str, Any],
    stories: list[dict[str, Any]],
    linked_roles_by_story: dict[int, set[str]],
    *,
    has_story_credit_table: bool,
    has_indicia_col: bool,
    has_barcode_col: bool,
    has_isbn_col: bool,
    series_year_began: int | None = None,
) -> IssueEvaluation:
    """Classify a single non-deleted GCD issue and identify its gap categories."""
    credit_masks: dict[int, int] = {}
    for sid, roles in linked_roles_by_story.items():
        mask = 0
        for r in roles:
            mask |= CREDIT_ROLE_BITS.get(r, 0)
        credit_masks[sid] = mask

    story_tuples = [
        (
            int(s["id"]),
            str(s.get("story_type_name") or "").strip().lower(),
            s.get("page_count"),
            bool(int(s.get("page_count_uncertain") or 0)),
            s.get("script"),
            s.get("pencils"),
            s.get("inks"),
            s.get("colors"),
            s.get("letters"),
            s.get("editing"),
            bool(int(s.get("no_script") or 0)),
            bool(int(s.get("no_pencils") or 0)),
            bool(int(s.get("no_inks") or 0)),
            bool(int(s.get("no_colors") or 0)),
            bool(int(s.get("no_letters") or 0)),
            bool(int(s.get("no_editing") or 0)),
            s.get("genre"),
            s.get("characters"),
            s.get("synopsis"),
        )
        for s in stories
    ]

    (
        status_code,
        missing_mask,
        applicable_mask,
        year,
        missing_role_mask,
        story_sum,
        issue_pages_f,
    ) = evaluate_issue_fast(
        is_indexed=issue.get("is_indexed"),
        page_count=issue.get("page_count"),
        page_count_uncertain=issue.get("page_count_uncertain"),
        publication_date=issue.get("publication_date"),
        key_date=issue.get("key_date"),
        price=issue.get("price"),
        indicia_publisher_id=issue.get("indicia_publisher_id"),
        barcode=issue.get("barcode"),
        no_barcode=issue.get("no_barcode"),
        isbn=issue.get("isbn"),
        no_isbn=issue.get("no_isbn"),
        series_year_began=series_year_began,
        stories=story_tuples,
        credit_masks=credit_masks,
        credit_masks_len=0,
        has_story_credit_table=has_story_credit_table,
        has_indicia_col=has_indicia_col,
        has_barcode_col=has_barcode_col,
        has_isbn_col=has_isbn_col,
    )

    missing = mask_to_categories(missing_mask)
    applicable = set(mask_to_categories(applicable_mask))
    descriptions: list[str] = []
    for cat in missing:
        if cat == GapCategory.UNINDEXED:
            descriptions.append("Full sequence-by-sequence index (cover and story breakdown)")
        elif cat == GapCategory.MISSING_PAGE_COUNT:
            descriptions.append("Total issue page count")
        elif cat == GapCategory.MISSING_BARCODE_OR_ISBN:
            descriptions.append("UPC barcode or ISBN")
        elif cat == GapCategory.MISSING_PUBLICATION_DATE:
            descriptions.append("Cover / publication date")
        elif cat == GapCategory.MISSING_PRICE:
            descriptions.append("Cover price with currency")
        elif cat == GapCategory.MISSING_INDICIA_PUBLISHER:
            descriptions.append("Indicia publisher")
        elif cat == GapCategory.UNLINKED_CREATORS:
            descriptions.append("Linked creator records (gcd_story_credit)")
        elif cat == GapCategory.MISSING_STORY_CREDITS:
            ordered_roles = [
                r for idx, r in enumerate(_CREDIT_ROLES) if missing_role_mask & (1 << idx)
            ]
            descriptions.append(f"Story credits ({', '.join(ordered_roles)})")
        elif cat == GapCategory.MISSING_SYNOPSIS:
            descriptions.append("Story synopsis")
        elif cat == GapCategory.MISSING_CHARACTERS_OR_GENRE:
            descriptions.append("Characters and genre")
        elif cat == GapCategory.PAGE_TOTAL_MISMATCH:
            descriptions.append(
                f"Reconciled page count (sequences sum to {story_sum:g} vs issue {issue_pages_f:g})"
            )

    return IssueEvaluation(
        status=STATUS_FROM_CODE[status_code],
        missing_categories=missing,
        missing_field_descriptions=descriptions,
        applicable_categories=applicable,
        year=year,
        decade=decade_label(year),
    )


_HIGH_VALUE_GAP_MASK = (
    GAP_BIT[GapCategory.MISSING_BARCODE_OR_ISBN]
    | GAP_BIT[GapCategory.MISSING_PAGE_COUNT]
    | GAP_BIT[GapCategory.UNLINKED_CREATORS]
    | GAP_BIT[GapCategory.MISSING_STORY_CREDITS]
    | GAP_BIT[GapCategory.PAGE_TOTAL_MISMATCH]
)
_QUICK_WIN_BLOCKER_MASK = (
    GAP_BIT[GapCategory.MISSING_SYNOPSIS] | GAP_BIT[GapCategory.PAGE_TOTAL_MISMATCH]
)


def score_impact_fast(
    status_code: int,
    missing_mask: int,
    *,
    series_completeness_pct: float,
    series_total_issues: int,
    series_complete_issues: int,
) -> tuple[float, EffortTier, str]:
    """Compute effort tier, 0-100 impact score, and rationale from compact bitmasks."""
    missing_count = missing_mask.bit_count()
    if status_code == STATUS_SKELETON:
        effort = EffortTier.DEEP_INDEX
    elif missing_count <= 3 and not (missing_mask & _QUICK_WIN_BLOCKER_MASK):
        effort = EffortTier.QUICK_WIN
    else:
        effort = EffortTier.STANDARD

    series_leverage = (series_completeness_pct / 100.0) * 45.0
    effort_bonus = {
        EffortTier.QUICK_WIN: 25.0,
        EffortTier.STANDARD: 16.0,
        EffortTier.DEEP_INDEX: 10.0,
    }[effort]

    high_count = (missing_mask & _HIGH_VALUE_GAP_MASK).bit_count()
    other_count = missing_count - high_count
    gap_bonus = min(high_count * 4.0 + other_count * 2.0, 20.0)

    momentum_bonus = 0.0
    if series_complete_issues > 0:
        momentum_bonus += 6.0
    if 1 <= series_total_issues <= 12:
        momentum_bonus += 4.0

    score = round(min(100.0, series_leverage + effort_bonus + gap_bonus + momentum_bonus), 1)

    cats = mask_to_categories(missing_mask)
    gap_names = ", ".join(c.value.replace("_", " ") for c in cats[:3])
    if len(cats) > 3:
        gap_names += f" (+{len(cats) - 3} more)"

    status_word = STATUS_FROM_CODE[status_code].value.title()
    if series_complete_issues > 0:
        rationale = (
            f"Series is {series_completeness_pct:.1f}% complete "
            f"({series_complete_issues}/{series_total_issues} issues); "
            f"gaps: {gap_names}."
        )
    else:
        rationale = (
            f"{status_word} issue in a {series_total_issues}-issue series; "
            f"gaps: {gap_names}."
        )

    return score, effort, rationale


_GCD_STATUS_LABELS: dict[int, str] = {
    0: "Skeleton (0)",
    1: "Cover Only (1)",
    2: "Partial - No Pages (2)",
    3: "Partial - 10% (3)",
    10: "Full Index (10)",
}


def score_backlog_fast(
    status_code: int,
    missing_mask: int,
    gcd_is_indexed: int,
    *,
    series_full_10_pct: float,
    series_total_issues: int,
    series_full_10_issues: int,
    year: int | None,
    has_pub_date: bool,
    has_price: bool,
    has_page_count: bool,
    has_indicia: bool,
) -> tuple[float, EffortTier, str]:
    """Compute effort tier, 0-100 backlog score, and rationale for unindexed/partial GCD issues."""
    if gcd_is_indexed == 0 or status_code == STATUS_SKELETON:
        effort = EffortTier.DEEP_INDEX
    elif gcd_is_indexed in (2, 3) and missing_mask.bit_count() <= 3:
        effort = EffortTier.QUICK_WIN
    else:
        effort = EffortTier.STANDARD

    series_leverage = (series_full_10_pct / 100.0) * 45.0

    if gcd_is_indexed in (2, 3):
        proximity_bonus = 25.0
    elif gcd_is_indexed == 1:
        proximity_bonus = 18.0
    else:
        proximity_bonus = 10.0

    visibility_bonus = 0.0
    if series_total_issues >= 12:
        visibility_bonus += 10.0
    elif series_total_issues >= 4:
        visibility_bonus += 7.0
    elif series_total_issues >= 2:
        visibility_bonus += 4.0

    if series_full_10_issues > 0:
        visibility_bonus += 6.0

    if year is not None:
        visibility_bonus += 4.0 if year <= 1999 else 3.0

    head_start = (
        (3.0 if has_pub_date else 0.0)
        + (2.0 if has_price else 0.0)
        + (3.0 if has_page_count else 0.0)
        + (2.0 if has_indicia else 0.0)
    )

    score = round(min(100.0, series_leverage + proximity_bonus + visibility_bonus + head_start), 1)

    status_label = _GCD_STATUS_LABELS.get(gcd_is_indexed, f"Status ({gcd_is_indexed})")
    if series_full_10_issues > 0:
        rationale = (
            f"GCD {status_label}; series is {series_full_10_pct:.1f}% officially indexed "
            f"({series_full_10_issues}/{series_total_issues} full-index issues)."
        )
    else:
        rationale = (
            f"GCD {status_label} in a {series_total_issues}-issue series; "
            f"needs full sequence indexing."
        )

    return score, effort, rationale


def score_impact_target(
    evaluation: IssueEvaluation,
    *,
    series_completeness_pct: float,
    series_total_issues: int,
    series_complete_issues: int,
) -> tuple[float, EffortTier, str]:
    """Compute effort tier, 0-100 impact score, and human-readable rationale."""
    status_code = {
        CompletenessStatus.COMPLETE: STATUS_COMPLETE,
        CompletenessStatus.PARTIAL: STATUS_PARTIAL,
        CompletenessStatus.SKELETON: STATUS_SKELETON,
    }[evaluation.status]
    missing_mask = 0
    for cat in evaluation.missing_categories:
        missing_mask |= GAP_BIT[cat]
    return score_impact_fast(
        status_code,
        missing_mask,
        series_completeness_pct=series_completeness_pct,
        series_total_issues=series_total_issues,
        series_complete_issues=series_complete_issues,
    )
