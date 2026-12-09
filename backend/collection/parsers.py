"""Hardened multi-format parsers (CLZ CSV/XML v14, LOCG CSV, generic CSV/TSV, shelf-list TXT)."""

from __future__ import annotations

import csv
import io
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from backend.collection.aliases import HEADER_ALIASES
from backend.collection.exceptions import (
    CollectionParseError,
    CollectionTooLargeError,
    UnsupportedFormatError,
)
from shared.schemas.models import CollectionSourceFormat

MAX_COLLECTION_BYTES = 50 * 1024 * 1024  # 50 MB hard limit (covers 15-30 MB CLZ XMLs)
MAX_COLLECTION_ITEMS = 100_000
MAX_TXT_RANGE_ISSUES = 500
SUPPORTED_EXTENSIONS = frozenset({".csv", ".tsv", ".xml", ".txt"})

_DTD_OR_ENTITY_RE = re.compile(r"<!\s*(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)
_FORMULA_TRIGGER_CHARS = ("=", "+", "-", "@")
_TXT_LINE_RE = re.compile(
    r"^(?P<series>.+?)\s*#(?P<issue>[A-Za-z0-9./½-]+(?:\s*-\s*\d+)?)"
    r"(?:\s+\((?P<pub>[^)]+)\))?(?:\s+\[(?P<variant>[^\]]+)\])?\s*$"
)
_TXT_RANGE_RE = re.compile(r"^(?P<start>\d+)\s*-\s*(?P<end>\d+)$")


@dataclass(frozen=True)
class RawCollectionRow:
    row_number: int
    series: str = ""
    issue: str = ""
    variant_description: str = ""
    publisher: str = ""
    cover_date: str = ""
    release_date: str = ""
    format: str = ""
    added_date: str = ""
    barcode: str = ""
    isbn: str = ""
    country: str = ""
    language: str = ""
    imprint: str = ""
    cover_price: str = ""
    quantity: int = 1
    storage_box: str = ""
    grade: str = ""
    volume: str = ""
    source_item_key: str = ""
    source_series_id: str = ""
    story_title: str = ""


def sanitize_csv_cell(value: object) -> str:
    """Neutralize spreadsheet formula injection (=, +, -, @) on exported CSV cells."""
    text = "" if value is None else str(value)
    if not text:
        return ""
    stripped = text.lstrip("\t\r\n ")
    if stripped and stripped[0] in _FORMULA_TRIGGER_CHARS:
        return "'" + text
    if text[0] in _FORMULA_TRIGGER_CHARS:
        return "'" + text
    return text


def decode_collection_bytes(content: bytes) -> str:
    """Validate max upload size and decode UTF-8 BOM or Latin-1/CP1252 bytes."""
    if len(content) > MAX_COLLECTION_BYTES:
        raise CollectionTooLargeError(
            f"Collection file exceeds maximum allowed size of {MAX_COLLECTION_BYTES // (1024 * 1024)} MB."
        )
    if not content or not content.strip():
        raise CollectionParseError("Uploaded collection file is empty.")

    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError:
        return content.decode("cp1252", errors="replace")


def _parse_quantity(raw: str) -> int:
    try:
        val = int(float(str(raw).strip()))
        return max(1, val)
    except (TypeError, ValueError):
        return 1


def _map_row_dict(raw_dict: dict[str, str], row_number: int) -> RawCollectionRow:
    mapped: dict[str, str] = {}
    for key, val in raw_dict.items():
        if key is None:
            continue
        canon = HEADER_ALIASES.get(str(key).strip().lower())
        if canon and not mapped.get(canon):
            mapped[canon] = str(val or "").strip()
    return RawCollectionRow(
        row_number=row_number,
        series=mapped.get("series", ""),
        issue=mapped.get("issue", ""),
        variant_description=mapped.get("variant_description", ""),
        publisher=mapped.get("publisher", ""),
        cover_date=mapped.get("cover_date", ""),
        release_date=mapped.get("release_date", ""),
        format=mapped.get("format", ""),
        added_date=mapped.get("added_date", ""),
        barcode=mapped.get("barcode", ""),
        isbn=mapped.get("isbn", ""),
        country=mapped.get("country", ""),
        language=mapped.get("language", ""),
        imprint=mapped.get("imprint", ""),
        cover_price=mapped.get("cover_price", ""),
        quantity=_parse_quantity(mapped.get("quantity", "1")),
        storage_box=mapped.get("storage_box", ""),
        grade=mapped.get("grade", ""),
        volume=mapped.get("volume", ""),
        source_item_key=mapped.get("source_item_key", ""),
        source_series_id=mapped.get("source_series_id", ""),
        story_title=mapped.get("story_title", ""),
    )


def _detect_csv_format(headers: list[str], ext: str, delimiter: str) -> CollectionSourceFormat:
    lower_set = {h.strip().lower() for h in headers if h}
    if ext == ".tsv" or delimiter == "\t":
        return CollectionSourceFormat.TSV
    if {"series", "issue", "variant description"}.issubset(lower_set):
        return CollectionSourceFormat.CLZ_CSV
    if "league of comic geeks" in " ".join(lower_set) or (
        {"series", "issue", "publisher"}.issubset(lower_set)
        and ("cover date" in lower_set or "upc" in lower_set)
    ):
        return CollectionSourceFormat.LOCG_CSV
    return CollectionSourceFormat.GENERIC_CSV


def _parse_delimited(
    text: str,
    ext: str,
) -> tuple[CollectionSourceFormat, list[RawCollectionRow], list[str]]:
    sample = text[:4096]
    delimiter = "\t" if ext == ".tsv" else ","
    if ext != ".tsv":
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",\t;|")
            delimiter = dialect.delimiter
        except csv.Error:
            delimiter = (
                "\t"
                if "\t" in sample.splitlines()[0] and "," not in sample.splitlines()[0]
                else ","
            )

    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    if not reader.fieldnames:
        raise CollectionParseError("Delimited collection file has no header row.")

    headers = [str(h) for h in reader.fieldnames if h is not None]
    mapped_headers = {HEADER_ALIASES.get(h.strip().lower()) for h in headers}
    if "series" not in mapped_headers:
        raise CollectionParseError(
            "Collection header must include a Series / Title column."
        )

    fmt = _detect_csv_format(headers, ext, delimiter)
    rows: list[RawCollectionRow] = []
    warnings: list[str] = []
    for idx, raw_row in enumerate(reader, start=2):
        row = _map_row_dict(raw_row, row_number=idx)
        if not row.series and not row.barcode and not row.isbn:
            continue
        rows.append(row)

    if not rows:
        raise CollectionParseError("No comic rows found in collection file.")
    return fmt, rows, warnings


def _xml_text(elem: ET.Element, *paths: str) -> str:
    for path in paths:
        node = elem.find(path)
        if node is not None:
            if node.text and node.text.strip():
                return node.text.strip()
            dn = node.find("displayname")
            if dn is not None and dn.text and dn.text.strip():
                return dn.text.strip()
    return ""


def _xml_date(elem: ET.Element, *containers: str) -> str:
    for container in containers:
        node = elem.find(container)
        if node is None:
            continue
        disp = node.find("displaydate")
        if disp is not None and disp.text and disp.text.strip():
            return disp.text.strip()
        raw_date = node.find("date")
        if raw_date is not None and raw_date.text and raw_date.text.strip():
            return raw_date.text.strip().replace("/", "-")
        yr = _xml_text(node, "year")
        if yr:
            return yr
        if node.text and node.text.strip():
            return node.text.strip().replace("/", "-")
    return ""


def _xml_added_date(elem: ET.Element) -> str:
    added = _xml_date(elem, "addeddate")
    if added:
        return added
    ts_raw = _xml_text(elem, "addeddate/timestamp")
    if ts_raw.isdigit():
        try:
            dt = datetime.fromtimestamp(int(ts_raw), tz=timezone.utc)
            return dt.strftime("%Y-%m-%d")
        except (OSError, OverflowError, ValueError):
            pass
    return ""


def _extract_xml_comic_row(node: ET.Element, row_number: int) -> RawCollectionRow | None:
    series = _xml_text(node, "mainsection/series", "series", "seriesname", "title")
    issue_num = _xml_text(node, "issuenr", "issue", "number")
    issue_ext = _xml_text(node, "issueext")
    if issue_ext:
        if not issue_num:
            issue_num = issue_ext
        elif not issue_num.lower().endswith(issue_ext.lower()):
            issue_num = f"{issue_num}{issue_ext}"

    variant = _xml_text(node, "variantdescription", "edition", "variant", "cover")
    publisher = _xml_text(node, "publisher", "publishername")
    cover_date = _xml_date(node, "coverdate")
    release_date = _xml_date(node, "releasedate", "publicationdate")
    fmt = _xml_text(node, "format", "binding")
    added_date = _xml_added_date(node)
    barcode = _xml_text(node, "barcode", "upc", "ean")
    isbn = _xml_text(node, "isbn")
    country = _xml_text(node, "country")
    language = _xml_text(node, "language")
    imprint = _xml_text(node, "imprint")
    cover_price = _xml_text(node, "coverprice", "price")
    quantity = _parse_quantity(_xml_text(node, "quantity") or "1")
    box = _xml_text(node, "storagebox", "box")
    grade = _xml_text(node, "grade", "mygrade")

    item_hash = _xml_text(node, "hash")
    bp_comic_id = _xml_text(node, "bpcomicid")
    source_item_key = item_hash or (f"bp:{bp_comic_id}" if bp_comic_id else "")
    source_series_id = _xml_text(node, "mainsection/series/bpseriesid", "series/bpseriesid", "bpseriesid")
    story_title = _xml_text(node, "mainsection/title", "storytitle", "issuetitle")

    if not series and not barcode and not isbn:
        return None
    return RawCollectionRow(
        row_number=row_number,
        series=series,
        issue=issue_num,
        variant_description=variant,
        publisher=publisher,
        cover_date=cover_date,
        release_date=release_date,
        format=fmt,
        added_date=added_date,
        barcode=barcode,
        isbn=isbn,
        country=country,
        language=language,
        imprint=imprint,
        cover_price=cover_price,
        quantity=quantity,
        storage_box=box,
        grade=grade,
        source_item_key=source_item_key,
        source_series_id=source_series_id,
        story_title=story_title,
    )


def _parse_clz_xml(text: str) -> tuple[CollectionSourceFormat, list[RawCollectionRow], list[str]]:
    if _DTD_OR_ENTITY_RE.search(text):
        raise CollectionParseError(
            "XML DTD/DOCTYPE and ENTITY declarations are rejected for security."
        )

    comic_rows: list[RawCollectionRow] = []
    fallback_rows: list[RawCollectionRow] = []
    saw_comic_tag = False
    comic_idx = 0
    issue_idx = 0

    try:
        stream = io.BytesIO(text.encode("utf-8"))
        for _event, elem in ET.iterparse(stream, events=("end",)):
            tag = elem.tag.rsplit("}", 1)[-1].lower()
            if tag == "comic":
                saw_comic_tag = True
                comic_idx += 1
                if comic_idx > MAX_COLLECTION_ITEMS:
                    elem.clear()
                    raise CollectionTooLargeError(
                        f"XML collection exceeds {MAX_COLLECTION_ITEMS:,} comic item limit."
                    )
                row = _extract_xml_comic_row(elem, comic_idx)
                if row is not None:
                    comic_rows.append(row)
                elem.clear()
            elif tag == "issue" and not saw_comic_tag and len(elem) > 0:
                issue_idx += 1
                if issue_idx > MAX_COLLECTION_ITEMS:
                    elem.clear()
                    raise CollectionTooLargeError(
                        f"XML collection exceeds {MAX_COLLECTION_ITEMS:,} comic item limit."
                    )
                row = _extract_xml_comic_row(elem, issue_idx)
                if row is not None:
                    fallback_rows.append(row)
                elem.clear()
    except ET.ParseError as exc:
        raise CollectionParseError(f"Malformed XML collection: {exc}") from exc

    if not saw_comic_tag and not fallback_rows:
        raise CollectionParseError("No <comic> entries found in XML collection.")

    rows = comic_rows if saw_comic_tag else fallback_rows
    if not rows:
        raise CollectionParseError("XML collection contained zero valid comic entries.")
    return CollectionSourceFormat.CLZ_XML, rows, []


def _parse_txt(text: str) -> tuple[CollectionSourceFormat, list[RawCollectionRow], list[str]]:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if not lines:
        raise CollectionParseError("Text collection file is empty.")

    first = lines[0]
    if ("|" in first or "\t" in first) and not first.startswith("#"):
        delim = "|" if "|" in first else "\t"
        lower_cells = {c.strip().lower() for c in first.split(delim)}
        if any(c in HEADER_ALIASES for c in lower_cells):
            reader = csv.DictReader(io.StringIO(text), delimiter=delim)
            rows: list[RawCollectionRow] = []
            for idx, raw_row in enumerate(reader, start=2):
                row = _map_row_dict(raw_row, row_number=idx)
                if row.series or row.barcode or row.isbn:
                    rows.append(row)
            if rows:
                return CollectionSourceFormat.TXT, rows, []

    rows = []
    warnings: list[str] = []
    for idx, line in enumerate(lines, start=1):
        if line.startswith("//") or line.startswith(";"):
            continue
        if "|" in line:
            parts = [p.strip() for p in line.split("|")]
            series = parts[0] if len(parts) > 0 else ""
            issue = parts[1] if len(parts) > 1 else ""
            publisher = parts[2] if len(parts) > 2 else ""
            release_date = parts[3] if len(parts) > 3 else ""
            variant = parts[4] if len(parts) > 4 else ""
            if series:
                rows.append(
                    RawCollectionRow(
                        row_number=idx,
                        series=series,
                        issue=issue,
                        publisher=publisher,
                        release_date=release_date,
                        variant_description=variant,
                    )
                )
            continue

        match = _TXT_LINE_RE.match(line)
        if not match:
            warnings.append(f"Line {idx} skipped (unrecognized shelf-list syntax): {line[:60]}")
            continue

        series = match.group("series").strip()
        issue_expr = match.group("issue").strip()
        pub = (match.group("pub") or "").strip()
        variant = (match.group("variant") or "").strip()

        range_match = _TXT_RANGE_RE.match(issue_expr)
        if range_match:
            start = int(range_match.group("start"))
            end = int(range_match.group("end"))
            if end < start:
                raise CollectionParseError(
                    f"Invalid issue range '{issue_expr}' on line {idx}: end < start."
                )
            if (end - start + 1) > MAX_TXT_RANGE_ISSUES:
                raise CollectionParseError(
                    f"Issue range '{issue_expr}' on line {idx} exceeds cap of {MAX_TXT_RANGE_ISSUES} issues."
                )
            for num in range(start, end + 1):
                rows.append(
                    RawCollectionRow(
                        row_number=idx,
                        series=series,
                        issue=str(num),
                        publisher=pub,
                        variant_description=variant,
                    )
                )
        else:
            rows.append(
                RawCollectionRow(
                    row_number=idx,
                    series=series,
                    issue=issue_expr,
                    publisher=pub,
                    variant_description=variant,
                )
            )

    if not rows:
        raise CollectionParseError("No recognizable comic lines found in TXT collection.")
    return CollectionSourceFormat.TXT, rows, warnings


def parse_collection_bytes(
    content: bytes,
    filename: str,
) -> tuple[CollectionSourceFormat, list[RawCollectionRow], list[str]]:
    """Parse uploaded collection bytes into RawCollectionRow items."""
    ext = Path(filename or "").suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise UnsupportedFormatError(
            f"Unsupported collection extension '{ext or '(none)'}'. Supported: .csv, .tsv, .xml, .txt."
        )

    text = decode_collection_bytes(content)
    if ext == ".xml":
        return _parse_clz_xml(text)
    if ext == ".txt":
        return _parse_txt(text)
    return _parse_delimited(text, ext)
