"""Canonical publisher aliases, imprint mappings, continuity renames, and CSV/TSV headers."""

from __future__ import annotations

import re

# Canonical header mappings across CLZ CSV, LOCG CSV, ComicBase, and generic spreadsheets
HEADER_ALIASES: dict[str, str] = {
    "series": "series",
    "series name": "series",
    "title": "series",
    "series title": "series",
    "comic series": "series",
    "issue": "issue",
    "issue #": "issue",
    "issue number": "issue",
    "number": "issue",
    "issue_number": "issue",
    "variant description": "variant_description",
    "variant": "variant_description",
    "variation": "variant_description",
    "cover": "variant_description",
    "edition": "variant_description",
    "variant_description": "variant_description",
    "publisher": "publisher",
    "publisher name": "publisher",
    "cover date": "cover_date",
    "cover_date": "cover_date",
    "release date": "release_date",
    "pub date": "release_date",
    "publication date": "release_date",
    "date": "release_date",
    "year": "release_date",
    "release_date": "release_date",
    "format": "format",
    "type": "format",
    "binding": "format",
    "added date": "added_date",
    "date added": "added_date",
    "added_date": "added_date",
    "barcode": "barcode",
    "upc": "barcode",
    "ean": "barcode",
    "isbn": "isbn",
    "country": "country",
    "language": "language",
    "imprint": "imprint",
    "cover price": "cover_price",
    "cover_price": "cover_price",
    "price": "cover_price",
    "quantity": "quantity",
    "qty": "quantity",
    "copies": "quantity",
    "storage box": "storage_box",
    "box": "storage_box",
    "location": "storage_box",
    "grade": "grade",
    "condition": "grade",
    "volume": "volume",
    "vol": "volume",
}

COUNTRY_ALIASES: dict[str, str] = {
    "usa": "us",
    "united states": "us",
    "u.s.a.": "us",
    "us": "us",
    "uk": "gb",
    "united kingdom": "gb",
    "great britain": "gb",
    "england": "gb",
    "gb": "gb",
    "canada": "ca",
    "ca": "ca",
    "japan": "jp",
    "jp": "jp",
    "france": "fr",
    "fr": "fr",
    "germany": "de",
    "de": "de",
    "italy": "it",
    "it": "it",
    "australia": "au",
    "au": "au",
    "brazil": "br",
    "br": "br",
    "spain": "es",
    "es": "es",
    "mexico": "mx",
    "mx": "mx",
}

# Exact lowercase publisher -> ordered list of canonical GCD publisher names
PUBLISHER_IMPRINT_CANDIDATES: dict[str, list[str]] = {
    "marvel comics": ["Marvel", "Marvel UK"],
    "marvel": ["Marvel", "Marvel UK"],
    "marvel tech": ["Marvel"],
    "marvel uk": ["Marvel UK", "Marvel"],
    "atlas comics (marvel comics)": ["Marvel", "Atlas"],
    "atlas comics": ["Atlas", "Marvel"],
    "image comics": ["Image"],
    "image": ["Image"],
    "top cow productions": ["Image", "Top Cow"],
    "top cow": ["Image", "Top Cow"],
    "dark horse comics": ["Dark Horse"],
    "dark horse": ["Dark Horse"],
    "dc comics": ["DC"],
    "dc": ["DC"],
    "vertigo": ["DC", "Vertigo"],
    "wildstorm": ["DC", "WildStorm"],
    "idw publishing": ["IDW"],
    "idw": ["IDW"],
    "eclipse comics": ["Eclipse"],
    "eclipse": ["Eclipse"],
    "malibu comics": ["Malibu"],
    "malibu": ["Malibu"],
    "shonen jump": ["Viz", "VIZ Media"],
    "viz media": ["Viz", "VIZ Media"],
    "viz": ["Viz", "VIZ Media"],
    "jets comics": ["白泉社 [Hakusensha]", "Hakusensha", "白泉社"],
    "hakusensha": ["白泉社 [Hakusensha]", "Hakusensha", "白泉社"],
    "valiant entertainment": ["Valiant", "Valiant Entertainment"],
    "valiant comics": ["Valiant"],
    "boom! studios": ["Boom! Studios", "BOOM! Studios"],
    "boom studios": ["Boom! Studios", "BOOM! Studios"],
    "avatar press": ["Avatar Press", "Avatar"],
    "kitchen sink press": ["Kitchen Sink", "Kitchen Sink Press"],
    "maximum press": ["Maximum Press"],
    "comico": ["Comico"],
    "stranger comics": ["Stranger Comics"],
    "dynamite entertainment": ["Dynamite Entertainment", "Dynamite"],
    "archie comics": ["Archie", "Archie Comics"],
    "titan comics": ["Titan", "Titan Comics"],
    "oni press": ["Oni Press", "Oni"],
}

IMPRINT_ONLY_KEYS: frozenset[str] = frozenset(
    {"shonen jump", "jets comics", "vertigo", "top cow", "top cow productions", "wildstorm"}
)

# Known CLZ-vs-GCD title continuity renames (folded base title -> GCD folded equivalents)
SERIES_CONTINUITY_ALIASES: dict[str, list[str]] = {
    "west coast avengers": ["avengers west coast"],
    "uncanny x men": ["the x men", "x men"],
    "x men": ["new x men"],
    "batman legends of the dark knight": ["legends of the dark knight"],
    "ka zar": ["ka zar the savage"],
    "silver sable": ["silver sable and the wild pack"],
    "x men classic": ["classic x men"],
    "wildc a t s": ["wildc a t s covert action teams", "wildcats"],
    "wildcats": ["wildc a t s covert action teams"],
}

_CORP_SUFFIX_RE = re.compile(
    r"\b(?:comics|publishing|entertainment|press|studios|inc\.?|ltd\.?|llc)\b",
    re.IGNORECASE,
)
_CO_PUB_SPLIT_RE = re.compile(r"\s+(?:and|&)\s+|\s*/\s*|\s*;\s*", re.IGNORECASE)
_PAREN_PUB_RE = re.compile(r"^(?P<main>.+?)\s*\((?P<inner>[^)]+)\)\s*$")


def normalize_country_hint(raw_country: str) -> str:
    """Normalize country strings like 'USA' or 'United Kingdom' to ISO-2 lowercase codes."""
    cleaned = re.sub(r"\s+", " ", (raw_country or "").strip()).lower()
    if not cleaned:
        return ""
    return COUNTRY_ALIASES.get(cleaned, cleaned if len(cleaned) == 2 else "")


def _strip_corporate_suffix(name: str) -> str:
    stripped = _CORP_SUFFIX_RE.sub("", name).strip(" ,.-")
    return re.sub(r"\s+", " ", stripped).strip()


def resolve_publisher_candidates(
    raw_publisher: str,
    imprint: str = "",
) -> tuple[str, list[str], bool]:
    """Resolve raw publisher & imprint text into (canonical_primary, ordered_candidates, is_imprint_mapped)."""
    cleaned = re.sub(r"\s+", " ", (raw_publisher or "").strip())
    imprint_clean = re.sub(r"\s+", " ", (imprint or "").strip())

    if not cleaned and imprint_clean:
        return resolve_publisher_candidates(imprint_clean)
    if not cleaned:
        return "", [], False

    low = cleaned.lower()
    if low in PUBLISHER_IMPRINT_CANDIDATES:
        cands = list(PUBLISHER_IMPRINT_CANDIDATES[low])
        if imprint_clean:
            _, imp_cands, _ = resolve_publisher_candidates(imprint_clean)
            for c in imp_cands:
                if c not in cands:
                    cands.append(c)
        return cands[0], cands, low in IMPRINT_ONLY_KEYS

    # Co-publisher split: e.g., "Marvel Comics and Image Comics"
    parts = [p.strip() for p in _CO_PUB_SPLIT_RE.split(cleaned) if p.strip()]
    if len(parts) > 1:
        sub_primaries: list[str] = []
        all_cands: list[str] = []
        imprint_hit = False
        for part in parts:
            p_canon, p_cands, p_imp = resolve_publisher_candidates(part)
            if p_canon:
                sub_primaries.append(p_canon)
            for c in p_cands:
                if c not in all_cands:
                    all_cands.append(c)
            imprint_hit = imprint_hit or p_imp
        combo_cands: list[str] = []
        if len(sub_primaries) == 2:
            a, b = sub_primaries
            combo_cands.extend([f"{a}; {b}", f"{b}; {a}", f"{a} / {b}", f"{b} / {a}"])
        elif len(sub_primaries) > 2:
            combo_cands.append("; ".join(sub_primaries))
        for c in all_cands:
            if c not in combo_cands:
                combo_cands.append(c)
        primary = combo_cands[0] if combo_cands else cleaned
        return primary, combo_cands, imprint_hit

    # Parenthetical publisher note: e.g., "Atlas Comics (Marvel Comics)"
    paren_match = _PAREN_PUB_RE.match(cleaned)
    if paren_match:
        outer = paren_match.group("main").strip()
        inner = paren_match.group("inner").strip()
        inner_canon, inner_cands, inner_imp = resolve_publisher_candidates(inner)
        outer_canon, outer_cands, outer_imp = resolve_publisher_candidates(outer)
        merged: list[str] = []
        for c in [*inner_cands, *outer_cands, cleaned]:
            if c and c not in merged:
                merged.append(c)
        return (inner_canon or outer_canon or cleaned), merged, (inner_imp or outer_imp)

    # Generic corporate suffix fallback
    candidates: list[str] = [cleaned]
    stripped = _strip_corporate_suffix(cleaned)
    if stripped and stripped.lower() != low:
        if stripped.lower() in PUBLISHER_IMPRINT_CANDIDATES:
            candidates = list(
                dict.fromkeys([*PUBLISHER_IMPRINT_CANDIDATES[stripped.lower()], *candidates])
            )
        elif stripped not in candidates:
            candidates.insert(0, stripped)

    if imprint_clean:
        _, imp_cands, _ = resolve_publisher_candidates(imprint_clean)
        for c in imp_cands:
            if c not in candidates:
                candidates.append(c)

    return candidates[0], candidates, False
