"""Golden GCD Compliance Regression Suite.

Locks down real-world comics.org import & Approver rules learned from live
Seven to Eternity #14 approval across TSV, JSON, YAML, Validator, and Harvester drafts.
"""

from __future__ import annotations

import json
import unittest

import yaml

from backend.exporter import (
    export_issue_structured_bundle,
    export_issue_tsv_bundle,
    import_structured_to_draft,
    import_tsv_to_draft,
)
from backend.harvesters import harvested_record_to_issue_draft
from backend.validator import validate_issue_draft
from shared.schemas.models import (
    HarvestedComicRecord,
    IssueDraft,
    SequenceDraft,
    StoryType,
    ValidationSeverity,
)


def _seven_to_eternity_golden_draft() -> IssueDraft:
    return IssueDraft(
        gcd_issue_id=2170806,
        gcd_series_id=106740,
        series_name="Seven to Eternity",
        publisher_name="Image",
        number="14",
        no_volume=True,
        indicia_publisher="Image Comics, Inc.",
        brand="Giant Generator; Image",
        publication_date="October 2020",
        key_date="2020-10-00",
        indicia_frequency="monthly",
        price="3.99 USD",
        page_count=36.0,
        editing="Will Dennis; Erika Schnatz (production design)",
        no_isbn=True,
        barcode="70985302225101411",
        on_sale_date="2020-10-21",
        rating="RATED T+ / TEEN PLUS",
        indicia_printer_not_printed=True,
        notes="Cover A.",
        sequences=[
            SequenceDraft(
                sequence_number=0,
                story_type=StoryType.COVER,
                feature="Seven to Eternity",
                page_count=1.0,
                pencils="Jerome Opeña",
                inks="Jerome Opeña",
                colors="Matt Hollingsworth",
                no_script=True,
                no_letters=True,
                no_editing=True,
            ),
            SequenceDraft(
                sequence_number=1,
                story_type=StoryType.CREDITS_TITLE_PAGE,
                title="Credits",
                feature="",
                page_count=1.0,
                no_script=True,
                no_pencils=True,
                no_inks=True,
                no_colors=True,
                letters="typeset",
                no_editing=True,
            ),
            SequenceDraft(
                sequence_number=2,
                story_type=StoryType.COMIC_STORY,
                title="The Mud King, Part One",
                feature="Seven to Eternity",
                page_count=28.0,
                script="Rick Remender",
                pencils="Jerome Opeña",
                inks="Jerome Opeña",
                colors="Matt Hollingsworth",
                letters="Rus Wooton",
                no_editing=True,
                genre="fantasy",
                characters="Adam Osidis; The Mud King",
            ),
            SequenceDraft(
                sequence_number=3,
                story_type=StoryType.LETTERS_PAGE,
                title="Letters",
                feature="",
                page_count=2.0,
                no_script=True,
                no_pencils=True,
                no_inks=True,
                no_colors=True,
                letters="typeset",
                no_editing=True,
            ),
            SequenceDraft(
                sequence_number=4,
                story_type=StoryType.PINUP,
                title="Variant Cover Gallery",
                feature="Seven to Eternity",
                page_count=1.0,
                pencils="Jerome Opeña",
                inks="Jerome Opeña",
                colors="Matt Hollingsworth",
                no_script=True,
                no_letters=True,
                no_editing=True,
            ),
            SequenceDraft(
                sequence_number=5,
                story_type=StoryType.PROMO,
                title="Image Comics House Ad",
                feature="",
                page_count=2.0,
                no_script=True,
                no_pencils=True,
                no_inks=True,
                no_colors=True,
                letters="typeset",
                no_editing=True,
            ),
            SequenceDraft(
                sequence_number=6,
                story_type=StoryType.BLANK_PAGES,
                feature="",
                page_count=1.0,
                no_script=True,
                no_pencils=True,
                no_inks=True,
                no_colors=True,
                no_letters=True,
                no_editing=True,
            ),
        ],
    )


class GcdGoldenComplianceTests(unittest.TestCase):
    def test_exact_17_col_issue_and_16_col_sequences_tsv_byte_layout(self) -> None:
        draft = _seven_to_eternity_golden_draft()
        bundle = export_issue_tsv_bundle(draft)

        self.assertEqual(bundle.encoding, "utf-8")
        self.assertTrue(bundle.validation_report.is_valid)
        self.assertEqual(bundle.validation_report.error_count, 0)
        self.assertFalse(bundle.issue_tsv_content.startswith("\ufeff"))
        self.assertFalse(bundle.sequences_tsv_content.startswith("\ufeff"))
        self.assertNotIn("\r", bundle.issue_tsv_content)
        self.assertNotIn("\r", bundle.sequences_tsv_content)

        expected_issue_row = "\t".join(
            [
                "14",
                "",
                "Image Comics, Inc.",
                "Giant Generator; Image",
                "October 2020",
                "2020-10-00",
                "monthly",
                "3.99 USD",
                "36",
                "Will Dennis; Erika Schnatz (production design)",
                "none",
                "Cover A.",
                "70985302225101411",
                "2020-10-21",
                "",
                "none",
                "RATED T+ / TEEN PLUS",
            ]
        )

        expected_seq_rows = [
            "\t".join(
                [
                    "",
                    "cover",
                    "Seven to Eternity",
                    "1",
                    "none",
                    "Jerome Opeña",
                    "Jerome Opeña",
                    "Matt Hollingsworth",
                    "none",
                    "none",
                    "",
                    "",
                    "",
                    "",
                    "",
                    "",
                ]
            ),
            "\t".join(
                [
                    "Credits",
                    "credits, title page",
                    "",
                    "1",
                    "none",
                    "none",
                    "none",
                    "none",
                    "typeset",
                    "none",
                    "",
                    "",
                    "",
                    "",
                    "",
                    "",
                ]
            ),
            "\t".join(
                [
                    "The Mud King, Part One",
                    "comic story",
                    "Seven to Eternity",
                    "28",
                    "Rick Remender",
                    "Jerome Opeña",
                    "Jerome Opeña",
                    "Matt Hollingsworth",
                    "Rus Wooton",
                    "none",
                    "fantasy",
                    "Adam Osidis; The Mud King",
                    "",
                    "",
                    "",
                    "",
                ]
            ),
            "\t".join(
                [
                    "Letters",
                    "letters page",
                    "",
                    "2",
                    "none",
                    "none",
                    "none",
                    "none",
                    "typeset",
                    "none",
                    "",
                    "",
                    "",
                    "",
                    "",
                    "",
                ]
            ),
            "\t".join(
                [
                    "Variant Cover Gallery",
                    "illustration",
                    "Seven to Eternity",
                    "1",
                    "none",
                    "Jerome Opeña",
                    "Jerome Opeña",
                    "Matt Hollingsworth",
                    "none",
                    "none",
                    "",
                    "",
                    "",
                    "",
                    "",
                    "",
                ]
            ),
            "\t".join(
                [
                    "Image Comics House Ad",
                    "promo (ad from the publisher)",
                    "",
                    "2",
                    "none",
                    "none",
                    "none",
                    "none",
                    "typeset",
                    "none",
                    "",
                    "",
                    "",
                    "",
                    "",
                    "",
                ]
            ),
            "\t".join(
                [
                    "",
                    "blank page(s)",
                    "",
                    "1",
                    "none",
                    "none",
                    "none",
                    "none",
                    "none",
                    "none",
                    "",
                    "",
                    "",
                    "",
                    "",
                    "",
                ]
            ),
        ]

        expected_sequences_tsv = "\n".join(expected_seq_rows) + "\n"
        expected_issue_tsv = expected_issue_row + "\n" + expected_sequences_tsv

        self.assertEqual(bundle.issue_tsv_content.encode("utf-8"), expected_issue_tsv.encode("utf-8"))
        self.assertEqual(
            bundle.sequences_tsv_content.encode("utf-8"),
            expected_sequences_tsv.encode("utf-8"),
        )

    def test_roundtrip_across_tsv_json_and_yaml_with_multi_brand(self) -> None:
        original = _seven_to_eternity_golden_draft()

        # TSV round-trip
        tsv_bundle = export_issue_tsv_bundle(original)
        from_tsv = import_tsv_to_draft(tsv_bundle.issue_tsv_content)
        self.assertEqual(from_tsv.number, "14")
        self.assertTrue(from_tsv.no_volume)
        self.assertTrue(from_tsv.no_isbn)
        self.assertEqual(from_tsv.brand, "Giant Generator; Image")
        self.assertEqual(from_tsv.editing, "Will Dennis; Erika Schnatz (production design)")
        self.assertEqual(from_tsv.rating, "RATED T+ / TEEN PLUS")
        self.assertTrue(from_tsv.indicia_printer_not_printed)
        self.assertEqual(len(from_tsv.sequences), 7)
        self.assertEqual(from_tsv.sequences[2].pencils, "Jerome Opeña")

        # JSON & YAML round-trips
        for fmt in ("json", "yaml"):
            sb = export_issue_structured_bundle(original, fmt=fmt)  # type: ignore[arg-type]
            parsed = json.loads(sb.issue_content) if fmt == "json" else yaml.safe_load(sb.issue_content)
            self.assertEqual(parsed["brand_emblem"], "Giant Generator; Image")
            self.assertEqual(parsed["rating"], "RATED T+ / TEEN PLUS")
            self.assertEqual(parsed["indicia_printer"], "none")
            self.assertIsInstance(parsed["page_count"], str)

            from_struct = import_structured_to_draft(sb.issue_content, fmt=fmt)  # type: ignore[arg-type]
            self.assertEqual(from_struct.brand, "Giant Generator; Image")
            self.assertEqual(from_struct.rating, "RATED T+ / TEEN PLUS")
            self.assertTrue(from_struct.indicia_printer_not_printed)
            self.assertEqual(len(from_struct.sequences), 7)
            self.assertEqual(from_struct.sequences[2].pencils, "Jerome Opeña")

    def test_canonical_story_type_mapping_across_tsv_json_yaml(self) -> None:
        draft = IssueDraft(
            series_name="Anthology",
            number="1",
            publication_date="2025",
            price="none",
            page_count=3.0,
            sequences=[
                SequenceDraft(sequence_number=0, story_type=StoryType.PINUP, feature="A", page_count=1.0),
                SequenceDraft(sequence_number=1, story_type=StoryType.COVER_REPRINT, feature="B", page_count=1.0),
                SequenceDraft(sequence_number=2, story_type=StoryType.OTHER, feature="C", page_count=1.0),
            ],
        )

        tsv_bundle = export_issue_tsv_bundle(draft)
        seq_types_tsv = [row.split("\t")[1] for row in tsv_bundle.sequences_tsv_content.rstrip("\n").split("\n")]
        self.assertEqual(seq_types_tsv, ["illustration", "cover reprint (on interior page)", "filler"])

        for fmt in ("json", "yaml"):
            sb = export_issue_structured_bundle(draft, fmt=fmt)  # type: ignore[arg-type]
            parsed = json.loads(sb.sequences_content) if fmt == "json" else yaml.safe_load(sb.sequences_content)
            seq_types = [item["type"] for item in parsed["story_set"]]
            self.assertEqual(seq_types, ["illustration", "cover reprint (on interior page)", "filler"])

    def test_learned_validator_rules_golden_regression(self) -> None:
        # 1. GCD-SEQ-008: forbids feature on credits, title page and blank page(s)
        for st in (StoryType.CREDITS_TITLE_PAGE, StoryType.BLANK_PAGES):
            d = _seven_to_eternity_golden_draft()
            idx = 1 if st == StoryType.CREDITS_TITLE_PAGE else 6
            d.sequences[idx].feature = "Seven to Eternity"
            rep = validate_issue_draft(d)
            self.assertFalse(rep.is_valid)
            self.assertIn("GCD-SEQ-008", {i.rule_id for i in rep.issues})

        # 2. GCD-EDIT-002: whole-issue design credit in issue.notes flagged
        d_edit2 = _seven_to_eternity_golden_draft()
        d_edit2.notes = "Production design by Erika Schnatz."
        rep_edit2 = validate_issue_draft(d_edit2)
        self.assertIn("GCD-EDIT-002", {i.rule_id for i in rep_edit2.issues})

        # 3. GCD-EDIT-003: duplicate issue.editing on sequence flagged unless distinct
        d_edit3 = _seven_to_eternity_golden_draft()
        d_edit3.sequences[2].no_editing = False
        d_edit3.sequences[2].editing = "Will Dennis (assistant editor)"
        rep_edit3 = validate_issue_draft(d_edit3)
        self.assertIn("GCD-EDIT-003", {i.rule_id for i in rep_edit3.issues})

        d_edit3.sequences[2].editing = "Distinct Guest Editor"
        rep_edit3_ok = validate_issue_draft(d_edit3)
        self.assertNotIn("GCD-EDIT-003", {i.rule_id for i in rep_edit3_ok.issues})

        # 4. Page count reconciliation warning
        d_page = _seven_to_eternity_golden_draft()
        d_page.page_count = 40.0
        rep_page = validate_issue_draft(d_page)
        page_issues = [i for i in rep_page.issues if i.rule_id == "GCD-PAGE-001"]
        self.assertEqual(len(page_issues), 1)
        self.assertEqual(page_issues[0].severity, ValidationSeverity.WARNING)

        # 5. Raw tab/newline TSV hygiene
        d_tsv = _seven_to_eternity_golden_draft()
        d_tsv.notes = "Bad\tTab"
        d_tsv.sequences[2].title = "Bad\nNewline"
        rep_tsv = validate_issue_draft(d_tsv)
        self.assertFalse(rep_tsv.is_valid)
        tsv_rules = {i.rule_id for i in rep_tsv.issues}
        self.assertIn("GCD-TSV-001", tsv_rules)
        self.assertIn("GCD-TSV-002", tsv_rules)

    def test_harvested_original_language_draft_fidelity(self) -> None:
        jp_record = HarvestedComicRecord(
            source="ndl_japan",
            source_record_id="ndl-1",
            source_url="https://ndlsearch.ndl.go.jp/books/R100000002-I000001",
            country_code="jp",
            language_code="ja",
            title="進撃の巨人 1",
            title_romaji="Shingeki no Kyojin 1",
            title_english="Attack on Titan Vol. 1",
            series_title="進撃の巨人",
            volume_or_number="1",
            publisher="講談社",
            publication_date="2010-03",
        )
        jp_draft = harvested_record_to_issue_draft(jp_record)
        self.assertEqual(jp_draft.series_name, "進撃の巨人")
        self.assertNotIn("Attack on Titan", jp_draft.series_name)
        self.assertNotIn("Shingeki", jp_draft.series_name)

        fr_record = HarvestedComicRecord(
            source="bnf_france",
            source_record_id="bnf-1",
            source_url="https://catalogue.bnf.fr/ark:/12148/cb1",
            country_code="fr",
            language_code="fr",
            title="L'Incal noir",
            title_english="The Black Incal",
            series_title="L'Incal",
            volume_or_number="1",
            publisher="Les Humanoïdes Associés",
            publication_date="1981",
        )
        fr_draft = harvested_record_to_issue_draft(fr_record)
        self.assertEqual(fr_draft.series_name, "L'Incal")
        self.assertNotIn("Black Incal", fr_draft.series_name)
        fr_tsv = export_issue_tsv_bundle(fr_draft)
        self.assertNotIn("Black Incal", fr_tsv.issue_tsv_content)


if __name__ == "__main__":
    unittest.main()
