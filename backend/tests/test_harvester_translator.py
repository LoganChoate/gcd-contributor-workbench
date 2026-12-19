"""Unit tests for the $0 Japanese Romaji converter, cache, and Gemini batch translator."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from backend.harvesters.translator import (
    init_translation_cache,
    kana_to_romaji,
    translate_harvested_records,
)
from shared.schemas.models import HarvestedComicRecord


def _ndl_record(
    rec_id: str,
    title: str,
    transcription: str = "",
) -> HarvestedComicRecord:
    return HarvestedComicRecord(
        source="ndl_japan",
        source_record_id=rec_id,
        country_code="jp",
        language_code="jpn",
        title=title,
        title_transcription=transcription,
        publisher="講談社",
        publication_date="2025-11",
    )


def _bnf_record(rec_id: str, title: str) -> HarvestedComicRecord:
    return HarvestedComicRecord(
        source="bnf_france",
        source_record_id=rec_id,
        country_code="fr",
        language_code="fre",
        title=title,
        publisher="Dargaud",
        publication_date="2025",
    )


class KanaToRomajiTests(unittest.TestCase):
    def test_katakana_and_hiragana_hepburn_conversions(self) -> None:
        self.assertEqual(kana_to_romaji("シンゲキ ノ キョジン"), "Shingeki no Kyojin")
        self.assertEqual(kana_to_romaji("キメツ ノ ヤイバ"), "Kimetsu no Yaiba")
        self.assertEqual(kana_to_romaji("ひらがな と カタカナ"), "Hiragana to Katakana")
        self.assertEqual(kana_to_romaji("チェンソーマン"), "Chensoman")

    def test_gemination_sokuon_moraic_n_and_extended_digraphs(self) -> None:
        self.assertEqual(kana_to_romaji("ブラック ジャック"), "Burakku Jakku")
        self.assertEqual(kana_to_romaji("マッチ ポンプ"), "Matchi Ponpu")
        self.assertEqual(kana_to_romaji("シンイチ"), "Shin'ichi")
        self.assertEqual(kana_to_romaji("ｶﾀｶﾅ ﾃｨｰ ﾌｧｲﾙ"), "Katakana Ti Fairu")
        self.assertEqual(kana_to_romaji(""), "")


class TranslateHarvestedRecordsTests(unittest.TestCase):
    def test_zero_dollar_romaji_without_ai_and_skips_pure_kanji_or_french(self) -> None:
        recs = [
            _ndl_record("ndl-1", "進撃の巨人", "シンゲキ ノ キョジン"),
            _ndl_record("ndl-2", "無題漢字", ""),
            _bnf_record("bnf-1", "Les Mondes de Thorgal"),
        ]
        updated, count, provider = translate_harvested_records(recs, enable_ai=False)
        self.assertEqual(provider, "romaji_only")
        self.assertEqual(count, 1)
        self.assertEqual(updated[0].title_romaji, "Shingeki no Kyojin")
        self.assertEqual(updated[0].title_english, "")
        self.assertEqual(updated[0].translation_source, "romaji_only")
        # Pure kanji without kana transcription is not falsely labeled romaji_only
        self.assertEqual(updated[1].title_romaji, "")
        self.assertEqual(updated[1].translation_source, "none")
        # Non-Japanese record untouched
        self.assertEqual(updated[2].title_romaji, "")
        self.assertEqual(updated[2].translation_source, "none")
        # Input records were not mutated in place
        self.assertEqual(recs[0].title_romaji, "")

    def test_batched_mock_generate_fn_populates_cache_and_hits_cache_next_call(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "workbench.db"
            init_translation_cache(db_path)

            recs = [
                _ndl_record("ndl-10", "進撃の巨人", "シンゲキ ノ キョジン"),
                _bnf_record("bnf-10", "Le Château des Animaux"),
            ]
            prompts_seen: list[str] = []

            def fake_generate(prompt: str) -> str:
                prompts_seen.append(prompt)
                return json.dumps(
                    {
                        "translations": [
                            {
                                "id": "ndl-10",
                                "english": "Attack on Titan",
                                "romaji": "Shingeki no Kyojin",
                            },
                            {
                                "id": "bnf-10",
                                "english": "Animal Castle",
                                "romaji": "",
                            },
                        ]
                    }
                )

            first_res, first_count, first_provider = translate_harvested_records(
                recs,
                workbench_db_path=db_path,
                enable_ai=True,
                model_name="gemini-3.5-flash",
                generate_fn=fake_generate,
            )
            self.assertEqual(len(prompts_seen), 1)
            self.assertEqual(first_count, 2)
            self.assertEqual(first_provider, "gemini:gemini-3.5-flash")
            self.assertEqual(first_res[0].title_english, "Attack on Titan")
            self.assertEqual(first_res[0].title_romaji, "Shingeki no Kyojin")
            self.assertEqual(first_res[0].translation_source, "gemini")
            self.assertEqual(first_res[1].title_english, "Animal Castle")
            self.assertEqual(first_res[1].translation_source, "gemini")

            # Verify persisted in SQLite cache
            conn = sqlite3.connect(db_path)
            try:
                rows = conn.execute(
                    "SELECT source, source_record_id, title_english FROM harvested_title_translations"
                ).fetchall()
            finally:
                conn.close()
            self.assertEqual(len(rows), 2)

            # Second call with enable_ai=True should hit cache and NEVER invoke generate_fn again
            def fail_if_called(prompt: str) -> str:
                raise AssertionError("generate_fn should not be called on cache hit")

            second_res, second_count, second_provider = translate_harvested_records(
                recs,
                workbench_db_path=db_path,
                enable_ai=True,
                generate_fn=fail_if_called,
            )
            self.assertEqual(second_count, 2)
            self.assertEqual(second_provider, "cache")
            self.assertEqual(second_res[0].title_english, "Attack on Titan")
            self.assertEqual(second_res[0].translation_source, "cache")
            self.assertEqual(second_res[1].title_english, "Animal Castle")
            self.assertEqual(second_res[1].translation_source, "cache")

    def test_batches_more_than_50_records_into_50_item_chunks(self) -> None:
        recs = [
            _ndl_record(f"ndl-{i}", f"漫画 {i}", "マンガ")
            for i in range(60)
        ]
        batch_calls: list[int] = []

        def fake_generate(prompt: str) -> str:
            payload = json.loads(prompt.split("INPUT:\n", 1)[1])
            batch_calls.append(len(payload))
            return json.dumps(
                {
                    "translations": [
                        {"id": item["id"], "english": f"Comic {item['id']}", "romaji": ""}
                        for item in payload
                    ]
                }
            )

        updated, count, provider = translate_harvested_records(
            recs,
            enable_ai=True,
            generate_fn=fake_generate,
        )
        self.assertEqual(batch_calls, [50, 10])
        self.assertEqual(count, 60)
        self.assertEqual(provider, "gemini:gemini-3.5-flash")
        self.assertEqual(updated[59].title_english, "Comic ndl-59")

    def test_graceful_fallback_when_api_key_missing_or_generate_raises(self) -> None:
        recs = [_ndl_record("ndl-err", "ワンピース", "ワン ピース")]

        # Missing API key + no generate_fn falls back cleanly to romaji_only
        res_no_key, count_no_key, prov_no_key = translate_harvested_records(
            recs,
            api_key="",
            enable_ai=True,
        )
        self.assertEqual(count_no_key, 1)
        self.assertEqual(prov_no_key, "romaji_only")
        self.assertEqual(res_no_key[0].title_romaji, "Wan Pisu")
        self.assertEqual(res_no_key[0].title_english, "")

        # Exception raised in generate_fn degrades gracefully without raising
        def boom(prompt: str) -> str:
            raise RuntimeError("Upstream quota exceeded")

        res_boom, count_boom, prov_boom = translate_harvested_records(
            recs,
            enable_ai=True,
            generate_fn=boom,
        )
        self.assertEqual(count_boom, 1)
        self.assertEqual(prov_boom, "romaji_only")
        self.assertEqual(res_boom[0].title_romaji, "Wan Pisu")

        # Network error via urllib fallback degrades gracefully without leaking key
        fake_key = "AIza" + "SyTranslatorTestKey123456"
        with mock.patch(
            "urllib.request.urlopen",
            side_effect=urllib.error.URLError(f"Failed for {fake_key}"),
        ):
            res_net, count_net, prov_net = translate_harvested_records(
                recs,
                api_key=fake_key,
                enable_ai=True,
            )
        self.assertEqual(count_net, 1)
        self.assertEqual(prov_net, "romaji_only")
        self.assertEqual(res_net[0].title_romaji, "Wan Pisu")

    def test_gemini_model_fallback_on_transient_503(self) -> None:
        from backend.harvesters import translator as tr_mod

        recs = [_bnf_record("bnf-503", "Dans la peau de Miwa")]
        attempted: list[str] = []

        def fake_single(prompt: str, *, api_key: str, model_name: str) -> str:
            attempted.append(model_name)
            if model_name == "gemini-3.5-flash":
                raise RuntimeError("HTTP Error 503: Service Unavailable")
            return json.dumps(
                {
                    "translations": [
                        {
                            "id": "bnf-503",
                            "english": "In Miwa's Shoes",
                            "romaji": "",
                        }
                    ]
                }
            )

        with mock.patch.object(tr_mod, "_call_gemini_single_model", side_effect=fake_single):
            updated, count, provider = translate_harvested_records(
                recs,
                api_key="test-key-value",
                model_name="gemini-3.5-flash",
                enable_ai=True,
            )

        self.assertEqual(attempted, ["gemini-3.5-flash", "gemini-3.5-flash-lite"])
        self.assertEqual(count, 1)
        self.assertEqual(provider, "gemini:gemini-3.5-flash-lite")
        self.assertEqual(updated[0].title_english, "In Miwa's Shoes")
        self.assertEqual(updated[0].translation_source, "gemini")


if __name__ == "__main__":
    unittest.main()
