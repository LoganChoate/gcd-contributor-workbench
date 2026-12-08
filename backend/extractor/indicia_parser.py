"""Pure-Python deterministic parser for comic book indicia and creator credit lines."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from backend.extractor.barcode import extract_barcodes_from_text
from shared.schemas.models import (
    FieldConfidence,
    IssueDraft,
    SequenceDraft,
    StoryType,
)

REVIEW_THRESHOLD = 0.85

_MONTH_MAP: dict[str, tuple[str, int]] = {
    "jan": ("January", 1),
    "january": ("January", 1),
    "feb": ("February", 2),
    "february": ("February", 2),
    "mar": ("March", 3),
    "march": ("March", 3),
    "apr": ("April", 4),
    "april": ("April", 4),
    "may": ("May", 5),
    "jun": ("June", 6),
    "june": ("June", 6),
    "jul": ("July", 7),
    "july": ("July", 7),
    "aug": ("August", 8),
    "august": ("August", 8),
    "sep": ("September", 9),
    "sept": ("September", 9),
    "september": ("September", 9),
    "oct": ("October", 10),
    "october": ("October", 10),
    "nov": ("November", 11),
    "november": ("November", 11),
    "dec": ("December", 12),
    "december": ("December", 12),
}

_VOLUME_RE = re.compile(
    r"(?i)\bVol(?:ume)?\.?\s*([0-9]+|[IVXLC]+)\b"
)
_ISSUE_NUMBER_RE = re.compile(
    r"(?i)(?:\b(?:No\.?|Issue)\s*#?\s*|#)([0-9]+(?:\.[0-9]+)?[A-Za-z]?)\b"
)
_PUB_DATE_RE = re.compile(
    r"(?i)\b("
    r"Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?"
    r")\.?,?\s+((?:19|20)\d{2})\b"
)
_SEASON_DATE_RE = re.compile(
    r"(?i)\b(Spring|Summer|Fall|Autumn|Winter)\s+((?:19|20)\d{2})\b"
)
_FREQUENCY_WORDS = (
    "bi-monthly|bimonthly|semi-monthly|semimonthly|bi-weekly|biweekly|"
    "monthly|weekly|quarterly|annual|annually|one-shot|irregular"
)
_PUBLISHED_BY_RE = re.compile(
    rf"(?i)\bPublished\s+(?:(?P<freq>{_FREQUENCY_WORDS})\s+)?by\s+"
    r"(?P<pub>[A-Za-z0-9][A-Za-z0-9&.,'’\-\s]{1,80}?)"
    r"(?=\s*(?:,\s*\d|\.\s|\n|$|\s+at\s+\d|\s+a\s+subsidiary|\s+under\s+))"
)
_FREQ_LABELED_RE = re.compile(
    rf"(?i)\b(?:Frequency|Published)\s*[: ]\s*(?P<freq>{_FREQUENCY_WORDS})\b"
)

# Price patterns (USD, CAD, GBP, EUR, cents, free/none)
_PRICE_CENTS_RE = re.compile(
    r"(?i)\b(?:(?:cover\s+price|price)\s*[: ]*)?(\d{1,3})\s*(?:¢|cents?\b)(?:\s*(?:per\s+copy\s+)?(?:in\s+the\s+)?(U\.?S\.?A?\.?|US|CAN(?:ADA)?))?"
)
_PRICE_DOLLAR_RE = re.compile(
    r"(?i)(?:US\s*)?\$\s*(\d{1,3}(?:\.\d{2})?)\s*(U\.?S\.?A?\.?|USD|CAN(?:ADA)?|CAD|AUD|NZD)?\b"
)
_PRICE_GBP_RE = re.compile(
    r"(?i)(?:£\s*(\d{1,3}(?:\.\d{2})?)|(\d{1,3}(?:\.\d{2})?)\s*(?:GBP|p)\b)"
)
_PRICE_EUR_RE = re.compile(
    r"(?i)(?:€\s*(\d{1,3}(?:\.\d{2})?)|(\d{1,3}(?:\.\d{2})?)\s*EUR\b)"
)
_PRICE_FREE_RE = re.compile(r"(?i)\b(?:cover\s+)?price\s*[: ]\s*(free|none|not\s+for\s+sale)\b")

# Credit role line patterns: noun labels require a delimiter (: / - / —); "... by" allows space or delimiter.
_CREDIT_LINE_RE = re.compile(
    r"(?im)^\s*(?:"
    r"(?P<role_by>"
    r"written\s+and\s+drawn\s+by|written\s+by|pencilled\s+by|penciled\s+by|"
    r"inked\s+by|colou?red\s+by|lettered\s+by|edited\s+by|art\s+by|drawn\s+by|illustrated\s+by"
    r")\s*(?::|-|—)?\s*"
    r"|"
    r"(?P<role_sep>"
    r"writer\s*/\s*artist|script\s*(?:&|and)\s*art|"
    r"pencils\s*(?:&|and)\s*inks|pencils\s*/\s*inks|"
    r"script(?:\s*(?:&|and)\s*plot)?|writer|story|plot|"
    r"penciller|penciler|pencils|breakdowns|"
    r"inker|inks|finishes|"
    r"colou?rist|colou?rs|"
    r"letterer|letters|"
    r"managing\s+editor|group\s+editor|senior\s+editor|associate\s+editor|editor|editing|"
    r"artist|art"
    r")\s*(?::|-|—)\s*"
    r")(?P<name>[^\n]+?)\s*$"
)
_SERIES_HEADER_RE = re.compile(
    r"(?m)^\s*([A-Z0-9][A-Z0-9\s:'’\-!&\.]{2,60}?)\s+(?:Vol(?:ume)?\.?\s*[0-9IVXLC]+|No\.?\s*#?\s*\d+|#\d+)"
)


@dataclass
class IndiciaParseResult:
    """Structured parse result with field-level confidence scores."""

    draft: IssueDraft
    confidences: list[FieldConfidence] = field(default_factory=list)
    detected_barcodes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _add_confidence(
    confidences: list[FieldConfidence],
    field_path: str,
    value: str,
    confidence: float,
    source: str = "ocr",
) -> None:
    clamped = max(0.0, min(1.0, round(confidence, 3)))
    confidences.append(
        FieldConfidence(
            field_path=field_path,
            value=value,
            confidence=clamped,
            source=source,  # type: ignore[arg-type]
            needs_review=clamped < REVIEW_THRESHOLD,
        )
    )


def _clean_indicia_publisher(raw: str) -> str:
    cleaned = re.sub(r"\s+", " ", raw).strip(" .,;:-")
    # Strip trailing legal boilerplate like ", a subsidiary of..."
    cleaned = re.sub(r",?\s+a\s+subsidiary\s+of\b.*$", "", cleaned, flags=re.IGNORECASE).strip(" .,")
    if cleaned.isupper():
        words = cleaned.split(" ")
        formatted: list[str] = []
        upper_keep = {"DC", "EC", "IDW", "LLC", "LP", "USA", "UK", "TM"}
        title_suffixes = {"INC.": "Inc.", "INC": "Inc.", "LTD.": "Ltd.", "LTD": "Ltd.", "CO.": "Co."}
        for word in words:
            bare = word.rstrip(",")
            comma = "," if word.endswith(",") else ""
            if bare in upper_keep:
                formatted.append(bare + comma)
            elif bare in title_suffixes:
                formatted.append(title_suffixes[bare] + comma)
            else:
                formatted.append(bare.capitalize() + comma)
        cleaned = " ".join(formatted)
    return cleaned


def _clean_person_name(raw: str) -> str:
    # Remove trailing sentence punctuation or common role dividers.
    cleaned = re.sub(r"\s+", " ", raw).strip(" \t\r\n.,;:-")
    # Strip trailing parenthetical notes like "(uncredited)"? Keep or clean trailing dot.
    return cleaned


def _extract_price(text: str) -> tuple[str, float] | None:
    if _PRICE_FREE_RE.search(text):
        return ("none", 0.90)

    dollar_matches = list(_PRICE_DOLLAR_RE.finditer(text))
    if dollar_matches:
        # Prefer explicit US / USD price when multiple North American prices are listed.
        chosen = None
        for m in dollar_matches:
            curr = (m.group(2) or "").upper().replace(".", "")
            if curr in {"US", "USA", "USD"}:
                chosen = (m.group(1), "USD", 0.92)
                break
        if chosen is None:
            first = dollar_matches[0]
            curr_raw = (first.group(2) or "").upper().replace(".", "")
            if curr_raw in {"CAN", "CANADA", "CAD"}:
                chosen = (first.group(1), "CAD", 0.88)
            elif curr_raw == "AUD":
                chosen = (first.group(1), "AUD", 0.88)
            elif curr_raw == "NZD":
                chosen = (first.group(1), "NZD", 0.88)
            else:
                chosen = (first.group(1), "USD", 0.78)
        amount_str, currency, conf = chosen
        try:
            formatted_amount = f"{float(amount_str):.2f}"
        except ValueError:
            formatted_amount = amount_str
        return (f"{formatted_amount} {currency}", conf)

    cents_match = _PRICE_CENTS_RE.search(text)
    if cents_match:
        cents = int(cents_match.group(1))
        curr_raw = (cents_match.group(2) or "").upper().replace(".", "")
        currency = "CAD" if curr_raw.startswith("CAN") else "USD"
        conf = 0.90 if curr_raw else 0.86
        return (f"{cents / 100.0:.2f} {currency}", conf)

    gbp_match = _PRICE_GBP_RE.search(text)
    if gbp_match:
        val = gbp_match.group(1) or gbp_match.group(2)
        if val:
            return (f"{float(val):.2f} GBP", 0.88)

    eur_match = _PRICE_EUR_RE.search(text)
    if eur_match:
        val = eur_match.group(1) or eur_match.group(2)
        if val:
            return (f"{float(val):.2f} EUR", 0.88)

    return None


def _normalize_role_targets(role_raw: str) -> tuple[list[str], float]:
    role = re.sub(r"\s+", " ", role_raw.strip().lower())
    if role in {"written and drawn by", "writer / artist", "writer/artist", "script & art", "script and art"}:
        return (["script", "pencils", "inks"], 0.78)
    if role in {"pencils & inks", "pencils and inks", "pencils/inks"}:
        return (["pencils", "inks"], 0.88)
    if role in {"art", "artist", "art by", "drawn by", "illustrated by"}:
        return (["pencils", "inks"], 0.80)
    if role in {"script", "writer", "written by", "story", "plot", "script & plot", "script and plot"}:
        return (["script"], 0.90)
    if role in {"pencils", "penciller", "penciler", "penciled by", "pencilled by", "breakdowns"}:
        return (["pencils"], 0.90)
    if role in {"inks", "inker", "inked by", "finishes"}:
        return (["inks"], 0.90)
    if role in {"colors", "colorist", "colored by", "colours", "colourist", "coloured by"}:
        return (["colors"], 0.90)
    if role in {"letters", "letterer", "lettered by"}:
        return (["letters"], 0.90)
    if "editor" in role or role in {"editing", "edited by"}:
        conf = 0.90 if role in {"editing", "editor", "edited by"} else 0.82
        return (["editing"], conf)
    return ([], 0.0)


def parse_indicia_and_credits(
    text: str,
    *,
    base_draft: IssueDraft | None = None,
    source: str = "ocr",
) -> IndiciaParseResult:
    """Deterministically parse comic indicia metadata and creator credits from text."""
    draft = base_draft.model_copy(deep=True) if base_draft is not None else IssueDraft()
    confidences: list[FieldConfidence] = []
    warnings: list[str] = []

    if not text or not text.strip():
        return IndiciaParseResult(draft=draft, confidences=confidences, warnings=warnings)

    # 1. Series title heuristic from indicia header (low confidence -> needs_review=True).
    if not draft.series_name:
        series_match = _SERIES_HEADER_RE.search(text)
        if series_match:
            candidate_title = series_match.group(1).strip(" .:-")
            if candidate_title:
                formatted_title = candidate_title.title() if candidate_title.isupper() else candidate_title
                draft.series_name = formatted_title
                _add_confidence(confidences, "issue.series_name", formatted_title, 0.76, source)

    # 2. Volume.
    vol_match = _VOLUME_RE.search(text)
    if vol_match and not draft.volume:
        draft.volume = vol_match.group(1).strip()
        _add_confidence(confidences, "issue.volume", draft.volume, 0.90, source)

    # 3. Issue number.
    num_match = _ISSUE_NUMBER_RE.search(text)
    if num_match and not draft.number:
        draft.number = num_match.group(1).strip()
        _add_confidence(confidences, "issue.number", draft.number, 0.91, source)

    # 4. Publication date (+ key_date when month & year are present).
    pub_match = _PUB_DATE_RE.search(text)
    if pub_match:
        raw_month = pub_match.group(1).lower().rstrip(".")
        year_str = pub_match.group(2)
        month_info = _MONTH_MAP.get(raw_month)
        if month_info:
            month_name, month_num = month_info
            pub_date = f"{month_name} {year_str}"
            if not draft.publication_date:
                draft.publication_date = pub_date
                _add_confidence(confidences, "issue.publication_date", pub_date, 0.91, source)
            if not draft.key_date:
                draft.key_date = f"{year_str}-{month_num:02d}-00"
                _add_confidence(confidences, "issue.key_date", draft.key_date, 0.87, source)
    else:
        season_match = _SEASON_DATE_RE.search(text)
        if season_match and not draft.publication_date:
            pub_date = f"{season_match.group(1).capitalize()} {season_match.group(2)}"
            draft.publication_date = pub_date
            _add_confidence(confidences, "issue.publication_date", pub_date, 0.84, source)

    # 5. Indicia publisher & frequency.
    pub_by_match = _PUBLISHED_BY_RE.search(text)
    if pub_by_match:
        freq_raw = (pub_by_match.group("freq") or "").strip().lower()
        if freq_raw and not draft.indicia_frequency:
            draft.indicia_frequency = freq_raw
            _add_confidence(confidences, "issue.indicia_frequency", freq_raw, 0.90, source)
        pub_raw = pub_by_match.group("pub")
        cleaned_pub = _clean_indicia_publisher(pub_raw)
        if cleaned_pub and not draft.indicia_publisher:
            draft.indicia_publisher = cleaned_pub
            _add_confidence(confidences, "issue.indicia_publisher", cleaned_pub, 0.88, source)
    else:
        freq_match = _FREQ_LABELED_RE.search(text)
        if freq_match and not draft.indicia_frequency:
            freq_val = freq_match.group("freq").strip().lower()
            draft.indicia_frequency = freq_val
            _add_confidence(confidences, "issue.indicia_frequency", freq_val, 0.86, source)

    # 6. Price + currency.
    price_info = _extract_price(text)
    if price_info and not draft.price:
        price_val, price_conf = price_info
        draft.price = price_val
        _add_confidence(confidences, "issue.price", price_val, price_conf, source)

    # 7. Barcodes / ISBNs from text.
    barcode_res = extract_barcodes_from_text(text)
    if barcode_res.primary_barcode and not draft.barcode:
        draft.barcode = barcode_res.primary_barcode
        _add_confidence(confidences, "issue.barcode", draft.barcode, 0.88, source)
    if barcode_res.primary_isbn and not draft.isbn:
        draft.isbn = barcode_res.primary_isbn
        _add_confidence(confidences, "issue.isbn", draft.isbn, 0.90, source)

    # 8. Creator credit lines.
    extracted_credits: dict[str, tuple[str, float]] = {}
    for line_match in _CREDIT_LINE_RE.finditer(text):
        role_raw = line_match.group("role_by") or line_match.group("role_sep") or ""
        name_raw = _clean_person_name(line_match.group("name"))
        if not name_raw:
            continue
        targets, role_conf = _normalize_role_targets(role_raw)
        for target_role in targets:
            if target_role in extracted_credits:
                existing_name, existing_conf = extracted_credits[target_role]
                if name_raw not in existing_name:
                    extracted_credits[target_role] = (
                        f"{existing_name}; {name_raw}",
                        min(existing_conf, role_conf),
                    )
            else:
                extracted_credits[target_role] = (name_raw, role_conf)

    if extracted_credits:
        if "editing" in extracted_credits and not draft.editing:
            edit_val, edit_conf = extracted_credits["editing"]
            draft.editing = edit_val
            _add_confidence(confidences, "issue.editing", edit_val, edit_conf, source)

        # Apply story-level credits onto the first comic story sequence (or create sequence 1).
        story_seq_idx = next(
            (i for i, seq in enumerate(draft.sequences) if seq.story_type == StoryType.COMIC_STORY),
            None,
        )
        if story_seq_idx is None:
            next_num = (
                max((seq.sequence_number for seq in draft.sequences), default=0) + 1
                if draft.sequences
                else 1
            )
            draft.sequences.append(
                SequenceDraft(sequence_number=next_num, story_type=StoryType.COMIC_STORY)
            )
            story_seq_idx = len(draft.sequences) - 1

        target_seq = draft.sequences[story_seq_idx]
        for role_name in ("script", "pencils", "inks", "colors", "letters", "editing"):
            if role_name not in extracted_credits:
                continue
            val, conf = extracted_credits[role_name]
            if not getattr(target_seq, role_name):
                setattr(target_seq, role_name, val)
                _add_confidence(
                    confidences,
                    f"sequences[{story_seq_idx}].{role_name}",
                    val,
                    conf,
                    source,
                )

    return IndiciaParseResult(
        draft=draft,
        confidences=confidences,
        detected_barcodes=barcode_res.detected_barcodes,
        warnings=warnings,
    )
