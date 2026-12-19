"""Opt-in live external feed canary suite (NOT named test_*.py so PR CI stays 100% offline).

Run manually when verifying live external network feeds:
    RUN_LIVE_CANARIES=1 python -m unittest backend/tests/live_canaries.py -v
"""

from __future__ import annotations

import os
import unittest

from backend.core.config import Settings
from backend.harvesters.bnf_france import harvest_bnf_france
from backend.harvesters.dnb_germany import harvest_dnb_germany
from backend.harvesters.ndl_japan import harvest_ndl_japan
from backend.harvesters.translator import translate_harvested_records
from shared.schemas.models import HarvestedComicRecord

_RUN_CANARIES = os.environ.get("RUN_LIVE_CANARIES") == "1"


@unittest.skipUnless(
    _RUN_CANARIES,
    "Set RUN_LIVE_CANARIES=1 to run live external feed canaries.",
)
class LiveExternalFeedCanaries(unittest.TestCase):
    def test_live_ndl_japan_opensearch_2025_11(self) -> None:
        total, records, _query_desc = harvest_ndl_japan(year=2025, month=11, limit=3)
        self.assertGreater(total, 0)
        self.assertGreater(len(records), 0)
        self.assertTrue(all(rec.title.strip() for rec in records))

    def test_live_bnf_france_sru_2025(self) -> None:
        total, records, _query_desc = harvest_bnf_france(year=2025, limit=3)
        self.assertGreater(total, 0)
        self.assertGreater(len(records), 0)
        self.assertTrue(all(rec.title.strip() for rec in records))

    def test_live_dnb_germany_sru_2025(self) -> None:
        total, records, _query_desc = harvest_dnb_germany(year=2025, limit=3)
        self.assertGreater(total, 0)
        self.assertGreater(len(records), 0)
        self.assertTrue(all(rec.title.strip() for rec in records))
        self.assertTrue(all(rec.source == "dnb_germany" for rec in records))

    def test_live_gemini_flash_translation_reachability(self) -> None:
        settings = Settings.from_env()
        if not settings.gemini_api_key.strip():
            self.skipTest("GEMINI_API_KEY not configured in Settings.from_env().")

        sample = [
            HarvestedComicRecord(
                source="ndl_japan",
                source_record_id="canary-ndl-1",
                country_code="jp",
                language_code="jpn",
                title="進撃の巨人",
                title_transcription="シンゲキ ノ キョジン",
            )
        ]
        updated, count, provider = translate_harvested_records(
            sample,
            api_key=settings.gemini_api_key,
            model_name=settings.gemini_model,
            enable_ai=True,
        )
        self.assertGreaterEqual(count, 1)
        self.assertTrue(updated[0].title_romaji.strip())
        self.assertTrue(
            updated[0].title_english.strip(),
            f"Expected live Gemini English translation (provider={provider}).",
        )


if __name__ == "__main__":
    unittest.main()
