"""Unit tests for backend/auditor (completeness snapshots, gap breakdowns, impact queue, forum requests)."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from backend.auditor import (
    AuditError,
    generate_forum_verification_request,
    get_latest_snapshot,
    get_snapshot_history,
    prune_old_snapshot_targets,
    query_impact_targets,
    run_audit_snapshot,
)
from backend.gcd_db import DumpNotFoundError
from backend.tests.fixtures.sample_gcd import build_sample_gcd_sqlite
from shared.schemas.models import CompletenessStatus, EffortTier, GapCategory


class AuditorTests(unittest.TestCase):
    def test_run_audit_snapshot_completeness_and_breakdowns(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            dump_path = build_sample_gcd_sqlite(tmp / "gcd.db")
            wb_path = tmp / "workbench.db"

            summary = run_audit_snapshot(dump_path, wb_path, dump_date="2026-12-01")
            self.assertEqual(summary.dump_filename, "gcd.db")
            self.assertEqual(summary.dump_date, "2026-12-01")
            self.assertEqual(summary.total_publishers, 2)
            self.assertEqual(summary.total_series, 2)
            self.assertEqual(summary.total_issues, 5)
            self.assertEqual(summary.total_stories, 7)
            self.assertEqual(summary.complete_issues, 2)
            self.assertEqual(summary.partial_issues, 2)
            self.assertEqual(summary.skeleton_issues, 1)
            self.assertEqual(summary.overall_completeness_pct, 40.0)

            pub_map = {item.label: item for item in summary.by_publisher}
            self.assertEqual(pub_map["Starlight Comics"].complete_issues, 2)
            self.assertEqual(pub_map["Starlight Comics"].partial_issues, 1)
            self.assertEqual(pub_map["Starlight Comics"].completeness_pct, 66.7)
            self.assertEqual(pub_map["Indie Press Collective"].complete_issues, 0)
            self.assertEqual(pub_map["Indie Press Collective"].partial_issues, 1)
            self.assertEqual(pub_map["Indie Press Collective"].skeleton_issues, 1)

            dec_map = {item.key: item for item in summary.by_decade}
            self.assertIn("1980s", dec_map)
            self.assertIn("1990s", dec_map)
            self.assertEqual(dec_map["1980s"].total_issues, 3)
            self.assertEqual(dec_map["1990s"].total_issues, 2)

            ctry_map = {item.key: item for item in summary.by_country}
            self.assertEqual(ctry_map["us"].total_issues, 5)

            gap_map = {g.category: g for g in summary.field_gaps}
            self.assertEqual(gap_map[GapCategory.MISSING_BARCODE_OR_ISBN].missing_count, 3)
            self.assertEqual(gap_map[GapCategory.MISSING_BARCODE_OR_ISBN].missing_pct, 60.0)
            self.assertEqual(gap_map[GapCategory.UNINDEXED].missing_count, 1)
            self.assertEqual(gap_map[GapCategory.PAGE_TOTAL_MISMATCH].missing_count, 1)
            self.assertEqual(gap_map[GapCategory.UNLINKED_CREATORS].missing_count, 1)

            # Top ranked target must be 10002 (Cosmic Rangers #2 in 66.7%-complete series)
            self.assertEqual(len(summary.top_impact_targets), 3)
            top = summary.top_impact_targets[0]
            self.assertEqual(top.gcd_issue_id, 10002)
            self.assertEqual(top.completeness_status, CompletenessStatus.PARTIAL)
            self.assertEqual(top.series_completeness_pct, 66.7)
            self.assertEqual(top.comics_org_url, "https://www.comics.org/issue/10002/")

            # Verify official GCD is_indexed breakdown & dual Backlog/Precision queues
            self.assertIsNotNone(summary.gcd_official_status)
            assert summary.gcd_official_status is not None
            self.assertEqual(summary.gcd_official_status.full_index_10, 3)
            self.assertEqual(summary.gcd_official_status.partial_no_pages_2, 1)
            self.assertEqual(summary.gcd_official_status.partial_ten_percent_3, 0)
            self.assertEqual(summary.gcd_official_status.cover_only_1, 0)
            self.assertEqual(summary.gcd_official_status.skeleton_0, 1)
            self.assertEqual(summary.gcd_official_status.gcd_full_index_pct, 60.0)
            self.assertEqual(summary.gcd_official_status.gcd_partial_pct, 20.0)
            self.assertEqual(summary.gcd_official_status.gcd_skeleton_pct, 20.0)

            self.assertEqual([t.gcd_issue_id for t in summary.top_precision_targets], [10002])
            self.assertEqual(summary.top_precision_targets[0].priority_mode, "precision")
            self.assertEqual(summary.top_precision_targets[0].gcd_is_indexed, 10)

            self.assertEqual([t.gcd_issue_id for t in summary.top_backlog_targets], [20002, 20001])
            self.assertTrue(all(t.priority_mode == "backlog" for t in summary.top_backlog_targets))
            self.assertEqual(summary.top_backlog_targets[0].gcd_is_indexed, 2)
            self.assertEqual(summary.top_backlog_targets[1].gcd_is_indexed, 0)

    def test_snapshot_persistence_and_history(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            dump_path = build_sample_gcd_sqlite(tmp / "gcd.db")
            wb_path = tmp / "workbench.db"

            self.assertIsNone(get_latest_snapshot(wb_path))
            self.assertEqual(get_snapshot_history(wb_path), [])
            self.assertEqual(query_impact_targets(wb_path), [])

            snap1 = run_audit_snapshot(dump_path, wb_path, dump_date="2026-11-01")
            # Complete issue 10002 partial -> add another snapshot to verify diff/history
            snap2 = run_audit_snapshot(dump_path, wb_path, dump_date="2026-12-01")

            latest = get_latest_snapshot(wb_path)
            self.assertIsNotNone(latest)
            assert latest is not None
            self.assertEqual(latest.snapshot_id, snap2.snapshot_id)

            history = get_snapshot_history(wb_path)
            self.assertEqual(len(history), 2)
            self.assertEqual(history[0].snapshot_id, snap1.snapshot_id)
            self.assertEqual(history[1].snapshot_id, snap2.snapshot_id)

    def test_query_impact_targets_filters_and_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            dump_path = build_sample_gcd_sqlite(tmp / "gcd.db")
            wb_path = tmp / "workbench.db"
            run_audit_snapshot(dump_path, wb_path)

            all_targets = query_impact_targets(wb_path)
            self.assertEqual(len(all_targets), 3)

            starlight = query_impact_targets(wb_path, publisher="Starlight Comics")
            self.assertEqual([t.gcd_issue_id for t in starlight], [10002])

            eighties = query_impact_targets(wb_path, decade="1980")
            self.assertEqual([t.gcd_issue_id for t in eighties], [10002])

            mismatch = query_impact_targets(wb_path, category=GapCategory.PAGE_TOTAL_MISMATCH.value)
            self.assertEqual([t.gcd_issue_id for t in mismatch], [20002])

            deep = query_impact_targets(wb_path, effort=EffortTier.DEEP_INDEX.value)
            self.assertEqual([t.gcd_issue_id for t in deep], [20001])

            paged = query_impact_targets(wb_path, limit=1, offset=1)
            self.assertEqual(len(paged), 1)
            self.assertEqual(paged[0].gcd_issue_id, all_targets[1].gcd_issue_id)

            backlog = query_impact_targets(wb_path, mode="backlog")
            self.assertEqual([t.gcd_issue_id for t in backlog], [20002, 20001])
            precision = query_impact_targets(wb_path, mode="precision")
            self.assertEqual([t.gcd_issue_id for t in precision], [10002])
            all_mode = query_impact_targets(wb_path, mode="all")
            self.assertEqual(len(all_mode), 3)

            us_code = query_impact_targets(wb_path, country="us")
            self.assertEqual(len(us_code), 3)
            self.assertTrue(all(t.country_code == "us" and t.country_name == "United States" for t in us_code))
            us_name = query_impact_targets(wb_path, country="United States")
            self.assertEqual(len(us_name), 3)
            jp_empty = query_impact_targets(wb_path, country="jp")
            self.assertEqual(jp_empty, [])

            with self.assertRaises(AuditError):
                query_impact_targets(wb_path, category="not_a_real_category")
            with self.assertRaises(AuditError):
                query_impact_targets(wb_path, effort="not_a_real_effort")
            with self.assertRaises(AuditError):
                query_impact_targets(wb_path, mode="invalid_mode")
            with self.assertRaises(AuditError):
                query_impact_targets(wb_path, offset=-1)

    def test_generate_forum_verification_request(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            dump_path = build_sample_gcd_sqlite(tmp / "gcd.db")
            wb_path = tmp / "workbench.db"

            req = generate_forum_verification_request(dump_path, 10002, wb_path)
            self.assertEqual(req.gcd_issue_id, 10002)
            self.assertEqual(req.series_name, "Cosmic Rangers")
            self.assertEqual(req.issue_number, "2")
            self.assertEqual(req.publisher_name, "Starlight Comics")
            self.assertEqual(req.comics_org_url, "https://www.comics.org/issue/10002/")
            self.assertTrue(len(req.missing_fields) >= 4)
            self.assertIn("Cosmic Rangers #2", req.markdown_post)
            self.assertIn("https://www.comics.org/issue/10002/", req.markdown_post)
            self.assertIn("Cosmic Rangers #2", req.plain_text_post)
            self.assertNotIn(str(tmp), req.markdown_post)

            with self.assertRaises(DumpNotFoundError):
                generate_forum_verification_request(dump_path, 999999)

    def test_auditor_degrades_gracefully_with_minimal_schema(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            minimal_db = tmp / "minimal.db"
            conn = sqlite3.connect(minimal_db)
            conn.executescript(
                """
                CREATE TABLE gcd_publisher (id INTEGER PRIMARY KEY, name TEXT NOT NULL);
                CREATE TABLE gcd_series (id INTEGER PRIMARY KEY, name TEXT NOT NULL, publisher_id INTEGER NOT NULL);
                CREATE TABLE gcd_issue (id INTEGER PRIMARY KEY, series_id INTEGER NOT NULL, number TEXT NOT NULL);
                CREATE TABLE gcd_story_type (id INTEGER PRIMARY KEY, name TEXT NOT NULL);
                CREATE TABLE gcd_story (id INTEGER PRIMARY KEY, issue_id INTEGER NOT NULL, sequence_number INTEGER NOT NULL, type_id INTEGER);
                INSERT INTO gcd_publisher VALUES (1, 'Minimal Press');
                INSERT INTO gcd_series VALUES (10, 'Minimal Series', 1);
                INSERT INTO gcd_issue VALUES (100, 10, '1');
                INSERT INTO gcd_story_type VALUES (1, 'comic story');
                INSERT INTO gcd_story VALUES (1000, 100, 0, 1);
                """
            )
            conn.commit()
            conn.close()

            wb_path = tmp / "workbench.db"
            summary = run_audit_snapshot(minimal_db, wb_path)
            self.assertEqual(summary.total_issues, 1)
            self.assertEqual(summary.partial_issues, 1)
            self.assertEqual(summary.by_country[0].label, "Unknown")

            req = generate_forum_verification_request(minimal_db, 100)
            self.assertEqual(req.gcd_issue_id, 100)
            self.assertEqual(req.series_name, "Minimal Series")

    def test_compound_credit_types_satisfy_story_credits(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            db_path = tmp / "compound.db"
            conn = sqlite3.connect(db_path)
            conn.executescript(
                """
                CREATE TABLE gcd_publisher (id INTEGER PRIMARY KEY, name TEXT NOT NULL, deleted INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE gcd_series (id INTEGER PRIMARY KEY, name TEXT NOT NULL, publisher_id INTEGER NOT NULL, deleted INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE gcd_issue (
                    id INTEGER PRIMARY KEY, series_id INTEGER NOT NULL, number TEXT NOT NULL,
                    publication_date TEXT, key_date TEXT, price TEXT, page_count REAL,
                    indicia_publisher_id INTEGER, barcode TEXT, is_indexed INTEGER, deleted INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE gcd_story_type (id INTEGER PRIMARY KEY, name TEXT NOT NULL);
                CREATE TABLE gcd_story (
                    id INTEGER PRIMARY KEY, issue_id INTEGER NOT NULL, sequence_number INTEGER NOT NULL, type_id INTEGER NOT NULL,
                    page_count REAL, no_editing INTEGER DEFAULT 0, genre TEXT, characters TEXT, synopsis TEXT,
                    deleted INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE gcd_credit_type (id INTEGER PRIMARY KEY, name TEXT NOT NULL);
                CREATE TABLE gcd_story_credit (id INTEGER PRIMARY KEY, story_id INTEGER NOT NULL, creator_id INTEGER NOT NULL, credit_type_id INTEGER NOT NULL, deleted INTEGER NOT NULL DEFAULT 0);
                INSERT INTO gcd_publisher VALUES (1, 'Pub', 0);
                INSERT INTO gcd_series VALUES (10, 'Ser', 1, 0);
                INSERT INTO gcd_issue VALUES (100, 10, '1', 'Jan 2020', '2020-01-00', '3.99 USD', 20.0, 1, '123456789012', 1, 0);
                INSERT INTO gcd_story_type VALUES (19, 'comic story');
                INSERT INTO gcd_story VALUES (1000, 100, 1, 19, 20.0, 1, 'action', 'Hero', 'Summary', 0);
                INSERT INTO gcd_credit_type VALUES (13, 'script, pencils, inks, colors, and letters');
                INSERT INTO gcd_story_credit VALUES (1, 1000, 50, 13, 0);
                """
            )
            conn.commit()
            conn.close()

            wb_path = tmp / "workbench.db"
            summary = run_audit_snapshot(db_path, wb_path)
            self.assertEqual(summary.complete_issues, 1)
            self.assertEqual(summary.overall_completeness_pct, 100.0)

    def test_storage_migrates_legacy_audit_targets_table(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            dump_path = build_sample_gcd_sqlite(tmp / "gcd.db")
            wb_path = tmp / "legacy_workbench.db"

            # Simulate an older workbench.db before gcd_is_indexed & priority_mode columns existed
            conn = sqlite3.connect(wb_path)
            conn.executescript(
                """
                CREATE TABLE audit_snapshots (
                    snapshot_id TEXT PRIMARY KEY, dump_filename TEXT NOT NULL, dump_date TEXT,
                    analyzed_at TEXT NOT NULL, total_publishers INTEGER NOT NULL, total_series INTEGER NOT NULL,
                    total_issues INTEGER NOT NULL, total_stories INTEGER NOT NULL, complete_issues INTEGER NOT NULL,
                    partial_issues INTEGER NOT NULL, skeleton_issues INTEGER NOT NULL,
                    overall_completeness_pct REAL NOT NULL, summary_json TEXT NOT NULL
                );
                CREATE TABLE audit_impact_targets (
                    snapshot_id TEXT NOT NULL, gcd_issue_id INTEGER NOT NULL, gcd_series_id INTEGER NOT NULL,
                    publisher_name TEXT NOT NULL, series_name TEXT NOT NULL, issue_number TEXT NOT NULL,
                    publication_date TEXT NOT NULL, year INTEGER, decade TEXT NOT NULL,
                    completeness_status TEXT NOT NULL, missing_categories_json TEXT NOT NULL,
                    series_completeness_pct REAL NOT NULL, series_total_issues INTEGER NOT NULL,
                    impact_score REAL NOT NULL, effort_tier TEXT NOT NULL, rationale TEXT NOT NULL,
                    comics_org_url TEXT NOT NULL, PRIMARY KEY (snapshot_id, gcd_issue_id)
                );
                """
            )
            conn.commit()
            conn.close()

            run_audit_snapshot(dump_path, wb_path)
            backlog = query_impact_targets(wb_path, mode="backlog", country="us")
            self.assertEqual([t.gcd_issue_id for t in backlog], [20002, 20001])
            self.assertEqual(backlog[0].country_code, "us")
            self.assertEqual(backlog[0].country_name, "United States")

    def test_non_latin_publisher_formatting_and_flexible_filtering(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            db_path = tmp / "non_latin.db"
            conn = sqlite3.connect(db_path)
            conn.executescript(
                """
                CREATE TABLE stddata_country (id INTEGER PRIMARY KEY, code TEXT NOT NULL, name TEXT NOT NULL);
                CREATE TABLE gcd_publisher (id INTEGER PRIMARY KEY, name TEXT NOT NULL, country_id INTEGER, notes TEXT DEFAULT '', deleted INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE gcd_series (id INTEGER PRIMARY KEY, name TEXT NOT NULL, publisher_id INTEGER NOT NULL, country_id INTEGER, deleted INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE gcd_issue (id INTEGER PRIMARY KEY, series_id INTEGER NOT NULL, number TEXT NOT NULL, is_indexed INTEGER NOT NULL DEFAULT 0, deleted INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE gcd_story_type (id INTEGER PRIMARY KEY, name TEXT NOT NULL);
                CREATE TABLE gcd_story (id INTEGER PRIMARY KEY, issue_id INTEGER NOT NULL, sequence_number INTEGER NOT NULL, type_id INTEGER NOT NULL, deleted INTEGER NOT NULL DEFAULT 0);
                INSERT INTO stddata_country VALUES (1, 'jp', 'Japan');
                INSERT INTO gcd_publisher VALUES (777, '三省堂', 1, '', 0);
                INSERT INTO gcd_series VALUES (10, 'Sample Manga', 777, 1, 0);
                INSERT INTO gcd_issue VALUES (100, 10, '1', 0, 0);
                INSERT INTO gcd_story_type VALUES (19, 'comic story');
                """
            )
            conn.commit()
            conn.close()

            wb_path = tmp / "workbench.db"
            summary = run_audit_snapshot(db_path, wb_path)
            self.assertEqual(summary.by_publisher[0].label, "三省堂 [Sanseido]")
            self.assertEqual(summary.top_impact_targets[0].publisher_name, "三省堂 [Sanseido]")

            for query in ("三省堂 [Sanseido]", "三省堂", "sanseido", "777"):
                hits = query_impact_targets(wb_path, publisher=query)
                self.assertEqual([h.gcd_issue_id for h in hits], [100], f"failed for query={query!r}")

    def test_snapshot_pruning_preserves_history_and_collection_id_filter(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            dump_path = build_sample_gcd_sqlite(tmp / "gcd.db")
            wb_path = tmp / "workbench.db"

            snap1 = run_audit_snapshot(dump_path, wb_path, dump_date="2026-11-01")
            snap2 = run_audit_snapshot(dump_path, wb_path, dump_date="2026-12-01")

            # Auto-pruning inside save_audit_snapshot keeps only latest targets while preserving history
            self.assertEqual(len(get_snapshot_history(wb_path)), 2)
            conn = sqlite3.connect(wb_path)
            target_snaps = {
                r[0]
                for r in conn.execute("SELECT DISTINCT snapshot_id FROM audit_impact_targets").fetchall()
            }
            self.assertEqual(target_snaps, {snap2.snapshot_id})

            # Simulate stale rows for snap1 and verify explicit prune + vacuum
            conn.execute(
                """
                INSERT INTO audit_impact_targets (
                    snapshot_id, gcd_issue_id, gcd_series_id, publisher_id, publisher_name,
                    country_code, country_name, series_name, issue_number, publication_date,
                    year, decade, completeness_status, gcd_is_indexed, priority_mode,
                    missing_categories_json, series_completeness_pct, series_total_issues,
                    impact_score, effort_tier, rationale, comics_org_url
                )
                SELECT ?, gcd_issue_id, gcd_series_id, publisher_id, publisher_name,
                       country_code, country_name, series_name, issue_number, publication_date,
                       year, decade, completeness_status, gcd_is_indexed, priority_mode,
                       missing_categories_json, series_completeness_pct, series_total_issues,
                       impact_score, effort_tier, rationale, comics_org_url
                FROM audit_impact_targets WHERE snapshot_id = ?
                """,
                (snap1.snapshot_id, snap2.snapshot_id),
            )
            conn.commit()
            conn.close()

            prune_stats = prune_old_snapshot_targets(wb_path, keep_latest=1, vacuum=True)
            self.assertEqual(prune_stats["deleted_rows"], 3)
            self.assertEqual(prune_stats["kept_snapshot_ids"], [snap2.snapshot_id])
            self.assertEqual(len(get_snapshot_history(wb_path)), 2)

            # Verify collection_id filter on query_impact_targets
            self.assertEqual(query_impact_targets(wb_path, collection_id="missing-col"), [])
            conn = sqlite3.connect(wb_path)
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS collections (
                    collection_id TEXT PRIMARY KEY, name TEXT, filename TEXT, source_format TEXT,
                    ephemeral INTEGER, created_at TEXT, expires_at TEXT, summary_json TEXT
                );
                CREATE TABLE IF NOT EXISTS collection_items (
                    item_id TEXT, collection_id TEXT, gcd_issue_id INTEGER,
                    match_status TEXT, match_tier TEXT, priority_mode TEXT, effort_tier TEXT,
                    impact_score REAL, publisher_name TEXT, search_text TEXT,
                    discrepancy_fields_json TEXT, record_json TEXT,
                    PRIMARY KEY (collection_id, item_id)
                );
                INSERT INTO collections VALUES ('col-1', 'Test', 't.csv', 'clz_csv', 0, '2026-12-08T00:00:00Z', NULL, '{}');
                INSERT INTO collection_items VALUES ('i-1', 'col-1', 10002, 'exact', 'structured_exact', 'precision', 'quick_win', 70.0, 'Starlight Comics', '', '[]', '{}');
                """
            )
            conn.commit()
            conn.close()

            filtered = query_impact_targets(wb_path, collection_id="col-1")
            self.assertEqual([t.gcd_issue_id for t in filtered], [10002])


if __name__ == "__main__":
    unittest.main()
