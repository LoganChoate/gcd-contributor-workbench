"""Unit tests for the GCD UTF-8 TSV exporter and importer."""

from __future__ import annotations

import unittest

from backend.exporter import (
    ISSUE_FIELDS,
    SEQUENCE_FIELDS,
    TsvExportError,
    TsvImportError,
    export_issue_tsv_bundle,
    import_tsv_to_draft,
)
from shared.schemas.models import IssueDraft, SequenceDraft, StoryType


def _sample_draft() -> IssueDraft:
    return IssueDraft(
        series_name="Cosmic Rangers",
        number="1",
        no_volume=True,
        indicia_publisher="Starlight Press, Inc.",
        brand="Starlight",
        publication_date="May 1985",
        key_date="1985-05-00",
        indicia_frequency="monthly",
        price="0.75 USD",
        page_count=36.0,
        no_editing=True,
        barcode="75960602450600111",
        no_isbn=True,
        notes="Indexed with UTF-8 accents: José García-López & René Goscinny.",
        sequences=[
            SequenceDraft(
                sequence_number=0,
                story_type=StoryType.COVER,
                feature="Cosmic Rangers",
                page_count=1.0,
                pencils="Samira Chen",
                inks="Samira Chen",
                no_script=True,
            ),
            SequenceDraft(
                sequence_number=1,
                story_type=StoryType.COMIC_STORY,
                title="Arrival at Sector 9",
                title_inferred=True,
                feature="Cosmic Rangers",
                page_count=35.0,
                page_count_uncertain=True,
                script="José García-López",
                pencils="Samira Chen",
                inks="?",
                colors="Mina Patel",
                letters="Jordan Lee",
                editing="Dana Cho",
                genre="science fiction",
                characters="Captain Nova; Commander Vance",
                synopsis="The crew lands on Sector 9.",
            ),
        ],
    )


class ExporterAndImporterTests(unittest.TestCase):
    def test_export_and_import_roundtrip_with_utf8_accents(self) -> None:
        original = _sample_draft()
        bundle = export_issue_tsv_bundle(original)

        self.assertEqual(bundle.encoding, "utf-8")
        self.assertEqual(bundle.issue_tsv_filename, "issue.tsv")
        self.assertEqual(bundle.sequences_tsv_filename, "sequences.tsv")
        self.assertFalse(bundle.issue_tsv_content.startswith("\ufeff"))
        self.assertNotIn("\r", bundle.issue_tsv_content)
        self.assertNotIn("\r", bundle.sequences_tsv_content)
        self.assertTrue(bundle.validation_report.is_valid)

        imported = import_tsv_to_draft(
            bundle.issue_tsv_content,
            bundle.sequences_tsv_content,
        )
        self.assertEqual(imported.number, original.number)
        self.assertTrue(imported.no_volume)
        self.assertEqual(imported.publication_date, original.publication_date)
        self.assertEqual(imported.price, original.price)
        self.assertEqual(imported.page_count, 36.0)
        self.assertTrue(imported.no_editing)
        self.assertTrue(imported.no_isbn)
        self.assertIn("José García-López", imported.notes)

        self.assertEqual(len(imported.sequences), 2)
        seq0 = imported.sequences[0]
        self.assertEqual(seq0.story_type, StoryType.COVER)
        self.assertTrue(seq0.no_script)

        seq1 = imported.sequences[1]
        self.assertEqual(seq1.title, "Arrival at Sector 9")
        self.assertTrue(seq1.title_inferred)
        self.assertEqual(seq1.page_count, 35.0)
        self.assertTrue(seq1.page_count_uncertain)
        self.assertEqual(seq1.script, "José García-López")
        self.assertEqual(seq1.inks, "?")

    def test_export_rejects_raw_tab_or_newline(self) -> None:
        draft = _sample_draft()
        draft.notes = "bad\ttab"
        with self.assertRaises(TsvExportError) as ctx:
            export_issue_tsv_bundle(draft)
        self.assertEqual(ctx.exception.code, "TSV_UNSAFE_CHARACTER")

        draft2 = _sample_draft()
        draft2.sequences[0].feature = "bad\nnewline"
        with self.assertRaises(TsvExportError):
            export_issue_tsv_bundle(draft2)

    def test_import_rejects_bom_crlf_and_control_chars(self) -> None:
        bundle = export_issue_tsv_bundle(_sample_draft())

        with self.assertRaises(TsvImportError) as bom_ctx:
            import_tsv_to_draft("\ufeff" + bundle.issue_tsv_content)
        self.assertEqual(bom_ctx.exception.code, "BOM_NOT_ALLOWED")

        with self.assertRaises(TsvImportError) as crlf_ctx:
            import_tsv_to_draft(bundle.issue_tsv_content.replace("\n", "\r\n"))
        self.assertEqual(crlf_ctx.exception.code, "INVALID_LINE_ENDING")

        with self.assertRaises(TsvImportError) as ctrl_ctx:
            import_tsv_to_draft(bundle.issue_tsv_content.replace("May 1985", "May\x001985"))
        self.assertEqual(ctrl_ctx.exception.code, "CONTROL_CHAR_CORRUPTION")

    def test_import_rejects_malformed_rows_and_headers(self) -> None:
        bad_header = "\t".join(["wrong"] * len(ISSUE_FIELDS)) + "\n" + "\t".join(["x"] * len(ISSUE_FIELDS)) + "\n"
        with self.assertRaises(TsvImportError) as hdr_ctx:
            import_tsv_to_draft(bad_header)
        self.assertEqual(hdr_ctx.exception.code, "INVALID_HEADER")

        short_row = "\t".join(ISSUE_FIELDS) + "\n1\t2\n"
        with self.assertRaises(TsvImportError) as row_ctx:
            import_tsv_to_draft(short_row)
        self.assertEqual(row_ctx.exception.code, "MALFORMED_ROW")

        bundle = export_issue_tsv_bundle(_sample_draft())
        bad_seq_row = "\t".join(SEQUENCE_FIELDS) + "\n0\tinvalid_type" + "\t" * (len(SEQUENCE_FIELDS) - 2) + "\n"
        with self.assertRaises(TsvImportError) as type_ctx:
            import_tsv_to_draft(bundle.issue_tsv_content, bad_seq_row)
        self.assertEqual(type_ctx.exception.code, "INVALID_STORY_TYPE")

    def test_import_rejects_oversized_payload(self) -> None:
        oversized = "\t".join(ISSUE_FIELDS) + "\n" + ("a" * (5 * 1024 * 1024 + 100)) + "\n"
        with self.assertRaises(TsvImportError) as ctx:
            import_tsv_to_draft(oversized)
        self.assertEqual(ctx.exception.code, "PAYLOAD_TOO_LARGE")

    def test_import_issue_only_without_sequences(self) -> None:
        bundle = export_issue_tsv_bundle(_sample_draft())
        imported = import_tsv_to_draft(bundle.issue_tsv_content, None)
        self.assertEqual(imported.number, "1")
        self.assertEqual(imported.sequences, [])


if __name__ == "__main__":
    unittest.main()
