"""Unit tests for the GCD style-guide validator and Rule Coach."""

from __future__ import annotations

import unittest

from backend.validator import ValidationEngineError, validate_issue_draft
from shared.schemas.models import (
    CreditEntry,
    CreditRole,
    IssueDraft,
    SequenceDraft,
    StoryType,
    ValidationSeverity,
)


def _valid_draft() -> IssueDraft:
    return IssueDraft(
        gcd_series_id=1000,
        series_name="Cosmic Rangers",
        publisher_name="Starlight Comics",
        number="1",
        publication_date="May 1985",
        key_date="1985-05-00",
        price="0.75 USD",
        page_count=36.0,
        barcode="75960602450600111",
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
                feature="Cosmic Rangers",
                page_count=35.0,
                script="Alex Rivera",
                pencils="Samira Chen",
                inks="Samira Chen",
                colors="Mina Patel",
                letters="Jordan Lee",
                editing="Dana Cho",
                genre="science fiction",
                characters="Captain Nova; Commander Vance",
            ),
        ],
    )


class ValidatorTests(unittest.TestCase):
    def test_valid_draft_passes_with_zero_errors(self) -> None:
        report = validate_issue_draft(_valid_draft())
        self.assertTrue(report.is_valid)
        self.assertEqual(report.error_count, 0)
        self.assertEqual(report.warning_count, 0)
        self.assertEqual(report.issues, [])

    def test_invalid_draft_type_raises_validation_engine_error(self) -> None:
        with self.assertRaises(ValidationEngineError) as ctx:
            validate_issue_draft({"number": "1"})  # type: ignore[arg-type]
        self.assertEqual(ctx.exception.code, "INVALID_DRAFT_TYPE")
        self.assertIn("code", ctx.exception.to_dict())

    def test_missing_required_issue_metadata_rules(self) -> None:
        draft = _valid_draft()
        draft.number = ""
        draft.series_name = ""
        draft.gcd_series_id = None
        draft.publication_date = ""
        draft.price = ""
        draft.page_count = None

        report = validate_issue_draft(draft)
        self.assertFalse(report.is_valid)
        rule_ids = {issue.rule_id for issue in report.issues}
        self.assertTrue(
            {
                "GCD-ISSUE-001",
                "GCD-ISSUE-002",
                "GCD-ISSUE-003",
                "GCD-ISSUE-004",
                "GCD-ISSUE-006",
            }.issubset(rule_ids)
        )
        for issue in report.issues:
            self.assertTrue(issue.coach_tip)
            self.assertTrue(issue.doc_reference)

    def test_price_formats_valid_and_invalid(self) -> None:
        for valid_price in ("0.75 USD", "none", "1.50 USD; 2.00 CAD"):
            draft = _valid_draft()
            draft.price = valid_price
            report = validate_issue_draft(draft)
            self.assertNotIn("GCD-ISSUE-005", {i.rule_id for i in report.issues})

        for invalid_price in ("$0.75", "75 cents", "0.75", "FREE"):
            draft = _valid_draft()
            draft.price = invalid_price
            report = validate_issue_draft(draft)
            self.assertIn("GCD-ISSUE-005", {i.rule_id for i in report.issues})
            self.assertFalse(report.is_valid)

    def test_barcode_and_isbn_validation(self) -> None:
        draft = _valid_draft()
        draft.barcode = "12345"
        draft.isbn = "invalid-isbn"
        draft.key_date = "May 1985"
        report = validate_issue_draft(draft)
        rule_ids = {i.rule_id for i in report.issues}
        self.assertIn("GCD-ISSUE-007", rule_ids)
        self.assertIn("GCD-ISSUE-008", rule_ids)
        self.assertIn("GCD-ISSUE-009", rule_ids)

        # Valid ISBN-13 and no_barcode conflict
        draft2 = _valid_draft()
        draft2.isbn = "978-0-7851-0000-3"
        draft2.no_barcode = True
        report2 = validate_issue_draft(draft2)
        rule_ids2 = {i.rule_id for i in report2.issues}
        self.assertNotIn("GCD-ISSUE-008", rule_ids2)
        self.assertIn("GCD-ISSUE-007", rule_ids2)

    def test_sequence_errors_and_warnings(self) -> None:
        draft = _valid_draft()
        draft.sequences = []
        report = validate_issue_draft(draft)
        self.assertFalse(report.is_valid)
        self.assertIn("GCD-SEQ-001", {i.rule_id for i in report.issues})

        draft2 = _valid_draft()
        draft2.sequences[1].sequence_number = 0  # duplicate
        draft2.sequences[1].feature = ""
        draft2.sequences[1].genre = ""
        draft2.sequences[1].characters = ""
        report2 = validate_issue_draft(draft2)
        rule_ids2 = {i.rule_id for i in report2.issues}
        self.assertIn("GCD-SEQ-002", rule_ids2)
        self.assertIn("GCD-SEQ-004", rule_ids2)
        self.assertIn("GCD-SEQ-005", rule_ids2)
        self.assertIn("GCD-SEQ-006", rule_ids2)

    def test_credit_hygiene_unknown_no_role_and_linked_credits(self) -> None:
        # Silent blank on required comic story role triggers GCD-CREDIT-001
        draft = _valid_draft()
        draft.sequences[1].inks = ""
        draft.sequences[1].no_inks = False
        report = validate_issue_draft(draft)
        self.assertFalse(report.is_valid)
        self.assertIn("GCD-CREDIT-001", {i.rule_id for i in report.issues})

        # '?' is valid (no error) and produces INFO GCD-CREDIT-003
        draft_q = _valid_draft()
        draft_q.sequences[1].inks = "?"
        report_q = validate_issue_draft(draft_q)
        self.assertTrue(report_q.is_valid)
        self.assertEqual(report_q.info_count, 1)
        self.assertEqual(report_q.issues[0].rule_id, "GCD-CREDIT-003")
        self.assertEqual(report_q.issues[0].severity, ValidationSeverity.INFO)

        # Linked credit satisfies requirement
        draft_linked = _valid_draft()
        draft_linked.sequences[1].inks = ""
        draft_linked.sequences[1].linked_credits = [
            CreditEntry(role=CreditRole.INKS, creator_name="Samira Chen", gcd_creator_id=42)
        ]
        report_linked = validate_issue_draft(draft_linked)
        self.assertTrue(report_linked.is_valid)

        # Contradictory credit + no_<role> triggers GCD-CREDIT-002
        draft_conflict = _valid_draft()
        draft_conflict.sequences[1].no_script = True
        report_conflict = validate_issue_draft(draft_conflict)
        self.assertFalse(report_conflict.is_valid)
        self.assertIn("GCD-CREDIT-002", {i.rule_id for i in report_conflict.issues})

    def test_page_reconciliation_mismatch_and_uncertain(self) -> None:
        draft = _valid_draft()
        draft.page_count = 40.0  # sum is 36.0
        draft.sequences[1].page_count_uncertain = True
        report = validate_issue_draft(draft)
        self.assertTrue(report.is_valid)  # page mismatch is a warning
        rule_ids = {i.rule_id for i in report.issues}
        self.assertIn("GCD-PAGE-001", rule_ids)
        self.assertIn("GCD-PAGE-002", rule_ids)

    def test_tsv_hygiene_tabs_newlines_and_smart_quotes(self) -> None:
        draft = _valid_draft()
        draft.notes = "Line1\tTabbed"
        draft.sequences[1].title = "Line1\nLine2"
        draft.sequences[1].synopsis = "“Smart” quotes"
        report = validate_issue_draft(draft)
        self.assertFalse(report.is_valid)
        rule_ids = {i.rule_id for i in report.issues}
        self.assertIn("GCD-TSV-001", rule_ids)
        self.assertIn("GCD-TSV-002", rule_ids)
        self.assertIn("GCD-TSV-003", rule_ids)

    def test_gcd_seq_008_disallows_feature_on_credits_and_blank_pages(self) -> None:
        for story_type in (StoryType.CREDITS_TITLE_PAGE, StoryType.BLANK_PAGES):
            draft = _valid_draft()
            draft.sequences.append(
                SequenceDraft(
                    sequence_number=2,
                    story_type=story_type,
                    feature="Cosmic Rangers",
                    page_count=1.0,
                )
            )
            draft.page_count = 37.0
            report = validate_issue_draft(draft)
            self.assertFalse(report.is_valid)
            seq8_issues = [i for i in report.issues if i.rule_id == "GCD-SEQ-008"]
            self.assertEqual(len(seq8_issues), 1)
            self.assertEqual(seq8_issues[0].severity, ValidationSeverity.ERROR)
            self.assertEqual(seq8_issues[0].field_path, "sequences[2].feature")
            self.assertEqual(seq8_issues[0].example_fix, "")

            # Passes when feature is blank
            draft.sequences[2].feature = ""
            clean_report = validate_issue_draft(draft)
            self.assertTrue(clean_report.is_valid)
            self.assertNotIn("GCD-SEQ-008", {i.rule_id for i in clean_report.issues})

    def test_gcd_edit_002_warns_whole_issue_design_credit_in_notes(self) -> None:
        draft = _valid_draft()
        draft.notes = "Production design by Erika Schnatz."
        report = validate_issue_draft(draft)
        self.assertTrue(report.is_valid)
        edit2_issues = [i for i in report.issues if i.rule_id == "GCD-EDIT-002"]
        self.assertEqual(len(edit2_issues), 1)
        self.assertEqual(edit2_issues[0].severity, ValidationSeverity.WARNING)
        self.assertEqual(edit2_issues[0].field_path, "issue.notes")
        self.assertIn("production design", edit2_issues[0].message)

        draft.notes = ""
        draft.editing = "Will Dennis; Erika Schnatz (production design)"
        clean_report = validate_issue_draft(draft)
        self.assertNotIn("GCD-EDIT-002", {i.rule_id for i in clean_report.issues})

    def test_gcd_edit_003_warns_only_on_duplicate_sequence_editing(self) -> None:
        # (a) Duplicate sequence editing (even with parenthetical qualifier) triggers GCD-EDIT-003
        draft = _valid_draft()
        draft.editing = "Will Dennis; Erika Schnatz (production design)"
        draft.sequences[1].editing = "Will Dennis (assistant editor)"
        report = validate_issue_draft(draft)
        self.assertTrue(report.is_valid)
        edit3_issues = [i for i in report.issues if i.rule_id == "GCD-EDIT-003"]
        self.assertEqual(len(edit3_issues), 1)
        self.assertEqual(edit3_issues[0].severity, ValidationSeverity.WARNING)
        self.assertEqual(edit3_issues[0].field_path, "sequences[1].editing")
        self.assertEqual(edit3_issues[0].example_fix, "none")

        # (b) Genuinely different sequence editor does NOT trigger GCD-EDIT-003
        draft.sequences[1].editing = "Dana Cho"
        diff_report = validate_issue_draft(draft)
        self.assertTrue(diff_report.is_valid)
        self.assertNotIn("GCD-EDIT-003", {i.rule_id for i in diff_report.issues})

        # (c) Cleared sequence editing with no_editing=True passes cleanly
        draft.sequences[1].editing = ""
        draft.sequences[1].no_editing = True
        clean_report = validate_issue_draft(draft)
        self.assertTrue(clean_report.is_valid)
        self.assertNotIn("GCD-EDIT-003", {i.rule_id for i in clean_report.issues})


if __name__ == "__main__":
    unittest.main()
