"""Japan National Diet Library (NDL) OpenSearch harvester for manga (NDC 726.1, CC0)."""

from __future__ import annotations

import calendar
import re
import urllib.parse
import xml.etree.ElementTree as ET
from typing import Callable

from backend.harvesters._common import (
    DEFAULT_HTTP_TIMEOUT_SECONDS,
    fetch_and_parse_xml,
    normalize_isbn_digits,
)
from shared.schemas.models import HarvestedComicRecord

_NDL_ENDPOINT = "https://ndlsearch.ndl.go.jp/api/opensearch"
_NS = {
    "dc": "http://purl.org/dc/elements/1.1/",
    "dcndl": "http://ndl.go.jp/dcndl/terms/",
    "dcterms": "http://purl.org/dc/terms/",
    "openSearch": "http://a9.com/-/spec/opensearchrss/1.0/",
    "xsi": "http://www.w3.org/2001/XMLSchema-instance",
}
_ISBN_IN_TEXT_RE = re.compile(r"(97[89][0-9\-]{10,16})")


def _elem_text(parent: ET.Element, tag: str) -> str:
    node = parent.find(tag, _NS)
    if node is None or node.text is None:
        return ""
    return re.sub(r"\s+", " ", node.text).strip()


def _elem_texts(parent: ET.Element, tag: str) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for node in parent.findall(tag, _NS):
        if node.text is None:
            continue
        cleaned = re.sub(r"\s+", " ", node.text).strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            out.append(cleaned)
    return out


def _extract_ndl_isbn(item: ET.Element) -> str:
    for node in item.findall("dc:identifier", _NS):
        raw_val = (node.text or "").strip()
        if not raw_val:
            continue
        xsi_type = ""
        for attr_k, attr_v in node.attrib.items():
            if attr_k.endswith("type") or attr_k == "type":
                xsi_type = str(attr_v).lower()
                break
        if "isbn" in xsi_type:
            norm = normalize_isbn_digits(raw_val)
            if norm:
                return norm
        match = _ISBN_IN_TEXT_RE.search(raw_val)
        if match:
            norm = normalize_isbn_digits(match.group(1))
            if norm:
                return norm

    desc = _elem_text(item, "description")
    if desc:
        match = _ISBN_IN_TEXT_RE.search(desc)
        if match:
            norm = normalize_isbn_digits(match.group(1))
            if norm:
                return norm
    return ""


def harvest_ndl_japan(
    *,
    year: int = 2025,
    month: int | None = 11,
    limit: int = 25,
    page: int = 1,
    query: str = "",
    timeout: float = DEFAULT_HTTP_TIMEOUT_SECONDS,
    urlopen_fn: Callable[..., object] | None = None,
    sleep_fn: Callable[[float], None] | None = None,
) -> tuple[int, list[HarvestedComicRecord], str]:
    """Query NDL Japan OpenSearch (NDC 726.1 manga) with pagination and search."""
    effective_month = month if month is not None else 1
    last_day = calendar.monthrange(year, effective_month)[1]
    from_date = f"{year:04d}-{effective_month:02d}-01"
    until_date = f"{year:04d}-{effective_month:02d}-{last_day:02d}"
    idx_start = max(1, (max(1, page) - 1) * limit + 1)

    query_params: dict[str, str] = {
        "dpid": "iss-ndl-opac",
        "ndc": "726.1",
        "from": from_date,
        "until": until_date,
        "cnt": str(limit),
        "idx": str(idx_start),
    }

    clean_q = re.sub(r"[\x00-\x1f\x7f]+", " ", (query or "")).strip()
    if clean_q:
        norm_isbn = normalize_isbn_digits(clean_q)
        if norm_isbn:
            query_params["isbn"] = norm_isbn
        else:
            query_params["any"] = clean_q

    url = f"{_NDL_ENDPOINT}?{urllib.parse.urlencode(query_params)}"
    sample_note = " (Jan preview for full-year)" if month is None else ""
    q_note = f" · q='{clean_q}'" if clean_q else ""
    query_description = (
        f"NDC 726.1 (Manga/Comics) · {from_date} to {until_date}{sample_note}"
        f" · page={page} (cnt={limit}, idx={idx_start}){q_note}"
    )

    root = fetch_and_parse_xml(
        url, timeout=timeout, urlopen_fn=urlopen_fn, sleep_fn=sleep_fn
    )

    total_node = root.find(".//openSearch:totalResults", _NS)
    total_available = 0
    if total_node is not None and total_node.text and total_node.text.strip().isdigit():
        total_available = int(total_node.text.strip())

    records: list[HarvestedComicRecord] = []
    for offset_i, item in enumerate(root.findall(".//item")):
        title = _elem_text(item, "dc:title") or _elem_text(item, "title")
        if not title:
            continue

        title_transcription = " / ".join(_elem_texts(item, "dcndl:titleTranscription"))
        series_title = _elem_text(item, "dcndl:seriesTitle")
        volume_or_number = _elem_text(item, "dcndl:volume")
        publisher = "; ".join(_elem_texts(item, "dc:publisher"))
        creators = _elem_texts(item, "dc:creator") or _elem_texts(item, "author")

        link_url = _elem_text(item, "link")
        guid_val = _elem_text(item, "guid")
        source_url = link_url or (guid_val if guid_val.startswith("http") else "")
        source_record_id = (
            guid_val
            or link_url.rstrip("/").rsplit("/", 1)[-1]
            or f"ndl-{year}-{effective_month:02d}-{idx_start + offset_i}"
        )

        pub_date = (
            _elem_text(item, "dcterms:issued")
            or _elem_text(item, "dc:date")
            or _elem_text(item, "pubDate")
            or f"{year:04d}-{effective_month:02d}"
        )
        isbn = _extract_ndl_isbn(item)

        records.append(
            HarvestedComicRecord(
                source="ndl_japan",
                source_record_id=source_record_id,
                source_url=source_url,
                country_code="jp",
                language_code="ja",
                title=title,
                title_transcription=title_transcription,
                series_title=series_title,
                volume_or_number=volume_or_number,
                publisher=publisher,
                publication_date=pub_date,
                isbn=isbn,
                page_count=None,
                creators=creators,
            )
        )
        if len(records) >= limit:
            break

    return total_available or len(records), records, query_description
