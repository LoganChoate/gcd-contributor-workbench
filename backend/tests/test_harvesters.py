"""Unit tests for Phase 2 National Legal-Deposit Harvesters (NDL Japan & BnF France SRU)."""

from __future__ import annotations

import io
import json
import sqlite3
import tempfile
import threading
import time
import unittest
import urllib.error
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from backend.harvesters import (
    HarvesterError,
    browse_cached_harvest,
    cancel_harvest_job,
    cross_match_harvested_with_gcd,
    get_cache_overview,
    get_harvest_job,
    harvest_bnf_france,
    harvest_ndl_japan,
    harvested_record_to_issue_draft,
    run_harvester,
    sanitize_cql_query,
    start_harvest_job,
    upsert_harvested_records,
)
from backend.harvesters._common import MAX_FEED_BYTES, fetch_and_parse_xml
from backend.tests.fixtures.sample_gcd import build_sample_gcd_sqlite
from shared.schemas.models import (
    HarvestJobRequest,
    HarvestRequest,
    HarvestedComicRecord,
    StoryType,
)


class _FakeHttpResponse:
    def __init__(self, payload: bytes) -> None:
        self._buf = io.BytesIO(payload)

    def read(self, n: int = -1) -> bytes:
        return self._buf.read(n)

    def __enter__(self) -> _FakeHttpResponse:
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        return False


_SAMPLE_NDL_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"
     xmlns:openSearch="http://a9.com/-/spec/opensearchrss/1.0/"
     xmlns:dc="http://purl.org/dc/elements/1.1/"
     xmlns:dcterms="http://purl.org/dc/terms/"
     xmlns:dcndl="http://ndl.go.jp/dcndl/terms/"
     xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
  <channel>
    <title>NDL OpenSearch</title>
    <openSearch:totalResults>1288</openSearch:totalResults>
    <item>
      <title>Sakura Quest 3</title>
      <dc:title>Sakura Quest</dc:title>
      <dcndl:titleTranscription>\xe3\x82\xb5\xe3\x82\xaf\xe3\x83\xa9 \xe3\x82\xaf\xe3\x82\xa8\xe3\x82\xb9\xe3\x83\x88</dcndl:titleTranscription>
      <dcndl:seriesTitle>Sakura Comic Series</dcndl:seriesTitle>
      <dcndl:volume>3</dcndl:volume>
      <dc:publisher>Shueisha</dc:publisher>
      <dc:creator>Hanako Sato</dc:creator>
      <dc:creator>Kenji Mori</dc:creator>
      <dcterms:issued>2025-11</dcterms:issued>
      <dc:identifier xsi:type="dcndl:ISBN">978-4-08-881234-5</dc:identifier>
      <link>https://ndlsearch.ndl.go.jp/books/R100000002-I00001</link>
      <guid>R100000002-I00001</guid>
    </item>
    <item>
      <dc:title>Missing From GCD Manga Vol. 1</dc:title>
      <dc:publisher>Kodansha</dc:publisher>
      <dc:creator>Aoi Tanaka</dc:creator>
      <dcterms:issued>2025-11</dcterms:issued>
      <description>NDC 726.1 ISBN 9784065301111 Tokyo</description>
      <link>https://ndlsearch.ndl.go.jp/books/R100000002-I00002</link>
    </item>
  </channel>
</rss>
"""

_SAMPLE_BNF_SRU_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<srw:searchRetrieveResponse xmlns:srw="http://www.loc.gov/zing/srw/">
  <srw:version>1.2</srw:version>
  <srw:numberOfRecords>5331</srw:numberOfRecords>
  <srw:records>
    <srw:record>
      <srw:recordIdentifier>ark:/12148/cb47500001x</srw:recordIdentifier>
      <srw:recordData>
        <oai_dc:dc xmlns:oai_dc="http://www.openarchives.org/OAI/2.0/oai_dc/"
                   xmlns:dc="http://purl.org/dc/elements/1.1/">
          <dc:title>Les Chroniques de Lune. Tome 2</dc:title>
          <dc:creator>Claire Martin. Auteur du texte</dc:creator>
          <dc:creator>Luc Moreau. Illustrateur</dc:creator>
          <dc:publisher>Dargaud</dc:publisher>
          <dc:date>2025</dc:date>
          <dc:format>1 vol. (48 p.)</dc:format>
          <dc:identifier>https://catalogue.bnf.fr/ark:/12148/cb47500001x</dc:identifier>
          <dc:identifier>ISBN 978-2-205-20455-1</dc:identifier>
        </oai_dc:dc>
      </srw:recordData>
    </srw:record>
  </srw:records>
</srw:searchRetrieveResponse>
"""


class HarvesterTests(unittest.TestCase):
    def test_ndl_japan_opensearch_parsing_and_request_headers(self) -> None:
        captured: dict[str, object] = {}

        def fake_urlopen(req, timeout=0):
            captured["url"] = req.full_url
            captured["ua"] = req.get_header("User-agent")
            captured["timeout"] = timeout
            return _FakeHttpResponse(_SAMPLE_NDL_XML)

        total, records, qdesc = harvest_ndl_japan(
            year=2025, month=11, limit=25, urlopen_fn=fake_urlopen
        )
        self.assertIn("dpid=iss-ndl-opac", str(captured["url"]))
        self.assertIn("ndc=726.1", str(captured["url"]))
        self.assertIn("from=2025-11-01", str(captured["url"]))
        self.assertIn("until=2025-11-30", str(captured["url"]))
        self.assertEqual(captured["ua"], "GCD-Contributor-Workbench/0.1")
        self.assertIn("2025-11", qdesc)

        self.assertEqual(total, 1288)
        self.assertEqual(len(records), 2)
        first = records[0]
        self.assertEqual(first.source, "ndl_japan")
        self.assertEqual(first.country_code, "jp")
        self.assertEqual(first.language_code, "ja")
        self.assertEqual(first.title, "Sakura Quest")
        self.assertEqual(first.series_title, "Sakura Comic Series")
        self.assertEqual(first.volume_or_number, "3")
        self.assertEqual(first.publisher, "Shueisha")
        self.assertEqual(first.creators, ["Hanako Sato", "Kenji Mori"])
        self.assertEqual(first.isbn, "9784088812345")
        self.assertEqual(first.source_record_id, "R100000002-I00001")
        self.assertEqual(records[1].isbn, "9784065301111")

    def test_bnf_france_sru_parsing_and_page_count(self) -> None:
        captured: dict[str, object] = {}

        def fake_urlopen(req, timeout=0):
            captured["url"] = req.full_url
            captured["ua"] = req.get_header("User-agent")
            return _FakeHttpResponse(_SAMPLE_BNF_SRU_XML)

        total, records, _ = harvest_bnf_france(year=2025, limit=10, urlopen_fn=fake_urlopen)
        self.assertIn("catalogue.bnf.fr/api/SRU", str(captured["url"]))
        self.assertIn("bandes", str(captured["url"]))
        self.assertEqual(captured["ua"], "GCD-Contributor-Workbench/0.1")

        self.assertEqual(total, 5331)
        self.assertEqual(len(records), 1)
        rec = records[0]
        self.assertEqual(rec.source, "bnf_france")
        self.assertEqual(rec.country_code, "fr")
        self.assertEqual(rec.language_code, "fr")
        self.assertEqual(rec.source_record_id, "ark:/12148/cb47500001x")
        self.assertEqual(
            rec.source_url, "https://catalogue.bnf.fr/ark:/12148/cb47500001x"
        )
        self.assertEqual(rec.isbn, "9782205204551")
        self.assertEqual(rec.page_count, 48.0)
        self.assertEqual(rec.creators, ["Claire Martin", "Luc Moreau"])
        self.assertEqual(rec.publisher, "Dargaud")

    def test_xxe_doctype_and_entity_rejected(self) -> None:
        xxe_payload = (
            b'<?xml version="1.0"?>'
            b'<!DOCTYPE foo [ <!ENTITY xxe SYSTEM "file:///etc/passwd"> ]>'
            b"<rss><channel><item><title>&xxe;</title></item></channel></rss>"
        )

        def fake_xxe_open(req, timeout=0):
            return _FakeHttpResponse(xxe_payload)

        for fn in (
            lambda: harvest_ndl_japan(urlopen_fn=fake_xxe_open),
            lambda: harvest_bnf_france(urlopen_fn=fake_xxe_open),
        ):
            with self.assertRaises(HarvesterError) as ctx:
                fn()
            self.assertEqual(ctx.exception.code, "HARVESTER_PARSE_ERROR")
            self.assertIn("DOCTYPE", ctx.exception.message)

    def test_cross_match_with_gcd_and_draft_seeding(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            db_path = build_sample_gcd_sqlite(tmp / "gcd.db")
            conn = sqlite3.connect(db_path)
            conn.execute("ALTER TABLE gcd_issue ADD COLUMN valid_isbn TEXT DEFAULT ''")
            conn.execute(
                "UPDATE gcd_issue SET valid_isbn = '9784088812345' WHERE id = 10001"
            )
            conn.commit()
            conn.close()

            run_res = run_harvester(
                HarvestRequest(source="ndl_japan", year=2025, month=11, limit=25),
                dump_path=db_path,
                urlopen_fn=lambda req, timeout=0: _FakeHttpResponse(_SAMPLE_NDL_XML),
            )
            self.assertTrue(run_res.gcd_dump_loaded)
            self.assertEqual(run_res.total_available_at_source, 1288)
            self.assertEqual(run_res.fetched_count, 2)
            self.assertEqual(run_res.already_in_gcd_count, 1)
            self.assertEqual(run_res.missing_from_gcd_count, 1)
            self.assertEqual(run_res.missing_pct, 50.0)

            in_gcd = run_res.records[0]
            missing = run_res.records[1]
            self.assertTrue(in_gcd.in_gcd)
            self.assertEqual(in_gcd.matched_gcd_issue_id, 10001)
            self.assertEqual(in_gcd.match_method, "isbn")
            self.assertFalse(missing.in_gcd)
            self.assertIsNone(missing.matched_gcd_issue_id)
            self.assertEqual(missing.match_method, "none")

            # Seed IssueDraft from BnF & NDL missing record
            draft = harvested_record_to_issue_draft(missing)
            self.assertEqual(draft.series_name, "Missing From GCD Manga Vol. 1")
            self.assertEqual(draft.number, "1")
            self.assertEqual(draft.publisher_name, "Kodansha")
            self.assertEqual(draft.key_date, "2025-11-00")
            self.assertEqual(draft.isbn, "9784065301111")
            self.assertIn("physical comic in hand", draft.notes)
            self.assertEqual(len(draft.sequences), 2)
            self.assertEqual(draft.sequences[0].story_type, StoryType.COVER)
            self.assertEqual(draft.sequences[1].story_type, StoryType.COMIC_STORY)
            self.assertEqual(draft.sequences[1].script, "Aoi Tanaka")
            self.assertEqual(draft.sequences[1].pencils, "Aoi Tanaka")

            # Graceful no-dump cross match
            no_dump_recs, loaded = cross_match_harvested_with_gcd(
                run_res.records, tmp / "nonexistent.db"
            )
            self.assertFalse(loaded)
            self.assertEqual(len(no_dump_recs), 2)

    def test_pagination_search_cql_sanitization_and_month_none_preview(self) -> None:
        captured_urls: list[str] = []

        def fake_urlopen(req, timeout=0):
            captured_urls.append(req.full_url)
            if "catalogue.bnf.fr" in req.full_url:
                return _FakeHttpResponse(_SAMPLE_BNF_SRU_XML)
            return _FakeHttpResponse(_SAMPLE_NDL_XML)

        # NDL month=None + page=2 + text query -> Jan preview + idx=26 + any=...
        harvest_ndl_japan(
            year=2025, month=None, limit=25, page=2, query="Sakura", urlopen_fn=fake_urlopen
        )
        qs_ndl = parse_qs(urlparse(captured_urls[-1]).query)
        self.assertEqual(qs_ndl["from"], ["2025-01-01"])
        self.assertEqual(qs_ndl["until"], ["2025-01-31"])
        self.assertEqual(qs_ndl["idx"], ["26"])
        self.assertEqual(qs_ndl["any"], ["Sakura"])

        # NDL ISBN query -> isbn=<digits>
        harvest_ndl_japan(
            year=2025, month=11, query="978-4-08-881234-5", urlopen_fn=fake_urlopen
        )
        qs_isbn = parse_qs(urlparse(captured_urls[-1]).query)
        self.assertEqual(qs_isbn["isbn"], ["9784088812345"])

        # BnF page=3, limit=10 -> startRecord=21 + CQL injection stripped safely
        poisoned = 'Asterix") OR (bib.title any "Hack'
        sanitized = sanitize_cql_query(poisoned)
        self.assertNotIn('"', sanitized)
        self.assertNotIn("(", sanitized)
        self.assertNotIn("bib.title", sanitized.lower())

        harvest_bnf_france(
            year=2025, limit=10, page=3, query=poisoned, urlopen_fn=fake_urlopen
        )
        qs_bnf = parse_qs(urlparse(captured_urls[-1]).query)
        self.assertEqual(qs_bnf["startRecord"], ["21"])
        self.assertNotIn('bib.title any "Hack"', qs_bnf["query"][0])

    def test_run_harvester_translation_and_original_language_draft_fidelity(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            wb_path = tmp / "workbench.db"
            db_path = build_sample_gcd_sqlite(tmp / "gcd.db")

            def fake_ai(_prompt: str) -> str:
                return json.dumps(
                    {
                        "translations": [
                            {
                                "id": "R100000002-I00001",
                                "english": "Cherry Blossom Quest",
                                "romaji": "Sakura Kuesuto",
                            },
                            {
                                "id": "R100000002-I00002",
                                "english": "Missing Manga EN",
                                "romaji": "Missing Manga RM",
                            },
                        ]
                    }
                )

            res = run_harvester(
                HarvestRequest(
                    source="ndl_japan",
                    year=2025,
                    month=None,
                    limit=25,
                    page=1,
                    translate_titles=True,
                ),
                dump_path=db_path,
                workbench_db_path=wb_path,
                urlopen_fn=lambda req, timeout=0: _FakeHttpResponse(_SAMPLE_NDL_XML),
                generate_fn=fake_ai,
            )
            self.assertFalse(res.from_cache)
            self.assertEqual(res.total_pages, 52)
            self.assertTrue(res.has_next_page)
            self.assertFalse(res.has_prev_page)
            self.assertTrue(any("sampled January" in w for w in res.warnings))
            self.assertEqual(res.records[0].title_english, "Cherry Blossom Quest")
            self.assertEqual(res.records[0].title_romaji, "Sakura Kuesuto")

            # Critical GCD fidelity: IssueDraft MUST keep original language, never English/Romaji
            draft = harvested_record_to_issue_draft(res.records[0])
            self.assertEqual(draft.series_name, "Sakura Comic Series")
            self.assertEqual(draft.sequences[1].title, "Sakura Quest")
            self.assertNotIn("Cherry Blossom", draft.series_name)
            self.assertNotIn("Cherry Blossom", draft.sequences[1].title)

    def test_cache_store_browse_and_background_sync_job_and_cancel(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            wb_path = tmp / "workbench.db"
            db_path = build_sample_gcd_sqlite(tmp / "gcd.db")
            conn = sqlite3.connect(db_path)
            conn.execute("ALTER TABLE gcd_issue ADD COLUMN valid_isbn TEXT DEFAULT ''")
            conn.execute(
                "UPDATE gcd_issue SET valid_isbn = '9784088812345' WHERE id = 10001"
            )
            conn.commit()
            conn.close()

            # 1. Start a BnF background sync job (multi-page mocked SRU)
            bnf_page_1 = _SAMPLE_BNF_SRU_XML.replace(
                b"<srw:numberOfRecords>5331</srw:numberOfRecords>",
                b"<srw:numberOfRecords>2</srw:numberOfRecords>",
            )
            bnf_page_2 = _SAMPLE_BNF_SRU_XML.replace(
                b"<srw:numberOfRecords>5331</srw:numberOfRecords>",
                b"<srw:numberOfRecords>2</srw:numberOfRecords>",
            ).replace(b"cb47500001x", b"cb47500002y").replace(
                b"Les Chroniques de Lune. Tome 2", b"Le Voyage Fantastique"
            )

            def multi_page_urlopen(req, timeout=0):
                qs = parse_qs(urlparse(req.full_url).query)
                start = int(qs.get("startRecord", ["1"])[0])
                return _FakeHttpResponse(bnf_page_1 if start == 1 else bnf_page_2)

            job = start_harvest_job(
                HarvestJobRequest(source="bnf_france", year=2025, page_size=25),
                workbench_db_path=wb_path,
                dump_path=db_path,
                sleep_fn=lambda _: None,
                urlopen_fn=multi_page_urlopen,
            )

            final_job = job
            for _ in range(50):
                st = get_harvest_job(wb_path, job.job_id)
                if st and st.status in ("completed", "failed", "cancelled"):
                    final_job = st
                    break
                time.sleep(0.02)

            self.assertEqual(final_job.status, "completed")
            self.assertEqual(final_job.progress_pct, 100.0)
            self.assertGreaterEqual(final_job.records_fetched, 1)

            # Upsert NDL records and test offline browse + search + translation join
            upsert_harvested_records(
                wb_path,
                [
                    HarvestedComicRecord(
                        source="ndl_japan",
                        source_record_id="rec-1",
                        country_code="jp",
                        language_code="ja",
                        title="サクラ",
                        title_transcription="サクラ",
                        title_english="Cherry Blossom",
                        publisher="Shueisha",
                        isbn="9784088812345",
                        in_gcd=True,
                        matched_gcd_issue_id=10001,
                        match_method="isbn",
                    ),
                    HarvestedComicRecord(
                        source="ndl_japan",
                        source_record_id="rec-2",
                        country_code="jp",
                        language_code="ja",
                        title="月光",
                        title_transcription="ゲッコウ",
                        title_english="Moonlight",
                        publisher="Kodansha",
                        isbn="9784065301111",
                        in_gcd=False,
                    ),
                ],
                source="ndl_japan",
                year=2025,
                month=1,
            )

            overview = get_cache_overview(wb_path)
            ndl_entry = next(
                e for e in overview.entries if e.source == "ndl_japan" and e.year == 2025
            )
            self.assertEqual(ndl_entry.total_cached, 2)
            self.assertEqual(ndl_entry.already_in_gcd_count, 1)
            self.assertEqual(ndl_entry.missing_from_gcd_count, 1)
            self.assertEqual(ndl_entry.translated_count, 2)

            # Offline search by English title + only_missing filter
            browsed = browse_cached_harvest(
                wb_path,
                source="ndl_japan",
                year=2025,
                query="Moonlight",
                only_missing=True,
            )
            self.assertTrue(browsed.from_cache)
            self.assertEqual(len(browsed.records), 1)
            self.assertEqual(browsed.records[0].source_record_id, "rec-2")
            self.assertEqual(browsed.records[0].title_romaji, "Gekkou")

            # Cancellation test for in-progress job
            gate = threading.Event()

            def blocking_urlopen(req, timeout=0):
                gate.wait(timeout=1.5)
                return _FakeHttpResponse(_SAMPLE_NDL_XML)

            job_c = start_harvest_job(
                HarvestJobRequest(source="ndl_japan", year=2024, page_size=25),
                workbench_db_path=wb_path,
                sleep_fn=lambda _: None,
                urlopen_fn=blocking_urlopen,
            )
            cancelled = cancel_harvest_job(wb_path, job_c.job_id)
            self.assertIsNotNone(cancelled)
            assert cancelled is not None
            self.assertEqual(cancelled.status, "cancelled")
            gate.set()
            time.sleep(0.05)

    def test_common_fetch_security_errors_and_size_cap(self) -> None:
        with self.assertRaises(HarvesterError) as ctx_http:
            fetch_and_parse_xml("http://insecure.example.com/feed")
        self.assertEqual(ctx_http.exception.code, "HARVESTER_URL_ERROR")

        # > 10 MiB payload cap
        with self.assertRaises(HarvesterError) as ctx_big:
            fetch_and_parse_xml(
                "https://example.com/big",
                urlopen_fn=lambda req, timeout=0: _FakeHttpResponse(
                    b"x" * (MAX_FEED_BYTES + 10)
                ),
            )
        self.assertEqual(ctx_big.exception.code, "HARVESTER_PARSE_ERROR")

        # HTTPError -> HARVESTER_NETWORK_ERROR
        def raise_http_err(req, timeout=0):
            raise urllib.error.HTTPError(
                req.full_url, 503, "Service Unavailable", None, None  # type: ignore[arg-type]
            )

        with self.assertRaises(HarvesterError) as ctx_503:
            fetch_and_parse_xml("https://example.com/503", urlopen_fn=raise_http_err)
        self.assertEqual(ctx_503.exception.code, "HARVESTER_NETWORK_ERROR")

        # TimeoutError / URLError -> HARVESTER_NETWORK_ERROR
        with self.assertRaises(HarvesterError) as ctx_to:
            fetch_and_parse_xml(
                "https://example.com/to",
                urlopen_fn=lambda req, timeout=0: (_ for _ in ()).throw(
                    TimeoutError("timed out")
                ),
            )
        self.assertEqual(ctx_to.exception.code, "HARVESTER_NETWORK_ERROR")

        # Invalid UTF-8 & Malformed XML
        with self.assertRaises(HarvesterError) as ctx_utf:
            fetch_and_parse_xml(
                "https://example.com/bad-utf8",
                urlopen_fn=lambda req, timeout=0: _FakeHttpResponse(b"\xff\xfe\xfd"),
            )
        self.assertEqual(ctx_utf.exception.code, "HARVESTER_PARSE_ERROR")

        with self.assertRaises(HarvesterError) as ctx_xml:
            fetch_and_parse_xml(
                "https://example.com/bad-xml",
                urlopen_fn=lambda req, timeout=0: _FakeHttpResponse(b"<rss><unclosed>"),
            )
        self.assertEqual(ctx_xml.exception.code, "HARVESTER_PARSE_ERROR")

    def test_ndl_12_month_loop_retry_dedup_max_records_and_browse_pagination(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            wb_path = tmp / "workbench.db"
            missing_wb = tmp / "missing.db"

            # Missing workbench DB degrades cleanly
            self.assertEqual(get_cache_overview(missing_wb).entries, [])
            self.assertIsNone(get_harvest_job(missing_wb, "no-such-job"))
            self.assertIsNone(cancel_harvest_job(missing_wb, "no-such-job"))
            empty_browse = browse_cached_harvest(missing_wb, source="ndl_japan", year=2025)
            self.assertEqual(empty_browse.fetched_count, 0)
            self.assertTrue(empty_browse.from_cache)

            # 12-month NDL loop with 1 transient retry failure on month 3 + max_records=15
            seen_months: list[str] = []
            retry_once = {"done": False}

            def ndl_12m_urlopen(req, timeout=0):
                qs = parse_qs(urlparse(req.full_url).query)
                from_d = qs["from"][0]
                month_str = from_d.split("-")[1]
                seen_months.append(month_str)
                if month_str == "03" and not retry_once["done"]:
                    retry_once["done"] = True
                    raise urllib.error.HTTPError(
                        req.full_url, 503, "Transient", None, None  # type: ignore[arg-type]
                    )
                payload = _SAMPLE_NDL_XML.replace(
                    b"<openSearch:totalResults>1288</openSearch:totalResults>",
                    b"<openSearch:totalResults>2</openSearch:totalResults>",
                ).replace(
                    b"R100000002-I00001", f"R100-{month_str}-1".encode("ascii")
                ).replace(
                    b"<link>https://ndlsearch.ndl.go.jp/books/R100000002-I00002</link>",
                    f"<guid>R100-{month_str}-2</guid><link>https://ndlsearch.ndl.go.jp/books/R100-{month_str}-2</link>".encode("ascii"),
                )
                return _FakeHttpResponse(payload)

            job_12m = start_harvest_job(
                HarvestJobRequest(source="ndl_japan", year=2025, page_size=25),
                workbench_db_path=wb_path,
                sleep_fn=lambda _: None,
                urlopen_fn=ndl_12m_urlopen,
            )
            done_12m = job_12m
            for _ in range(80):
                st = get_harvest_job(wb_path, job_12m.job_id)
                if st and st.status in ("completed", "failed", "cancelled"):
                    done_12m = st
                    break
                time.sleep(0.02)

            self.assertEqual(done_12m.status, "completed")
            self.assertEqual(len(set(seen_months)), 12)
            self.assertTrue(retry_once["done"])
            self.assertEqual(done_12m.records_fetched, 24)

            # max_records cap stops early after 3 records on a separate year
            j_cap = start_harvest_job(
                HarvestJobRequest(
                    source="ndl_japan", year=2021, page_size=25, max_records=3
                ),
                workbench_db_path=wb_path,
                sleep_fn=lambda _: None,
                urlopen_fn=ndl_12m_urlopen,
            )
            done_cap = j_cap
            for _ in range(60):
                st = get_harvest_job(wb_path, j_cap.job_id)
                if st and st.status in ("completed", "failed", "cancelled"):
                    done_cap = st
                    break
                time.sleep(0.02)
            self.assertEqual(done_cap.status, "completed")
            self.assertEqual(done_cap.records_fetched, 3)

            # Browse cached page 2 with limit=10 & AI translation callback
            page2 = browse_cached_harvest(
                wb_path,
                source="ndl_japan",
                year=2025,
                page=2,
                limit=10,
                translate_titles=True,
                generate_fn=lambda _p: json.dumps({"translations": []}),
            )
            self.assertEqual(page2.page, 2)
            self.assertEqual(page2.total_pages, 3)
            self.assertTrue(page2.has_prev_page)
            self.assertTrue(page2.has_next_page)
            self.assertEqual(len(page2.records), 10)

            # Active job deduplication while job thread is blocked
            gate = threading.Event()

            def slow_open(req, timeout=0):
                gate.wait(timeout=1.5)
                return _FakeHttpResponse(_SAMPLE_NDL_XML)

            j1 = start_harvest_job(
                HarvestJobRequest(source="ndl_japan", year=2023, page_size=25),
                workbench_db_path=wb_path,
                sleep_fn=lambda _: None,
                urlopen_fn=slow_open,
            )
            j2 = start_harvest_job(
                HarvestJobRequest(source="ndl_japan", year=2023, page_size=25),
                workbench_db_path=wb_path,
                sleep_fn=lambda _: None,
                urlopen_fn=slow_open,
            )
            self.assertEqual(j1.job_id, j2.job_id)
            cancel_harvest_job(wb_path, j1.job_id)
            gate.set()
            time.sleep(0.05)

            # 3 consecutive failures -> status='failed'
            def always_fail(req, timeout=0):
                raise urllib.error.URLError("down")

            j_fail = start_harvest_job(
                HarvestJobRequest(source="ndl_japan", year=2022, page_size=25),
                workbench_db_path=wb_path,
                sleep_fn=lambda _: None,
                urlopen_fn=always_fail,
            )
            failed_st = j_fail
            for _ in range(60):
                st = get_harvest_job(wb_path, j_fail.job_id)
                if st and st.status in ("completed", "failed", "cancelled"):
                    failed_st = st
                    break
                time.sleep(0.02)
            self.assertEqual(failed_st.status, "failed")
            self.assertTrue(bool(failed_st.error_message))


if __name__ == "__main__":
    unittest.main()
