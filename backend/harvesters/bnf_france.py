"""Bibliothèque nationale de France (BnF) SRU Legal Deposit harvester (bandes dessinées)."""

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
from shared.schemas.models import HarvestedComicRecord

_BNF_SRU_ENDPOINT = "https://catalogue.bnf.fr/api/SRU"
_NS = {
    "srw": "http://www.loc.gov/zing/srw/",
    "dc": "http://purl.org/dc/elements/1.1/",
}
_DC_NS = _NS["dc"]
_ISBN_LABEL_RE = re.compile(r"ISBN\s*([0-9Xx\-]{10,17})", re.IGNORECASE)
_PAGE_COUNT_RE = re.compile(r"\((\d+)\s*p\.\)", re.IGNORECASE)
_CREATOR_ROLE_RE = re.compile(
    r"\.\s*(?:Auteur du texte|Illustrateur|Dessinateur|Sc[eé]nariste|"
    r"Coloriste|Adaptateur|Traducteur|Lettreur|Directeur de publication|"
    r"[EÉ]diteur scientifique).*$",
    re.IGNORECASE,
)


def _clean_space(text: str | None) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _dc_texts(record_elem: ET.Element, local_name: str) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for node in record_elem.findall(f".//{{{_DC_NS}}}{local_name}"):
        cleaned = _clean_space(node.text)
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            out.append(cleaned)
    return out


def harvest_bnf_france(
    *,
    year: int = 2025,
    limit: int = 25,
    timeout: float = DEFAULT_HTTP_TIMEOUT_SECONDS,
    urlopen_fn: Callable[..., object] | None = None,
) -> tuple[int, list[HarvestedComicRecord], str]:
    """Query BnF Catalogue Général SRU for legal-deposit bandes dessinées in `year`."""
    cql_query = f'(bib.subject all "bandes dessinées") and (bib.date = "{year}")'
    params = urllib.parse.urlencode(
        {
            "version": "1.2",
            "operation": "searchRetrieve",
            "query": cql_query,
            "recordSchema": "dublinCore",
            "maximumRecords": str(limit),
            "startRecord": "1",
        }
    )
    url = f"{_BNF_SRU_ENDPOINT}?{params}"
    query_description = f'bib.subject all "bandes dessinées" · bib.date={year} · max={limit}'

    root = fetch_and_parse_xml(url, timeout=timeout, urlopen_fn=urlopen_fn)

    total_node = root.find(".//srw:numberOfRecords", _NS)
    total_available = 0
    if total_node is not None and total_node.text and total_node.text.strip().isdigit():
        total_available = int(total_node.text.strip())

    records: list[HarvestedComicRecord] = []
    for idx, rec_node in enumerate(root.findall(".//srw:record", _NS), start=1):
        titles = _dc_texts(rec_node, "title")
        if not titles:
            continue
        title = titles[0]

        rec_id_node = rec_node.find("srw:recordIdentifier", _NS)
        source_record_id = _clean_space(rec_id_node.text if rec_id_node is not None else "")

        source_url = ""
        isbn = ""
        for ident in _dc_texts(rec_node, "identifier"):
            if ident.startswith("http") and not source_url:
                source_url = ident
            m_isbn = _ISBN_LABEL_RE.search(ident)
            if m_isbn and not isbn:
                isbn = normalize_isbn_digits(m_isbn.group(1))
            elif not isbn:
                norm_plain = normalize_isbn_digits(ident)
                if norm_plain:
                    isbn = norm_plain

        if not source_record_id:
            source_record_id = source_url.rstrip("/").rsplit("/", 1)[-1] or f"bnf-{year}-{idx}"

        creators: list[str] = []
        seen_creators: set[str] = set()
        for raw_creator in _dc_texts(rec_node, "creator"):
            stripped = _CREATOR_ROLE_RE.sub("", raw_creator).strip().rstrip(".").strip()
            if stripped and stripped not in seen_creators:
                seen_creators.add(stripped)
                creators.append(stripped)

        publisher = "; ".join(_dc_texts(rec_node, "publisher"))
        dates = _dc_texts(rec_node, "date")
        publication_date = dates[0] if dates else str(year)

        page_count: float | None = None
        for fmt in _dc_texts(rec_node, "format"):
            m_pg = _PAGE_COUNT_RE.search(fmt)
            if m_pg:
                page_count = float(int(m_pg.group(1)))
                break

        records.append(
            HarvestedComicRecord(
                source="bnf_france",
                source_record_id=source_record_id,
                source_url=source_url,
                country_code="fr",
                language_code="fr",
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
