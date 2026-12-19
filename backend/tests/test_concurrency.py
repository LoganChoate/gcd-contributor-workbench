"""Multi-threaded SQLite WAL + PRAGMA busy_timeout concurrency resilience tests."""

from __future__ import annotations

import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path

from backend.benchmarks import create_benchmark, list_benchmarks
from backend.collection import import_collection_bytes, query_collection_items
from backend.drafts import list_drafts, save_draft
from backend.gcd_db import open_workbench_db
from backend.harvesters import get_cache_overview, upsert_harvested_records
from backend.tests.fixtures.sample_gcd import build_sample_gcd_sqlite
from shared.schemas.models import (
    BenchmarkCreateRequest,
    HarvestedComicRecord,
    IssueDraft,
    SequenceDraft,
    StoryType,
)


class SqliteWalConcurrencyTests(unittest.TestCase):
    def test_concurrent_multi_writer_wal_and_busy_timeout(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            wb_path = tmp / "workbench.db"
            dump_path = build_sample_gcd_sqlite(tmp / "gcd.db")

            # Verify PRAGMA journal_mode = wal and PRAGMA busy_timeout = 5000
            probe_conn = open_workbench_db(wb_path)
            try:
                jm = str(probe_conn.execute("PRAGMA journal_mode;").fetchone()[0]).lower()
                bt = int(probe_conn.execute("PRAGMA busy_timeout;").fetchone()[0])
                self.assertEqual(jm, "wal")
                self.assertEqual(bt, 5000)
            finally:
                probe_conn.close()

            iterations = 10
            barrier = threading.Barrier(4)
            errors: list[tuple[str, BaseException]] = []
            err_lock = threading.Lock()

            def record_error(name: str, exc: BaseException) -> None:
                with err_lock:
                    errors.append((name, exc))

            def draft_worker() -> None:
                try:
                    barrier.wait(timeout=5.0)
                    for i in range(iterations):
                        save_draft(
                            wb_path,
                            IssueDraft(
                                gcd_issue_id=10001,
                                series_name="Cosmic Rangers",
                                number=str(i + 1),
                                publication_date="May 1985",
                                price="0.75 USD",
                                no_barcode=True,
                                no_isbn=True,
                                sequences=[
                                    SequenceDraft(
                                        sequence_number=0,
                                        story_type=StoryType.COVER,
                                        page_count=1.0,
                                        no_script=True,
                                        no_letters=True,
                                        no_editing=True,
                                    )
                                ],
                            ),
                            draft_id=f"concurrent-draft-{i}",
                        )
                        list_drafts(wb_path, limit=20)
                except BaseException as exc:  # noqa: BLE001
                    record_error("drafts", exc)

            def benchmark_worker() -> None:
                try:
                    barrier.wait(timeout=5.0)
                    for i in range(iterations):
                        create_benchmark(
                            wb_path,
                            BenchmarkCreateRequest(
                                gcd_issue_id=10001 + i,
                                series_name="Cosmic Rangers",
                                number=str(i + 1),
                                elapsed_seconds=30.0 + i,
                                approval_status="draft",
                            ),
                        )
                        list_benchmarks(wb_path)
                except BaseException as exc:  # noqa: BLE001
                    record_error("benchmarks", exc)

            def collection_worker() -> None:
                try:
                    barrier.wait(timeout=5.0)
                    for i in range(iterations):
                        csv_bytes = (
                            "Series,Issue,Publisher,Release Date\n"
                            f'Cosmic Rangers,{1 + (i % 3)},Starlight Comics,"May 1985"\n'
                        ).encode("utf-8")
                        col = import_collection_bytes(
                            csv_bytes,
                            f"col_{i}.csv",
                            dump_path,
                            wb_path,
                            name=f"Shelf {i}",
                        )
                        query_collection_items(wb_path, col.collection_id, limit=5)
                except BaseException as exc:  # noqa: BLE001
                    record_error("collection", exc)

            def harvester_worker() -> None:
                try:
                    barrier.wait(timeout=5.0)
                    for i in range(iterations):
                        upsert_harvested_records(
                            wb_path,
                            [
                                HarvestedComicRecord(
                                    source="ndl_japan",
                                    source_record_id=f"conc-{i}",
                                    country_code="jp",
                                    language_code="ja",
                                    title=f"Manga Vol {i}",
                                    publisher="Kodansha",
                                    isbn=f"97840653011{i:02d}",
                                )
                            ],
                            source="ndl_japan",
                            year=2025,
                            month=(i % 12) + 1,
                        )
                        get_cache_overview(wb_path)
                except BaseException as exc:  # noqa: BLE001
                    record_error("harvester", exc)

            threads = [
                threading.Thread(target=draft_worker, name="w-drafts"),
                threading.Thread(target=benchmark_worker, name="w-benchmarks"),
                threading.Thread(target=collection_worker, name="w-collection"),
                threading.Thread(target=harvester_worker, name="w-harvester"),
            ]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=30.0)
                self.assertFalse(t.is_alive(), f"Thread {t.name} timed out")

            self.assertEqual(errors, [], f"Concurrent SQLite errors occurred: {errors}")

            # Verify exact persisted row counts
            conn = sqlite3.connect(wb_path)
            try:
                drafts_cnt = conn.execute("SELECT COUNT(*) FROM saved_drafts").fetchone()[0]
                bench_cnt = conn.execute("SELECT COUNT(*) FROM benchmark_logs").fetchone()[0]
                cols_cnt = conn.execute("SELECT COUNT(*) FROM collections").fetchone()[0]
                harv_cnt = conn.execute("SELECT COUNT(*) FROM harvested_catalog").fetchone()[0]
            finally:
                conn.close()

            self.assertEqual(drafts_cnt, iterations)
            self.assertEqual(bench_cnt, iterations)
            self.assertEqual(cols_cnt, iterations)
            self.assertEqual(harv_cnt, iterations)


if __name__ == "__main__":
    unittest.main()
