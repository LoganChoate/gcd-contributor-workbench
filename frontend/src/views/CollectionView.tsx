import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { apiClient, ApiClientError } from "../api/client";
import {
  SAMPLE_COLLECTION_ITEMS,
  SAMPLE_COLLECTION_SUMMARY,
  SAMPLE_ISSUE_DRAFT,
} from "../data/sampleData";
import type {
  CollectionItemRecord,
  CollectionSummary,
  DiscrepancySeverity,
  EffortTier,
  IssueDraft,
  MatchStatus,
} from "../types/gcd";

interface CollectionViewProps {
  offlinePreview: boolean;
  onOpenWorkbench: (draft: IssueDraft, sourceLabel?: string) => void;
}

const MATCH_STATUS_BADGE: Record<
  MatchStatus,
  { label: string; className: string }
> = {
  exact: {
    label: "Exact",
    className: "bg-emerald-100 text-emerald-800 border-emerald-200",
  },
  likely_verify: {
    label: "Verify",
    className: "bg-amber-100 text-amber-800 border-amber-200",
  },
  ambiguous: {
    label: "Ambiguous",
    className: "bg-orange-100 text-orange-800 border-orange-200",
  },
  unmatched: {
    label: "Unmatched",
    className: "bg-rose-100 text-rose-800 border-rose-200",
  },
};

const DISCREPANCY_BADGE: Record<DiscrepancySeverity, string> = {
  info: "bg-sky-50 text-sky-800 border-sky-200",
  warning: "bg-amber-50 text-amber-800 border-amber-200",
  action_needed: "bg-rose-50 text-rose-800 border-rose-200",
};

const EFFORT_LABELS: Record<EffortTier, string> = {
  quick_win: "Quick Win",
  standard: "Standard",
  deep_index: "Deep Index",
};

function formatGcdIndexLabel(isIndexed?: number | null): string {
  if (isIndexed === null || isIndexed === undefined) return "Unlinked";
  if (isIndexed === 10) return "Full Index (10)";
  if (isIndexed === 2) return "Partial (2)";
  if (isIndexed === 3) return "Partial (3)";
  if (isIndexed === 1) return "Cover Only (1)";
  return `Skeleton (${isIndexed})`;
}

export function CollectionView({
  offlinePreview,
  onOpenWorkbench,
}: CollectionViewProps) {
  const [collections, setCollections] = useState<CollectionSummary[]>([]);
  const [activeId, setActiveId] = useState<string>("");
  const [items, setItems] = useState<CollectionItemRecord[]>([]);
  const [totalItems, setTotalItems] = useState(0);

  // Upload state
  const [dragOver, setDragOver] = useState(false);
  const [customName, setCustomName] = useState("");
  const [ephemeral, setEphemeral] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [syncing, setSyncing] = useState(false);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [actionBanner, setActionBanner] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const syncInputRef = useRef<HTMLInputElement | null>(null);

  // Filters & pagination
  const [matchStatusFilter, setMatchStatusFilter] = useState("");
  const [priorityModeFilter, setPriorityModeFilter] = useState("");
  const [effortFilter, setEffortFilter] = useState("");
  const [discrepancyFilter, setDiscrepancyFilter] = useState("");
  const [publisherFilter, setPublisherFilter] = useState("");
  const [barcodeReadyFilter, setBarcodeReadyFilter] = useState(false);
  const [searchQuery, setSearchQuery] = useState("");
  const [pageOffset, setPageOffset] = useState(0);
  const pageLimit = 50;

  // Loading & row expansion
  const [loadingItems, setLoadingItems] = useState(false);
  const [expandedRowId, setExpandedRowId] = useState<string | null>(null);
  const [confirmingKey, setConfirmingKey] = useState<string | null>(null);
  const [confirmingSeries, setConfirmingSeries] = useState<string | null>(null);
  const [openingIssueId, setOpeningIssueId] = useState<number | null>(null);

  const activeCollection = useMemo(
    () => collections.find((c) => c.collection_id === activeId) ?? null,
    [collections, activeId],
  );

  const loadCollectionsList = useCallback(
    async (preferredId?: string) => {
      if (offlinePreview) {
        setCollections([SAMPLE_COLLECTION_SUMMARY]);
        setActiveId(SAMPLE_COLLECTION_SUMMARY.collection_id);
        return;
      }
      try {
        const list = await apiClient.listCollections();
        setCollections(list);
        if (list.length > 0) {
          setActiveId((prev) => {
            if (preferredId && list.some((c) => c.collection_id === preferredId)) {
              return preferredId;
            }
            if (prev && list.some((c) => c.collection_id === prev)) {
              return prev;
            }
            return list[0].collection_id;
          });
        } else {
          setActiveId("");
        }
      } catch (err) {
        if (err instanceof ApiClientError && err.isNetworkError) {
          setCollections([SAMPLE_COLLECTION_SUMMARY]);
          setActiveId(SAMPLE_COLLECTION_SUMMARY.collection_id);
        } else {
          setUploadError(
            err instanceof Error ? err.message : "Failed to load collections.",
          );
        }
      }
    },
    [offlinePreview],
  );

  useEffect(() => {
    void loadCollectionsList();
  }, [loadCollectionsList]);

  const loadItems = useCallback(async () => {
    if (!activeId) {
      setItems([]);
      setTotalItems(0);
      return;
    }

    if (offlinePreview || activeId === SAMPLE_COLLECTION_SUMMARY.collection_id) {
      const q = searchQuery.trim().toLowerCase();
      const filtered = SAMPLE_COLLECTION_ITEMS.filter((item) => {
        if (matchStatusFilter && item.match_status !== matchStatusFilter) {
          return false;
        }
        if (priorityModeFilter && item.priority_mode !== priorityModeFilter) {
          return false;
        }
        if (effortFilter && item.effort_tier !== effortFilter) {
          return false;
        }
        if (
          discrepancyFilter &&
          !item.discrepancies.some((d) => d.field === discrepancyFilter)
        ) {
          return false;
        }
        if (
          publisherFilter &&
          item.gcd_publisher_name.toLowerCase() !==
            publisherFilter.toLowerCase() &&
          item.normalized_publisher.toLowerCase() !==
            publisherFilter.toLowerCase()
        ) {
          return false;
        }
        if (q) {
          const hay = `${item.series_raw} ${item.issue_raw} ${item.gcd_series_name} ${item.gcd_publisher_name} ${item.storage_box}`.toLowerCase();
          if (!hay.includes(q)) return false;
        }
        if (barcodeReadyFilter && !item.barcode_quick_win) {
          return false;
        }
        return true;
      });
      setTotalItems(filtered.length);
      setItems(filtered.slice(pageOffset, pageOffset + pageLimit));
      return;
    }

    setLoadingItems(true);
    try {
      const page = await apiClient.getCollectionItems(activeId, {
        match_status: matchStatusFilter || undefined,
        priority_mode: priorityModeFilter || undefined,
        effort: effortFilter || undefined,
        discrepancy_field: discrepancyFilter || undefined,
        publisher: publisherFilter || undefined,
        q: searchQuery.trim() || undefined,
        barcode_ready: barcodeReadyFilter ? true : undefined,
        limit: pageLimit,
        offset: pageOffset,
      });
      setItems(page.items);
      setTotalItems(page.total);
    } catch (err) {
      setUploadError(
        err instanceof Error ? err.message : "Failed to load collection items.",
      );
    } finally {
      setLoadingItems(false);
    }
  }, [
    activeId,
    offlinePreview,
    matchStatusFilter,
    priorityModeFilter,
    effortFilter,
    discrepancyFilter,
    publisherFilter,
    barcodeReadyFilter,
    searchQuery,
    pageOffset,
  ]);

  useEffect(() => {
    void loadItems();
  }, [loadItems]);

  const handleUploadFile = async (file: File | undefined) => {
    if (!file) return;
    setUploadError(null);
    setActionBanner(null);
    setUploading(true);
    try {
      const summary = await apiClient.importCollection(file, {
        name: customName,
        ephemeral,
      });
      setCustomName("");
      setPageOffset(0);
      await loadCollectionsList(summary.collection_id);
      setActionBanner(
        `Imported "${summary.name}" (${summary.unique_items.toLocaleString()} unique issues, ${summary.match_rate_pct.toFixed(1)}% matched).`,
      );
    } catch (err) {
      setUploadError(
        err instanceof Error
          ? err.message
          : "Collection import failed. Verify file format and size (max 50 MB).",
      );
    } finally {
      setUploading(false);
      if (fileInputRef.current) {
        fileInputRef.current.value = "";
      }
    }
  };

  const handleSyncFile = async (file: File | undefined) => {
    if (!file || !activeCollection) return;
    if (offlinePreview) {
      setActionBanner("Sync / Update is disabled in Offline Preview mode.");
      return;
    }
    setUploadError(null);
    setActionBanner(null);
    setSyncing(true);
    try {
      const res = await apiClient.syncCollection(
        activeCollection.collection_id,
        file,
      );
      setPageOffset(0);
      await Promise.all([
        loadCollectionsList(res.summary.collection_id),
        loadItems(),
      ]);
      setActionBanner(
        `Synced "${res.summary.name}": +${res.added_count} added, -${res.removed_count} removed, ${res.unchanged_count} unchanged, ${res.preserved_overrides_count} manual overrides preserved.`,
      );
    } catch (err) {
      setUploadError(
        err instanceof Error
          ? err.message
          : "Collection sync failed. Verify file format and size (max 50 MB).",
      );
    } finally {
      setSyncing(false);
      if (syncInputRef.current) {
        syncInputRef.current.value = "";
      }
    }
  };

  const handleDeleteCollection = async () => {
    if (!activeCollection) return;
    if (offlinePreview) {
      setActionBanner("Delete is disabled in Offline Preview mode.");
      return;
    }
    try {
      await apiClient.deleteCollection(activeCollection.collection_id);
      setActionBanner(`Deleted collection "${activeCollection.name}".`);
      setPageOffset(0);
      await loadCollectionsList();
    } catch (err) {
      setUploadError(
        err instanceof Error ? err.message : "Failed to delete collection.",
      );
    }
  };

  const handleConfirmMatch = async (itemId: string, gcdIssueId: number) => {
    if (!activeId) return;
    if (offlinePreview) {
      setActionBanner(
        `Confirmed match #${gcdIssueId} in Offline Preview mode.`,
      );
      return;
    }
    const key = `${itemId}:${gcdIssueId}`;
    setConfirmingKey(key);
    try {
      const updated = await apiClient.confirmCollectionMatch(
        activeId,
        itemId,
        gcdIssueId,
      );
      setItems((prev) =>
        prev.map((row) => (row.item_id === itemId ? updated : row)),
      );
      await loadCollectionsList(activeId);
      setActionBanner(
        `Confirmed match -> GCD #${gcdIssueId} (${updated.gcd_series_name} #${updated.gcd_issue_number}).`,
      );
    } catch (err) {
      setUploadError(
        err instanceof Error ? err.message : "Failed to confirm match.",
      );
    } finally {
      setConfirmingKey(null);
    }
  };

  const handleConfirmSeries = async (seriesRaw: string) => {
    if (!activeId || !seriesRaw) return;
    if (offlinePreview) {
      setActionBanner(
        `Confirmed all verify items in "${seriesRaw}" in Offline Preview mode.`,
      );
      return;
    }
    setConfirmingSeries(seriesRaw);
    try {
      const res = await apiClient.confirmCollectionSeries(activeId, seriesRaw);
      await Promise.all([loadItems(), loadCollectionsList(activeId)]);
      setActionBanner(
        `Confirmed ${res.confirmed_count} item${res.confirmed_count === 1 ? "" : "s"} in "${res.series_raw}".`,
      );
    } catch (err) {
      setUploadError(
        err instanceof Error
          ? err.message
          : "Failed to bulk-confirm series matches.",
      );
    } finally {
      setConfirmingSeries(null);
    }
  };

  const handleOpenInStudio = async (item: CollectionItemRecord) => {
    if (!item.gcd_issue_id) return;
    setOpeningIssueId(item.gcd_issue_id);
    try {
      const draft = await apiClient.getIssueDraft(item.gcd_issue_id);
      onOpenWorkbench(
        draft,
        `${item.gcd_series_name || item.series_raw} #${item.gcd_issue_number || item.base_issue_number}`,
      );
    } catch (err) {
      if (offlinePreview || (err instanceof ApiClientError && err.isNetworkError)) {
        const draftCopy = structuredClone(SAMPLE_ISSUE_DRAFT);
        draftCopy.gcd_issue_id = item.gcd_issue_id;
        draftCopy.series_name = item.gcd_series_name || item.series_raw;
        draftCopy.number = item.gcd_issue_number || item.base_issue_number;
        onOpenWorkbench(
          draftCopy,
          `${draftCopy.series_name} #${draftCopy.number} (Offline Preview)`,
        );
      } else {
        setUploadError(
          err instanceof Error ? err.message : "Failed to load issue draft.",
        );
      }
    } finally {
      setOpeningIssueId(null);
    }
  };

  const resetFilters = () => {
    setMatchStatusFilter("");
    setPriorityModeFilter("");
    setEffortFilter("");
    setDiscrepancyFilter("");
    setPublisherFilter("");
    setBarcodeReadyFilter(false);
    setSearchQuery("");
    setPageOffset(0);
  };

  const hasFilters = Boolean(
    matchStatusFilter ||
      priorityModeFilter ||
      effortFilter ||
      discrepancyFilter ||
      publisherFilter ||
      barcodeReadyFilter ||
      searchQuery.trim(),
  );

  const discrepancyEntries = activeCollection
    ? Object.entries(activeCollection.discrepancy_counts).sort(
        (a, b) => b[1] - a[1],
      )
    : [];

  const publisherOptions = activeCollection
    ? Object.entries(activeCollection.publisher_counts)
        .sort((a, b) => b[1] - a[1])
        .slice(0, 60)
    : [];

  return (
    <div className="space-y-6">
      {/* Header + Importer */}
      <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
        <div className="flex flex-col justify-between gap-4 lg:flex-row lg:items-start">
          <div className="space-y-1">
            <h1 className="text-base font-bold text-slate-900">
              My Collection — GCD Parity & Action Queue
            </h1>
            <p className="text-xs text-slate-600">
              Upload your comic inventory (CLZ CSV/XML, League of Comic Geeks CSV, generic CSV/TSV, or shelf-list TXT) to cross-reference against the local GCD dump and surface primary-source indexing opportunities.
            </p>
          </div>

          {collections.length > 0 && (
            <div className="flex flex-wrap items-center gap-2">
              <select
                aria-label="Active collection"
                value={activeId}
                onChange={(e) => {
                  setActiveId(e.target.value);
                  setPageOffset(0);
                  setExpandedRowId(null);
                }}
                className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold text-slate-800"
              >
                {collections.map((c) => (
                  <option key={c.collection_id} value={c.collection_id}>
                    {c.name} ({c.unique_items.toLocaleString()} issues)
                  </option>
                ))}
              </select>

              {activeCollection && !offlinePreview && (
                <>
                  <button
                    type="button"
                    disabled={syncing}
                    onClick={() => syncInputRef.current?.click()}
                    className="rounded-lg border border-amber-300 bg-amber-50 px-3 py-1.5 text-xs font-semibold text-amber-900 hover:bg-amber-100 disabled:opacity-50"
                  >
                    {syncing ? "Syncing..." : "Sync / Update File"}
                  </button>
                  <input
                    ref={syncInputRef}
                    type="file"
                    accept=".xml,.csv,.tsv,.txt"
                    className="sr-only"
                    onChange={(e) => void handleSyncFile(e.target.files?.[0])}
                  />
                  <a
                    href={apiClient.getCollectionExportUrl(
                      activeCollection.collection_id,
                      "csv",
                      true,
                    )}
                    className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
                  >
                    Export Action CSV
                  </a>
                  <a
                    href={apiClient.getCollectionExportUrl(
                      activeCollection.collection_id,
                      "json",
                      true,
                    )}
                    className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
                  >
                    Export JSON
                  </a>
                  <button
                    type="button"
                    onClick={() => void handleDeleteCollection()}
                    className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-1.5 text-xs font-semibold text-rose-700 hover:bg-rose-100"
                  >
                    Delete
                  </button>
                </>
              )}
            </div>
          )}
        </div>

        {/* Drag-and-Drop Multi-Format Importer */}
        <div
          onDragOver={(e) => {
            e.preventDefault();
            setDragOver(true);
          }}
          onDragLeave={() => setDragOver(false)}
          onDrop={(e) => {
            e.preventDefault();
            setDragOver(false);
            const dropped = e.dataTransfer.files?.[0];
            void handleUploadFile(dropped);
          }}
          className={`mt-4 rounded-xl border-2 border-dashed p-4 transition ${
            dragOver
              ? "border-amber-500 bg-amber-50/70"
              : "border-slate-300 bg-slate-50/60"
          }`}
        >
          <div className="flex flex-col justify-between gap-3 md:flex-row md:items-center">
            <div className="space-y-1">
              <div className="text-xs font-semibold text-slate-800">
                Drop a collection file here (.xml, .csv, .tsv, .txt — max 50 MB)
              </div>
              <div className="text-[11px] text-slate-500">
                Preferred order for maximum data richness:{" "}
                <strong className="text-slate-700">1. XML</strong> (CLZ XML — Barcodes, Cover Dates, Country, Imprint, Cover Price) →{" "}
                <strong className="text-slate-700">2. CSV / TSV</strong> (League of Comic Geeks, ComicBase, CLZ CSV, spreadsheets) →{" "}
                <strong className="text-slate-700">3. TXT</strong> (shelf lists &amp; ranges).
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2.5">
              <input
                type="text"
                value={customName}
                onChange={(e) => setCustomName(e.target.value)}
                placeholder="Optional collection name"
                aria-label="Collection name"
                className="w-44 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-slate-800 placeholder:text-slate-400 focus:border-amber-500 focus:outline-none"
              />
              <label className="flex items-center gap-1.5 text-xs text-slate-700">
                <input
                  type="checkbox"
                  checked={ephemeral}
                  onChange={(e) => setEphemeral(e.target.checked)}
                  className="rounded border-slate-300"
                />
                Private / Ephemeral (24h)
              </label>
              <button
                type="button"
                disabled={uploading}
                onClick={() => fileInputRef.current?.click()}
                className="rounded-lg bg-slate-900 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-slate-800 disabled:opacity-50"
              >
                {uploading ? "Importing & Matching..." : "Choose File"}
              </button>
              <input
                ref={fileInputRef}
                type="file"
                accept=".csv,.tsv,.xml,.txt"
                className="sr-only"
                onChange={(e) => void handleUploadFile(e.target.files?.[0])}
              />
            </div>
          </div>
        </div>

        {uploadError && (
          <div
            role="alert"
            className="mt-3 rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs font-medium text-rose-800"
          >
            {uploadError}
          </div>
        )}

        {actionBanner && (
          <div className="mt-3 rounded-lg border border-emerald-200 bg-emerald-50 px-3.5 py-2.5 text-xs font-medium text-emerald-900">
            {actionBanner}
          </div>
        )}
      </section>

      {activeCollection && (
        <>
          {/* Shelf-vs-GCD Scorecard */}
          <section
            aria-label="Collection Parity Scorecard"
            className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6"
          >
            <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
              <div className="text-xs font-medium text-slate-500">
                Unique Comics
              </div>
              <div className="mt-1 text-2xl font-bold text-slate-900 tabular-nums">
                {activeCollection.unique_items.toLocaleString()}
              </div>
              <div className="mt-1 text-[11px] text-slate-500">
                {activeCollection.duplicate_copies > 0
                  ? `+${activeCollection.duplicate_copies.toLocaleString()} duplicate copies`
                  : `${activeCollection.total_rows.toLocaleString()} source rows`}
              </div>
            </div>

            <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
              <div className="text-xs font-medium text-slate-500">
                GCD Match Rate
              </div>
              <div className="mt-1 text-2xl font-bold text-emerald-700 tabular-nums">
                {activeCollection.match_rate_pct.toFixed(1)}%
              </div>
              <div className="mt-1 text-[11px] text-slate-500 tabular-nums">
                {activeCollection.match_breakdown.exact_count.toLocaleString()} exact ·{" "}
                {activeCollection.match_breakdown.likely_verify_count.toLocaleString()} verify ·{" "}
                {activeCollection.match_breakdown.unmatched_count.toLocaleString()} unmatched
              </div>
            </div>

            <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
              <div className="text-xs font-medium text-slate-500">
                GCD Backlog Hits
              </div>
              <div className="mt-1 text-2xl font-bold text-amber-600 tabular-nums">
                {activeCollection.gap_breakdown.backlog_actionable.toLocaleString()}
              </div>
              <div className="mt-1 text-[11px] text-slate-500">
                Primary-source ready (is_indexed &lt; 10)
              </div>
            </div>

            <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
              <div className="text-xs font-medium text-slate-500">
                Precision Polish Hits
              </div>
              <div className="mt-1 text-2xl font-bold text-slate-900 tabular-nums">
                {activeCollection.gap_breakdown.precision_actionable.toLocaleString()}
              </div>
              <div className="mt-1 text-[11px] text-slate-500">
                Missing page count, barcode, or creators
              </div>
            </div>

            <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
              <div className="text-xs font-medium text-slate-500">
                Quick Wins (&lt;2 min)
              </div>
              <div className="mt-1 text-2xl font-bold text-emerald-600 tabular-nums">
                {activeCollection.gap_breakdown.quick_win_count.toLocaleString()}
              </div>
              <div className="mt-1 text-[11px] text-slate-500">
                {activeCollection.gap_breakdown.missing_page_count.toLocaleString()} missing pages
              </div>
            </div>

            <button
              type="button"
              onClick={() => {
                setBarcodeReadyFilter((prev) => !prev);
                setPageOffset(0);
              }}
              className={`rounded-xl border p-4 text-left shadow-xs transition ${
                barcodeReadyFilter
                  ? "border-amber-500 bg-amber-50 ring-2 ring-amber-400"
                  : "border-slate-200 bg-white hover:border-amber-300 hover:bg-amber-50/40"
              }`}
            >
              <div className="flex items-center justify-between gap-1 text-xs font-medium text-slate-600">
                <span>Barcode-Ready (In-Hand)</span>
                {barcodeReadyFilter && (
                  <span className="rounded bg-slate-900 px-1.5 py-0.5 text-[10px] font-bold text-amber-300">
                    Active
                  </span>
                )}
              </div>
              <div className="mt-1 text-2xl font-bold text-amber-700 tabular-nums">
                {(
                  activeCollection.gap_breakdown.barcode_quick_win_count ?? 0
                ).toLocaleString()}
              </div>
              <div className="mt-1 text-[11px] text-slate-500">
                Click to filter missing GCD UPC/ISBN
              </div>
            </button>
          </section>

          {barcodeReadyFilter && (
            <div
              role="note"
              className="rounded-xl border border-amber-300 bg-amber-50 px-4 py-3 text-xs text-amber-950"
            >
              <strong>GCD Comic-in-Hand Policy Reminder:</strong> Pull your
              physical comic to verify the printed UPC/ISBN before submitting to
              GCD — third-party CLZ metadata is never auto-copied into GCD TSV
              exports.
            </div>
          )}

          {/* Parity & Discrepancy Summary Strip */}
          {discrepancyEntries.length > 0 && (
            <section className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
              <div className="mb-2 flex items-center justify-between gap-2">
                <div>
                  <h2 className="text-xs font-bold uppercase tracking-wider text-slate-700">
                    Parity & Discrepancy Breakdown (Click to filter)
                  </h2>
                </div>
                {discrepancyFilter && (
                  <button
                    type="button"
                    onClick={() => {
                      setDiscrepancyFilter("");
                      setPageOffset(0);
                    }}
                    className="text-xs font-semibold text-amber-700 hover:underline"
                  >
                    Clear discrepancy filter
                  </button>
                )}
              </div>
              <div className="flex flex-wrap gap-2">
                {discrepancyEntries.map(([field, count]) => {
                  const active = discrepancyFilter === field;
                  return (
                    <button
                      key={field}
                      type="button"
                      onClick={() => {
                        setDiscrepancyFilter((prev) =>
                          prev === field ? "" : field,
                        );
                        setPageOffset(0);
                      }}
                      className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs font-semibold transition ${
                        active
                          ? "border-slate-900 bg-slate-900 text-amber-300"
                          : "border-slate-200 bg-slate-50 text-slate-700 hover:bg-slate-100"
                      }`}
                    >
                      <span className="capitalize">
                        {field.replace(/_/g, " ")}
                      </span>
                      <span className="rounded-full bg-white/20 px-1.5 py-0.2 text-[11px] tabular-nums">
                        {count.toLocaleString()}
                      </span>
                    </button>
                  );
                })}
              </div>
            </section>
          )}

          {/* Filterable Collection & Action Queue Table */}
          <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
            <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-2">
                <input
                  type="search"
                  value={searchQuery}
                  onChange={(e) => {
                    setSearchQuery(e.target.value);
                    setPageOffset(0);
                  }}
                  placeholder="Search series, issue, box..."
                  aria-label="Search collection items"
                  className="w-52 rounded-lg border border-slate-200 bg-slate-50 px-3 py-1.5 text-xs text-slate-900 placeholder:text-slate-400 focus:border-amber-500 focus:bg-white focus:outline-none"
                />

                <select
                  aria-label="Filter by match status"
                  value={matchStatusFilter}
                  onChange={(e) => {
                    setMatchStatusFilter(e.target.value);
                    setPageOffset(0);
                  }}
                  className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-slate-700"
                >
                  <option value="">All Match Status</option>
                  <option value="exact">Exact</option>
                  <option value="likely_verify">Verify</option>
                  <option value="ambiguous">Ambiguous</option>
                  <option value="unmatched">Unmatched</option>
                </select>

                <select
                  aria-label="Filter by priority mode"
                  value={priorityModeFilter}
                  onChange={(e) => {
                    setPriorityModeFilter(e.target.value);
                    setPageOffset(0);
                  }}
                  className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-slate-700"
                >
                  <option value="">All Priority Modes</option>
                  <option value="backlog">GCD Backlog</option>
                  <option value="precision">Precision Polish</option>
                </select>

                <select
                  aria-label="Filter by effort tier"
                  value={effortFilter}
                  onChange={(e) => {
                    setEffortFilter(e.target.value);
                    setPageOffset(0);
                  }}
                  className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-slate-700"
                >
                  <option value="">All Effort Tiers</option>
                  <option value="quick_win">Quick Win</option>
                  <option value="standard">Standard</option>
                  <option value="deep_index">Deep Index</option>
                </select>

                <select
                  aria-label="Filter by publisher"
                  value={publisherFilter}
                  onChange={(e) => {
                    setPublisherFilter(e.target.value);
                    setPageOffset(0);
                  }}
                  className="max-w-44 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-slate-700"
                >
                  <option value="">All Publishers</option>
                  {publisherOptions.map(([pub, count]) => (
                    <option key={pub} value={pub}>
                      {pub} ({count})
                    </option>
                  ))}
                </select>

                {hasFilters && (
                  <button
                    type="button"
                    onClick={resetFilters}
                    className="rounded-lg border border-amber-200 bg-amber-50 px-2.5 py-1.5 text-xs font-semibold text-amber-800 hover:bg-amber-100"
                  >
                    Reset
                  </button>
                )}
              </div>

              <div className="text-xs text-slate-500 tabular-nums">
                {loadingItems
                  ? "Loading..."
                  : `Showing ${items.length} of ${totalItems.toLocaleString()}`}
              </div>
            </div>

            {items.length === 0 ? (
              <div className="rounded-xl border border-dashed border-slate-200 py-10 text-center text-sm text-slate-500">
                No collection items match the selected filters.
              </div>
            ) : (
              <div className="space-y-2.5">
                {items.map((item) => {
                  const statusBadge = MATCH_STATUS_BADGE[item.match_status];
                  const isExpanded = expandedRowId === item.item_id;
                  return (
                    <div
                      key={item.item_id}
                      className="rounded-xl border border-slate-200 bg-slate-50/40 transition hover:border-slate-300 hover:bg-white"
                    >
                      <div className="flex flex-col justify-between gap-3 p-3.5 lg:flex-row lg:items-center">
                        <div className="min-w-0 flex-1 space-y-1">
                          <div className="flex flex-wrap items-center gap-2">
                            <span
                              className={`inline-flex items-center rounded-md border px-2 py-0.5 text-[11px] font-semibold ${statusBadge.className}`}
                            >
                              {statusBadge.label} ({Math.round(item.match_confidence * 100)}%)
                            </span>

                            {item.gcd_is_indexed !== null &&
                              item.gcd_is_indexed !== undefined && (
                                <span className="rounded-md border border-slate-200 bg-white px-2 py-0.5 text-[11px] font-medium text-slate-700">
                                  GCD: {formatGcdIndexLabel(item.gcd_is_indexed)}
                                </span>
                              )}

                            {item.impact_score !== null &&
                              item.impact_score !== undefined && (
                                <span className="rounded-md bg-slate-900 px-2 py-0.5 text-[11px] font-bold text-amber-300 tabular-nums">
                                  Impact {item.impact_score.toFixed(1)}
                                </span>
                              )}

                            {item.effort_tier && (
                              <span className="rounded-md bg-emerald-50 px-2 py-0.5 text-[11px] font-semibold text-emerald-800">
                                {EFFORT_LABELS[item.effort_tier]}
                              </span>
                            )}

                            {item.barcode_quick_win && (
                              <span className="rounded-md border border-amber-300 bg-amber-50 px-2 py-0.5 text-[11px] font-semibold text-amber-900">
                                Barcode-Ready Quick Win
                              </span>
                            )}

                            {item.copy_count > 1 && (
                              <span className="rounded-md bg-sky-50 px-2 py-0.5 text-[11px] font-semibold text-sky-800">
                                {item.copy_count} copies
                              </span>
                            )}

                            {item.discrepancies.length > 0 && (
                              <span className="rounded-md bg-amber-50 px-2 py-0.5 text-[11px] font-medium text-amber-800">
                                {item.discrepancies.length} parity note
                                {item.discrepancies.length > 1 ? "s" : ""}
                              </span>
                            )}
                          </div>

                          <div className="text-sm font-semibold text-slate-900">
                            {item.series_raw} #{item.issue_raw || item.base_issue_number || "?"}{" "}
                            <span className="font-normal text-slate-500">
                              · {item.publisher_raw || item.normalized_publisher}
                              {item.release_date_raw ? ` · ${item.release_date_raw}` : ""}
                              {item.storage_box ? ` · Box: ${item.storage_box}` : ""}
                            </span>
                          </div>

                          {item.gcd_issue_id && (
                            <div className="text-xs text-slate-600">
                              GCD Match:{" "}
                              <strong className="text-slate-900">
                                {item.gcd_series_name} #{item.gcd_issue_number}
                              </strong>{" "}
                              ({item.gcd_publisher_name}
                              {item.gcd_series_year_began
                                ? `, ${item.gcd_series_year_began}`
                                : ""}
                              )
                              {item.rationale ? ` — ${item.rationale}` : ""}
                            </div>
                          )}
                        </div>

                        <div className="flex flex-wrap items-center gap-2 lg:shrink-0">
                          <button
                            type="button"
                            onClick={() =>
                              setExpandedRowId((prev) =>
                                prev === item.item_id ? null : item.item_id,
                              )
                            }
                            className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
                          >
                            {isExpanded ? "Hide Parity" : "Inspect Parity"}
                          </button>

                          {item.comics_org_url && (
                            <a
                              href={item.comics_org_url}
                              target="_blank"
                              rel="noopener noreferrer"
                              className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-amber-700 hover:bg-slate-50"
                            >
                              comics.org ↗
                            </a>
                          )}

                          {item.gcd_issue_id && (
                            <button
                              type="button"
                              disabled={openingIssueId === item.gcd_issue_id}
                              onClick={() => void handleOpenInStudio(item)}
                              className="rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-semibold text-white hover:bg-slate-800 disabled:opacity-50"
                            >
                              {openingIssueId === item.gcd_issue_id
                                ? "Opening..."
                                : "Open in 3-Pane Studio"}
                            </button>
                          )}
                        </div>
                      </div>

                      {/* Expandable Parity & Discrepancy Inspector */}
                      {isExpanded && (
                        <div className="border-t border-slate-200 bg-white p-4 text-xs space-y-4 rounded-b-xl">
                          {(item.barcode_raw ||
                            item.cover_date_raw ||
                            item.country_raw ||
                            item.imprint_raw ||
                            item.cover_price_raw ||
                            item.grade ||
                            item.story_title_raw ||
                            item.source_series_id) && (
                            <div className="flex flex-wrap items-center gap-1.5 rounded-lg border border-slate-100 bg-slate-50 px-3 py-2 text-[11px]">
                              <span className="font-semibold text-slate-600 mr-1">
                                Source Metadata:
                              </span>
                              {item.barcode_raw && (
                                <span className="rounded bg-white px-2 py-0.5 font-mono text-slate-800 border border-slate-200">
                                  Barcode: {item.barcode_raw}
                                </span>
                              )}
                              {item.cover_date_raw && (
                                <span className="rounded bg-white px-2 py-0.5 text-slate-800 border border-slate-200">
                                  Cover Date: {item.cover_date_raw}
                                </span>
                              )}
                              {item.country_raw && (
                                <span className="rounded bg-white px-2 py-0.5 text-slate-800 border border-slate-200">
                                  Country: {item.country_raw}
                                </span>
                              )}
                              {item.imprint_raw && (
                                <span className="rounded bg-white px-2 py-0.5 text-slate-800 border border-slate-200">
                                  Imprint: {item.imprint_raw}
                                </span>
                              )}
                              {item.cover_price_raw && (
                                <span className="rounded bg-white px-2 py-0.5 text-slate-800 border border-slate-200">
                                  Cover Price: {item.cover_price_raw}
                                </span>
                              )}
                              {item.grade && (
                                <span className="rounded bg-white px-2 py-0.5 text-slate-800 border border-slate-200">
                                  Grade: {item.grade}
                                </span>
                              )}
                              {item.story_title_raw && (
                                <span className="rounded bg-white px-2 py-0.5 text-slate-800 border border-slate-200">
                                  Story: {item.story_title_raw}
                                </span>
                              )}
                              {item.source_series_id && (
                                <span className="rounded bg-white px-2 py-0.5 font-mono text-slate-700 border border-slate-200">
                                  CLZ Series #{item.source_series_id}
                                </span>
                              )}
                            </div>
                          )}

                          {item.barcode_quick_win && !barcodeReadyFilter && (
                            <div className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-[11px] text-amber-950">
                              <strong>Comic-in-Hand Reminder:</strong> Pull your physical comic to verify the printed UPC/ISBN before submitting to GCD — third-party CLZ metadata is never auto-copied into GCD TSV exports.
                            </div>
                          )}

                          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
                            <div>
                              <h3 className="font-bold uppercase tracking-wider text-slate-700 text-[11px] mb-2">
                                Your File vs. GCD Listing
                              </h3>
                              {item.discrepancies.length === 0 ? (
                                <p className="text-slate-500">
                                  No formatting discrepancies detected between your file and GCD.
                                </p>
                              ) : (
                                <div className="space-y-2">
                                  {item.discrepancies.map((disc, idx) => (
                                    <div
                                      key={`${disc.field}-${idx}`}
                                      className={`rounded-lg border p-2.5 ${DISCREPANCY_BADGE[disc.severity]}`}
                                    >
                                      <div className="flex items-center justify-between font-semibold">
                                        <span className="capitalize">
                                          {disc.field.replace(/_/g, " ")}
                                        </span>
                                        <span className="uppercase text-[10px]">
                                          {disc.severity.replace(/_/g, " ")}
                                        </span>
                                      </div>
                                      <div className="mt-1 grid grid-cols-2 gap-2 text-[11px]">
                                        <div>
                                          <span className="opacity-75">Your File: </span>
                                          <strong className="font-mono">
                                            {disc.collection_value || "—"}
                                          </strong>
                                        </div>
                                        <div>
                                          <span className="opacity-75">GCD: </span>
                                          <strong className="font-mono">
                                            {disc.gcd_value || "—"}
                                          </strong>
                                        </div>
                                      </div>
                                      <p className="mt-1 text-[11px] opacity-90">
                                        {disc.explanation}
                                      </p>
                                    </div>
                                  ))}
                                </div>
                              )}
                            </div>

                            <div>
                              <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                                <h3 className="font-bold uppercase tracking-wider text-slate-700 text-[11px]">
                                  Match Reasons & Candidate Overrides
                                </h3>
                                {item.match_status === "likely_verify" &&
                                  item.gcd_issue_id && (
                                    <button
                                      type="button"
                                      disabled={confirmingSeries === item.series_raw}
                                      onClick={() =>
                                        void handleConfirmSeries(item.series_raw)
                                      }
                                      className="rounded-lg bg-slate-900 px-2.5 py-1 text-[11px] font-semibold text-amber-300 hover:bg-slate-800 disabled:opacity-50"
                                    >
                                      {confirmingSeries === item.series_raw
                                        ? "Confirming..."
                                        : "Confirm All in Series"}
                                    </button>
                                  )}
                              </div>
                              {item.match_reasons.length > 0 && (
                                <ul className="mb-3 list-disc space-y-1 pl-4 text-[11px] text-slate-600">
                                  {item.match_reasons.map((r, i) => (
                                    <li key={i}>{r}</li>
                                  ))}
                                </ul>
                              )}

                              {item.candidate_matches.length > 0 && (
                                <div className="space-y-2">
                                  <div className="text-[11px] font-semibold text-slate-700">
                                    Candidate Matches (Confirm to lock):
                                  </div>
                                  {item.candidate_matches.map((cand) => {
                                    const btnKey = `${item.item_id}:${cand.gcd_issue_id}`;
                                    return (
                                      <div
                                        key={cand.gcd_issue_id}
                                        className="flex items-center justify-between gap-2 rounded-lg border border-slate-200 bg-slate-50 p-2.5"
                                      >
                                        <div className="min-w-0">
                                          <div className="font-semibold text-slate-900">
                                            {cand.series_name} #{cand.issue_number}{" "}
                                            <span className="font-normal text-slate-500">
                                              ({cand.publisher_name}, {cand.publication_date || cand.series_year_began || "?"})
                                            </span>
                                          </div>
                                          <div className="text-[11px] text-slate-500">
                                            Confidence {Math.round(cand.confidence * 100)}% · GCD #{cand.gcd_issue_id}
                                          </div>
                                        </div>
                                        <button
                                          type="button"
                                          disabled={confirmingKey === btnKey}
                                          onClick={() =>
                                            void handleConfirmMatch(
                                              item.item_id,
                                              cand.gcd_issue_id,
                                            )
                                          }
                                          className="shrink-0 rounded-lg bg-emerald-700 px-3 py-1.5 text-[11px] font-semibold text-white hover:bg-emerald-800 disabled:opacity-50"
                                        >
                                          {confirmingKey === btnKey
                                            ? "Saving..."
                                            : "Confirm Match"}
                                        </button>
                                      </div>
                                    );
                                  })}
                                </div>
                              )}
                            </div>
                          </div>
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}

            {/* Pagination */}
            {totalItems > pageLimit && (
              <div className="mt-4 flex items-center justify-between border-t border-slate-200 pt-3 text-xs">
                <button
                  type="button"
                  disabled={pageOffset === 0}
                  onClick={() =>
                    setPageOffset((prev) => Math.max(0, prev - pageLimit))
                  }
                  className="rounded-lg border border-slate-200 px-3 py-1.5 font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-40"
                >
                  ← Previous
                </button>
                <span className="text-slate-500 tabular-nums">
                  {pageOffset + 1}–{Math.min(pageOffset + pageLimit, totalItems)} of{" "}
                  {totalItems.toLocaleString()}
                </span>
                <button
                  type="button"
                  disabled={pageOffset + pageLimit >= totalItems}
                  onClick={() => setPageOffset((prev) => prev + pageLimit)}
                  className="rounded-lg border border-slate-200 px-3 py-1.5 font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-40"
                >
                  Next →
                </button>
              </div>
            )}
          </section>
        </>
      )}
    </div>
  );
}
