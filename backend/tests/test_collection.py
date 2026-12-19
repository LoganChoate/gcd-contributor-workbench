"""Comprehensive unit tests for backend/collection (parsers, normalizer, 4-tier matcher, storage)."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from unittest import mock

from backend.auditor import run_audit_snapshot
from backend.collection import (
    MAX_COLLECTION_BYTES,
    CollectionNotFoundError,
    CollectionParseError,
    CollectionTooLargeError,
    UnsupportedFormatError,
    confirm_collection_item_match,
    confirm_series_matches,
    delete_collection,
    export_collection_action_plan,
    get_collection_summary,
    import_collection_bytes,
    list_collections,
    query_collection_items,
    sanitize_csv_cell,
    sync_collection_bytes,
)
from backend.collection.aliases import resolve_publisher_candidates
from backend.collection.normalizer import (
    fold_series_key,
    normalize_issue_number,
    normalize_series_title,
)
from backend.collection.parsers import parse_collection_bytes
from backend.gcd_db import build_fts_sidecar, load_issue_draft
from backend.tests.fixtures.sample_gcd import build_sample_gcd_sqlite
from shared.schemas.models import CollectionSourceFormat, MatchStatus, MatchTier


def _build_collection_test_gcd(db_path: Path) -> Path:
    """Create a synthetic GCD SQLite dump with variants, aliases, and multi-volume series."""
    build_sample_gcd_sqlite(db_path)
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        ALTER TABLE gcd_issue ADD COLUMN variant_of_id INTEGER;
        ALTER TABLE gcd_issue ADD COLUMN variant_name TEXT DEFAULT '';
        ALTER TABLE gcd_issue ADD COLUMN valid_isbn TEXT DEFAULT '';
        ALTER TABLE gcd_series ADD COLUMN binding TEXT DEFAULT '';
        ALTER TABLE gcd_series ADD COLUMN publication_type_id INTEGER;
        """
    )
    conn.executemany(
        "INSERT INTO gcd_publisher (id, name, country_id, year_began, deleted) VALUES (?, ?, ?, ?, 0)",
        [
            (30, "Marvel", 1, 1961),
            (40, "Viz", 1, 1986),
            (50, "白泉社 [Hakusensha]", 2, 1973),
        ],
    )
    conn.executemany(
        """INSERT INTO gcd_series
           (id, name, sort_name, year_began, year_ended, publisher_id, country_id, language_id, is_current, issue_count, deleted)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, 5, 0)""",
        [
            (3000, "Avengers", "Avengers", 1963, 1996, 30, 1, 1),
            (3001, "Avengers", "Avengers", 1998, 2004, 30, 1, 1),
            (3002, "Death's Head II", "Death's Head II", 1992, 1994, 30, 1, 1),
            (4000, "X-Force Annual", "X-Force Annual", 1995, 1999, 30, 1, 1),
            (5000, "Berserk Official Guidebook", "Berserk Official Guidebook", 2018, 2018, 50, 2, 2),
        ],
    )
    conn.executemany(
        """INSERT INTO gcd_issue
           (id, series_id, number, publication_date, key_date, price, page_count, barcode, valid_isbn, variant_of_id, variant_name, is_indexed, deleted)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)""",
        [
            (30001, 3000, "1", "September 1963", "1963-09-00", "0.12 USD", 28.0, "", "", None, "", 10),
            (30011, 3001, "41", "June 2001", "2001-06-00", "2.25 USD", 36.0, "", "", None, "", 10),
            (30012, 3001, "51", "April 2002", "2002-04-00", "2.25 USD", 36.0, "", "", None, "Direct", 2),
            (30013, 3001, "51", "April 2002", "2002-04-00", "2.25 USD", 36.0, "", "", 30012, "Cover B", 2),
            (30021, 3002, "1", "December 1992", "1992-12-00", "1.75 USD", 36.0, "", "", None, "", 10),
            (40001, 4000, "1997", "1997", "1997-00-00", "2.99 USD", 48.0, "", "", None, "", 0),
            (50001, 5000, "[nn]", "2018", "2018-00-00", "14.99 USD", 192.0, "", "9781506707068", None, "", 10),
        ],
    )
    conn.commit()
    conn.close()
    return db_path


class CollectionNormalizerAndParserTests(unittest.TestCase):
    def test_publisher_aliases_and_copublisher_splitting(self) -> None:
        canon, cands, imp = resolve_publisher_candidates("Marvel Comics")
        self.assertEqual(canon, "Marvel")
        self.assertFalse(imp)

        canon_sj, cands_sj, imp_sj = resolve_publisher_candidates("Shonen Jump")
        self.assertEqual(canon_sj, "Viz")
        self.assertTrue(imp_sj)

        canon_jets, cands_jets, imp_jets = resolve_publisher_candidates("Jets Comics")
        self.assertIn("Hakusensha", " ".join(cands_jets))
        self.assertTrue(imp_jets)

        _, cands_co, _ = resolve_publisher_candidates("Marvel Comics and Image Comics")
        self.assertEqual(cands_co[:4], ["Marvel; Image", "Image; Marvel", "Marvel / Image", "Image / Marvel"])
        self.assertIn("Marvel", cands_co)
        self.assertIn("Image", cands_co)

    def test_series_and_issue_normalization_nuances(self) -> None:
        s1 = normalize_series_title("Avengers, Vol. 3 (1998-2004) (Marvel)")
        self.assertEqual(s1.base_series, "Avengers")
        self.assertEqual(s1.volume_hint, 3)
        self.assertEqual(s1.hint_start_year, 1998)
        self.assertEqual(s1.paren_publisher_hint, "Marvel")

        self.assertEqual(fold_series_key("deaths head 2"), fold_series_key("Death's Head II"))

        s_tp = normalize_series_title("Berserk Official Guidebook TP")
        self.assertEqual(s_tp.base_series, "Berserk Official Guidebook")
        self.assertEqual(s_tp.format_hint, "TP")

        s_ann = normalize_series_title("X-Force Annuals")
        self.assertTrue(s_ann.is_annual)
        self.assertIn("X-Force Annual", s_ann.base_series)

        i_dual = normalize_issue_number("51/466 B", "", 2002, "Comic", False)
        self.assertEqual(i_dual.base_issue_number, "51")
        self.assertEqual(i_dual.legacy_number, "466")
        self.assertEqual(i_dual.variant_code, "B")

        i_half = normalize_issue_number("½-B", "", 1999, "Comic", False)
        self.assertEqual(i_half.base_issue_number, "1/2")
        self.assertEqual(i_half.variant_code, "B")

        i_blank = normalize_issue_number("", "1997", 1997, "Comic", True)
        self.assertEqual(i_blank.base_issue_number, "1997")

        i_ynn = normalize_issue_number("1995NN", "", 1995, "Comic", False)
        self.assertEqual(i_ynn.base_issue_number, "1995")
        self.assertIn("[nn]", i_ynn.candidate_numbers)

    def test_parsers_security_limits_xxe_and_formats(self) -> None:
        # >15 MB cap
        with self.assertRaises(CollectionTooLargeError):
            parse_collection_bytes(b"a" * (MAX_COLLECTION_BYTES + 1), "huge.csv")

        # Unsupported extension
        with self.assertRaises(UnsupportedFormatError):
            parse_collection_bytes(b"hello", "bad.exe")

        # XXE / DOCTYPE rejection
        xxe_xml = b'<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><comicinfo><comiclist><comic><series>&xxe;</series></comic></comiclist></comicinfo>'
        with self.assertRaises(CollectionParseError):
            parse_collection_bytes(xxe_xml, "evil.xml")

        # Valid CLZ XML
        valid_xml = (
            b"<comicinfo><comiclist><comic>"
            b"<mainsection><series><displayname>Cosmic Rangers</displayname></series></mainsection>"
            b"<issue>2</issue><publisher><displayname>Starlight Comics</displayname></publisher>"
            b"</comic></comiclist></comicinfo>"
        )
        fmt, rows, _ = parse_collection_bytes(valid_xml, "clz.xml")
        self.assertEqual(fmt, CollectionSourceFormat.CLZ_XML)
        self.assertEqual((rows[0].series, rows[0].issue), ("Cosmic Rangers", "2"))

        # TSV & Latin-1 fallback + TXT shelf-list range expansion + cap
        tsv_bytes = "Title\tIssue #\tPublisher\nCosmic Rangers\t1\tStarlight Comics\n".encode("latin-1")
        fmt_tsv, rows_tsv, _ = parse_collection_bytes(tsv_bytes, "list.tsv")
        self.assertEqual(fmt_tsv, CollectionSourceFormat.TSV)
        self.assertEqual(rows_tsv[0].series, "Cosmic Rangers")

        txt_bytes = b"Cosmic Rangers #1-3 (Starlight Comics)\n"
        fmt_txt, rows_txt, _ = parse_collection_bytes(txt_bytes, "shelf.txt")
        self.assertEqual(fmt_txt, CollectionSourceFormat.TXT)
        self.assertEqual([r.issue for r in rows_txt], ["1", "2", "3"])

        with self.assertRaises(CollectionParseError):
            parse_collection_bytes(b"X-Men #1-999\n", "huge_range.txt")

        # Formula injection neutralization
        self.assertEqual(sanitize_csv_cell("=CMD()"), "'=CMD()")
        self.assertEqual(sanitize_csv_cell("+123"), "'+123")
        self.assertEqual(sanitize_csv_cell("-1"), "'-1")
        self.assertEqual(sanitize_csv_cell("@SUM"), "'@SUM")
        self.assertEqual(sanitize_csv_cell("Normal Text"), "Normal Text")

    def test_parser_encodings_pipe_txt_malformed_xml_and_normalizer_variants(self) -> None:
        # CP1252 / Latin-1 CSV decode fallback (with accented/smart-quote bytes)
        cp1252_csv = "Series,Issue,Publisher\nCafé Comics — Vol. 1,1,Starlight Comics\n".encode("cp1252")
        fmt_1252, rows_1252, _ = parse_collection_bytes(cp1252_csv, "cp1252.csv")
        self.assertEqual(fmt_1252, CollectionSourceFormat.GENERIC_CSV)
        self.assertEqual(rows_1252[0].series, "Café Comics — Vol. 1")

        # Malformed XML & XML missing <comic> nodes
        with self.assertRaises(CollectionParseError):
            parse_collection_bytes(b"<collectorz><comic><broken></collectorz>", "bad.xml")
        with self.assertRaises(CollectionParseError):
            parse_collection_bytes(b"<collectorz><empty/></collectorz>", "empty.xml")

        # Pipe-delimited shelf TXT with comments + headered pipe TXT
        pipe_txt = (
            "// comment line\n"
            "; another comment\n"
            "Cosmic Rangers|1|Starlight Comics|May 1985|Newsstand Variant\n"
        ).encode("utf-8")
        fmt_p, rows_p, _ = parse_collection_bytes(pipe_txt, "pipe_shelf.txt")
        self.assertEqual(fmt_p, CollectionSourceFormat.TXT)
        self.assertEqual(rows_p[0].series, "Cosmic Rangers")
        self.assertEqual(rows_p[0].variant_description, "Newsstand Variant")

        hdr_pipe_txt = b"Series|Issue|Publisher\nMidnight Tales|2|Indie Press\n"
        fmt_hp, rows_hp, _ = parse_collection_bytes(hdr_pipe_txt, "hdr_pipe.txt")
        self.assertEqual(fmt_hp, CollectionSourceFormat.TXT)
        self.assertEqual(rows_hp[0].issue, "2")

        # Roman numeral folding + integer volume hint + special issue numbers (-1, (30), TP, GN, NN)
        self.assertEqual(fold_series_key("Daredevil IV"), "daredevil 4")
        s_vol4 = normalize_series_title("Daredevil Vol. 4")
        self.assertEqual(s_vol4.volume_hint, 4)

        self.assertEqual(normalize_issue_number("-1", "", 2000, "Comic", False).base_issue_number, "-1")
        self.assertEqual(normalize_issue_number("(30)", "", 1995, "Comic", False).base_issue_number, "30")
        i_tp = normalize_issue_number("TP", "", 2010, "Trade Paperback", False)
        self.assertTrue(i_tp.is_oneshot_candidate)
        self.assertEqual(i_tp.base_issue_number, "[nn]")
        i_nn = normalize_issue_number("NN", "", 1992, "Comic", False)
        self.assertEqual(i_nn.base_issue_number, "[nn]")


class CollectionMatchingAndStorageTests(unittest.TestCase):
    def test_end_to_end_matching_discrepancies_confirm_export_and_expiry(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            dump_path = _build_collection_test_gcd(tmp / "gcd.db")
            wb_path = tmp / "workbench.db"
            build_fts_sidecar(dump_path, wb_path)
            run_audit_snapshot(dump_path, wb_path)

            csv_content = (
                "Series,Issue,Variant Description,Publisher,Release Date,Format,Barcode,ISBN\n"
                'Cosmic Rangers,2,,Starlight Comics,"Jun 01, 1985",Comic,,\n'
                'Cosmic Rangers,2,,Starlight Comics,"Jun 01, 1985",Comic,,\n'
                '"Avengers, Vol. 3",41/456,Direct Edition,Marvel Comics,"Jun 2001",Comic,,\n'
                '"Avengers, Vol. 3",51/466 B,Cover B Variant,Marvel Comics,"Apr 2002",Comic,,\n'
                'deaths head 2,1,,Marvel Comics,"Dec 1992",Comic,,\n'
                'X-Force Annuals,,,Marvel Comics,"1997",Comic,,\n'
                'Berserk Official Guidebook TP,,,Jets Comics,"2018",Trade Paperback,,978-1-50670-706-8\n'
                '=Injected Title,1,,Unknown Pub,"2020",Comic,,\n'
            ).encode("utf-8-sig")

            summary = import_collection_bytes(
                csv_content,
                "my_clz.csv",
                dump_path,
                wb_path,
                name="My Test Shelf",
                ephemeral=False,
            )
            self.assertEqual(summary.total_rows, 8)
            self.assertEqual(summary.unique_items, 7)
            self.assertEqual(summary.duplicate_copies, 1)
            self.assertGreaterEqual(summary.matched_items, 6)

            page = query_collection_items(wb_path, summary.collection_id, limit=50)
            by_series = {it.series_raw: it for it in page.items}

            # Cosmic Rangers #2: duplicate consolidated + joined live precision target!
            cr2 = by_series["Cosmic Rangers"]
            self.assertEqual(cr2.copy_count, 2)
            self.assertEqual(cr2.gcd_issue_id, 10002)
            self.assertEqual(cr2.priority_mode, "precision")
            self.assertTrue(any(d.field == "duplicate" for d in cr2.discrepancies))

            # Avengers 41/456 -> Vol. 3 #41
            self.assertIn("Avengers, Vol. 3", by_series)
            # Look up specific items for 41/456 and 51/466 B
            av_items = [it for it in page.items if it.series_raw == "Avengers, Vol. 3"]
            av_by_iss = {it.issue_raw: it for it in av_items}
            self.assertEqual(av_by_iss["41/456"].gcd_issue_id, 30011)
            self.assertEqual(av_by_iss["41/456"].match_status, MatchStatus.EXACT)
            self.assertTrue(any(d.field == "issue_number" for d in av_by_iss["41/456"].discrepancies))
            self.assertEqual(av_by_iss["51/466 B"].gcd_issue_id, 30013)
            self.assertEqual(av_by_iss["51/466 B"].match_tier, MatchTier.VARIANT_MATCHED)

            # deaths head 2 -> Death's Head II #1
            dh = by_series["deaths head 2"]
            self.assertEqual(dh.gcd_issue_id, 30021)

            # X-Force Annuals blank issue -> 1997 backlog skeleton
            xf = by_series["X-Force Annuals"]
            self.assertEqual(xf.gcd_issue_id, 40001)
            self.assertEqual(xf.priority_mode, "backlog")

            # Berserk via ISBN Tier 1 + Jets Comics imprint
            bz = by_series["Berserk Official Guidebook TP"]
            self.assertEqual(bz.gcd_issue_id, 50001)
            self.assertEqual(bz.match_tier, MatchTier.BARCODE_ISBN)

            # Unmatched formula-prefixed title -> safe CSV export neutralization
            inj = by_series["=Injected Title"]
            self.assertEqual(inj.match_status, MatchStatus.UNMATCHED)

            fname, media, csv_out = export_collection_action_plan(
                wb_path, summary.collection_id, fmt="csv", only_actionable=False
            )
            self.assertTrue(fname.endswith(".csv"))
            self.assertIn("text/csv", media)
            self.assertIn("'=Injected Title", csv_out)

            # Confirm manual override on unmatched item
            confirmed = confirm_collection_item_match(
                wb_path, dump_path, summary.collection_id, inj.item_id, 20001
            )
            self.assertEqual(confirmed.match_tier, MatchTier.MANUAL_OVERRIDE)
            self.assertEqual(confirmed.gcd_issue_id, 20001)
            self.assertEqual(confirmed.priority_mode, "backlog")

            refreshed = get_collection_summary(wb_path, summary.collection_id)
            self.assertEqual(refreshed.match_breakdown.manual_override_count, 1)

            # Ephemeral TTL auto-purge
            eph = import_collection_bytes(
                b"Series,Issue,Publisher\nCosmic Rangers,1,Starlight Comics\n",
                "eph.csv",
                dump_path,
                wb_path,
                ephemeral=True,
            )
            self.assertEqual(len(list_collections(wb_path)), 2)

            conn = sqlite3.connect(wb_path)
            past = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
            conn.execute(
                "UPDATE collections SET expires_at = ? WHERE collection_id = ?",
                (past, eph.collection_id),
            )
            conn.commit()
            conn.close()

            remaining = list_collections(wb_path)
            self.assertEqual([c.collection_id for c in remaining], [summary.collection_id])
            with self.assertRaises(CollectionNotFoundError):
                get_collection_summary(wb_path, eph.collection_id)

            self.assertTrue(delete_collection(wb_path, summary.collection_id))
            self.assertEqual(list_collections(wb_path), [])

    def test_foreign_reprint_rejection_versus_folding_and_continuity_aliases(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            dump_path = _build_collection_test_gcd(tmp / "gcd.db")
            conn = sqlite3.connect(dump_path)
            conn.execute("INSERT INTO stddata_country (id, code, name) VALUES (3, 'fr', 'France'), (4, 'gb', 'United Kingdom')")
            conn.execute("INSERT INTO gcd_publisher (id, name, country_id, year_began, deleted) VALUES (60, 'Panini France', 3, 1997, 0), (61, 'Marvel UK', 4, 1972, 0)")
            conn.executemany(
                """INSERT INTO gcd_series
                   (id, name, sort_name, year_began, year_ended, publisher_id, country_id, language_id, is_current, issue_count, deleted)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 1, 0, 5, 0)""",
                [
                    (6000, "Foreign Only Title", "Foreign Only Title", 2000, 2005, 60, 3),
                    (6001, "Fantastic Four vs. X-Men", "Fantastic Four vs. X-Men", 1987, 1987, 30, 1),
                    (6002, "Avengers West Coast", "Avengers West Coast", 1989, 1994, 30, 1),
                    (6003, "Avengers '99", "Avengers '99", 1999, 1999, 30, 1),
                    (6004, "UK Exclusive", "UK Exclusive", 1992, 1993, 61, 4),
                ],
            )
            conn.executemany(
                """INSERT INTO gcd_issue
                   (id, series_id, number, publication_date, key_date, price, page_count, is_indexed, deleted)
                   VALUES (?, ?, ?, ?, ?, '1.99 USD', 32.0, 10, 0)""",
                [
                    (60001, 6000, "1", "Jan 2000", "2000-01-00"),
                    (60011, 6001, "1", "Feb 1987", "1987-02-00"),
                    (60021, 6002, "66", "Jan 1991", "1991-01-00"),
                    (60031, 6003, "[nn]", "1999", "1999-00-00"),
                    (60041, 6004, "1", "May 1992", "1992-05-00"),
                ],
            )
            conn.commit()
            conn.close()

            wb_path = tmp / "workbench.db"
            build_fts_sidecar(dump_path, wb_path)
            run_audit_snapshot(dump_path, wb_path)

            csv_bytes = (
                "Series,Issue,Variant Description,Publisher,Release Date\n"
                'Foreign Only Title,1,,Marvel Comics,"Jan 2000"\n'
                'Fantastic Four Versus the X-Men,1,,Marvel Comics,"Feb 1987"\n'
                '"The West Coast Avengers, Vol. 2",66,,Marvel Comics,"Jan 1991"\n'
                'The Avengers Annual,1999,,Marvel Comics,"Jul 1999"\n'
                'UK Exclusive,1,,Marvel Comics,"May 1992"\n'
            ).encode("utf-8")

            summary = import_collection_bytes(csv_bytes, "tighten.csv", dump_path, wb_path)
            items = {it.series_raw: it for it in query_collection_items(wb_path, summary.collection_id, limit=50).items}

            # Foreign reprint (Panini France) must NOT match Marvel Comics item
            foreign = items["Foreign Only Title"]
            self.assertEqual(foreign.match_status, MatchStatus.UNMATCHED)
            self.assertIsNone(foreign.gcd_issue_id)

            # Versus -> vs. folding
            ff_vs = items["Fantastic Four Versus the X-Men"]
            self.assertEqual(ff_vs.gcd_issue_id, 60011)
            self.assertEqual(ff_vs.match_status, MatchStatus.EXACT)

            # Continuity alias + series discrepancy
            wca = items["The West Coast Avengers, Vol. 2"]
            self.assertEqual(wca.gcd_issue_id, 60021)
            self.assertEqual(wca.match_status, MatchStatus.EXACT)
            self.assertTrue(
                any(d.field == "series" and "continuity rename" in d.explanation.lower() for d in wca.discrepancies)
            )

            # Late-90s annual '99 [nn]
            ann99 = items["The Avengers Annual"]
            self.assertEqual(ann99.gcd_issue_id, 60031)

            # Marvel UK stays matched as legitimate Marvel imprint
            uk = items["UK Exclusive"]
            self.assertEqual(uk.gcd_issue_id, 60041)

    def test_clz_v14_xml_50mb_cap_and_six_parity_upgrades(self) -> None:
        self.assertEqual(MAX_COLLECTION_BYTES, 50 * 1024 * 1024)
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            dump_path = _build_collection_test_gcd(tmp / "gcd.db")
            conn = sqlite3.connect(dump_path)
            conn.executemany(
                """INSERT INTO gcd_series
                   (id, name, sort_name, year_began, year_ended, publisher_id, country_id, language_id, is_current, issue_count, deleted)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, 5, 0)""",
                [
                    (7000, "The Uncanny X-Men", "Uncanny X-Men", 1981, 2011, 30, 1, 1),
                    (7001, "The X-Men", "X-Men", 1963, 1981, 30, 1, 1),
                    (7002, "Savage Dragon", "Savage Dragon", 2010, 2020, 30, 1, 1),
                    (7003, "Excalibur: Mojo Mayhem", "Excalibur: Mojo Mayhem", 1989, 1989, 30, 1, 1),
                    (7004, "Amazing Spider-Man", "Amazing Spider-Man", 2014, 2015, 30, 1, 1),
                    (7005, "ベルセルク [Berserk]", "Berserk", 1990, 2021, 50, 2, 2),
                    (7006, "Conan the King", "Conan the King", 1984, 1989, 30, 1, 1),
                    (7007, "Elektra", "Elektra", 1996, 1998, 30, 1, 1),
                    (7008, "Doctor Strange", "Doctor Strange", 1974, 1987, 30, 1, 1),
                    (7009, "Tyson Hesse's Diesel", "Tyson Hesse's Diesel", 2015, 2016, 30, 1, 1),
                    (7010, "Captain America / Citizen V '98", "Captain America / Citizen V '98", 1998, 1998, 30, 1, 1),
                ],
            )
            conn.executemany(
                """INSERT INTO gcd_issue
                   (id, series_id, number, publication_date, key_date, price, page_count, barcode, is_indexed, deleted)
                   VALUES (?, ?, ?, ?, ?, ?, 32.0, ?, 10, 0)""",
                [
                    (70001, 7000, "142", "Feb 1981", "1981-02-00", "0.50 USD", ""),
                    (70011, 7001, "94", "Aug 1975", "1975-08-00", "0.25 USD", ""),
                    (70021, 7002, "13", "Aug 2016", "2016-08-00", "3.99 USD", ""),
                    (70031, 7003, "[nn]", "Dec 1989", "1989-12-00", "4.95 USD", ""),
                    (70041, 7004, "1 (1.2)", "Jun 2014", "2014-06-00", "3.99 USD", ""),
                    (70042, 7004, "1", "Jun 2014", "2014-06-00", "3.99 USD", "75960607901800111"),
                    (70043, 7004, "2", "Jul 2014", "2014-07-00", "3.99 USD", "75960607901800211"),
                    (70051, 7005, "1", "Dec 1990", "1990-12-00", "500 JPY", ""),
                    (70061, 7006, "8", "Dec 1981", "1981-12-00", "0.60 USD", ""),
                    (70071, 7007, "2", "Dec 1996", "1996-12-00", "1.95 USD", ""),
                    (70081, 7008, "5", "Dec 1974", "1974-12-00", "0.25 USD", ""),
                    (70091, 7009, "1", "Sep 2015", "2015-09-00", "3.99 USD", ""),
                    (70101, 7010, "[nn]", "1998", "1998-00-00", "2.99 USD", ""),
                ],
            )
            conn.commit()
            conn.close()

            wb_path = tmp / "workbench.db"
            build_fts_sidecar(dump_path, wb_path)
            run_audit_snapshot(dump_path, wb_path)

            xml_bytes = (
                "<collectorz><comiclist>"
                # 1. Exact 17-digit barcode + XML v14 fields (<edition>, <coverdate>, <country>, <imprint>, <coverprice>, <quantity>)
                "<comic><mainsection><series><displayname>Amazing Spider-Man</displayname></series></mainsection>"
                "<issuenr>1</issuenr><issueext>A</issueext><publisher><displayname>Marvel Comics</displayname></publisher>"
                "<imprint><displayname>Marvel Knights</displayname></imprint>"
                "<edition><displayname>Alex Ross Cover</displayname></edition>"
                "<coverdate><date>2014/06</date><displaydate>Jun 2014</displaydate></coverdate>"
                "<releasedate><displaydate>Apr 2014</displaydate></releasedate>"
                "<country><displayname>USA</displayname></country><language><displayname>English</displayname></language>"
                "<coverprice>3.99</coverprice><barcode>75960607901800111</barcode><quantity>2</quantity></comic>"
                # 2. 12-digit base UPC collision guard -> must match #2 via issue number, NOT #1!
                "<comic><mainsection><series><displayname>Amazing Spider-Man</displayname></series></mainsection>"
                "<issuenr>2</issuenr><publisher><displayname>Marvel Comics</displayname></publisher>"
                "<coverdate><displaydate>Jul 2014</displaydate></coverdate><barcode>759606079018</barcode><quantity>1</quantity></comic>"
                # 3. Parenthesized decimal 1 (1.2)
                "<comic><mainsection><series><displayname>Amazing Spider-Man</displayname></series></mainsection>"
                "<issuenr>1.2</issuenr><publisher><displayname>Marvel Comics</displayname></publisher>"
                "<coverdate><displaydate>Jun 2014</displaydate></coverdate><quantity>1</quantity></comic>"
                # 4. Date-divergence guard: 1994 Savage Dragon #13 vs 2016 series -> MUST NOT be EXACT
                "<comic><mainsection><series><displayname>Savage Dragon</displayname></series></mainsection>"
                "<issuenr>13</issuenr><publisher><displayname>Marvel Comics</displayname></publisher>"
                "<coverdate><displaydate>Oct 1994</displaydate></coverdate><quantity>1</quantity></comic>"
                # 5. One-shot [nn] parity
                "<comic><mainsection><series><displayname>Excalibur: Mojo Mayhem</displayname></series></mainsection>"
                "<issuenr>1</issuenr><publisher><displayname>Marvel Comics</displayname></publisher>"
                "<format><displayname>Squarebound</displayname></format>"
                "<coverdate><displaydate>Dec 1989</displaydate></coverdate><quantity>1</quantity></comic>"
                # 6. Bilingual [English] series extraction (Hakusensha / Berserk #1)
                "<comic><mainsection><series><displayname>Berserk</displayname></series></mainsection>"
                "<issuenr>1</issuenr><publisher><displayname>Jets Comics</displayname></publisher>"
                "<country><displayname>Japan</displayname></country>"
                "<coverdate><displaydate>Dec 1990</displaydate></coverdate><quantity>1</quantity></comic>"
                # 7. Mid-run rename fallthrough: Uncanny X-Men (1981 starts at #142) #94 -> The X-Men #94
                "<comic><mainsection><series><displayname>Uncanny X-Men, Vol. 1</displayname></series></mainsection>"
                "<issuenr>94</issuenr><issueext>A</issueext><publisher><displayname>Marvel Comics</displayname></publisher>"
                "<coverdate><displaydate>Aug 1975</displaydate></coverdate><quantity>1</quantity></comic>"
                # 8. Slash-split, colon-subtitle, abbreviation, possessive, split-annual
                "<comic><mainsection><series><displayname>King Conan / Conan the King</displayname></series></mainsection>"
                "<issuenr>8</issuenr><publisher><displayname>Marvel Comics</displayname></publisher>"
                "<coverdate><displaydate>Dec 1981</displaydate></coverdate><quantity>1</quantity></comic>"
                "<comic><mainsection><series><displayname>Elektra: Root of Evil</displayname></series></mainsection>"
                "<issuenr>2</issuenr><publisher><displayname>Marvel Comics</displayname></publisher>"
                "<coverdate><displaydate>Dec 1996</displaydate></coverdate><quantity>1</quantity></comic>"
                "<comic><mainsection><series><displayname>Dr. Strange</displayname></series></mainsection>"
                "<issuenr>5</issuenr><publisher><displayname>Marvel Comics</displayname></publisher>"
                "<coverdate><displaydate>Dec 1974</displaydate></coverdate><quantity>1</quantity></comic>"
                "<comic><mainsection><series><displayname>Tyson Hesse Diesel</displayname></series></mainsection>"
                "<issuenr>1</issuenr><publisher><displayname>Marvel Comics</displayname></publisher>"
                "<coverdate><displaydate>Sep 2015</displaydate></coverdate><quantity>1</quantity></comic>"
                "<comic><mainsection><series><displayname>Captain America Annual</displayname></series></mainsection>"
                "<issuenr>1998</issuenr><publisher><displayname>Marvel Comics</displayname></publisher>"
                "<coverdate><displaydate>Dec 1998</displaydate></coverdate><quantity>1</quantity></comic>"
                "</comiclist></collectorz>"
            ).encode("utf-8")

            summary = import_collection_bytes(xml_bytes, "clz_v14.xml", dump_path, wb_path)
            self.assertEqual(summary.source_format, CollectionSourceFormat.CLZ_XML)
            self.assertEqual(summary.duplicate_copies, 1)  # quantity=2 on item #1

            all_items = query_collection_items(wb_path, summary.collection_id, limit=50).items
            by_key = {(it.series_raw, it.issue_raw): it for it in all_items}

            asm1 = by_key[("Amazing Spider-Man", "1A")]
            self.assertEqual(asm1.gcd_issue_id, 70042)
            self.assertEqual(asm1.match_tier, MatchTier.BARCODE_ISBN)
            self.assertEqual(asm1.copy_count, 2)
            self.assertEqual(asm1.cover_date_raw, "Jun 2014")
            self.assertEqual(asm1.country_raw, "USA")
            self.assertEqual(asm1.imprint_raw, "Marvel Knights")
            self.assertEqual(asm1.cover_price_raw, "3.99")
            self.assertEqual(asm1.variant_description, "Alex Ross Cover")

            asm2 = by_key[("Amazing Spider-Man", "2")]
            self.assertEqual(asm2.gcd_issue_id, 70043)
            self.assertEqual(asm2.match_tier, MatchTier.BARCODE_ISBN)

            asm12 = by_key[("Amazing Spider-Man", "1.2")]
            self.assertEqual(asm12.gcd_issue_id, 70041)

            sd = by_key[("Savage Dragon", "13")]
            self.assertNotEqual(sd.match_status, MatchStatus.EXACT)
            self.assertNotEqual(sd.match_status, MatchStatus.LIKELY_VERIFY)

            mojo = by_key[("Excalibur: Mojo Mayhem", "1")]
            self.assertEqual(mojo.gcd_issue_id, 70031)
            self.assertEqual(mojo.match_status, MatchStatus.EXACT)

            bz = by_key[("Berserk", "1")]
            self.assertEqual(bz.gcd_issue_id, 70051)
            self.assertEqual(bz.match_status, MatchStatus.EXACT)

            uxm94 = by_key[("Uncanny X-Men, Vol. 1", "94A")]
            self.assertEqual(uxm94.gcd_issue_id, 70011)

            self.assertEqual(by_key[("King Conan / Conan the King", "8")].gcd_issue_id, 70061)
            self.assertEqual(by_key[("Elektra: Root of Evil", "2")].gcd_issue_id, 70071)
            self.assertEqual(by_key[("Dr. Strange", "5")].gcd_issue_id, 70081)
            self.assertEqual(by_key[("Tyson Hesse Diesel", "1")].gcd_issue_id, 70091)
            self.assertEqual(by_key[("Captain America Annual", "1998")].gcd_issue_id, 70101)

            # Test bulk confirm_series_matches on any likely_verify series
            conn = sqlite3.connect(wb_path)
            conn.execute(
                "UPDATE collection_items SET match_status = 'likely_verify' WHERE collection_id = ? AND item_id = ?",
                (summary.collection_id, uxm94.item_id),
            )
            row_json = conn.execute(
                "SELECT record_json FROM collection_items WHERE collection_id = ? AND item_id = ?",
                (summary.collection_id, uxm94.item_id),
            ).fetchone()[0]
            import json as _json
            rec_obj = _json.loads(row_json)
            rec_obj["match_status"] = "likely_verify"
            conn.execute(
                "UPDATE collection_items SET record_json = ? WHERE collection_id = ? AND item_id = ?",
                (_json.dumps(rec_obj), summary.collection_id, uxm94.item_id),
            )
            conn.commit()
            conn.close()

            bulk_resp = confirm_series_matches(
                wb_path, summary.collection_id, "Uncanny X-Men, Vol. 1"
            )
            self.assertEqual(bulk_resp.confirmed_count, 1)
            after_uxm = query_collection_items(
                wb_path, summary.collection_id, q="Uncanny X-Men"
            ).items[0]
            self.assertEqual(after_uxm.match_status, MatchStatus.EXACT)
            self.assertEqual(after_uxm.match_tier, MatchTier.MANUAL_OVERRIDE)

    def test_streaming_xml_item_limit_and_clz_metadata_extraction(self) -> None:
        xml_bytes = (
            "<collectorz><comiclist>"
            "<comic><hash>h-101</hash><bpcomicid>551</bpcomicid>"
            "<mainsection><title>First Flight</title>"
            "<series><bpseriesid>9910</bpseriesid><displayname>Nova</displayname></series></mainsection>"
            "<issuenr>1</issuenr><publisher><displayname>Marvel</displayname></publisher></comic>"
            "<comic><bpcomicid>552</bpcomicid>"
            "<mainsection><title>Second Act</title>"
            "<series><bpseriesid>9910</bpseriesid><displayname>Nova</displayname></series></mainsection>"
            "<issuenr>2</issuenr><publisher><displayname>Marvel</displayname></publisher></comic>"
            "<comic><hash>h-103</hash>"
            "<mainsection><series><bpseriesid>9910</bpseriesid><displayname>Nova</displayname></series></mainsection>"
            "<issuenr>3</issuenr><publisher><displayname>Marvel</displayname></publisher></comic>"
            "</comiclist></collectorz>"
        ).encode("utf-8")

        fmt, rows, _ = parse_collection_bytes(xml_bytes, "meta.xml")
        self.assertEqual(fmt, CollectionSourceFormat.CLZ_XML)
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0].source_item_key, "h-101")
        self.assertEqual(rows[0].source_series_id, "9910")
        self.assertEqual(rows[0].story_title, "First Flight")
        self.assertEqual(rows[1].source_item_key, "bp:552")

        with mock.patch("backend.collection.parsers.MAX_COLLECTION_ITEMS", 2):
            with self.assertRaises(CollectionTooLargeError):
                parse_collection_bytes(xml_bytes, "too_many.xml")

    def test_series_cohesion_cover_price_story_title_and_barcode_quick_wins(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            dump_path = _build_collection_test_gcd(tmp / "gcd.db")
            conn = sqlite3.connect(dump_path)
            # Ensure gcd_story_type and two competing series for cover price & story title tests
            conn.executemany(
                """INSERT INTO gcd_series
                   (id, name, sort_name, year_began, year_ended, publisher_id, country_id, language_id, is_current, issue_count, deleted)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, 5, 0)""",
                [
                    (8100, "Shadowrun", "Shadowrun", 1986, 1988, 30, 1, 1),
                    (8101, "Shadowrun", "Shadowrun", 2018, 2020, 30, 1, 1),
                    (8200, "Mystery Tales", "Mystery Tales", 1990, 1992, 30, 1, 1),
                    (8201, "Mystery Tales", "Mystery Tales", 1990, 1992, 30, 1, 1),
                    (8300, "Cosmic Guard", "Cosmic Guard", 1994, 1996, 30, 1, 1),
                ],
            )
            conn.executemany(
                """INSERT INTO gcd_issue
                   (id, series_id, number, publication_date, key_date, price, page_count, barcode, is_indexed, deleted)
                   VALUES (?, ?, ?, ?, ?, ?, NULL, ?, 0, 0)""",
                [
                    # Price-disambiguated pair (both missing dates? keep distinct years or omitted dates)
                    (81001, 8100, "1", "", "", "0.75 USD", ""),
                    (81011, 8101, "1", "", "", "3.99 USD", ""),
                    # Story-title corroborated tie pair (identical title, issue, pub, no date/price)
                    (82001, 8200, "4", "", "", "1.50 USD", ""),
                    (82011, 8201, "4", "", "", "1.50 USD", ""),
                    # Series cohesion pair: #1 matched by exact 17-digit barcode, #2 matched via bpseriesid even with garbled title
                    (83001, 8300, "1", "May 1994", "1994-05-00", "1.95 USD", "75960609999900111"),
                    (83002, 8300, "2", "Jun 1994", "1994-06-00", "1.95 USD", ""),
                    (83003, 8300, "3", "Jul 1994", "1994-07-00", "1.95 USD", ""),
                ],
            )
            # Clear barcode on 83002? It's already "". Mark 83002 missing barcode in audit + supply barcode in CLZ -> barcode_quick_win!
            # Also add story rows: cover story (type_id=6) on wrong issue 82001 vs interior comic story (type_id=19) on 82011!
            conn.execute(
                "INSERT OR IGNORE INTO gcd_story_type (id, name) VALUES (6, 'cover'), (19, 'comic story')"
            )
            conn.executemany(
                "INSERT INTO gcd_story (id, issue_id, title, sequence_number, type_id, deleted) VALUES (?, ?, ?, 0, ?, 0)",
                [
                    (89001, 82001, "Night of the Owl", 6),  # cover story -> must be excluded
                    (89002, 82001, "Completely Different Story", 19),
                    (89003, 82011, "Night of the Owl", 19),  # comic story -> must corroborate 82011
                ],
            )
            conn.commit()
            conn.close()

            wb_path = tmp / "workbench.db"
            build_fts_sidecar(dump_path, wb_path)
            run_audit_snapshot(dump_path, wb_path)

            xml_bytes = (
                "<collectorz><comiclist>"
                # 1. Cover price selects 81001 ($0.75) over 81011 ($3.99)
                "<comic><hash>k-price</hash><mainsection><series><displayname>Shadowrun</displayname></series></mainsection>"
                "<issuenr>1</issuenr><publisher><displayname>Marvel</displayname></publisher><coverprice>$0.75</coverprice></comic>"
                # 2. Story title corroborates 82011 over 82001
                "<comic><hash>k-story</hash><mainsection><title>Night of the Owl</title>"
                "<series><displayname>Mystery Tales</displayname></series></mainsection>"
                "<issuenr>4</issuenr><publisher><displayname>Marvel</displayname></publisher><coverprice>1.50</coverprice></comic>"
                # 3. Cohesion anchor (50% rule in 2-item group): barcode matches 83001 under bpseriesid 777001
                "<comic><hash>k-anchor</hash><mainsection><series><bpseriesid>777001</bpseriesid>"
                "<displayname>Cosmic Guard</displayname></series></mainsection>"
                "<issuenr>1</issuenr><publisher><displayname>Marvel</displayname></publisher>"
                "<coverdate><displaydate>May 1994</displaydate></coverdate><barcode>75960609999900111</barcode></comic>"
                # 4. Cohesion beneficiary: garbled title + unrecognized barcode -> rescued by bpseriesid 777001 (1/2 = 50% + barcode_isbn anchor)!
                # Also has CLZ barcode while GCD 83002 lacks barcode -> becomes barcode_quick_win=True!
                "<comic><hash>k-rescued</hash><mainsection><series><bpseriesid>777001</bpseriesid>"
                "<displayname>Kozmic Gard Unlisted Title</displayname></series></mainsection>"
                "<issuenr>2</issuenr><publisher><displayname>Marvel</displayname></publisher>"
                "<coverdate><displaydate>Jun 1994</displaydate></coverdate><barcode>75960609999900211</barcode></comic>"
                # 5. Cohesion date-divergence guard (>=2 votes in bpseriesid 777002, yet 2022 is >= 3 yrs off 1994 -> must NOT promote)
                "<comic><hash>k-anchor2a</hash><mainsection><series><bpseriesid>777002</bpseriesid>"
                "<displayname>Cosmic Guard</displayname></series></mainsection>"
                "<issuenr>1</issuenr><publisher><displayname>Marvel</displayname></publisher>"
                "<edition><displayname>Newsstand</displayname></edition>"
                "<coverdate><displaydate>May 1994</displaydate></coverdate></comic>"
                "<comic><hash>k-anchor2b</hash><mainsection><series><bpseriesid>777002</bpseriesid>"
                "<displayname>Cosmic Guard</displayname></series></mainsection>"
                "<issuenr>2</issuenr><publisher><displayname>Marvel</displayname></publisher>"
                "<coverdate><displaydate>Jun 1994</displaydate></coverdate></comic>"
                "<comic><hash>k-diverged</hash><mainsection><series><bpseriesid>777002</bpseriesid>"
                "<displayname>Kozmic Gard Unlisted Title</displayname></series></mainsection>"
                "<issuenr>3</issuenr><publisher><displayname>Marvel</displayname></publisher>"
                "<coverdate><displaydate>Jul 2022</displaydate></coverdate></comic>"
                "</comiclist></collectorz>"
            ).encode("utf-8")

            summary = import_collection_bytes(xml_bytes, "enrichment.xml", dump_path, wb_path)
            items = {
                it.source_item_key: it
                for it in query_collection_items(wb_path, summary.collection_id, limit=50).items
            }

            price_item = items["k-price"]
            self.assertEqual(price_item.gcd_issue_id, 81001)
            self.assertIn("cover price matched", price_item.match_reasons)

            story_item = items["k-story"]
            self.assertEqual(story_item.gcd_issue_id, 82011)
            self.assertEqual(story_item.story_title_raw, "Night of the Owl")
            self.assertIn("story title corroborated", story_item.match_reasons)

            rescued = items["k-rescued"]
            self.assertEqual(rescued.gcd_issue_id, 83002)
            self.assertEqual(rescued.match_status, MatchStatus.EXACT)
            self.assertGreaterEqual(rescued.match_confidence, 0.92)
            self.assertIn("series cohesion consensus (bpseriesid)", rescued.match_reasons)
            self.assertTrue(rescued.barcode_quick_win)

            diverged_item = items["k-diverged"]
            self.assertNotEqual(diverged_item.match_status, MatchStatus.EXACT)

            # Verify barcode_quick_win_count and barcode_ready=True filter
            self.assertGreaterEqual(summary.gap_breakdown.barcode_quick_win_count, 1)
            qw_page = query_collection_items(
                wb_path, summary.collection_id, barcode_ready=True, limit=50
            )
            self.assertIn("k-rescued", {it.source_item_key for it in qw_page.items})
            self.assertTrue(all(it.barcode_quick_win for it in qw_page.items))

            # Comic-in-hand compliance: load_issue_draft never copies CLZ barcode or story title
            draft = load_issue_draft(dump_path, 83002)
            self.assertEqual(draft.barcode, "")
            self.assertNotIn("75960609999900211", draft.model_dump_json())

    def test_sync_collection_preserves_manual_overrides_and_computes_diff(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            dump_path = _build_collection_test_gcd(tmp / "gcd.db")
            wb_path = tmp / "workbench.db"
            build_fts_sidecar(dump_path, wb_path)
            run_audit_snapshot(dump_path, wb_path)

            initial_xml = (
                "<collectorz><comiclist>"
                "<comic><hash>h-stay</hash><mainsection><series><displayname>Avengers</displayname></series></mainsection>"
                "<issuenr>1</issuenr><publisher><displayname>Marvel</displayname></publisher>"
                "<coverdate><displaydate>Sep 1963</displaydate></coverdate></comic>"
                "<comic><hash>h-override</hash><mainsection><series><displayname>Totally Unknown Alias</displayname></series></mainsection>"
                "<issuenr>51</issuenr><publisher><displayname>Marvel</displayname></publisher></comic>"
                "<comic><hash>h-remove</hash><mainsection><series><displayname>Death's Head II</displayname></series></mainsection>"
                "<issuenr>1</issuenr><publisher><displayname>Marvel</displayname></publisher>"
                "<coverdate><displaydate>Dec 1992</displaydate></coverdate></comic>"
                "</comiclist></collectorz>"
            ).encode("utf-8")

            summary = import_collection_bytes(
                initial_xml, "v1.xml", dump_path, wb_path, name="Sync Box"
            )
            items_v1 = {
                it.source_item_key: it
                for it in query_collection_items(wb_path, summary.collection_id, limit=50).items
            }
            ov_target = items_v1["h-override"]
            self.assertEqual(ov_target.match_status, MatchStatus.UNMATCHED)
            confirm_collection_item_match(
                wb_path, dump_path, summary.collection_id, ov_target.item_id, 30012
            )

            updated_xml = (
                "<collectorz><comiclist>"
                "<comic><hash>h-stay</hash><mainsection><series><displayname>Avengers</displayname></series></mainsection>"
                "<issuenr>1</issuenr><publisher><displayname>Marvel</displayname></publisher>"
                "<coverdate><displaydate>Sep 1963</displaydate></coverdate></comic>"
                "<comic><hash>h-override</hash><mainsection><series><displayname>Totally Unknown Alias</displayname></series></mainsection>"
                "<issuenr>51</issuenr><publisher><displayname>Marvel</displayname></publisher></comic>"
                "<comic><hash>h-added</hash><mainsection><series><displayname>X-Force Annual</displayname></series></mainsection>"
                "<issuenr>1997</issuenr><publisher><displayname>Marvel</displayname></publisher>"
                "<coverdate><displaydate>1997</displaydate></coverdate></comic>"
                "</comiclist></collectorz>"
            ).encode("utf-8")

            sync_res = sync_collection_bytes(
                updated_xml, "v2.xml", dump_path, wb_path, summary.collection_id
            )
            self.assertEqual(sync_res.summary.collection_id, summary.collection_id)
            self.assertEqual(sync_res.summary.name, "Sync Box")
            self.assertEqual(sync_res.summary.filename, "v2.xml")
            self.assertEqual(sync_res.unchanged_count, 2)
            self.assertEqual(sync_res.added_count, 1)
            self.assertEqual(sync_res.removed_count, 1)
            self.assertEqual(sync_res.preserved_overrides_count, 1)

            items_v2 = {
                it.source_item_key: it
                for it in query_collection_items(wb_path, summary.collection_id, limit=50).items
            }
            restored = items_v2["h-override"]
            self.assertEqual(restored.match_status, MatchStatus.EXACT)
            self.assertEqual(restored.match_tier, MatchTier.MANUAL_OVERRIDE)
            self.assertEqual(restored.match_confidence, 1.0)
            self.assertEqual(restored.gcd_issue_id, 30012)
            self.assertNotIn("h-remove", items_v2)
            self.assertEqual(items_v2["h-added"].gcd_issue_id, 40001)

            with self.assertRaises(CollectionNotFoundError):
                sync_collection_bytes(
                    updated_xml, "v2.xml", dump_path, wb_path, "missing-col-id"
                )


if __name__ == "__main__":
    unittest.main()
