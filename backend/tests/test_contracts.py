"""Smoke tests for locked shared schemas, API health route, and synthetic GCD SQLite fixture."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from backend.api.main import health
from backend.tests.fixtures.sample_gcd import build_sample_gcd_sqlite
from shared.schemas import (
    AuditSnapshotSummary,
    CompletenessStatus,
    EffortTier,
    FieldGapMetric,
    GapCategory,
    ImpactTarget,
    IssueDraft,
    SequenceDraft,
    StoryType,
)


class ContractAndFixtureTests(unittest.TestCase):
    def test_issue_draft_roundtrip(self) -> None:
        draft = IssueDraft(
            gcd_issue_id=10001,
            series_name="Cosmic Rangers",
            publisher_name="Starlight Comics",
            number="1",
            publication_date="May 1985",
            price="0.75 USD",
            page_count=36.0,
            sequences=[
                SequenceDraft(
                    sequence_number=0,
                    story_type=StoryType.COVER,
                    feature="Cosmic Rangers",
                    page_count=1.0,
                    pencils="Samira Chen",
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
                ),
            ],
        )
        encoded = draft.model_dump_json()
        decoded = IssueDraft.model_validate_json(encoded)
        self.assertEqual(decoded.number, "1")
        self.assertEqual(len(decoded.sequences), 2)
        self.assertEqual(decoded.sequences[0].story_type, StoryType.COVER)

    def test_audit_snapshot_summary_contract(self) -> None:
        snapshot = AuditSnapshotSummary(
            snapshot_id="snap-2026-12-07",
            dump_filename="gcd.db",
            dump_date="2026-12-07",
            analyzed_at=datetime.now(timezone.utc),
            total_publishers=2,
            total_series=2,
            total_issues=5,
            total_stories=7,
            complete_issues=2,
            partial_issues=2,
            skeleton_issues=1,
            overall_completeness_pct=40.0,
            field_gaps=[
                FieldGapMetric(
                    category=GapCategory.MISSING_BARCODE_OR_ISBN,
                    label="Missing Barcode / ISBN",
                    missing_count=3,
                    applicable_total=5,
                    missing_pct=60.0,
                )
            ],
            top_impact_targets=[
                ImpactTarget(
                    gcd_issue_id=10002,
                    gcd_series_id=1000,
                    publisher_name="Starlight Comics",
                    series_name="Cosmic Rangers",
                    issue_number="2",
                    publication_date="June 1985",
                    year=1985,
                    completeness_status=CompletenessStatus.PARTIAL,
                    missing_categories=[GapCategory.MISSING_BARCODE_OR_ISBN, GapCategory.MISSING_PAGE_COUNT],
                    series_completeness_pct=66.7,
                    series_total_issues=3,
                    impact_score=88.5,
                    effort_tier=EffortTier.QUICK_WIN,
                    rationale="Only incomplete issue in a 3-issue series; missing barcode and page count.",
                    comics_org_url="https://www.comics.org/issue/10002/",
                )
            ],
        )
        self.assertEqual(snapshot.overall_completeness_pct, 40.0)
        self.assertEqual(snapshot.top_impact_targets[0].effort_tier, EffortTier.QUICK_WIN)

    def test_synthetic_gcd_sqlite_fixture(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = build_sample_gcd_sqlite(Path(tmpdir) / "sample_gcd.db")
            self.assertTrue(db_path.is_file())
            conn = sqlite3.connect(db_path)
            try:
                issue_count = conn.execute("SELECT COUNT(*) FROM gcd_issue").fetchone()[0]
                story_count = conn.execute("SELECT COUNT(*) FROM gcd_story").fetchone()[0]
                credit_count = conn.execute("SELECT COUNT(*) FROM gcd_story_credit").fetchone()[0]
            finally:
                conn.close()
            self.assertEqual(issue_count, 5)
            self.assertEqual(story_count, 7)
            self.assertEqual(credit_count, 7)

    def test_health_endpoint(self) -> None:
        result = health()
        self.assertEqual(result["status"], "ok")
        self.assertIn("gcd_dump_loaded", result)


if __name__ == "__main__":
    unittest.main()
