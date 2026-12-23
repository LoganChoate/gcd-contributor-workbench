"""Unit tests for backend/gcd_db (read-only mount, PRAGMA schema inspection, FTS5, drafts)."""

from __future__ import annotations

import hashlib
import sqlite3
import tempfile
import unittest
from pathlib import Path

from backend.gcd_db import (
    DumpNotFoundError,
    GcdDbError,
    SchemaCompatibilityError,
    build_fts_sidecar,
    clone_previous_issue_draft,
    inspect_dump_schema,
    load_issue_draft,
    open_gcd_readonly,
    preview_creator_links,
    resolve_gcd_issue_from_signals,
    search_gcd,
)
from backend.tests.fixtures.sample_gcd import build_sample_gcd_sqlite
from shared.schemas.models import IssueDraft, SequenceDraft, StoryType


class GcdDbTests(unittest.TestCase):
    def test_readonly_mount_prevents_mutation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            dump_path = build_sample_gcd_sqlite(tmp / "gcd.db")
            before_hash = hashlib.sha256(dump_path.read_bytes()).hexdigest()

            conn = open_gcd_readonly(dump_path)
            try:
                with self.assertRaises(sqlite3.OperationalError):
                    conn.execute("UPDATE gcd_issue SET price = '9.99 USD' WHERE id = 10001")
            finally:
                conn.close()

            wb_path = tmp / "workbench.db"
            build_fts_sidecar(dump_path, wb_path)
            after_hash = hashlib.sha256(dump_path.read_bytes()).hexdigest()
            self.assertEqual(before_hash, after_hash)

    def test_path_traversal_and_missing_dump_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            with self.assertRaises(DumpNotFoundError):
                inspect_dump_schema(tmp / "missing.db")

            with self.assertRaises(GcdDbError):
                inspect_dump_schema(Path("../escape.db"))

            with self.assertRaises(GcdDbError):
                inspect_dump_schema("bad\x00path.db")

            outside = tmp / "outside.db"
            build_sample_gcd_sqlite(outside)
            allowed = tmp / "allowed"
            allowed.mkdir()
            with self.assertRaises(GcdDbError):
                open_gcd_readonly(outside, base_dir=allowed)

    def test_inspect_dump_schema_and_degraded_variations(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            dump_path = build_sample_gcd_sqlite(tmp / "gcd.db")
            report = inspect_dump_schema(dump_path)
            self.assertTrue(report["compatible"])
            self.assertEqual(report["counts"]["gcd_issue"], 5)
            self.assertEqual(report["counts"]["gcd_story"], 7)
            self.assertIn("job_number", report["tables"]["gcd_story"]["missing_optional_columns"])

            # Missing required table -> SchemaCompatibilityError
            bad_db = tmp / "broken.db"
            conn = sqlite3.connect(bad_db)
            conn.execute("CREATE TABLE gcd_publisher (id INTEGER PRIMARY KEY, name TEXT)")
            conn.commit()
            conn.close()
            with self.assertRaises(SchemaCompatibilityError):
                inspect_dump_schema(bad_db)
            non_strict = inspect_dump_schema(bad_db, strict=False)
            self.assertFalse(non_strict["compatible"])
            self.assertIn("gcd_issue", non_strict["missing_required_tables"])

            # Minimal dump missing optional tables/columns degrades gracefully
            minimal_db = tmp / "minimal.db"
            mconn = sqlite3.connect(minimal_db)
            mconn.executescript(
                """
                CREATE TABLE gcd_publisher (id INTEGER PRIMARY KEY, name TEXT NOT NULL);
                CREATE TABLE gcd_series (id INTEGER PRIMARY KEY, name TEXT NOT NULL, publisher_id INTEGER NOT NULL);
                CREATE TABLE gcd_issue (id INTEGER PRIMARY KEY, series_id INTEGER NOT NULL, number TEXT NOT NULL);
                CREATE TABLE gcd_story_type (id INTEGER PRIMARY KEY, name TEXT NOT NULL);
                CREATE TABLE gcd_story (id INTEGER PRIMARY KEY, issue_id INTEGER NOT NULL, sequence_number INTEGER NOT NULL, type_id INTEGER);
                INSERT INTO gcd_publisher VALUES (1, 'Minimal Press');
                INSERT INTO gcd_series VALUES (10, 'Tiny Run', 1);
                INSERT INTO gcd_issue VALUES (100, 10, '1');
                INSERT INTO gcd_story_type VALUES (1, 'comic story');
                INSERT INTO gcd_story VALUES (1000, 100, 0, 1);
                """
            )
            mconn.commit()
            mconn.close()
            min_report = inspect_dump_schema(minimal_db)
            self.assertTrue(min_report["compatible"])
            self.assertTrue(len(min_report["warnings"]) > 0)
            min_draft = load_issue_draft(minimal_db, 100)
            self.assertEqual(min_draft.series_name, "Tiny Run")
            self.assertEqual(len(min_draft.sequences), 1)

    def test_build_fts_sidecar_and_search_gcd(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            dump_path = build_sample_gcd_sqlite(tmp / "gcd.db")
            # Mark one extra deleted creator to verify deleted rows are excluded
            conn = sqlite3.connect(dump_path)
            conn.execute(
                "INSERT INTO gcd_creator (id, gcd_official_name, sort_name, deleted) VALUES (999, 'Ghost Deleted', 'Deleted, Ghost', 1)"
            )
            conn.commit()
            conn.close()

            wb_path = tmp / "workbench.db"
            summary = build_fts_sidecar(dump_path, wb_path)
            self.assertEqual(
                summary["counts"],
                {
                    "publisher": 2,
                    "series": 2,
                    "issue": 5,
                    "creator": 3,
                    "indicia_publisher": 1,
                    "brand": 1,
                },
            )

            # Verify all 6 FTS5 tables exist
            wb_conn = sqlite3.connect(wb_path)
            tables = {
                r[0]
                for r in wb_conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            wb_conn.close()
            for expected in (
                "fts_publisher",
                "fts_series",
                "fts_issue",
                "fts_creator",
                "fts_indicia_publisher",
                "fts_brand",
            ):
                self.assertIn(expected, tables)

            # Search across all entities + entity-type filters
            cosmic = search_gcd("Cosmic", wb_path)
            self.assertTrue(any(r.entity_type == "series" and r.gcd_id == 1000 for r in cosmic))
            self.assertTrue(any(r.entity_type == "issue" and r.gcd_id == 10001 for r in cosmic))

            creators = search_gcd("Samira", wb_path, entity_type="creator")
            self.assertEqual(len(creators), 1)
            self.assertEqual(creators[0].gcd_id, 502)
            self.assertEqual(creators[0].label, "Samira Chen")

            brands = search_gcd("Deluxe", wb_path, entity_type="brand")
            self.assertEqual(len(brands), 1)
            self.assertEqual(brands[0].gcd_id, 200)

            indicia = search_gcd("Publishing Group", wb_path, entity_type="indicia_publisher")
            self.assertEqual(len(indicia), 1)
            self.assertEqual(indicia[0].gcd_id, 100)

            barcode_hits = search_gcd("07148602123405", wb_path, entity_type="issue")
            self.assertEqual(len(barcode_hits), 1)
            self.assertEqual(barcode_hits[0].gcd_id, 10001)

            # Deleted creator is excluded
            self.assertEqual(search_gcd("Ghost Deleted", wb_path, entity_type="creator"), [])

            # Special FTS5 characters and empty queries never crash
            self.assertEqual(search_gcd("   ", wb_path), [])
            self.assertEqual(search_gcd("OR AND NOT * : ()", wb_path), [])
            special_hits = search_gcd("Cosmic #1 (Starlight) - 1985", wb_path, entity_type="issue")
            self.assertTrue(any(r.gcd_id == 10001 for r in special_hits))

            with self.assertRaises(GcdDbError):
                search_gcd("Cosmic", wb_path, entity_type="invalid_type")

    def test_load_issue_draft_and_credit_synthesis(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            dump_path = build_sample_gcd_sqlite(tmp / "gcd.db")

            draft = load_issue_draft(dump_path, 10001)
            self.assertEqual(draft.gcd_issue_id, 10001)
            self.assertEqual(draft.series_name, "Cosmic Rangers")
            self.assertEqual(draft.publisher_name, "Starlight Comics")
            self.assertEqual(draft.indicia_publisher, "Starlight Publishing Group, Inc.")
            self.assertEqual(draft.brand, "Starlight Deluxe")
            self.assertEqual(draft.page_count, 36.0)
            self.assertEqual(len(draft.sequences), 2)
            self.assertEqual(draft.sequences[0].story_type, StoryType.COVER)
            self.assertTrue(draft.sequences[0].no_script)
            self.assertEqual(draft.sequences[1].story_type, StoryType.COMIC_STORY)
            self.assertEqual(draft.sequences[1].title, "Arrival at Sector 9")
            self.assertTrue(
                any(c.gcd_creator_id == 501 and c.role.value == "script" for c in draft.sequences[1].linked_credits)
            )

            # Empty flat text credit with linked gcd_story_credit synthesizes creator name
            conn = sqlite3.connect(dump_path)
            conn.execute("UPDATE gcd_story SET script = '' WHERE id = 9002")
            conn.commit()
            conn.close()
            synthesized = load_issue_draft(dump_path, 10001)
            self.assertEqual(synthesized.sequences[1].script, "Alex Rivera")

            with self.assertRaises(DumpNotFoundError):
                load_issue_draft(dump_path, 999999)

    def test_clone_previous_issue_draft(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            dump_path = build_sample_gcd_sqlite(tmp / "gcd.db")

            # Issue 10002 merges missing metadata & credits from 10001 while preserving title
            cloned_2 = clone_previous_issue_draft(dump_path, 10002)
            self.assertEqual(cloned_2.number, "2")
            self.assertEqual(cloned_2.publication_date, "June 1985")
            self.assertEqual(cloned_2.indicia_publisher, "Starlight Publishing Group, Inc.")
            self.assertEqual(cloned_2.page_count, 36.0)
            self.assertEqual(cloned_2.editing, "Devon Brooks")
            self.assertEqual(cloned_2.sequences[1].title, "Shadow Moon")
            self.assertEqual(cloned_2.sequences[1].inks, "Samira Chen")
            self.assertEqual(cloned_2.sequences[1].letters, "Devon Brooks")
            self.assertEqual(cloned_2.sequences[1].genre, "science fiction")

            # New skeleton issue #4 in Cosmic Rangers clones sequence templates with cleared titles/synopses
            conn = sqlite3.connect(dump_path)
            conn.execute(
                """
                INSERT INTO gcd_issue (id, series_id, number, publication_date, key_date, is_indexed)
                VALUES (10004, 1000, '4', 'August 1985', '1985-08-00', 0)
                """
            )
            conn.commit()
            conn.close()
            cloned_4 = clone_previous_issue_draft(dump_path, 10004)
            self.assertEqual(cloned_4.number, "4")
            self.assertEqual(len(cloned_4.sequences), 2)
            self.assertEqual(cloned_4.sequences[1].title, "")
            self.assertEqual(cloned_4.sequences[1].synopsis, "")
            self.assertEqual(cloned_4.sequences[1].feature, "Cosmic Rangers")
            self.assertEqual(cloned_4.sequences[1].script, "Alex Rivera")

            # Issue #1 with no prior issue returns target draft unchanged
            cloned_1 = clone_previous_issue_draft(dump_path, 20001)
            self.assertEqual(cloned_1.gcd_issue_id, 20001)
            self.assertEqual(cloned_1.sequences, [])

    def test_live_schema_fk_name_detail_compound_credits_and_brand_emblem(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            db_path = tmp / "modern_gcd.db"
            conn = sqlite3.connect(db_path)
            conn.executescript(
                """
                CREATE TABLE gcd_publisher (id INTEGER PRIMARY KEY, name TEXT NOT NULL, deleted INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE gcd_series (id INTEGER PRIMARY KEY, name TEXT NOT NULL, publisher_id INTEGER NOT NULL, deleted INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE gcd_brand (id INTEGER PRIMARY KEY, name TEXT NOT NULL, deleted INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE gcd_issue (id INTEGER PRIMARY KEY, series_id INTEGER NOT NULL, number TEXT NOT NULL, deleted INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE gcd_issue_brand_emblem (id INTEGER PRIMARY KEY, issue_id INTEGER NOT NULL, brand_id INTEGER NOT NULL);
                CREATE TABLE gcd_story_type (id INTEGER PRIMARY KEY, name TEXT NOT NULL);
                CREATE TABLE gcd_story (id INTEGER PRIMARY KEY, issue_id INTEGER NOT NULL, sequence_number INTEGER NOT NULL, type_id INTEGER NOT NULL, deleted INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE gcd_credit_type (id INTEGER PRIMARY KEY, name TEXT NOT NULL);
                CREATE TABLE gcd_creator (id INTEGER PRIMARY KEY, gcd_official_name TEXT NOT NULL, deleted INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE gcd_creator_name_detail (id INTEGER PRIMARY KEY, creator_id INTEGER NOT NULL, name TEXT NOT NULL, deleted INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE gcd_story_credit (
                    id INTEGER PRIMARY KEY,
                    story_id INTEGER NOT NULL,
                    creator_id INTEGER NOT NULL REFERENCES gcd_creator_name_detail(id),
                    credit_type_id INTEGER NOT NULL,
                    deleted INTEGER NOT NULL DEFAULT 0
                );
                INSERT INTO gcd_publisher VALUES (1, 'Modern Comics', 0);
                INSERT INTO gcd_series VALUES (10, 'Modern Hero', 1, 0);
                INSERT INTO gcd_brand VALUES (5, 'Modern Imprint', 0);
                INSERT INTO gcd_issue VALUES (100, 10, '1', 0);
                INSERT INTO gcd_issue_brand_emblem VALUES (1, 100, 5);
                INSERT INTO gcd_story_type VALUES (19, 'comic story');
                INSERT INTO gcd_story VALUES (1000, 100, 1, 19, 0);
                INSERT INTO gcd_credit_type VALUES (7, 'pencils and inks');
                INSERT INTO gcd_creator VALUES (90, 'Real Creator', 0);
                INSERT INTO gcd_creator_name_detail VALUES (500, 90, 'Pen Name', 0);
                INSERT INTO gcd_story_credit VALUES (1, 1000, 500, 7, 0);
                """
            )
            conn.commit()
            conn.close()

            draft = load_issue_draft(db_path, 100)
            self.assertEqual(draft.brand, "Modern Imprint")
            self.assertEqual(draft.sequences[0].pencils, "Pen Name")
            self.assertEqual(draft.sequences[0].inks, "Pen Name")
            roles = {c.role.value: c.gcd_creator_id for c in draft.sequences[0].linked_credits}
            self.assertEqual(roles, {"pencils": 90, "inks": 90})

    def test_resolve_gcd_issue_from_signals_all_three_tiers(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            db_path = build_sample_gcd_sqlite(tmp / "gcd.db")
            conn = sqlite3.connect(db_path)
            conn.executescript(
                """
                ALTER TABLE gcd_issue ADD COLUMN variant_of_id INTEGER;
                ALTER TABLE gcd_issue ADD COLUMN variant_name TEXT DEFAULT '';
                INSERT INTO gcd_series
                    (id, name, sort_name, year_began, year_ended, publisher_id, country_id, language_id, is_current, issue_count, deleted)
                VALUES
                    (3000, 'Seven To Eternity', 'Seven To Eternity', 2016, 2021, 10, 1, 1, 0, 17, 0),
                    (3001, 'Starlight Anthology', 'Starlight Anthology', 1988, 1990, 10, 1, 1, 0, 5, 0),
                    (3002, 'Starlight Anthology', 'Starlight Anthology', 2020, 2022, 10, 1, 1, 0, 5, 0);
                INSERT INTO gcd_issue
                    (id, series_id, number, publication_date, key_date, barcode, variant_of_id, variant_name, deleted)
                VALUES
                    (30001, 3000, '1', 'September 2016', '2016-09-00', '70985302225100111', NULL, '', 0),
                    (30014, 3000, '14', 'July 2018', '2018-07-00', '', NULL, '', 0),
                    (30015, 3000, '14', 'July 2018', '2018-07-00', '', 30014, 'Cover B', 0),
                    (30101, 3001, '2', 'May 1988', '1988-05-00', '', NULL, '', 0),
                    (30201, 3002, '2', 'May 2020', '2020-05-00', '', NULL, '', 0);
                """
            )
            conn.commit()
            conn.close()

            # Tier 1: Exact barcode match (normalized hyphens/whitespace)
            gid1, msg1 = resolve_gcd_issue_from_signals(
                db_path, barcode="709853-022251-00111"
            )
            self.assertEqual(gid1, 30001)
            self.assertIsNotNone(msg1)
            self.assertIn("exact barcode", str(msg1).lower())

            # Tier 2: 12-digit UPC prefix + 5-digit add-on -> Cover A (variant_of_id IS NULL) vs Cover B
            gid2a, msg2a = resolve_gcd_issue_from_signals(
                db_path, barcode="70985302225101411"
            )
            self.assertEqual(gid2a, 30014)
            self.assertIn("709853022251", str(msg2a))
            self.assertIn("01411", str(msg2a))

            gid2b, _ = resolve_gcd_issue_from_signals(
                db_path, barcode="70985302225101421"
            )
            self.assertEqual(gid2b, 30015)

            # Tier 3: Title + Number + Publisher + optional Year narrowing
            gid3_ambig, _ = resolve_gcd_issue_from_signals(
                db_path,
                series_name="Starlight Anthology",
                number="2",
                publisher_name="Starlight Comics",
            )
            self.assertEqual((gid3_ambig, None)[0], None)

            gid3_yr, msg3_yr = resolve_gcd_issue_from_signals(
                db_path,
                series_name="starlight anthology",
                number="2",
                publisher_name="Starlight",
                publication_year=2020,
            )
            self.assertEqual(gid3_yr, 30201)
            self.assertIsNotNone(msg3_yr)

            # Sample fixture fallback: Cosmic Rangers #1 unambiguous via publisher
            gid_cr, _ = resolve_gcd_issue_from_signals(
                db_path,
                series_name="Cosmic Rangers",
                number="1",
                publisher_name="Starlight Comics",
            )
            self.assertEqual(gid_cr, 10001)

            # Unmatched returns (None, None)
            self.assertEqual(
                resolve_gcd_issue_from_signals(
                    db_path, series_name="Nonexistent Series", number="99"
                ),
                (None, None),
            )

    def test_preview_creator_links_exact_ambiguous_skipped_qualifier_and_accents(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            db_path = build_sample_gcd_sqlite(tmp / "gcd.db")
            conn = sqlite3.connect(db_path)
            conn.executescript(
                """
                CREATE TABLE stddata_date (
                    id INTEGER PRIMARY KEY,
                    year TEXT DEFAULT ''
                );
                ALTER TABLE gcd_creator ADD COLUMN birth_date_id INTEGER;
                INSERT INTO stddata_date (id, year) VALUES (1, '1978'), (2, '1965'), (3, '1980');
                INSERT INTO gcd_creator (id, gcd_official_name, sort_name, birth_date_id, deleted)
                VALUES
                    (510, 'Erika Schnatz', 'Schnatz, Erika', 1, 0),
                    (511, 'Jerome Opeña', 'Opeña, Jerome', 3, 0),
                    (512, 'John Smith', 'Smith, John', 1, 0),
                    (513, 'John Smith', 'Smith, John', 2, 0);
                INSERT INTO gcd_creator_name_detail
                    (id, creator_id, name, sort_name, is_official_name, deleted)
                VALUES
                    (610, 510, 'Erika Schnatz', 'Schnatz, Erika', 1, 0),
                    (611, 511, 'Jerome Opeña', 'Opeña, Jerome', 1, 0),
                    (612, 512, 'John Smith', 'Smith, John', 1, 0),
                    (613, 513, 'John Smith', 'Smith, John', 1, 0);
                """
            )
            conn.commit()
            conn.close()

            draft = IssueDraft(
                series_name="Seven To Eternity",
                number="1",
                editing="Alex Rivera; Erika Schnatz (production design)",
                sequences=[
                    SequenceDraft(
                        sequence_number=0,
                        story_type=StoryType.COVER,
                        pencils="Jerome Opena",
                        inks="John Smith",
                        no_script=True,
                        no_colors=True,
                        no_letters=True,
                        no_editing=True,
                    ),
                    SequenceDraft(
                        sequence_number=1,
                        story_type=StoryType.COMIC_STORY,
                        script="Alex Rivera; ?",
                        pencils="Jerome Opena",
                        letters="typeset",
                        no_inks=True,
                        no_colors=True,
                        no_editing=True,
                    ),
                    SequenceDraft(
                        sequence_number=2,
                        story_type=StoryType.CREDITS_TITLE_PAGE,
                        editing="Alex Rivera",
                        no_editing=True,
                    ),
                ],
            )

            res = preview_creator_links(db_path, draft)
            self.assertTrue(res.dump_loaded)
            # exact: Alex Rivera (issue.editing), Erika Schnatz (issue.editing), Alex Rivera (seq 1) -> 3
            # ambiguous: John Smith -> 1
            # unmatched: Jerome Opena (seq 0), Jerome Opena (seq 1) -> 2
            # skipped (not counted in total_credits): ? (seq 1), typeset (seq 1); seq 2 editing ignored because no_editing=True
            self.assertEqual(res.exact_matches, 3)
            self.assertEqual(res.ambiguous_matches, 1)
            self.assertEqual(res.unmatched_count, 2)
            self.assertEqual(res.total_credits, 6)

            by_key = {(e.field_path, e.parsed_name): e for e in res.entries}
            erika = by_key[("issue.editing", "Erika Schnatz")]
            self.assertEqual(erika.status, "exact")
            self.assertEqual(erika.role_qualifier, "production design")
            self.assertEqual(erika.candidates[0].birth_year, 1978)

            jerome = by_key[("sequences[0].pencils", "Jerome Opena")]
            self.assertEqual(jerome.status, "unmatched")
            self.assertEqual(jerome.suggested_name, "Jerome Opeña")
            self.assertEqual(jerome.candidates[0].exact, False)
            self.assertEqual(jerome.candidates[0].birth_year, 1980)

            john = by_key[("sequences[0].inks", "John Smith")]
            self.assertEqual(john.status, "ambiguous")
            self.assertEqual(len(john.candidates), 2)

            self.assertEqual(by_key[("sequences[1].letters", "typeset")].status, "skipped")
            self.assertEqual(by_key[("sequences[1].script", "?")].status, "skipped")

    def test_tier2_dashed_upc_and_tier3_mixed_case_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            db_path = build_sample_gcd_sqlite(tmp / "gcd.db")
            conn = sqlite3.connect(db_path)
            conn.executescript(
                """
                INSERT INTO gcd_series
                    (id, name, sort_name, year_began, year_ended, publisher_id, country_id, language_id, is_current, issue_count, deleted)
                VALUES
                    (3100, 'Dashed Series', 'Dashed Series', 2022, 2024, 10, 1, 1, 0, 10, 0),
                    (3101, 'iZombie', 'iZombie', 2010, 2012, 10, 1, 1, 0, 28, 0);
                INSERT INTO gcd_issue
                    (id, series_id, number, publication_date, key_date, barcode, deleted)
                VALUES
                    (31001, 3100, '1', 'January 2022', '2022-01-00', '7098-5302-2251-00111', 0),
                    (31005, 3100, '5', 'May 2022', '2022-05-00', '', 0),
                    (31101, 3101, '1', 'May 2010', '2010-05-00', '', 0);
                """
            )
            conn.commit()
            conn.close()

            # H2: Tier 2 bounded p4/upper4 REPLACE fallback finds dashed barcode prefix
            gid2, msg2 = resolve_gcd_issue_from_signals(
                db_path, barcode="70985302225100511"
            )
            self.assertEqual(gid2, 31005)
            self.assertIn("709853022251", str(msg2))

            # Clean miss on unindexed UPC
            self.assertEqual(
                resolve_gcd_issue_from_signals(db_path, barcode="99999999999900111"),
                (None, None),
            )

            # M1: Tier 3 LOWER(s.name) fallback handles unusual casing like "iZombie"
            gid3, _ = resolve_gcd_issue_from_signals(
                db_path, series_name="izombie", number="1"
            )
            self.assertEqual(gid3, 31101)

    def test_preview_creator_links_finds_accented_match_past_300_colliding_prefixes(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            db_path = build_sample_gcd_sqlite(tmp / "gcd.db")
            conn = sqlite3.connect(db_path)
            rows_c = [(2000 + i, f"Jose Filler{i:03d}", f"Filler{i:03d}, Jose", 0) for i in range(360)]
            rows_nd = [
                (3000 + i, 2000 + i, f"Jose Filler{i:03d}", f"Filler{i:03d}, Jose", 1, 0)
                for i in range(360)
            ]
            # Place target accented match beyond row 300
            rows_c.append((2999, "Jose Núñez", "Núñez, Jose", 0))
            rows_nd.append((3999, 2999, "Jose Núñez", "Núñez, Jose", 1, 0))
            conn.executemany(
                "INSERT INTO gcd_creator (id, gcd_official_name, sort_name, deleted) VALUES (?, ?, ?, ?)",
                rows_c,
            )
            conn.executemany(
                "INSERT INTO gcd_creator_name_detail (id, creator_id, name, sort_name, is_official_name, deleted) VALUES (?, ?, ?, ?, ?, ?)",
                rows_nd,
            )
            conn.commit()
            conn.close()

            draft = IssueDraft(
                series_name="Test",
                number="1",
                sequences=[
                    SequenceDraft(
                        sequence_number=0,
                        story_type=StoryType.COMIC_STORY,
                        pencils="Jose Nunez",
                        no_script=True,
                        no_inks=True,
                        no_colors=True,
                        no_letters=True,
                        no_editing=True,
                    )
                ],
            )
            res = preview_creator_links(db_path, draft)
            self.assertEqual(len(res.entries), 1)
            entry = res.entries[0]
            self.assertEqual(entry.status, "unmatched")
            self.assertEqual(entry.suggested_name, "Jose Núñez")


if __name__ == "__main__":
    unittest.main()
