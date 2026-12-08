"""Deterministic synthetic GCD SQLite dump generator for offline testing.

Produces a tiny, realistic SQLite database mirroring core Grand Comics Database
tables so all modules (gcd_db, auditor, validator, exporter, api) can be tested
without downloading the multi-gigabyte production dump.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path


SCHEMA_SQL = """
CREATE TABLE stddata_country (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL,
    name TEXT NOT NULL
);

CREATE TABLE stddata_language (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL,
    name TEXT NOT NULL
);

CREATE TABLE gcd_publisher (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    country_id INTEGER NOT NULL,
    year_began INTEGER,
    year_ended INTEGER,
    deleted INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE gcd_indicia_publisher (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    parent_id INTEGER NOT NULL,
    country_id INTEGER NOT NULL,
    deleted INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE gcd_brand (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    group_id INTEGER,
    deleted INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE gcd_series (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    sort_name TEXT NOT NULL,
    year_began INTEGER,
    year_ended INTEGER,
    publisher_id INTEGER NOT NULL,
    country_id INTEGER NOT NULL,
    language_id INTEGER NOT NULL,
    is_current INTEGER NOT NULL DEFAULT 0,
    issue_count INTEGER NOT NULL DEFAULT 0,
    deleted INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE gcd_issue (
    id INTEGER PRIMARY KEY,
    series_id INTEGER NOT NULL,
    number TEXT NOT NULL,
    volume TEXT DEFAULT '',
    no_volume INTEGER NOT NULL DEFAULT 0,
    publication_date TEXT DEFAULT '',
    key_date TEXT DEFAULT '',
    price TEXT DEFAULT '',
    page_count REAL,
    page_count_uncertain INTEGER NOT NULL DEFAULT 0,
    indicia_publisher_id INTEGER,
    brand_id INTEGER,
    indicia_frequency TEXT DEFAULT '',
    editing TEXT DEFAULT '',
    no_editing INTEGER NOT NULL DEFAULT 0,
    barcode TEXT DEFAULT '',
    no_barcode INTEGER NOT NULL DEFAULT 0,
    isbn TEXT DEFAULT '',
    no_isbn INTEGER NOT NULL DEFAULT 0,
    notes TEXT DEFAULT '',
    is_indexed INTEGER NOT NULL DEFAULT 0,
    deleted INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE gcd_story_type (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL
);

CREATE TABLE gcd_story (
    id INTEGER PRIMARY KEY,
    issue_id INTEGER NOT NULL,
    sequence_number INTEGER NOT NULL,
    type_id INTEGER NOT NULL,
    title TEXT DEFAULT '',
    title_inferred INTEGER NOT NULL DEFAULT 0,
    feature TEXT DEFAULT '',
    page_count REAL,
    page_count_uncertain INTEGER NOT NULL DEFAULT 0,
    script TEXT DEFAULT '',
    pencils TEXT DEFAULT '',
    inks TEXT DEFAULT '',
    colors TEXT DEFAULT '',
    letters TEXT DEFAULT '',
    editing TEXT DEFAULT '',
    no_script INTEGER NOT NULL DEFAULT 0,
    no_pencils INTEGER NOT NULL DEFAULT 0,
    no_inks INTEGER NOT NULL DEFAULT 0,
    no_colors INTEGER NOT NULL DEFAULT 0,
    no_letters INTEGER NOT NULL DEFAULT 0,
    no_editing INTEGER NOT NULL DEFAULT 0,
    genre TEXT DEFAULT '',
    characters TEXT DEFAULT '',
    synopsis TEXT DEFAULT '',
    reprint_notes TEXT DEFAULT '',
    notes TEXT DEFAULT '',
    deleted INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE gcd_credit_type (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL
);

CREATE TABLE gcd_creator (
    id INTEGER PRIMARY KEY,
    gcd_official_name TEXT NOT NULL,
    sort_name TEXT NOT NULL,
    deleted INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE gcd_creator_name_detail (
    id INTEGER PRIMARY KEY,
    creator_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    sort_name TEXT NOT NULL,
    is_official_name INTEGER NOT NULL DEFAULT 1,
    deleted INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE gcd_story_credit (
    id INTEGER PRIMARY KEY,
    story_id INTEGER NOT NULL,
    creator_id INTEGER NOT NULL,
    credit_type_id INTEGER NOT NULL,
    is_credited INTEGER NOT NULL DEFAULT 1,
    uncertain INTEGER NOT NULL DEFAULT 0,
    deleted INTEGER NOT NULL DEFAULT 0
);
"""


def build_sample_gcd_sqlite(db_path: Path) -> Path:
    """Create a populated synthetic GCD SQLite database with complete, partial, and skeleton issues."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()

    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(SCHEMA_SQL)

        conn.executemany(
            "INSERT INTO stddata_country (id, code, name) VALUES (?, ?, ?)",
            [(1, "us", "United States"), (2, "jp", "Japan")],
        )
        conn.executemany(
            "INSERT INTO stddata_language (id, code, name) VALUES (?, ?, ?)",
            [(1, "en", "English"), (2, "ja", "Japanese")],
        )
        conn.executemany(
            "INSERT INTO gcd_publisher (id, name, country_id, year_began, year_ended) VALUES (?, ?, ?, ?, ?)",
            [
                (10, "Starlight Comics", 1, 1962, None),
                (20, "Indie Press Collective", 1, 1988, 1995),
            ],
        )
        conn.executemany(
            "INSERT INTO gcd_indicia_publisher (id, name, parent_id, country_id) VALUES (?, ?, ?, ?)",
            [(100, "Starlight Publishing Group, Inc.", 10, 1)],
        )
        conn.executemany(
            "INSERT INTO gcd_brand (id, name, group_id) VALUES (?, ?, ?)",
            [(200, "Starlight Deluxe", 10)],
        )
        conn.executemany(
            """INSERT INTO gcd_series
               (id, name, sort_name, year_began, year_ended, publisher_id, country_id, language_id, is_current, issue_count)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            [
                (1000, "Cosmic Rangers", "Cosmic Rangers", 1985, 1990, 10, 1, 1, 0, 3),
                (2000, "Midnight Tales", "Midnight Tales", 1991, 1993, 20, 1, 1, 0, 2),
            ],
        )
        conn.executemany(
            "INSERT INTO gcd_story_type (id, name) VALUES (?, ?)",
            [
                (6, "cover"),
                (19, "comic story"),
                (12, "letters page"),
                (2, "advertisement"),
            ],
        )
        conn.executemany(
            "INSERT INTO gcd_credit_type (id, name) VALUES (?, ?)",
            [
                (1, "script"),
                (2, "pencils"),
                (3, "inks"),
                (4, "colors"),
                (5, "letters"),
                (6, "editing"),
            ],
        )
        conn.executemany(
            "INSERT INTO gcd_creator (id, gcd_official_name, sort_name) VALUES (?, ?, ?)",
            [
                (501, "Alex Rivera", "Rivera, Alex"),
                (502, "Samira Chen", "Chen, Samira"),
                (503, "Devon Brooks", "Brooks, Devon"),
            ],
        )
        conn.executemany(
            "INSERT INTO gcd_creator_name_detail (id, creator_id, name, sort_name, is_official_name) VALUES (?, ?, ?, ?, ?)",
            [
                (601, 501, "Alex Rivera", "Rivera, Alex", 1),
                (602, 502, "Samira Chen", "Chen, Samira", 1),
                (603, 503, "Devon Brooks", "Brooks, Devon", 1),
            ],
        )

        # Issues across all 3 completeness tiers and realistic GCD is_indexed codes:
        # 10001: Complete issue (is_indexed=10, all metadata + linked credits + matching pages)
        # 10002: Partial issue (is_indexed=10 precision polish: missing barcode, page_count, unlinked credits)
        # 10003: Complete issue (is_indexed=10, makes Cosmic Rangers 2/3 = 66.7% complete)
        # 20001: Skeleton / Unindexed issue (is_indexed=0 backlog: no stories, missing metadata)
        # 20002: Partial issue (is_indexed=2 backlog: page sum mismatch, missing synopsis/characters)
        conn.executemany(
            """INSERT INTO gcd_issue
               (id, series_id, number, volume, publication_date, key_date, price, page_count,
                indicia_publisher_id, brand_id, indicia_frequency, editing, barcode, is_indexed)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            [
                (10001, 1000, "1", "1", "May 1985", "1985-05-00", "0.75 USD", 36.0, 100, 200, "monthly", "Devon Brooks", "07148602123405", 10),
                (10002, 1000, "2", "1", "June 1985", "1985-06-00", "0.75 USD", None, None, 200, "monthly", "", "", 10),
                (10003, 1000, "3", "1", "July 1985", "1985-07-00", "0.75 USD", 36.0, 100, 200, "monthly", "Devon Brooks", "07148602123407", 10),
                (20001, 2000, "1", "1", "", "1991-00-00", "", None, None, None, "", "", "", 0),
                (20002, 2000, "2", "1", "October 1991", "1991-10-00", "1.95 USD", 32.0, None, None, "quarterly", "?", "", 2),
            ],
        )

        conn.executemany(
            """INSERT INTO gcd_story
               (id, issue_id, sequence_number, type_id, title, feature, page_count,
                script, pencils, inks, colors, letters, editing,
                no_script, no_letters, genre, characters, synopsis)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            [
                # Issue 10001 (36 pages total: 1 cover + 35 story)
                (9001, 10001, 0, 6, "", "Cosmic Rangers", 1.0, "", "Samira Chen", "Samira Chen", "Samira Chen", "", "Devon Brooks", 1, 1, "science fiction", "Captain Nova", ""),
                (9002, 10001, 1, 19, "Arrival at Sector 9", "Cosmic Rangers", 35.0, "Alex Rivera", "Samira Chen", "Samira Chen", "Samira Chen", "Devon Brooks", "Devon Brooks", 0, 0, "science fiction", "Captain Nova; Dr. Orbit", "The Cosmic Rangers intercept a distress beacon."),
                # Issue 10002 (partial: plain-text credits not linked in gcd_story_credit, missing synopsis)
                (9003, 10002, 0, 6, "", "Cosmic Rangers", 1.0, "", "Samira Chen", "Samira Chen", "?", "", "?", 1, 1, "science fiction", "Captain Nova", ""),
                (9004, 10002, 1, 19, "Shadow Moon", "Cosmic Rangers", 22.0, "Alex Rivera", "Samira Chen", "", "", "", "", 0, 0, "", "", ""),
                # Issue 10003 (complete: 1 + 35 = 36)
                (9005, 10003, 0, 6, "", "Cosmic Rangers", 1.0, "", "Samira Chen", "Samira Chen", "Samira Chen", "", "Devon Brooks", 1, 1, "science fiction", "Captain Nova", ""),
                (9006, 10003, 1, 19, "Return Home", "Cosmic Rangers", 35.0, "Alex Rivera", "Samira Chen", "Samira Chen", "Samira Chen", "Devon Brooks", "Devon Brooks", 0, 0, "science fiction", "Captain Nova", "The crew escapes the nebula."),
                # Issue 20002 (page mismatch: 20 != 32, missing credits & synopsis)
                (9007, 20002, 1, 19, "Whispers in Fog", "Midnight Tales", 20.0, "?", "?", "", "", "", "", 0, 0, "horror", "", ""),
            ],
        )

        # Linked creator credits for complete issues 10001 & 10003
        conn.executemany(
            "INSERT INTO gcd_story_credit (id, story_id, creator_id, credit_type_id) VALUES (?, ?, ?, ?)",
            [
                (1, 9001, 502, 2),
                (2, 9002, 501, 1),
                (3, 9002, 502, 2),
                (4, 9002, 503, 6),
                (5, 9005, 502, 2),
                (6, 9006, 501, 1),
                (7, 9006, 502, 2),
            ],
        )

        conn.commit()
    finally:
        conn.close()

    return db_path
