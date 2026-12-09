"""Upfront deterministic normalization & duplicate consolidation for collection rows."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field

from backend.collection.aliases import (
    SERIES_CONTINUITY_ALIASES,
    normalize_country_hint,
    resolve_publisher_candidates,
)
from backend.collection.parsers import RawCollectionRow

_LEADING_ARTICLE_RE = re.compile(r"^(?:the|a|an)\s+", re.IGNORECASE)
_VERSUS_RE = re.compile(r"\bversus\b", re.IGNORECASE)
_VS_THE_RE = re.compile(r"\bvs\s+the\s+", re.IGNORECASE)
_ABBREV_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bdr\.?(?=\s|$)", re.IGNORECASE), "doctor"),
    (re.compile(r"\bst\.?(?=\s|$)", re.IGNORECASE), "saint"),
    (re.compile(r"\bmt\.?(?=\s|$)", re.IGNORECASE), "mount"),
)
_POSSESSIVE_S_RE = re.compile(r"['\u2019]s\b", re.IGNORECASE)
# Fold Roman numerals II..IX (avoid standalone 'X' which means X-Men / Weapon X / Generation X in comics)
_ROMAN_TOKEN_RE = re.compile(r"(?<!-)\b(ii|iii|iv|vi|vii|viii|ix)\b(?!-)", re.IGNORECASE)
_ROMAN_MAP: dict[str, str] = {
    "ii": "2",
    "iii": "3",
    "iv": "4",
    "vi": "6",
    "vii": "7",
    "viii": "8",
    "ix": "9",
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
_SPECIAL_EDITION_RE = re.compile(r"\s*\bSpecial\s+Edition\b", re.IGNORECASE)

_YEAR_RE = re.compile(r"\b(18\d{2}|19\d{2}|20\d{2})\b")
_PRICE_RE = re.compile(r"(\d+(?:\.\d{1,2})?)")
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


def _apply_common_folding(text: str) -> str:
    text = text.replace("&", " and ")
    text = _VERSUS_RE.sub("vs", text)
    for pat, repl in _ABBREV_RULES:
        text = pat.sub(repl, text)
    text = _LEADING_ARTICLE_RE.sub("", text)
    text = _ROMAN_TOKEN_RE.sub(lambda m: _ROMAN_MAP[m.group(1).lower()], text)
    text = text.replace("'", "").replace("\u2019", "")
    text = _NON_ALNUM_RE.sub(" ", text)
    return _WS_RE.sub(" ", text).strip()


def fold_series_key(series_name: str) -> str:
    """Fold a series title for article-, apostrophe-, abbreviation-, and Roman-tolerant lookup."""
    return _apply_common_folding((series_name or "").strip().lower())


def fold_series_lookup_keys(series_name: str) -> list[str]:
    """Return ordered folded lookup keys including possessive, 'vs the', and continuity aliases."""
    raw = (series_name or "").strip().lower()
    if not raw:
        return []
    primary = _apply_common_folding(raw)
    keys: list[str] = [primary] if primary else []

    # Possessive 's dropped variant: "Tyson Hesse's Diesel" -> "tyson hesse diesel"
    if _POSSESSIVE_S_RE.search(raw):
        poss_dropped = _apply_common_folding(_POSSESSIVE_S_RE.sub("", raw))
        if poss_dropped and poss_dropped not in keys:
            keys.append(poss_dropped)

    for k in list(keys):
        vs_collapsed = _VS_THE_RE.sub("vs ", k)
        if vs_collapsed != k and vs_collapsed not in keys:
            keys.append(vs_collapsed)

    for k in list(keys):
        for alias in SERIES_CONTINUITY_ALIASES.get(k, ()):
            fk = fold_series_key(alias)
            if fk and fk not in keys:
                keys.append(fk)

    return keys


def normalize_barcode_tokens(
    raw_barcode: str,
    raw_isbn: str,
) -> tuple[str, str, list[str], str]:
    """Strip spaces/hyphens and return (barcode_full, barcode_12_base, exact_variants, isbn_clean)."""
    bc = re.sub(r"[\s-]+", "", (raw_barcode or "").strip())
    bc_prefix = bc[:12] if len(bc) >= 12 and bc[:12].isdigit() else ""
    exact_variants: list[str] = []
    if bc:
        exact_variants.append(bc)
        if bc.isdigit():
            if len(bc) in (12, 14, 17):
                exact_variants.append("0" + bc)
            if len(bc) in (13, 15, 18) and bc.startswith("0"):
                exact_variants.append(bc[1:])
    isbn = re.sub(r"[\s-]+", "", (raw_isbn or "").strip()).upper()
    return bc, bc_prefix, list(dict.fromkeys(exact_variants)), isbn


def parse_release_year(raw_date: str) -> int | None:
    """Extract a 4-digit year from Mon DD, YYYY / Mon YYYY / YYYY / YYYY-MM-DD / YYYY/MM."""
    if not raw_date:
        return None
    m = _YEAR_RE.search(raw_date)
    if not m:
        return None
    yr = int(m.group(1))
    return yr if 1850 <= yr <= 2100 else None


def parse_price_float(raw_price: str) -> float | None:
    """Extract numeric cover price (e.g. '1.25 USD' -> 1.25)."""
    if not raw_price:
        return None
    m = _PRICE_RE.search(str(raw_price))
    if not m:
        return None
    try:
        return float(m.group(1))
    except ValueError:
        return None


@dataclass
class NormalizedSeriesInfo:
    base_series: str
    folded_key: str
    alt_series: list[str]
    colon_prefix: str
    volume_hint: int | None
    year_range_hint: str
    hint_start_year: int | None
    hint_end_year: int | None
    paren_publisher_hint: str
    format_hint: str
    is_annual: bool


def normalize_series_title(raw_series: str) -> NormalizedSeriesInfo:
    """Extract Volume, Year Range, Publisher paren, Format token, slash splits, and Annual hints."""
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

    # Slash-split titles e.g. "King Conan / Conan the King"
    if " / " in working:
        for part in working.split(" / "):
            p = part.strip()
            if p and p != working and p not in alt_series:
                alt_series.append(p)

    # Strip "Special Edition" e.g. "Excalibur Special Edition: Air Apparent" -> "Excalibur: Air Apparent"
    if _SPECIAL_EDITION_RE.search(working):
        no_se = _WS_RE.sub(" ", _SPECIAL_EDITION_RE.sub("", working)).strip()
        if no_se and no_se != working and no_se not in alt_series:
            alt_series.append(no_se)

    colon_prefix = ""
    if ":" in working:
        cand_prefix = working.split(":", 1)[0].strip()
        cand_prefix = _WS_RE.sub(" ", _SPECIAL_EDITION_RE.sub("", cand_prefix)).strip()
        if len(cand_prefix) >= 3:
            colon_prefix = cand_prefix

    folded = fold_series_key(working)
    return NormalizedSeriesInfo(
        base_series=working,
        folded_key=folded,
        alt_series=[a for a in alt_series if a],
        colon_prefix=colon_prefix,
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
    is_oneshot_candidate: bool = False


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
    fmt_low = (format_raw or "").strip().lower()
    is_book = fmt_low in (
        "trade paperback",
        "graphic novel",
        "softcover",
        "hardcover",
        "treasury",
        "squarebound",
        "tp",
        "tpb",
        "gn",
        "hc",
    )

    base = ""
    legacy = ""
    var_code = ""
    candidates: list[str] = []

    if not cleaned:
        yr_m = _VAR_DESC_YEAR_RE.search(var_desc)
        if yr_m:
            base = yr_m.group(1)
            candidates.extend([base, "[nn]", "1"])
        elif is_annual and release_year is not None:
            base = str(release_year)
            candidates.extend([base, "1", "[nn]"])
        elif is_book:
            base = "[nn]"
            candidates.extend(["[nn]", "1", ""])
        else:
            base = "1"
            candidates.extend(["1", "[nn]"])
        return NormalizedIssueInfo(
            base, legacy, var_code, list(dict.fromkeys(candidates)), is_oneshot_candidate=True
        )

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
        return NormalizedIssueInfo(
            base, legacy, var_code, list(dict.fromkeys(candidates)), is_oneshot_candidate=True
        )

    # 5. Pure "NN" or single-letter "A"
    if cleaned.upper() in ("NN", "A"):
        base = "[nn]" if cleaned.upper() == "NN" else "1"
        var_code = "A" if cleaned.upper() == "A" else ""
        candidates.extend(["[nn]", "nn", "1", cleaned])
        return NormalizedIssueInfo(
            base, legacy, var_code, list(dict.fromkeys(candidates)), is_oneshot_candidate=True
        )

    # 6. Variant suffix: "1A", "1N", "-1A", "63B", "TP-A"
    m_var = _VARIANT_SUFFIX_RE.match(cleaned)
    if m_var:
        base = m_var.group("base")
        var_code = m_var.group("var").upper()
        if base.upper() in ("TP", "GN"):
            candidates.extend(["[nn]", "1", base, cleaned])
            return NormalizedIssueInfo(
                base, legacy, var_code, list(dict.fromkeys(candidates)), is_oneshot_candidate=True
            )
        candidates.extend([base, cleaned])
        return NormalizedIssueInfo(
            base,
            legacy,
            var_code,
            list(dict.fromkeys(candidates)),
            is_oneshot_candidate=(base == "1"),
        )

    # 7. Pure "TP" / "GN"
    if cleaned.upper() in ("TP", "GN", "TPB"):
        return NormalizedIssueInfo(
            "[nn]", legacy, var_code, ["[nn]", "1", cleaned], is_oneshot_candidate=True
        )

    # 8. Standard / decimal / negative / other issue number
    base = cleaned
    candidates.append(cleaned)
    if cleaned.isdigit():
        no_zero = str(int(cleaned))
        if no_zero != cleaned:
            candidates.append(no_zero)
    return NormalizedIssueInfo(
        base,
        legacy,
        var_code,
        list(dict.fromkeys(candidates)),
        is_oneshot_candidate=(base == "1" or is_book),
    )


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
    country_code: str = ""
    cover_price_num: float | None = None
    normalized_publisher: str = ""
    publisher_candidates: list[str] = field(default_factory=list)
    is_imprint_mapped: bool = False
    barcode_full: str = ""
    barcode_prefix: str = ""
    barcode_variants: list[str] = field(default_factory=list)
    isbn_clean: str = ""
    source_item_key: str = ""


def normalize_and_deduplicate_rows(
    raw_rows: list[RawCollectionRow],
) -> tuple[list[NormalizedCollectionItem], int]:
    """Normalize raw rows upfront and consolidate duplicate physical copies."""
    by_key: dict[tuple[str, str, str, str, str], NormalizedCollectionItem] = {}
    ordered: list[NormalizedCollectionItem] = []
    duplicate_copies = 0

    for r in raw_rows:
        s_info = normalize_series_title(r.series)
        # Prefer cover_date over release_date for GCD cover-date parity!
        parsed_year = parse_release_year(r.cover_date) or parse_release_year(r.release_date)

        pub_source = r.publisher.strip() or s_info.paren_publisher_hint
        norm_pub, pub_cands, is_imprint = resolve_publisher_candidates(
            pub_source, imprint=r.imprint
        )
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
        bc_full, bc_prefix, bc_variants, isbn_clean = normalize_barcode_tokens(
            r.barcode, r.isbn
        )
        qty = max(1, r.quantity)
        date_key = (r.cover_date or r.release_date).strip().lower()

        dedup_key = (
            s_info.folded_key,
            r.issue.strip().lower(),
            r.variant_description.strip().lower(),
            norm_pub.lower(),
            date_key,
        )
        existing = by_key.get(dedup_key)
        if existing is not None:
            existing.copy_count += qty
            existing.source_rows.append(r.row_number)
            duplicate_copies += qty
            continue

        if qty > 1:
            duplicate_copies += qty - 1

        norm_source_key = (
            r.source_item_key.strip()
            or f"norm:{s_info.folded_key}|{r.issue.strip().lower()}|{r.variant_description.strip().lower()}|{norm_pub.lower()}|{date_key}"
        )

        item = NormalizedCollectionItem(
            item_id=str(uuid.uuid4()),
            source_rows=[r.row_number],
            copy_count=qty,
            raw=r,
            series_info=s_info,
            issue_info=i_info,
            parsed_year=parsed_year,
            country_code=normalize_country_hint(r.country),
            cover_price_num=parse_price_float(r.cover_price),
            normalized_publisher=norm_pub,
            publisher_candidates=pub_cands,
            is_imprint_mapped=is_imprint,
            barcode_full=bc_full,
            barcode_prefix=bc_prefix,
            barcode_variants=bc_variants,
            isbn_clean=isbn_clean,
            source_item_key=norm_source_key,
        )
        by_key[dedup_key] = item
        ordered.append(item)

    return ordered, duplicate_copies
