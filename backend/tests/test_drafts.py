"""Unit tests for backend.drafts SQLite persistence in workbench.db."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
import uuid
from pathlib import Path

from backend.drafts import (
    DraftError,
    DraftNotFoundError,
    delete_draft,
    get_draft,
    list_drafts,
    save_draft,
)
from shared.schemas.models import IssueDraft, SequenceDraft, StoryType


def _sample_draft(
    *,
    number: str = "1",
    series_name: str = "Amazing Spider-Man",
    valid: bool = True,
) -> IssueDraft:
    if not valid:
        return IssueDraft(
            gcd_issue_id=501,
            gcd_series_id=50,
            series_name=series_name,
            publisher_name="Marvel Comics",
            number=number,
            publication_date="March 1963",
            price="",
            sequences=[],
        )
    return IssueDraft(
        gcd_issue_id=1234,
        gcd_series_id=100,
        series_name=series_name,
        publisher_name="Marvel Comics",
        number=number,
        volume="1",
        indicia_publisher="Canam Publishers Sales Corp.",
        publication_date="March 1963",
        key_date="1963-03-00",
        price="0.12 USD",
        page_count=36.0,
        no_editing=True,
        no_barcode=True,
        no_isbn=True,
        sequences=[
            SequenceDraft(
                sequence_number=0,
                story_type=StoryType.COVER,
                title="",
                feature="Spider-Man",
                page_count=1.0,
                pencils="Jack Kirby",
                inks="Steve Ditko",
                no_script=True,
                no_colors=True,
                no_letters=True,
                no_editing=True,
            ),
            SequenceDraft(
                sequence_number=1,
                story_type=StoryType.COMIC_STORY,
                title="Spider-Man!",
                feature="Spider-Man",
                page_count=14.0,
                script="Stan Lee",
                pencils="Steve Ditko",
                inks="Steve Ditko",
                no_colors=True,
                letters="Artie Simek",
                no_editing=True,
            ),
        ],
    )


class SavedDraftsStorageTests(unittest.TestCase):
    def test_empty_and_missing_db_behavior(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            missing_wb = tmp / "nonexistent.db"

            self.assertEqual(list_drafts(missing_wb), [])
            with self.assertRaises(DraftNotFoundError):
                get_draft(missing_wb, "missing-id")
            with self.assertRaises(DraftNotFoundError):
                delete_draft(missing_wb, "missing-id")

            empty_wb = tmp / "empty.db"
            conn = sqlite3.connect(empty_wb)
            conn.execute("CREATE TABLE other_table (id INTEGER PRIMARY KEY)")
            conn.commit()
            conn.close()

            self.assertEqual(list_drafts(empty_wb), [])
            with self.assertRaises(DraftNotFoundError):
                get_draft(empty_wb, "missing-id")
            with self.assertRaises(DraftNotFoundError):
                delete_draft(empty_wb, "missing-id")

    def test_create_upsert_get_list_pagination_and_delete(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            wb_path = Path(tmpdir) / "workbench.db"

            # 1. Create with auto UUID4 + error/warning tracking on incomplete draft
            saved_invalid = save_draft(
                wb_path,
                _sample_draft(number="10", series_name="Broken Issue", valid=False),
            )
            self.assertIsNotNone(saved_invalid.draft_id)
            parsed_uuid = uuid.UUID(str(saved_invalid.draft_id))
            self.assertEqual(parsed_uuid.version, 4)
            self.assertIsNotNone(saved_invalid.updated_at)

            # 2. Save a valid draft and a third draft to test ordering & pagination
            saved_two = save_draft(
                wb_path,
                _sample_draft(number="2", series_name="Fantastic Four", valid=True),
                draft_id="draft-custom-2",
            )
            self.assertEqual(saved_two.draft_id, "draft-custom-2")

            saved_three = save_draft(
                wb_path,
                _sample_draft(number="3", series_name="Avengers", valid=True),
            )

            summaries = list_drafts(wb_path, limit=10, offset=0)
            self.assertEqual(len(summaries), 3)
            # Ordered newest first
            self.assertEqual(
                [s.draft_id for s in summaries],
                [saved_three.draft_id, "draft-custom-2", saved_invalid.draft_id],
            )
            self.assertGreater(summaries[2].error_count, 0)
            self.assertEqual(summaries[2].sequence_count, 0)
            self.assertEqual(summaries[0].sequence_count, 2)
            self.assertEqual(summaries[0].error_count, 0)

            # Pagination slice
            page_slice = list_drafts(wb_path, limit=1, offset=1)
            self.assertEqual(len(page_slice), 1)
            self.assertEqual(page_slice[0].draft_id, "draft-custom-2")

            # 3. Upsert existing draft updates fields, timestamp, and ordering
            updated_obj = _sample_draft(number="10A", series_name="Fixed Issue", valid=True)
            resaved = save_draft(wb_path, updated_obj, draft_id=saved_invalid.draft_id)
            self.assertEqual(resaved.draft_id, saved_invalid.draft_id)
            self.assertGreaterEqual(resaved.updated_at, saved_invalid.updated_at)

            loaded = get_draft(wb_path, str(saved_invalid.draft_id))
            self.assertEqual(loaded.series_name, "Fixed Issue")
            self.assertEqual(loaded.number, "10A")
            self.assertEqual(len(loaded.sequences), 2)

            after_upsert = list_drafts(wb_path, limit=10, offset=0)
            self.assertEqual(after_upsert[0].draft_id, saved_invalid.draft_id)
            self.assertEqual(after_upsert[0].error_count, 0)
            self.assertEqual(after_upsert[0].sequence_count, 2)

            # 4. Delete and confirm DraftNotFoundError on follow-up get/delete
            self.assertTrue(delete_draft(wb_path, "draft-custom-2"))
            with self.assertRaises(DraftNotFoundError):
                get_draft(wb_path, "draft-custom-2")
            with self.assertRaises(DraftNotFoundError):
                delete_draft(wb_path, "draft-custom-2")

    def test_draft_id_and_path_security_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            wb_path = Path(tmpdir) / "workbench.db"
            draft = _sample_draft()

            for bad_id in ("", "   ", "../escape", "dir/id", r"dir\id", "x" * 129, "a\x00b"):
                with self.subTest(bad_id=bad_id):
                    with self.assertRaises(DraftError) as ctx:
                        save_draft(wb_path, draft, draft_id=bad_id)
                    self.assertEqual(ctx.exception.code, "INVALID_DRAFT_ID")

            with self.assertRaises(DraftError):
                list_drafts(wb_path, offset=-1)


if __name__ == "__main__":
    unittest.main()
