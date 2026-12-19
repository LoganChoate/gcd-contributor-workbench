"""Isolated FastAPI + SQLite + stubbed Harvester runner for Playwright E2E tests."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

import uvicorn

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.auditor import run_audit_snapshot  # noqa: E402
from backend.gcd_db import build_fts_sidecar  # noqa: E402
from backend.harvesters import _common as harvester_common  # noqa: E402
from backend.harvesters import bnf_france, dnb_germany, ndl_japan, translator  # noqa: E402
from backend.tests.fixtures.sample_gcd import build_sample_gcd_sqlite  # noqa: E402


def _build_ndl_stub_xml(start_record: int = 1, count: int = 2) -> ET.Element:
    items_xml = []
    for offset in range(count):
        idx = start_record + offset
        items_xml.append(
            f"""
            <item>
              <title>進撃の巨人 {idx}</title>
              <link>https://ndlsearch.ndl.go.jp/books/R100000002-I{9000 + idx}</link>
              <author>諫山創</author>
              <dc:title>進撃の巨人 {idx}</dc:title>
              <dcndl:titleTranscription>シンゲキ ノ キョジン {idx}</dcndl:titleTranscription>
              <dc:creator>諫山創</dc:creator>
              <dc:publisher>講談社</dc:publisher>
              <dcterms:issued>2025-11</dcterms:issued>
              <dc:identifier xsi:type="dcndl:ISBN">97840638427{idx:02d}</dc:identifier>
              <dc:extent>192p</dc:extent>
            </item>
            """
        )
    xml_str = f"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"
      xmlns:openSearch="http://a9.com/-/spec/opensearchrss/1.0/"
      xmlns:dc="http://purl.org/dc/elements/1.1/"
      xmlns:dcterms="http://purl.org/dc/terms/"
      xmlns:dcndl="http://ndl.go.jp/dcndl/terms/"
      xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
      <channel>
        <openSearch:totalResults>50</openSearch:totalResults>
        <openSearch:startIndex>{start_record}</openSearch:startIndex>
        <openSearch:itemsPerPage>25</openSearch:itemsPerPage>
        {''.join(items_xml)}
      </channel>
    </rss>"""
    return ET.fromstring(xml_str)


def _stub_fetch_and_parse_xml(url: str, **_kwargs: object) -> ET.Element:
    start_idx = 1
    if "idx=" in url:
        try:
            start_idx = int(url.split("idx=")[1].split("&")[0])
        except ValueError:
            start_idx = 1
    return _build_ndl_stub_xml(start_record=start_idx, count=2)


def _stub_gemini_text(prompt: str, **_kwargs: object) -> tuple[str, str]:
    translations = []
    # Parse embedded JSON list of items from prompt if present
    marker = "INPUT:\n"
    raw_json = prompt.split(marker, 1)[1] if marker in prompt else ""
    if raw_json:
        try:
            items = json.loads(raw_json)
            for item in items:
                rec_id = item.get("id") or item.get("source_record_id", "")
                title = item.get("title", "")
                suffix = title.split()[-1] if title else "1"
                translations.append(
                    {
                        "id": rec_id,
                        "english": f"Attack on Titan Vol. {suffix}",
                        "romaji": "",
                    }
                )
        except Exception:
            pass
    if not translations:
        translations = [
            {
                "id": "https://ndlsearch.ndl.go.jp/books/R100000002-I9001",
                "english": "Attack on Titan Vol. 1",
                "romaji": "",
            },
            {
                "id": "https://ndlsearch.ndl.go.jp/books/R100000002-I9002",
                "english": "Attack on Titan Vol. 2",
                "romaji": "",
            },
        ]
    return json.dumps({"translations": translations}), "gemini-stub"


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="gcd_e2e_") as tmpdir:
        data_dir = Path(tmpdir)
        gcd_db_path = data_dir / "gcd.db"
        workbench_db_path = data_dir / "workbench.db"
        dumps_dir = data_dir / "dumps"
        uploads_dir = data_dir / "uploads"
        dumps_dir.mkdir(parents=True, exist_ok=True)
        uploads_dir.mkdir(parents=True, exist_ok=True)

        build_sample_gcd_sqlite(gcd_db_path)
        build_fts_sidecar(gcd_db_path, workbench_db_path)
        run_audit_snapshot(gcd_db_path, workbench_db_path)

        # Patch external harvester/translator calls with deterministic local stubs
        harvester_common.fetch_and_parse_xml = _stub_fetch_and_parse_xml
        ndl_japan.fetch_and_parse_xml = _stub_fetch_and_parse_xml
        bnf_france.fetch_and_parse_xml = _stub_fetch_and_parse_xml
        dnb_germany.fetch_and_parse_xml = _stub_fetch_and_parse_xml
        translator._call_gemini_text_with_fallback = _stub_gemini_text

        # Configure env BEFORE importing backend.api.main so module-level app mounts the temp DBs
        os.environ["DATA_DIR"] = str(data_dir)
        os.environ["GCD_SQLITE_PATH"] = str(gcd_db_path)
        os.environ["WORKBENCH_DB_PATH"] = str(workbench_db_path)
        os.environ["GCD_DUMP_WATCH_DIR"] = str(dumps_dir)
        os.environ["USER_UPLOADS_DIR"] = str(uploads_dir)
        os.environ["GEMINI_API_KEY"] = "e2e-stub-key"
        os.environ["ALLOWED_ORIGINS"] = (
            "http://localhost:5173,http://127.0.0.1:5173,"
            "http://localhost:4174,http://127.0.0.1:4174"
        )

        from backend.api import main as api_main

        api_main.app.state.dump_job_state["fts_ready"] = True
        uvicorn.run(api_main.app, host="127.0.0.1", port=8011, log_level="warning")


if __name__ == "__main__":
    main()
