"""Shared HTTP fetching, verified TLS, polite 429/503 backoff, XXE checks, and ISBN helpers."""

from __future__ import annotations

import importlib
import re
import ssl
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Callable

from shared.schemas.models import HarvestedComicRecord, HarvesterSource

USER_AGENT = "GCD-Contributor-Workbench/0.1"
DEFAULT_HTTP_TIMEOUT_SECONDS = 25.0
MAX_FEED_BYTES = 10 * 1024 * 1024  # 10 MiB safety bound

_DTD_OR_ENTITY_RE = re.compile(r"<!\s*(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)
_ISBN_HYPHEN_RE = re.compile(r"[\s-]+")

SOURCE_LABELS: dict[HarvesterSource, str] = {
    "ndl_japan": "NDL Japan (National Diet Library · NDC 726.1)",
    "bnf_france": "BnF France (Bibliothèque nationale · Dépôt Légal)",
    "dnb_germany": "DNB Germany (Comics & Manga — DDC 741.5, CC0)",
}

SOURCE_COUNTRY_CODES: dict[HarvesterSource, str] = {
    "ndl_japan": "jp",
    "bnf_france": "fr",
    "dnb_germany": "de",
}


class HarvesterError(Exception):
    """Base error for national legal-deposit catalog harvesting and parsing."""

    def __init__(self, message: str, *, code: str = "HARVESTER_ERROR") -> None:
        super().__init__(message)
        self.message = message
        self.code = code


def get_source_label(source: HarvesterSource) -> str:
    return SOURCE_LABELS.get(source, str(source))


def normalize_isbn_digits(raw: str) -> str:
    """Normalize an ISBN-10 or ISBN-13 string to uppercase digits/X only."""
    cleaned = _ISBN_HYPHEN_RE.sub("", (raw or "").strip()).upper()
    cleaned = re.sub(r"^ISBN[:\s]*", "", cleaned)
    if len(cleaned) == 13 and cleaned.isdigit() and cleaned.startswith(("978", "979")):
        return cleaned
    if len(cleaned) == 10 and re.fullmatch(r"\d{9}[\dX]", cleaned):
        return cleaned
    return ""


def build_verified_ssl_context() -> ssl.SSLContext:
    """Create a verified TLS context preferring certifi's CA bundle when installed."""
    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


def _parse_retry_after_seconds(
    exc: urllib.error.HTTPError,
    *,
    attempt: int,
    backoff_base_seconds: float,
) -> float:
    raw_delay = backoff_base_seconds * (2**attempt)
    if exc.headers is not None:
        ra_val = exc.headers.get("Retry-After")
        if ra_val is not None:
            try:
                raw_delay = float(str(ra_val).strip())
            except ValueError:
                pass
    return max(0.5, min(15.0, raw_delay))


def fetch_and_parse_xml(
    url: str,
    *,
    timeout: float = DEFAULT_HTTP_TIMEOUT_SECONDS,
    urlopen_fn: Callable[..., object] | None = None,
    max_retries: int = 2,
    backoff_base_seconds: float = 2.0,
    sleep_fn: Callable[[float], None] | None = None,
) -> ET.Element:
    """Fetch an HTTPS XML feed safely with TLS verification, 429/503 backoff, and XXE rejection."""
    if not url.startswith("https://"):
        raise HarvesterError("Only HTTPS harvester endpoints are allowed.", code="HARVESTER_URL_ERROR")

    ssl_ctx = build_verified_ssl_context() if urlopen_fn is None else None
    sleep_impl = sleep_fn or time.sleep
    req = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": "application/xml, text/xml"},
    )

    raw_bytes: bytes | bytearray | None = None
    for attempt in range(max(0, max_retries) + 1):
        try:
            if urlopen_fn is not None:
                ctx_mgr = urlopen_fn(req, timeout=timeout)
            else:
                ctx_mgr = urllib.request.urlopen(req, timeout=timeout, context=ssl_ctx)
            with ctx_mgr as resp:  # type: ignore[attr-defined]
                raw_bytes = resp.read(MAX_FEED_BYTES + 1)
            break
        except HarvesterError:
            raise
        except urllib.error.HTTPError as exc:
            if exc.code in (429, 503) and attempt < max_retries:
                delay = _parse_retry_after_seconds(
                    exc, attempt=attempt, backoff_base_seconds=backoff_base_seconds
                )
                sleep_impl(delay)
                continue
            raise HarvesterError(
                f"Upstream catalog returned HTTP {exc.code}.",
                code="HARVESTER_NETWORK_ERROR",
            ) from exc
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            raise HarvesterError(
                f"Network error contacting upstream catalog: {exc}",
                code="HARVESTER_NETWORK_ERROR",
            ) from exc

    if not isinstance(raw_bytes, (bytes, bytearray)):
        raise HarvesterError("Upstream catalog returned non-binary payload.", code="HARVESTER_PARSE_ERROR")
    if len(raw_bytes) > MAX_FEED_BYTES:
        raise HarvesterError("Upstream catalog XML response exceeded 10 MiB limit.", code="HARVESTER_PARSE_ERROR")

    try:
        xml_text = bytes(raw_bytes).decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise HarvesterError(f"Invalid UTF-8 XML payload: {exc}", code="HARVESTER_PARSE_ERROR") from exc

    if _DTD_OR_ENTITY_RE.search(xml_text):
        raise HarvesterError(
            "XML DTD/DOCTYPE and ENTITY declarations are rejected for security.",
            code="HARVESTER_PARSE_ERROR",
        )

    try:
        return ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise HarvesterError(f"Malformed XML payload from catalog: {exc}", code="HARVESTER_PARSE_ERROR") from exc


def translate_records_safe(
    records: list[HarvestedComicRecord],
    *,
    workbench_db_path: Path | str | None = None,
    api_key: str = "",
    model_name: str = "gemini-3.5-flash",
    enable_ai: bool = False,
    generate_fn: Callable[[str], str] | None = None,
) -> tuple[list[HarvestedComicRecord], int, str]:
    """Lazily invoke backend.harvesters.translator.translate_harvested_records if present."""
    if not records:
        return records, 0, ""
    try:
        mod: Any = importlib.import_module("backend.harvesters.translator")
        fn = getattr(mod, "translate_harvested_records", None)
    except ImportError:
        fn = None
    if fn is None:
        return records, 0, ""
    return fn(
        records,
        workbench_db_path=workbench_db_path,
        api_key=api_key,
        model_name=model_name,
        enable_ai=enable_ai,
        generate_fn=generate_fn,
    )
