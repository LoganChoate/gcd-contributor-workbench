"""Unit tests for the upstream-aligned GCD UTF-8 TSV exporter and importer."""

from __future__ import annotations

import json
import unittest

import yaml

from backend.exporter import (
    ISSUE_FIELDS,
    SEQUENCE_FIELDS,
    TsvExportError,
    TsvImportError,
    export_issue_structured_bundle,
    export_issue_tsv_bundle,
    import_structured_to_draft,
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
        on_sale_date="1985-02-12",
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
                reprint_notes="from Cosmic Preview #1",
                synopsis="The crew lands on Sector 9.",
                notes="Main feature.",
            ),
        ],
    )


class ExporterAndImporterTests(unittest.TestCase):
    def test_upstream_column_order_headerless_and_roundtrip(self) -> None:
        original = _sample_draft()
        bundle = export_issue_tsv_bundle(original)

        self.assertEqual(bundle.encoding, "utf-8")
        self.assertEqual(bundle.issue_tsv_filename, "issue.tsv")
        self.assertEqual(bundle.sequences_tsv_filename, "sequences.tsv")
        self.assertFalse(bundle.issue_tsv_content.startswith("\ufeff"))
        self.assertNotIn("\r", bundle.issue_tsv_content)
        self.assertNotIn("\r", bundle.sequences_tsv_content)
        self.assertTrue(bundle.validation_report.is_valid)

        # Verify headerless upstream layout: line 1 = issue (14 cols), lines 2-3 = sequences (16 cols)
        issue_lines = bundle.issue_tsv_content.rstrip("\n").split("\n")
        self.assertEqual(len(issue_lines), 3)
        issue_cols = issue_lines[0].split("\t")
        self.assertEqual(len(issue_cols), len(ISSUE_FIELDS))
        self.assertEqual(issue_cols[0], "1")  # number
        self.assertEqual(issue_cols[1], "")  # empty volume == no_volume in upstream _parse_volume
        self.assertEqual(issue_cols[10], "none")  # isbn
        self.assertIn("José García-López", issue_cols[11])  # notes
        self.assertEqual(issue_cols[12], "75960602450600111")  # barcode
        self.assertEqual(issue_cols[13], "1985-02-12")  # on_sale_date

        seq_lines = bundle.sequences_tsv_content.rstrip("\n").split("\n")
        self.assertEqual(len(seq_lines), 2)
        seq1_cols = seq_lines[1].split("\t")
        self.assertEqual(len(seq1_cols), len(SEQUENCE_FIELDS))
        self.assertEqual(seq1_cols[0], "[Arrival at Sector 9]")  # title first (no sequence_number)
        self.assertEqual(seq1_cols[1], "comic story")  # type
        self.assertEqual(seq1_cols[13], "from Cosmic Preview #1")  # reprint_notes before synopsis
        self.assertEqual(seq1_cols[14], "The crew lands on Sector 9.")  # synopsis

        # Combined issue.tsv round-trip (single file, like comics.org Import Issue)
        imported_combined = import_tsv_to_draft(bundle.issue_tsv_content)
        self.assertEqual(imported_combined.number, original.number)
        self.assertTrue(imported_combined.no_volume)
        self.assertEqual(imported_combined.barcode, original.barcode)
        self.assertTrue(imported_combined.no_isbn)
        self.assertEqual(imported_combined.on_sale_date, "1985-02-12")
        self.assertEqual(len(imported_combined.sequences), 2)
        self.assertEqual(imported_combined.sequences[1].reprint_notes, "from Cosmic Preview #1")
        self.assertEqual(imported_combined.sequences[1].synopsis, "The crew lands on Sector 9.")

        # Separate issue.tsv + sequences.tsv round-trip
        imported = import_tsv_to_draft(
            bundle.issue_tsv_content,
            bundle.sequences_tsv_content,
        )
        self.assertEqual(imported.page_count, 36.0)
        self.assertTrue(imported.no_editing)
        self.assertTrue(imported.sequences[0].no_script)
        self.assertTrue(imported.sequences[1].title_inferred)
        self.assertTrue(imported.sequences[1].page_count_uncertain)

    def test_import_accepts_comics_org_crlf_and_extended_19_18_columns(self) -> None:
        # Upstream export_issue_to_file emits CRLF, 19 issue cols, 18 sequence cols, and "None"
        upstream_issue_row = "\t".join(
            [
                "385", "", "Marvel Comics", "Marvel", "February 1994", "1994-02-00",
                "monthly", "1.25 USD", "36", "Ralph Macchio", "None", "Issue note",
                "07148602462002", "1993-12-21", "", "", "", "from FF #1", "marvel",
            ]
        )
        upstream_seq_row = "\t".join(
            [
                "[Cover Title]", "cover", "Fantastic Four", "1", "None", "Paul Ryan",
                "Danny Bulanadi", "?", "None", "None", "superhero", "Mr. Fantastic",
                "", "", "", "Cover note", "ff", "First line here",
            ]
        )
        crlf_payload = f"{upstream_issue_row}\r\n{upstream_seq_row}\r\n"
        imported = import_tsv_to_draft(crlf_payload)
        self.assertEqual(imported.number, "385")
        self.assertTrue(imported.no_volume)
        self.assertTrue(imported.no_isbn)
        self.assertEqual(imported.barcode, "07148602462002")
        self.assertEqual(len(imported.sequences), 1)
        self.assertEqual(imported.sequences[0].story_type, StoryType.COVER)
        self.assertTrue(imported.sequences[0].title_inferred)
        self.assertEqual(imported.sequences[0].title, "Cover Title")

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

    def test_import_rejects_bom_stray_cr_and_control_chars(self) -> None:
        bundle = export_issue_tsv_bundle(_sample_draft())

        with self.assertRaises(TsvImportError) as bom_ctx:
            import_tsv_to_draft("\ufeff" + bundle.issue_tsv_content)
        self.assertEqual(bom_ctx.exception.code, "BOM_NOT_ALLOWED")

        with self.assertRaises(TsvImportError) as cr_ctx:
            import_tsv_to_draft(bundle.issue_tsv_content.replace("\n", "\r"))
        self.assertEqual(cr_ctx.exception.code, "INVALID_LINE_ENDING")

        with self.assertRaises(TsvImportError) as ctrl_ctx:
            import_tsv_to_draft(bundle.issue_tsv_content.replace("May 1985", "May\x001985"))
        self.assertEqual(ctrl_ctx.exception.code, "CONTROL_CHAR_CORRUPTION")

    def test_import_rejects_malformed_rows_and_invalid_story_type(self) -> None:
        short_row = "1\t2\n"
        with self.assertRaises(TsvImportError) as row_ctx:
            import_tsv_to_draft(short_row)
        self.assertEqual(row_ctx.exception.code, "MALFORMED_ROW")

        bundle = export_issue_tsv_bundle(_sample_draft())
        bad_seq_row = "Some Title\tinvalid_type" + "\t" * (len(SEQUENCE_FIELDS) - 2) + "\n"
        with self.assertRaises(TsvImportError) as type_ctx:
            import_tsv_to_draft(bundle.issue_tsv_content, bad_seq_row)
        self.assertEqual(type_ctx.exception.code, "INVALID_STORY_TYPE")

    def test_import_rejects_oversized_payload(self) -> None:
        oversized = "1" + "\t" * 13 + ("a" * (5 * 1024 * 1024 + 100)) + "\n"
        with self.assertRaises(TsvImportError) as ctx:
            import_tsv_to_draft(oversized)
        self.assertEqual(ctx.exception.code, "PAYLOAD_TOO_LARGE")

    def test_import_issue_only_without_sequences(self) -> None:
        draft = _sample_draft()
        draft.sequences = []
        bundle = export_issue_tsv_bundle(draft)
        imported = import_tsv_to_draft(bundle.issue_tsv_content, None)
        self.assertEqual(imported.number, "1")
        self.assertEqual(imported.sequences, [])


class StructuredExporterAndImporterTests(unittest.TestCase):
    def test_json_export_and_import_roundtrip_multiline_and_utf8(self) -> None:
        original = _sample_draft()
        original.notes = "Line 1: Indicia note\nLine 2: José García-López"
        original.sequences[1].synopsis = "Act 1: Arrival.\nAct 2: Departure."

        bundle = export_issue_structured_bundle(original, fmt="json")
        self.assertEqual(bundle.format, "json")
        self.assertEqual(bundle.issue_filename, "issue.json")
        self.assertEqual(bundle.sequences_filename, "sequences.json")
        self.assertEqual(bundle.encoding, "utf-8")
        # Multi-line notes/synopsis trigger GCD-TSV-002 in validation_report, while JSON preserves them natively
        self.assertIn("GCD-TSV-002", {i.rule_id for i in bundle.validation_report.issues})

        parsed_issue = json.loads(bundle.issue_content)
        self.assertEqual(parsed_issue["volume"], "")
        self.assertEqual(parsed_issue["brand_emblem"], "Starlight")
        self.assertIsInstance(parsed_issue["page_count"], str)
        self.assertEqual(parsed_issue["page_count"], "36")
        self.assertEqual(parsed_issue["editing"], "none")
        self.assertEqual(parsed_issue["isbn"], "none")
        self.assertEqual(parsed_issue["notes"], original.notes)
        self.assertEqual(len(parsed_issue["story_set"]), 2)
        self.assertEqual(parsed_issue["story_set"][1]["title"], "[Arrival at Sector 9]")
        self.assertIsInstance(parsed_issue["story_set"][1]["page_count"], str)
        self.assertEqual(parsed_issue["story_set"][1]["page_count"], "35?")
        self.assertEqual(parsed_issue["story_set"][1]["synopsis"], original.sequences[1].synopsis)

        parsed_seq_only = json.loads(bundle.sequences_content)
        self.assertEqual(list(parsed_seq_only.keys()), ["story_set"])
        self.assertEqual(len(parsed_seq_only["story_set"]), 2)

        imported = import_structured_to_draft(bundle.issue_content, fmt="json")
        self.assertEqual(imported.number, original.number)
        self.assertEqual(imported.brand, "Starlight")
        self.assertEqual(imported.page_count, 36.0)
        self.assertTrue(imported.no_editing)
        self.assertTrue(imported.no_isbn)
        self.assertEqual(imported.notes, original.notes)
        self.assertEqual(len(imported.sequences), 2)
        self.assertTrue(imported.sequences[0].no_script)
        self.assertTrue(imported.sequences[1].title_inferred)
        self.assertEqual(imported.sequences[1].title, "Arrival at Sector 9")
        self.assertTrue(imported.sequences[1].page_count_uncertain)
        self.assertEqual(imported.sequences[1].synopsis, original.sequences[1].synopsis)

    def test_yaml_export_and_import_roundtrip(self) -> None:
        original = _sample_draft()
        original.notes = "First line\nSecond line"
        bundle = export_issue_structured_bundle(original, fmt="yaml")
        self.assertEqual(bundle.format, "yaml")
        self.assertEqual(bundle.issue_filename, "issue.yaml")
        self.assertEqual(bundle.sequences_filename, "sequences.yaml")

        loaded = yaml.safe_load(bundle.issue_content)
        self.assertIsInstance(loaded["page_count"], str)
        self.assertEqual(loaded["page_count"], "36")
        self.assertEqual(loaded["brand_emblem"], "Starlight")

        imported = import_structured_to_draft(bundle.issue_content, fmt="yaml")
        self.assertEqual(imported.number, "1")
        self.assertEqual(imported.brand, "Starlight")
        self.assertEqual(imported.notes, "First line\nSecond line")
        self.assertEqual(len(imported.sequences), 2)
        self.assertEqual(imported.sequences[1].script, "José García-López")

    def test_import_sequences_only_and_null_values(self) -> None:
        payload = json.dumps(
            {
                "story_set": [
                    {
                        "type": "comic story",
                        "title": None,
                        "feature": "Cosmic Rangers",
                        "page_count": 22,
                        "script": "Alex Rivera",
                        "pencils": None,
                        "inks": "none",
                    }
                ]
            }
        )
        imported = import_structured_to_draft(payload, fmt="json")
        self.assertEqual(imported.number, "")
        self.assertEqual(len(imported.sequences), 1)
        seq = imported.sequences[0]
        self.assertEqual(seq.sequence_number, 0)
        self.assertEqual(seq.title, "")
        self.assertEqual(seq.page_count, 22.0)
        self.assertEqual(seq.pencils, "")
        self.assertTrue(seq.no_inks)

    def test_structured_security_and_error_guards(self) -> None:
        with self.assertRaises(TsvExportError) as fmt_err:
            export_issue_structured_bundle(_sample_draft(), fmt="xml")  # type: ignore[arg-type]
        self.assertEqual(fmt_err.exception.code, "UNSUPPORTED_EXPORT_FORMAT")

        with self.assertRaises(TsvImportError) as bom_err:
            import_structured_to_draft(b"\xef\xbb\xbf{}", fmt="json")
        self.assertEqual(bom_err.exception.code, "BOM_NOT_ALLOWED")

        with self.assertRaises(TsvImportError) as utf8_err:
            import_structured_to_draft(b"\xff\xfe{}", fmt="json")
        self.assertEqual(utf8_err.exception.code, "INVALID_UTF8")

        with self.assertRaises(TsvImportError) as size_err:
            import_structured_to_draft("{" + (" " * (5 * 1024 * 1024 + 10)) + "}", fmt="json")
        self.assertEqual(size_err.exception.code, "PAYLOAD_TOO_LARGE")

        with self.assertRaises(TsvImportError) as unsafe_yaml:
            import_structured_to_draft("!!python/object/apply:os.system ['echo pwned']", fmt="yaml")
        self.assertEqual(unsafe_yaml.exception.code, "INVALID_STRUCTURED_PAYLOAD")

        with self.assertRaises(TsvImportError) as bad_json:
            import_structured_to_draft("{not valid json", fmt="json")
        self.assertEqual(bad_json.exception.code, "INVALID_STRUCTURED_PAYLOAD")

    def test_17_col_tsv_roundtrip_with_rating_and_indicia_printer_and_pinup_mapping(self) -> None:
        draft = _sample_draft()
        draft.rating = "RATED T / TEEN"
        draft.indicia_printer_not_printed = True
        draft.variant_name = "Cover A"
        draft.sequences.append(
            SequenceDraft(
                sequence_number=2,
                story_type=StoryType.PINUP,
                feature="Cosmic Rangers",
                page_count=1.0,
                pencils="Samira Chen",
            )
        )

        bundle = export_issue_tsv_bundle(draft)
        lines = bundle.issue_tsv_content.rstrip("\n").split("\n")
        issue_cols = lines[0].split("\t")
        self.assertEqual(len(issue_cols), 17)
        self.assertEqual(issue_cols[14], "")
        self.assertEqual(issue_cols[15], "none")
        self.assertEqual(issue_cols[16], "RATED T / TEEN")

        # Canonical story type mapping: pinup -> illustration
        pinup_cols = lines[3].split("\t")
        self.assertEqual(pinup_cols[1], "illustration")

        imported = import_tsv_to_draft(bundle.issue_tsv_content)
        self.assertEqual(imported.rating, "RATED T / TEEN")
        self.assertFalse(imported.no_rating)
        self.assertTrue(imported.indicia_printer_not_printed)
        self.assertEqual(imported.sequences[2].story_type, StoryType.ILLUSTRATION)

        # no_rating=True exports "none" in col 16
        draft_no_rating = _sample_draft()
        draft_no_rating.no_rating = True
        bundle_no_rating = export_issue_tsv_bundle(draft_no_rating)
        cols_no_rating = bundle_no_rating.issue_tsv_content.rstrip("\n").split("\n")[0].split("\t")
        self.assertEqual(len(cols_no_rating), 17)
        self.assertEqual(cols_no_rating[15], "")
        self.assertEqual(cols_no_rating[16], "none")
        imported_no_rating = import_tsv_to_draft(bundle_no_rating.issue_tsv_content)
        self.assertTrue(imported_no_rating.no_rating)
        self.assertEqual(imported_no_rating.rating, "")

    def test_structured_json_yaml_rating_indicia_printer_and_no_variant_name(self) -> None:
        draft = _sample_draft()
        draft.rating = "RATED T+"
        draft.indicia_printer_not_printed = True
        draft.variant_name = "Cover A"

        for fmt in ("json", "yaml"):
            bundle = export_issue_structured_bundle(draft, fmt=fmt)  # type: ignore[arg-type]
            parsed = json.loads(bundle.issue_content) if fmt == "json" else yaml.safe_load(bundle.issue_content)
            self.assertEqual(parsed["rating"], "RATED T+")
            self.assertEqual(parsed["indicia_printer"], "none")
            self.assertNotIn("variant_name", parsed)

            imported = import_structured_to_draft(bundle.issue_content, fmt=fmt)  # type: ignore[arg-type]
            self.assertEqual(imported.rating, "RATED T+")
            self.assertFalse(imported.no_rating)
            self.assertTrue(imported.indicia_printer_not_printed)


if __name__ == "__main__":
    unittest.main()
