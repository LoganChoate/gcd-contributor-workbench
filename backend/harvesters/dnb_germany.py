"""Deutsche Nationalbibliothek (DNB) SRU harvester (Comics & Manga, DDC 741.5, CC0)."""

from __future__ import annotations

import re
import urllib.parse
import xml.etree.ElementTree as ET
from typing import Callable

from backend.harvesters._common import (
    DEFAULT_HTTP_TIMEOUT_SECONDS,
    fetch_and_parse_xml,
    normalize_isbn_digits,
)
from backend.harvesters.bnf_france import sanitize_cql_query
from shared.schemas.models import HarvestedComicRecord

_DNB_SRU_ENDPOINT = "https://services.dnb.de/sru/dnb"
_SRW_NS = "http://www.loc.gov/zing/srw/"
_DC_NS = "http://purl.org/dc/elements/1.1/"
_NS = {"srw": _SRW_NS, "dc": _DC_NS}

_ROLE_BRACKET_RE = re.compile(r"\s*\[[^\]]+\]")
_PAGES_RE = re.compile(r"(\d+)\s*(?:Seiten|S\.)", re.IGNORECASE)
_ISBN_TOKEN_RE = re.compile(
    r"(?:tel:\s*)?(?:ISBN[:\s]*)?(97[89][0-9\-]{10,16}|[0-9]{1,5}-[0-9\-]{5,14}[0-9Xx]|[0-9]{9}[0-9Xx])\b",
    re.IGNORECASE,
)
_DNB_IDN_RE = re.compile(r"(?:https?://d-nb\.info/|dnb:IDN[:\s]*)([0-9]+[0-9Xx]?)", re.IGNORECASE)


def _clean_space(text: str | None) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _dc_elements(record_elem: ET.Element, local_name: str) -> list[ET.Element]:
    found = record_elem.findall(f".//{{{_DC_NS}}}{local_name}")
    if found:
        return found
    return [
        el
        for el in record_elem.iter()
        if el.tag.rsplit("}", 1)[-1].lower() == local_name.lower()
    ]


def _dc_texts(record_elem: ET.Element, local_name: str) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for node in _dc_elements(record_elem, local_name):
        cleaned = _clean_space(node.text)
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            out.append(cleaned)
    return out


def harvest_dnb_germany(
    *,
    year: int = 2025,
    limit: int = 25,
    page: int = 1,
    query: str = "",
    timeout: float = DEFAULT_HTTP_TIMEOUT_SECONDS,
    urlopen_fn: Callable[..., object] | None = None,
    sleep_fn: Callable[[float], None] | None = None,
) -> tuple[int, list[HarvestedComicRecord], str]:
    """Query DNB Germany SRU (sgt=741.5 and jhr={year} and mat=books) with pagination & search."""
    cql_clauses = [f"sgt=741.5 and jhr={year} and mat=books"]
    raw_q = (query or "").strip()
    if raw_q:
        norm_isbn = normalize_isbn_digits(raw_q)
        if norm_isbn:
            cql_clauses.append(f'num="{norm_isbn}"')
        else:
            sanitized = sanitize_cql_query(raw_q)
            if sanitized:
                cql_clauses.append(f'any="{sanitized}"')

    cql_query = " and ".join(cql_clauses)
    start_record = max(1, (max(1, page) - 1) * limit + 1)

    params = urllib.parse.urlencode(
        {
            "version": "1.1",
            "operation": "searchRetrieve",
            "query": cql_query,
            "recordSchema": "oai_dc",
            "maximumRecords": str(limit),
            "startRecord": str(start_record),
        }
    )
    url = f"{_DNB_SRU_ENDPOINT}?{params}"
    q_note = f" · q='{raw_q}'" if raw_q else ""
    query_description = (
        f"sgt=741.5 and jhr={year} and mat=books · page={page} (max={limit}, start={start_record}){q_note}"
    )

    root = fetch_and_parse_xml(
        url, timeout=timeout, urlopen_fn=urlopen_fn, sleep_fn=sleep_fn
    )

    total_node = root.find(".//srw:numberOfRecords", _NS)
    if total_node is None:
        total_node = next(
            (el for el in root.iter() if el.tag.rsplit("}", 1)[-1] == "numberOfRecords"),
            None,
        )
    total_available = 0
    if total_node is not None and total_node.text and total_node.text.strip().isdigit():
        total_available = int(total_node.text.strip())

    rec_nodes = root.findall(".//srw:record", _NS)
    if not rec_nodes:
        rec_nodes = [
            el for el in root.iter() if el.tag.rsplit("}", 1)[-1] == "record"
        ]

    records: list[HarvestedComicRecord] = []
    for offset_i, rec_node in enumerate(rec_nodes):
        titles = _dc_texts(rec_node, "title")
        if not titles:
            continue
        title = titles[0]

        creators: list[str] = []
        seen_creators: set[str] = set()
        for raw_creator in _dc_texts(rec_node, "creator"):
            stripped = _ROLE_BRACKET_RE.sub("", raw_creator)
            stripped = _clean_space(stripped).rstrip(",").strip()
            if stripped and stripped not in seen_creators:
                seen_creators.add(stripped)
                creators.append(stripped)

        publisher = "; ".join(_dc_texts(rec_node, "publisher"))
        dates = _dc_texts(rec_node, "date")
        publication_date = dates[0] if dates else str(year)
        langs = _dc_texts(rec_node, "language")
        language_code = langs[0] if langs else "ger"

        isbn = ""
        idn = ""
        source_url = ""
        for ident_el in _dc_elements(rec_node, "identifier"):
            val = _clean_space(ident_el.text)
            if not val:
                continue
            attr_type = ""
            for ak, av in ident_el.attrib.items():
                if ak.endswith("type") or ak == "type":
                    attr_type = str(av).lower()
                    break

            if val.startswith("http") and "d-nb.info/" in val and not source_url:
                source_url = val
            if ("idn" in attr_type or val.lower().startswith("dnb:idn")) and not idn:
                candidate_idn = re.sub(r"^dnb:idn[:\s]*", "", val, flags=re.IGNORECASE).strip()
                if candidate_idn:
                    idn = candidate_idn
            elif not idn:
                m_idn = _DNB_IDN_RE.search(val)
                if m_idn:
                    idn = m_idn.group(1)

            if not isbn and ("isbn" in attr_type or "isbn" in val.lower() or val.lower().startswith("tel:isbn") or val.startswith(("978", "979"))):
                cleaned_val = re.sub(r"^(?:tel:)?\s*", "", val, flags=re.IGNORECASE).strip()
                m_isbn = _ISBN_TOKEN_RE.search(cleaned_val)
                if m_isbn:
                    isbn = normalize_isbn_digits(m_isbn.group(1))
                else:
                    isbn = normalize_isbn_digits(cleaned_val)

        if idn and not source_url:
            source_url = f"https://d-nb.info/{idn}"
        source_record_id = idn or f"dnb-{year}-{start_record + offset_i}"

        page_count: float | None = None
        for fmt in _dc_texts(rec_node, "format"):
            m_pg = _PAGES_RE.search(fmt)
            if m_pg:
                page_count = float(int(m_pg.group(1)))
                break

        records.append(
            HarvestedComicRecord(
                source="dnb_germany",
                source_record_id=source_record_id,
                source_url=source_url,
                country_code="de",
                language_code=language_code,
                title=title,
                title_transcription="",
                series_title="",
                volume_or_number="",
                publisher=publisher,
                publication_date=publication_date,
                isbn=isbn,
                page_count=page_count,
                creators=creators,
            )
        )
        if len(records) >= limit:
            break

    return total_available or len(records), records, query_description
