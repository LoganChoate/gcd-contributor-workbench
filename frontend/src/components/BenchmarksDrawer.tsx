import { useState, type FormEvent } from "react";
import { apiClient } from "../api/client";
import type { BenchmarkApprovalStatus, BenchmarkSummary } from "../types/gcd";

interface BenchmarksDrawerProps {
  open: boolean;
  benchmarkSummary: BenchmarkSummary | null;
  offlinePreview: boolean;
  formatElapsedTime: (seconds: number) => string;
  onRefreshBenchmarks: () => Promise<void>;
  onUpdateBenchmarkStatus: (
    benchmarkId: string,
    status: BenchmarkApprovalStatus,
  ) => Promise<void>;
  onDeleteBenchmark: (benchmarkId: string) => Promise<void>;
  onActionStatus: (message: string) => void;
}

export function BenchmarksDrawer({
  open,
  benchmarkSummary,
  offlinePreview,
  formatElapsedTime,
  onRefreshBenchmarks,
  onUpdateBenchmarkStatus,
  onDeleteBenchmark,
  onActionStatus,
}: BenchmarksDrawerProps) {
  const [reconcilingDump, setReconcilingDump] = useState(false);
  const [emailSyncOpen, setEmailSyncOpen] = useState(false);
  const [emailSubject, setEmailSubject] = useState("");
  const [emailBody, setEmailBody] = useState("");
  const [syncingEmail, setSyncingEmail] = useState(false);

  if (!open || !benchmarkSummary) {
    return null;
  }

  const handleReconcileDump = async () => {
    if (offlinePreview) {
      onActionStatus("Dump reconcile requires live backend connection.");
      return;
    }
    setReconcilingDump(true);
    try {
      const res = await apiClient.reconcileBenchmarksWithDump();
      await onRefreshBenchmarks();
      onActionStatus(
        res.message ||
          `Reconciled ${res.reconciled_approved_count} of ${res.checked_count} benchmarks against GCD dump.`,
      );
    } catch (err) {
      onActionStatus(
        err instanceof Error ? err.message : "Failed to reconcile dump.",
      );
    } finally {
      setReconcilingDump(false);
    }
  };

  const handleSyncGcdEmail = async (e: FormEvent) => {
    e.preventDefault();
    if (!emailBody.trim()) return;
    if (offlinePreview) {
      onActionStatus("GCD Email Sync requires live backend connection.");
      return;
    }
    setSyncingEmail(true);
    try {
      const res = await apiClient.syncBenchmarkEmail({
        subject: emailSubject.trim(),
        body: emailBody.trim(),
      });
      await onRefreshBenchmarks();
      setEmailSubject("");
      setEmailBody("");
      setEmailSyncOpen(false);
      onActionStatus(
        res.message ||
          `Synced email (${res.parsed_status ?? "updated"}) for ${res.series_name} #${res.number}.`,
      );
    } catch (err) {
      onActionStatus(
        err instanceof Error ? err.message : "Failed to sync GCD email.",
      );
    } finally {
      setSyncingEmail(false);
    }
  };

  return (
    <div className="mt-3 space-y-2.5 border-t border-slate-200 pt-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-3 text-[11px] text-slate-600">
          <span>
            Avg Time:{" "}
            <strong className="text-slate-900 tabular-nums">
              {formatElapsedTime(benchmarkSummary.avg_seconds_per_issue)}
            </strong>
          </span>
          <span>
            Median:{" "}
            <strong className="text-slate-900 tabular-nums">
              {formatElapsedTime(benchmarkSummary.median_seconds_per_issue)}
            </strong>
          </span>
          <span>
            First-Pass Approval:{" "}
            <strong className="text-emerald-700 tabular-nums">
              {benchmarkSummary.first_pass_approval_rate_pct.toFixed(1)}%
            </strong>
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          <button
            type="button"
            disabled={reconcilingDump}
            onClick={() => void handleReconcileDump()}
            className="rounded-md border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50"
          >
            {reconcilingDump ? "Reconciling..." : "Reconcile Dump"}
          </button>
          <button
            type="button"
            onClick={() => setEmailSyncOpen((prev) => !prev)}
            className={`rounded-md border px-2.5 py-1 text-[11px] font-semibold ${
              emailSyncOpen
                ? "border-sky-400 bg-sky-50 text-sky-900"
                : "border-slate-200 bg-white text-slate-700 hover:bg-slate-50"
            }`}
          >
            Sync GCD Email
          </button>
        </div>
      </div>

      {emailSyncOpen && (
        <form
          onSubmit={(e) => void handleSyncGcdEmail(e)}
          className="space-y-2 rounded-xl border border-sky-200 bg-sky-50/70 p-3 text-xs"
        >
          <div className="font-semibold text-sky-950">
            Paste comics.org Notification Email
          </div>
          <input
            type="text"
            value={emailSubject}
            onChange={(e) => setEmailSubject(e.target.value)}
            placeholder="Subject (e.g. GCD change approved with a comment)"
            aria-label="GCD Email Subject"
            className="w-full rounded-lg border border-sky-200 bg-white px-2.5 py-1.5 text-xs text-slate-900 focus:border-sky-500 focus:outline-none"
          />
          <textarea
            rows={3}
            required
            value={emailBody}
            onChange={(e) => setEmailBody(e.target.value)}
            placeholder="Paste full email body from no-reply@comics.org..."
            aria-label="GCD Email Body"
            className="w-full rounded-lg border border-sky-200 bg-white px-2.5 py-1.5 text-xs text-slate-900 focus:border-sky-500 focus:outline-none"
          />
          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={() => setEmailSyncOpen(false)}
              className="rounded-lg border border-slate-200 bg-white px-3 py-1 text-[11px] font-semibold text-slate-700"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={syncingEmail || !emailBody.trim()}
              className="rounded-lg bg-slate-900 px-3 py-1 text-[11px] font-semibold text-white hover:bg-slate-800 disabled:opacity-50"
            >
              {syncingEmail ? "Syncing..." : "Parse & Sync Email"}
            </button>
          </div>
        </form>
      )}

      {benchmarkSummary.entries.length === 0 ? (
        <p className="py-2 text-center text-[11px] text-slate-500">
          No benchmark sessions logged yet.
        </p>
      ) : (
        <div className="max-h-64 space-y-2 overflow-y-auto">
          {benchmarkSummary.entries.map((b) => (
            <div
              key={b.benchmark_id}
              className="space-y-1.5 rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-xs"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="min-w-0">
                  <span className="font-semibold text-slate-900">
                    {b.series_name || "Untitled"} #{b.number || "?"}
                  </span>{" "}
                  <span className="font-mono text-[11px] text-slate-600 tabular-nums">
                    · {formatElapsedTime(b.elapsed_seconds)}
                  </span>{" "}
                  <span className="text-[10px] text-slate-500">
                    ({b.validation_errors} err / {b.validation_warnings} warn)
                  </span>
                  {b.status_source && (
                    <span className="ml-1.5 rounded bg-slate-200 px-1.5 py-0.5 text-[10px] font-medium text-slate-700">
                      {b.status_source}
                    </span>
                  )}
                  {b.changeset_id && (
                    <a
                      href={
                        b.changeset_url ||
                        `https://www.comics.org/changeset/${b.changeset_id}/`
                      }
                      target="_blank"
                      rel="noopener noreferrer"
                      className="ml-1.5 text-[11px] font-semibold text-amber-700 hover:underline"
                    >
                      Changeset #{b.changeset_id} ↗
                    </a>
                  )}
                  {b.approver_name && (
                    <span className="ml-1.5 text-[11px] text-slate-600">
                      · Approver: <strong>{b.approver_name}</strong>
                    </span>
                  )}
                </div>
                <div className="flex items-center gap-1.5">
                  <select
                    aria-label={`Status for ${b.series_name || "Untitled"} #${b.number || "?"}`}
                    value={b.approval_status}
                    onChange={(e) =>
                      void onUpdateBenchmarkStatus(
                        b.benchmark_id,
                        e.target.value as BenchmarkApprovalStatus,
                      )
                    }
                    className="rounded border border-slate-200 bg-white px-2 py-0.5 text-[11px] text-slate-800"
                  >
                    <option value="draft">draft</option>
                    <option value="exported">exported</option>
                    <option value="submitted">submitted</option>
                    <option value="pending_review">pending_review</option>
                    <option value="under_review">under_review</option>
                    <option value="revision_requested">
                      revision_requested
                    </option>
                    <option value="approved">approved</option>
                  </select>
                  <button
                    type="button"
                    onClick={() => void onDeleteBenchmark(b.benchmark_id)}
                    className="rounded border border-rose-200 bg-white px-2 py-0.5 text-[11px] font-semibold text-rose-700 hover:bg-rose-50"
                  >
                    Delete
                  </button>
                </div>
              </div>

              {b.latest_editor_comment && (
                <div
                  className={`rounded-md border px-2.5 py-1.5 text-[11px] ${
                    b.approval_status === "approved"
                      ? "border-emerald-200 bg-emerald-50 text-emerald-900"
                      : "border-amber-200 bg-amber-50 text-amber-900"
                  }`}
                >
                  &ldquo;{b.latest_editor_comment}&rdquo;
                </div>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
