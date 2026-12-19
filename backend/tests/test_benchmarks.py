"""Comprehensive unit tests for backend.benchmarks (6-state lifecycle, email sync, dump reconciler)."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from backend.benchmarks import (
    create_benchmark,
    delete_benchmark,
    list_benchmarks,
    parse_gcd_notification_email,
    reconcile_benchmarks_with_dump,
    sync_gcd_email_notification,
    update_benchmark,
)
from backend.tests.fixtures.sample_gcd import build_sample_gcd_sqlite
from shared.schemas.models import (
    BenchmarkCreateRequest,
    BenchmarkUpdateRequest,
    GcdEmailSyncRequest,
)


class BenchmarksStoreLifecycleTests(unittest.TestCase):
    def test_full_six_state_lifecycle_median_avg_and_upsert_guards(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            wb_path = Path(tmpdir) / "workbench.db"

            # Empty DB returns zeroed summary cleanly
            empty_sum = list_benchmarks(wb_path)
            self.assertEqual(empty_sum.total_logged, 0)
            self.assertEqual(empty_sum.first_pass_approval_rate_pct, 0.0)
            self.assertFalse(delete_benchmark(wb_path, "missing-id"))
            self.assertIsNone(
                update_benchmark(
                    wb_path,
                    "missing-id",
                    BenchmarkUpdateRequest(approval_status="approved"),
                )
            )

            # Create 4 benchmarks and exercise all 6 lifecycle states
            e1 = create_benchmark(
                wb_path,
                BenchmarkCreateRequest(
                    gcd_issue_id=10001,
                    series_name="Cosmic Rangers",
                    number="1",
                    publisher_name="Starlight Comics",
                    photo_count=3,
                    provider="gemini",
                    elapsed_seconds=120.0,
                    validation_errors=0,
                    validation_warnings=1,
                    approval_status="draft",
                    status_source="auto_timer",
                    upsert_by_issue=True,
                ),
            )
            self.assertEqual(e1.approval_status, "draft")

            # Upsert e1 to exported, preserving elapsed_seconds when incoming is 0
            e1_exp = create_benchmark(
                wb_path,
                BenchmarkCreateRequest(
                    gcd_issue_id=10001,
                    series_name="Cosmic Rangers",
                    number="1",
                    photo_count=4,
                    elapsed_seconds=0.0,
                    approval_status="exported",
                    status_source="auto_export",
                    upsert_by_issue=True,
                ),
            )
            self.assertEqual(e1_exp.benchmark_id, e1.benchmark_id)
            self.assertEqual(e1_exp.elapsed_seconds, 120.0)
            self.assertEqual(e1_exp.photo_count, 4)

            # Transition through pending_review -> under_review -> revision_requested -> approved
            u_pr = update_benchmark(
                wb_path,
                e1.benchmark_id,
                BenchmarkUpdateRequest(
                    approval_status="pending_review", changeset_id=777001
                ),
            )
            assert u_pr is not None
            self.assertEqual(u_pr.approval_status, "pending_review")

            u_ur = update_benchmark(
                wb_path,
                e1.benchmark_id,
                BenchmarkUpdateRequest(
                    approval_status="under_review",
                    approver_name="Hunter Johnson",
                    status_source="email_sync",
                ),
            )
            assert u_ur is not None
            self.assertIsNotNone(u_ur.last_synced_at)

            u_app = update_benchmark(
                wb_path,
                e1.benchmark_id,
                BenchmarkUpdateRequest(approval_status="approved"),
            )
            assert u_app is not None
            self.assertEqual(u_app.approval_status, "approved")

            # Upsert by issue/changeset must NEVER downgrade already-approved back to draft/exported
            no_downgrade = create_benchmark(
                wb_path,
                BenchmarkCreateRequest(
                    gcd_issue_id=10001,
                    changeset_id=777001,
                    elapsed_seconds=0.0,
                    approval_status="draft",
                    status_source="auto_timer",
                    upsert_by_issue=True,
                ),
            )
            self.assertEqual(no_downgrade.approval_status, "approved")
            self.assertEqual(no_downgrade.approver_name, "Hunter Johnson")

            # Create remaining entries across states for exact summary math
            create_benchmark(
                wb_path,
                BenchmarkCreateRequest(
                    gcd_issue_id=10002,
                    series_name="Cosmic Rangers",
                    number="2",
                    elapsed_seconds=60.0,
                    approval_status="revision_requested",
                ),
            )
            create_benchmark(
                wb_path,
                BenchmarkCreateRequest(
                    gcd_issue_id=10003,
                    series_name="Cosmic Rangers",
                    number="3",
                    elapsed_seconds=240.0,
                    approval_status="exported",
                ),
            )
            create_benchmark(
                wb_path,
                BenchmarkCreateRequest(
                    gcd_issue_id=20001,
                    series_name="Midnight Tales",
                    number="1",
                    elapsed_seconds=180.0,
                    approval_status="pending_review",
                ),
            )

            summary = list_benchmarks(wb_path)
            self.assertEqual(summary.total_logged, 4)
            self.assertEqual(summary.approved_count, 1)
            self.assertEqual(summary.revision_requested_count, 1)
            self.assertEqual(summary.exported_count, 1)
            self.assertEqual(summary.pending_review_count, 1)
            self.assertEqual(summary.submitted_count, 2)  # exported + pending_review
            # Durations: [60, 120, 180, 240] -> avg=150.0, median=150.0
            self.assertEqual(summary.avg_seconds_per_issue, 150.0)
            self.assertEqual(summary.median_seconds_per_issue, 150.0)
            # First-pass approval: 1 / (1 + 1) = 50.0%
            self.assertEqual(summary.first_pass_approval_rate_pct, 50.0)


class BenchmarksEmailAndDumpReconcileTests(unittest.TestCase):
    def test_real_world_email_parsing_variants_and_idempotency(self) -> None:
        # 1. Approved with quoted comment
        p1 = parse_gcd_notification_email(
            "GCD change approved with a comment",
            'Your change for "Seven to Eternity (2016 series) #14 [Cover A]" was '
            'approved by GCD editor Hunter Johnson with the comment:\n'
            '"I only just noticed that the editorial credits are repeated on the sequences; they shouldn\'t be..."\n\n'
            "You can view the full change at https://www.comics.org/changeset/8647715/compare/.",
            sender="no-reply@comics.org",
        )
        self.assertEqual(p1.parsed_status, "approved")
        self.assertEqual(p1.changeset_id, 8647715)
        self.assertEqual(p1.approver_name, "Hunter Johnson")
        self.assertEqual(p1.series_name, "Seven to Eternity")
        self.assertEqual(p1.number, "14")
        self.assertEqual(p1.variant_name, "Cover A")
        self.assertIn("editorial credits are repeated", p1.editor_comment)

        # 2. Approved without comment
        p2 = parse_gcd_notification_email(
            "GCD change approved",
            'See https://www.comics.org/changeset/9001122/compare/\n'
            'Your change for "Avengers #41" was approved by GCD editor Jane Doe',
        )
        self.assertEqual(p2.parsed_status, "approved")
        self.assertEqual(p2.approver_name, "Jane Doe")
        self.assertEqual(p2.changeset_id, 9001122)
        self.assertEqual(p2.editor_comment, "")

        # 3. Sent back / returned -> revision_requested
        p3 = parse_gcd_notification_email(
            "GCD change sent back",
            'Your change for "Batman (1940 series) #400" was sent back to you by '
            "GCD editor Bob Smith with the comment:\n"
            "Missing page count on cover\n"
            "Need printed indicia date too\n\n"
            "https://www.comics.org/changeset/9002233/compare/",
        )
        self.assertEqual(p3.parsed_status, "revision_requested")
        self.assertEqual(p3.approver_name, "Bob Smith")
        self.assertEqual(p3.series_name, "Batman")
        self.assertEqual(p3.number, "400")
        self.assertIn("Missing page count on cover", p3.editor_comment)
        self.assertIn("Need printed indicia date too", p3.editor_comment)

        # 4. Under review / assigned / claimed
        p4 = parse_gcd_notification_email(
            "Change claimed",
            'Your change for "Saga #1" has been claimed by Alice Park',
        )
        self.assertEqual(p4.parsed_status, "under_review")
        self.assertEqual(p4.approver_name, "Alice Park")

        # 5. Commented without approved/sent back -> under_review
        p5 = parse_gcd_notification_email(
            "New comment on GCD change",
            'Commented by Reviewer One:\n"Please double-check colorist."',
        )
        self.assertEqual(p5.parsed_status, "under_review")
        self.assertEqual(p5.approver_name, "Reviewer One")

        # 6. Noise email -> unmatched, no entry created
        with tempfile.TemporaryDirectory() as tmpdir:
            wb_path = Path(tmpdir) / "workbench.db"
            noise = sync_gcd_email_notification(
                wb_path,
                GcdEmailSyncRequest(
                    subject="Weekly newsletter",
                    body="Nothing related to changesets here.",
                ),
            )
            self.assertFalse(noise.matched)
            self.assertFalse(noise.created_new)
            self.assertIsNone(noise.entry)

            # 7. Duplicate email sync is idempotent (updates existing instead of creating 2 rows)
            first_sync = sync_gcd_email_notification(
                wb_path,
                GcdEmailSyncRequest(
                    subject="GCD change approved with a comment",
                    body='Your change for "Seven to Eternity (2016 series) #14 [Cover A]" was approved by Hunter Johnson with the comment:\n"Looks great!"\nhttps://www.comics.org/changeset/8647715/compare/',
                ),
            )
            self.assertTrue(first_sync.created_new)
            second_sync = sync_gcd_email_notification(
                wb_path,
                GcdEmailSyncRequest(
                    subject="GCD change approved with a comment",
                    body='Your change for "Seven to Eternity (2016 series) #14 [Cover A]" was approved by Hunter Johnson with the comment:\n"Looks great!"\nhttps://www.comics.org/changeset/8647715/compare/',
                ),
            )
            self.assertTrue(second_sync.matched)
            self.assertFalse(second_sync.created_new)
            self.assertEqual(list_benchmarks(wb_path).total_logged, 1)

    def test_dump_reconciler_modified_timestamp_and_edge_cases(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            wb_path = tmp / "workbench.db"
            dump_path = build_sample_gcd_sqlite(tmp / "gcd.db")

            # Missing DBs degrade gracefully
            self.assertEqual(
                reconcile_benchmarks_with_dump(tmp / "nope.db", dump_path).checked_count,
                0,
            )

            # Add modified column to sample gcd_issue so timestamp guard runs:
            # - 10001: is_indexed=10, modified IN FUTURE -> should promote!
            # - 10002: is_indexed=10, modified IN PAST (older dump) -> must NOT falsely promote!
            # - 10003: is_indexed=2 (not 10), modified IN FUTURE -> must NOT promote!
            now = datetime.now(timezone.utc)
            future_iso = (now + timedelta(hours=2)).isoformat()
            past_iso = (now - timedelta(days=10)).isoformat()

            conn = sqlite3.connect(dump_path)
            conn.execute("ALTER TABLE gcd_issue ADD COLUMN modified TEXT DEFAULT ''")
            conn.execute(
                "UPDATE gcd_issue SET is_indexed = 10, modified = ? WHERE id = 10001",
                (future_iso,),
            )
            conn.execute(
                "UPDATE gcd_issue SET is_indexed = 10, modified = ? WHERE id = 10002",
                (past_iso,),
            )
            conn.execute(
                "UPDATE gcd_issue SET is_indexed = 2, modified = ? WHERE id = 10003",
                (future_iso,),
            )
            conn.commit()
            conn.close()

            b1 = create_benchmark(
                wb_path,
                BenchmarkCreateRequest(
                    gcd_issue_id=10001,
                    series_name="Cosmic Rangers",
                    number="1",
                    elapsed_seconds=45.0,
                    approval_status="submitted",
                ),
            )
            b2 = create_benchmark(
                wb_path,
                BenchmarkCreateRequest(
                    gcd_issue_id=10002,
                    series_name="Cosmic Rangers",
                    number="2",
                    elapsed_seconds=55.0,
                    approval_status="pending_review",
                ),
            )
            b3 = create_benchmark(
                wb_path,
                BenchmarkCreateRequest(
                    gcd_issue_id=10003,
                    series_name="Cosmic Rangers",
                    number="3",
                    elapsed_seconds=65.0,
                    approval_status="exported",
                ),
            )

            res = reconcile_benchmarks_with_dump(wb_path, dump_path)
            self.assertEqual(res.checked_count, 3)
            self.assertEqual(res.reconciled_approved_count, 1)
            self.assertEqual(res.updated_benchmark_ids, [b1.benchmark_id])

            entries = {e.benchmark_id: e for e in list_benchmarks(wb_path).entries}
            self.assertEqual(entries[b1.benchmark_id].approval_status, "approved")
            self.assertEqual(entries[b1.benchmark_id].status_source, "dump_reconcile")
            self.assertEqual(entries[b2.benchmark_id].approval_status, "pending_review")
            self.assertEqual(entries[b3.benchmark_id].approval_status, "exported")


if __name__ == "__main__":
    unittest.main()
