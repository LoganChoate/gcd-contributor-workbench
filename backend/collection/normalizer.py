"""Upfront deterministic normalization & duplicate consolidation for collection rows."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field

from backend.collection.aliases import (
    SERIES_CONTINUITY_ALIASES,
    resolve_publisher_candidates,
)
from backend.collection.parsers import RawCollectionRow

_LEADING_ARTICLE_RE = re.compile(r"^(?:the|a|an)\s+", re.IGNORECASE)
_VERSUS_RE = re.compile(r"\bversus\b", re.IGNORECASE)
_VS_THE_RE = re.compile(r"\bvs\s+the\s+", re.IGNORECASE)
_ROMAN_TOKEN_RE = re.compile(r"\b(ii|iii|iv|vi|vii|viii|ix|x)\b", re.IGNORECASE)
_ROMAN_MAP: dict[str, str] = {
    "ii": "2",
    "iii": "3",
    "iv": "4",
    "vi": "6",
    "vii": "7",
    "viii": "8",
    "ix": "9",
    "x": "10",
}
_NON_ALNUM_RE = re.compile(r"[^\w\s]+", re.UNICODE)
_WS_RE = re.compile(r"\s+")

_VOL_HINT_RE = re.compile(r"(?:,\s*|\s+)(?:vol\.?|v\.?)\s*(\d+)\b", re.IGNORECASE)
_YEAR_RANGE_PAREN_RE = re.compile(
    r"\s*\(\s*(\d{4})(?:\s*[-–]\s*(\d{4}|present))?\s*\)\s*", re.IGNORECASE
)
_PUB_PAREN_RE = re.compile(r"\s*\(([^()]{2,40})\)\s*$")
_TRAILING_FMT_RE = re.compile(r"\s+(TPB|TP|GN|HC)\s*$", re.IGNORECASE)
_ANNUALS_RE = re.compile(r"\bAnnuals\b", re.IGNORECASE)

_YEAR_RE = re.compile(r"\b(18\d{2}|19\d{2}|20\d{2})\b")
_DUAL_ISSUE_RE = re.compile(
    r"^(?P<base>-?\d+(?:\.\d+)?|½)\s*/\s*(?P<legacy>\d+[A-Za-z]?)(?:\s*-?\s*(?P<var>[A-Za-z]{1,4}))?$"
)
_DUAL_VAR_BEFORE_SLASH_RE = re.compile(
    r"^(?P<base>-?\d+)(?P<var>[A-Za-z])\s*/\s*(?P<legacy>\d+)$"
)
_PAREN_NUM_RE = re.compile(r"^\((?P<num>\d+)\)$")
_VARIANT_SUFFIX_RE = re.compile(
    r"^(?P<base>-?\d+(?:\.\d+)?|½|TP|GN)\s*-?\s*(?P<var>[A-Za-z]{1,4})$",
    re.IGNORECASE,
)
_YEAR_NN_RE = re.compile(r"^(?P<yr>\d{4})\s*NN$", re.IGNORECASE)
_HALF_ISSUE_RE = re.compile(r"^(?:1/2|½)(?:\s*-?\s*(?P<var>[A-Za-z]{1,4}))?$")
_VAR_DESC_YEAR_RE = re.compile(r"\b(19\d{2}|20\d{2})\b")


def fold_series_key(series_name: str) -> str:
    """Fold a series title for article-, apostrophe-, punctuation-, and Roman-numeral-tolerant lookup."""
    text = (series_name or "").strip().lower()
    text = text.replace("&", " and ")
    text = _VERSUS_RE.sub("vs", text)
    text = _LEADING_ARTICLE_RE.sub("", text)
    text = _ROMAN_TOKEN_RE.sub(lambda m: _ROMAN_MAP[m.group(1).lower()], text)
    text = text.replace("'", "").replace("\u2019", "")
    text = _NON_ALNUM_RE.sub(" ", text)
    return _WS_RE.sub(" ", text).strip()


def fold_series_lookup_keys(series_name: str) -> list[str]:
    """Return ordered folded lookup keys including 'vs the' -> 'vs' and continuity aliases."""
    primary = fold_series_key(series_name)
    if not primary:
        return []
    keys = [primary]
    vs_collapsed = _VS_THE_RE.sub("vs ", primary)
    if vs_collapsed != primary and vs_collapsed not in keys:
        keys.append(vs_collapsed)
    for alias in SERIES_CONTINUITY_ALIASES.get(primary, ()):
        fk = fold_series_key(alias)
        if fk and fk not in keys:
            keys.append(fk)
    return keys


def normalize_barcode_tokens(raw_barcode: str, raw_isbn: str) -> tuple[str, str, str]:
    """Strip spaces/hyphens and extract (barcode_full, barcode_12_prefix, isbn_clean)."""
    bc = re.sub(r"[\s-]+", "", (raw_barcode or "").strip())
    bc_prefix = bc[:12] if len(bc) >= 15 and bc[:12].isdigit() else ""
    isbn = re.sub(r"[\s-]+", "", (raw_isbn or "").strip()).upper()
    return bc, bc_prefix, isbn


def parse_release_year(raw_date: str) -> int | None:
    """Extract a 4-digit year from Mon DD, YYYY / Mon YYYY / YYYY / YYYY-MM-DD."""
    if not raw_date:
        return None
    m = _YEAR_RE.search(raw_date)
    if not m:
        return None
    yr = int(m.group(1))
    return yr if 1850 <= yr <= 2100 else None


@dataclass
class NormalizedSeriesInfo:
    base_series: str
    folded_key: str
    alt_series: list[str]
    volume_hint: int | None
    year_range_hint: str
    hint_start_year: int | None
    hint_end_year: int | None
    paren_publisher_hint: str
    format_hint: str
    is_annual: bool


def normalize_series_title(raw_series: str) -> NormalizedSeriesInfo:
    """Extract Volume, Year Range, Publisher paren, Format token, and Annual hints from Series."""
    working = _WS_RE.sub(" ", (raw_series or "").strip())
    volume_hint: int | None = None
    year_range_hint = ""
    hint_start_year: int | None = None
    hint_end_year: int | None = None
    paren_pub = ""
    format_hint = ""
    is_annual = False

    # 1. Extract parenthetical year ranges e.g. "(1990-1998)" or "(2000)"
    yr_match = _YEAR_RANGE_PAREN_RE.search(working)
    if yr_match:
        y1 = int(yr_match.group(1))
        if 1900 <= y1 <= 2100:
            y2_raw = yr_match.group(2)
            hint_start_year = y1
            if y2_raw:
                hint_end_year = 2100 if y2_raw.lower() == "present" else int(y2_raw)
                year_range_hint = f"{y1}-{y2_raw}"
            else:
                hint_end_year = y1
                year_range_hint = str(y1)
            working = (working[: yr_match.start()] + " " + working[yr_match.end() :]).strip()

    # 2. Extract volume hint e.g. ", Vol. 1" or "Vol 2"
    vol_match = _VOL_HINT_RE.search(working)
    if vol_match:
        volume_hint = int(vol_match.group(1))
        working = (working[: vol_match.start()] + " " + working[vol_match.end() :]).strip(" ,")

    # 3. Extract trailing parenthetical publisher hint e.g. "(Marvel)", "(Image Comics)"
    pub_match = _PUB_PAREN_RE.search(working)
    if pub_match:
        inner = pub_match.group(1).strip()
        if not inner.isdigit():
            paren_pub = inner
            working = working[: pub_match.start()].strip()

    # 4. Extract trailing format token (TP, TPB, GN, HC)
    fmt_match = _TRAILING_FMT_RE.search(working)
    if fmt_match:
        format_hint = fmt_match.group(1).upper()
        working = working[: fmt_match.start()].strip()

    working = _WS_RE.sub(" ", working).strip(" ,")
    alt_series: list[str] = []

    if _ANNUALS_RE.search(working):
        is_annual = True
        singular = _ANNUALS_RE.sub("Annual", working)
        stripped_annual = _ANNUALS_RE.sub("", working).strip()
        alt_series.extend([singular, stripped_annual])
        working = singular
    elif re.search(r"\bAnnual\b", working, re.IGNORECASE):
        is_annual = True
        stripped_annual = re.sub(r"\s*\bAnnual\b", "", working, flags=re.IGNORECASE).strip()
        if stripped_annual:
            alt_series.append(stripped_annual)

    folded = fold_series_key(working)
    return NormalizedSeriesInfo(
        base_series=working,
        folded_key=folded,
        alt_series=[a for a in alt_series if a],
        volume_hint=volume_hint,
        year_range_hint=year_range_hint,
        hint_start_year=hint_start_year,
        hint_end_year=hint_end_year,
        paren_publisher_hint=paren_pub,
        format_hint=format_hint,
        is_annual=is_annual,
    )


@dataclass
class NormalizedIssueInfo:
    base_issue_number: str
    legacy_number: str
    variant_code: str
    candidate_numbers: list[str]


def normalize_issue_number(
    raw_issue: str,
    variant_description: str,
    release_year: int | None,
    format_raw: str,
    is_annual: bool,
) -> NormalizedIssueInfo:
    """Parse dual/legacy numbers, variant suffixes, special tokens, and blank issues."""
    cleaned = _WS_RE.sub(" ", (raw_issue or "").strip())
    cleaned = cleaned.replace("½", "1/2")
    var_desc = (variant_description or "").strip()

    base = ""
    legacy = ""
    var_code = ""
    candidates: list[str] = []

    if not cleaned:
        # Recover blank issue number from Variant Description, Annual year, or TPB/One-shot
        yr_m = _VAR_DESC_YEAR_RE.search(var_desc)
        if yr_m:
            base = yr_m.group(1)
            candidates.extend([base, "[nn]", "1"])
        elif is_annual and release_year is not None:
            base = str(release_year)
            candidates.extend([base, "1", "[nn]"])
        elif format_raw.strip().lower() in ("trade paperback", "graphic novel", "softcover", "hardcover", "treasury", "squarebound"):
            base = "[nn]"
            candidates.extend(["[nn]", "1", ""])
        else:
            base = "1"
            candidates.extend(["1", "[nn]"])
        return NormalizedIssueInfo(base, legacy, var_code, list(dict.fromkeys(candidates)))

    # 0. Fractional half issue: "½", "½-B", "1/2", "1/2-B"
    m_half = _HALF_ISSUE_RE.match(cleaned)
    if m_half:
        base = "1/2"
        var_code = (m_half.group("var") or "").upper()
        return NormalizedIssueInfo(base, legacy, var_code, list(dict.fromkeys(["1/2", "½", cleaned])))

    # 1. Dual / legacy with variant before slash: "500A/85"
    m_vbs = _DUAL_VAR_BEFORE_SLASH_RE.match(cleaned)
    if m_vbs:
        base = m_vbs.group("base")
        var_code = m_vbs.group("var").upper()
        legacy = m_vbs.group("legacy")
        candidates.extend([base, legacy, cleaned])
        return NormalizedIssueInfo(base, legacy, var_code, list(dict.fromkeys(candidates)))

    # 2. Dual / legacy numbering: "41/456", "51/466 B"
    m_dual = _DUAL_ISSUE_RE.match(cleaned)
    if m_dual:
        base = m_dual.group("base")
        legacy = m_dual.group("legacy")
        var_code = (m_dual.group("var") or "").upper()
        candidates.extend([base, legacy, cleaned])
        return NormalizedIssueInfo(base, legacy, var_code, list(dict.fromkeys(candidates)))

    # 3. Parenthesized issue number: "(30)"
    m_paren = _PAREN_NUM_RE.match(cleaned)
    if m_paren:
        base = m_paren.group("num")
        candidates.extend([base, cleaned])
        yr_m = _VAR_DESC_YEAR_RE.search(var_desc)
        if yr_m:
            candidates.append(yr_m.group(1))
        return NormalizedIssueInfo(base, legacy, var_code, list(dict.fromkeys(candidates)))

    # 4. Year + NN: "1995NN"
    m_ynn = _YEAR_NN_RE.match(cleaned)
    if m_ynn:
        base = m_ynn.group("yr")
        candidates.extend([base, "[nn]", "nn", cleaned])
        return NormalizedIssueInfo(base, legacy, var_code, list(dict.fromkeys(candidates)))

    # 5. Pure "NN"
    if cleaned.upper() == "NN":
        base = "[nn]"
        candidates.extend(["[nn]", "nn", "1"])
        return NormalizedIssueInfo(base, legacy, var_code, list(dict.fromkeys(candidates)))

    # 6. Variant suffix: "1A", "1N", "-1A", "1/2-B", "63B"
    m_var = _VARIANT_SUFFIX_RE.match(cleaned)
    if m_var:
        base = m_var.group("base")
        var_code = m_var.group("var").upper()
        if base.upper() in ("TP", "GN"):
            candidates.extend(["[nn]", "1", base, cleaned])
        else:
            candidates.extend([base, cleaned])
        return NormalizedIssueInfo(base, legacy, var_code, list(dict.fromkeys(candidates)))

    # 7. Standard / decimal / negative / other issue number
    base = cleaned
    candidates.append(cleaned)
    if cleaned.isdigit():
        no_zero = str(int(cleaned))
        if no_zero != cleaned:
            candidates.append(no_zero)
    return NormalizedIssueInfo(base, legacy, var_code, list(dict.fromkeys(candidates)))


@dataclass
class NormalizedCollectionItem:
    item_id: str
    source_rows: list[int] = field(default_factory=list)
    copy_count: int = 1
    raw: RawCollectionRow = field(default_factory=lambda: RawCollectionRow(0))
    series_info: NormalizedSeriesInfo = field(
        default_factory=lambda: normalize_series_title("")
    )
    issue_info: NormalizedIssueInfo = field(
        default_factory=lambda: normalize_issue_number("", "", None, "", False)
    )
    parsed_year: int | None = None
    normalized_publisher: str = ""
    publisher_candidates: list[str] = field(default_factory=list)
    is_imprint_mapped: bool = False
    barcode_full: str = ""
    barcode_prefix: str = ""
    isbn_clean: str = ""


def normalize_and_deduplicate_rows(
    raw_rows: list[RawCollectionRow],
) -> tuple[list[NormalizedCollectionItem], int]:
    """Normalize raw rows upfront and consolidate duplicate physical copies."""
    by_key: dict[tuple[str, str, str, str, str], NormalizedCollectionItem] = {}
    ordered: list[NormalizedCollectionItem] = []
    duplicate_copies = 0

    for r in raw_rows:
        s_info = normalize_series_title(r.series)
        parsed_year = parse_release_year(r.release_date)

        pub_source = r.publisher.strip() or s_info.paren_publisher_hint
        norm_pub, pub_cands, is_imprint = resolve_publisher_candidates(pub_source)
        if s_info.paren_publisher_hint:
            _, p_cands, _ = resolve_publisher_candidates(s_info.paren_publisher_hint)
            for pc in p_cands:
                if pc not in pub_cands:
                    pub_cands.append(pc)
            if not norm_pub and p_cands:
                norm_pub = p_cands[0]

        i_info = normalize_issue_number(
            r.issue,
            r.variant_description,
            parsed_year,
            r.format or s_info.format_hint,
            s_info.is_annual,
        )
        bc_full, bc_prefix, isbn_clean = normalize_barcode_tokens(r.barcode, r.isbn)

        dedup_key = (
            s_info.folded_key,
            r.issue.strip().lower(),
            r.variant_description.strip().lower(),
            norm_pub.lower(),
            r.release_date.strip().lower(),
        )
        existing = by_key.get(dedup_key)
        if existing is not None:
            existing.copy_count += 1
            existing.source_rows.append(r.row_number)
            duplicate_copies += 1
            continue

        item = NormalizedCollectionItem(
            item_id=str(uuid.uuid4()),
            source_rows=[r.row_number],
            copy_count=1,
            raw=r,
            series_info=s_info,
            issue_info=i_info,
            parsed_year=parsed_year,
            normalized_publisher=norm_pub,
            publisher_candidates=pub_cands,
            is_imprint_mapped=is_imprint,
            barcode_full=bc_full,
            barcode_prefix=bc_prefix,
            isbn_clean=isbn_clean,
        )
        by_key[dedup_key] = item
        ordered.append(item)

    return ordered, duplicate_copies
