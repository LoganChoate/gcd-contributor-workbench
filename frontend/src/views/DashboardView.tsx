import { useCallback, useEffect, useMemo, useState } from "react";
import { apiClient, ApiClientError } from "../api/client";
import {
  CompletenessDonutChart,
  MissingFieldBarChart,
  SnapshotTrendChart,
} from "../components/Charts";
import { ForumVerificationModal } from "../components/ForumVerificationModal";
import {
  buildSampleDraftForTarget,
  buildSampleForumRequest,
  SAMPLE_AUDIT_SUMMARY,
  SAMPLE_COLLECTION_ITEMS,
  SAMPLE_COLLECTION_SUMMARY,
  SAMPLE_DUMP_STATUS,
  SAMPLE_HISTORY,
  SAMPLE_IMPACT_TARGETS,
} from "../data/sampleData";
import type {
  AuditSnapshotHistoryPoint,
  AuditSnapshotSummary,
  CollectionSummary,
  DimensionBreakdown,
  DumpStatusResponse,
  EffortTier,
  ForumVerificationRequest,
  GapCategory,
  HarvestCacheOverview,
  HarvestedComicRecord,
  HarvesterSource,
  HarvestJobStatus,
  HarvestRunResult,
  ImpactTarget,
  IssueDraft,
  PriorityMode,
} from "../types/gcd";

interface DashboardViewProps {
  offlinePreview: boolean;
  onOpenWorkbench: (draft: IssueDraft, sourceLabel?: string) => void;
  onBackendReachable?: () => void;
}

type DrilldownTab = "publisher" | "decade" | "country";
type QueueModeFilter = "backlog" | "precision" | "all";

function formatGcdStatusBadge(isIndexed: number): {
  label: string;
  className: string;
} {
  switch (isIndexed) {
    case 10:
      return {
        label: "Full Index (10)",
        className: "bg-emerald-50 text-emerald-800 border-emerald-200",
      };
    case 2:
      return {
        label: "Partial (2)",
        className: "bg-amber-50 text-amber-800 border-amber-200",
      };
    case 3:
      return {
        label: "Partial (3)",
        className: "bg-amber-50 text-amber-800 border-amber-200",
      };
    case 1:
      return {
        label: "Cover Only (1)",
        className: "bg-orange-50 text-orange-800 border-orange-200",
      };
    default:
      return {
        label: `Skeleton (${isIndexed})`,
        className: "bg-rose-50 text-rose-800 border-rose-200",
      };
  }
}

const EFFORT_LABELS: Record<EffortTier, { label: string; className: string }> = {
  quick_win: {
    label: "Quick Win",
    className: "bg-emerald-100 text-emerald-800 border-emerald-200",
  },
  standard: {
    label: "Standard",
    className: "bg-amber-100 text-amber-800 border-amber-200",
  },
  deep_index: {
    label: "Deep Index",
    className: "bg-slate-100 text-slate-800 border-slate-200",
  },
};

export function DashboardView({
  offlinePreview,
  onOpenWorkbench,
  onBackendReachable,
}: DashboardViewProps) {
  const [summary, setSummary] = useState<AuditSnapshotSummary>(SAMPLE_AUDIT_SUMMARY);
  const [history, setHistory] = useState<AuditSnapshotHistoryPoint[]>(SAMPLE_HISTORY);
  const [targets, setTargets] = useState<ImpactTarget[]>(SAMPLE_IMPACT_TARGETS);
  const [dumpStatus, setDumpStatus] = useState<DumpStatusResponse>(SAMPLE_DUMP_STATUS);

  const [loading, setLoading] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  // Filters
  const [completenessView, setCompletenessView] = useState<
    "gcd_official" | "precision"
  >("gcd_official");
  const [drilldownTab, setDrilldownTab] = useState<DrilldownTab>("publisher");
  const [dimensionSearch, setDimensionSearch] = useState("");
  const [showAllDimensions, setShowAllDimensions] = useState(false);
  const [queueMode, setQueueMode] = useState<QueueModeFilter>("backlog");
  const [publisherFilter, setPublisherFilter] = useState("");
  const [decadeFilter, setDecadeFilter] = useState("");
  const [countryFilter, setCountryFilter] = useState("");
  const [categoryFilter, setCategoryFilter] = useState<GapCategory | "">("");
  const [effortFilter, setEffortFilter] = useState<EffortTier | "">("");

  // Collection ownership filter
  const [collections, setCollections] = useState<CollectionSummary[]>([]);
  const [onlyOwned, setOnlyOwned] = useState(false);
  const [selectedCollectionId, setSelectedCollectionId] = useState("");

  // Dump ingest controls
  const [dumpPathInput, setDumpPathInput] = useState("");
  const [ingesting, setIngesting] = useState(false);
  const [ingestFeedback, setIngestFeedback] = useState<string | null>(null);

  // Forum modal
  const [forumModalReq, setForumModalReq] =
    useState<ForumVerificationRequest | null>(null);
  const [forumLoading, setForumLoading] = useState(false);

  // Opening workbench loading state
  const [openingIssueId, setOpeningIssueId] = useState<number | null>(null);

  // Global Legal-Deposit Harvesters (Phase 2 & v2)
  const [harvestSource, setHarvestSource] =
    useState<HarvesterSource>("ndl_japan");
  const [harvestYear, setHarvestYear] = useState<number>(2025);
  const [harvestMonth, setHarvestMonth] = useState<number | null>(11);
  const [harvestLimit, setHarvestLimit] = useState<number>(25);
  const [harvestPage, setHarvestPage] = useState<number>(1);
  const [harvestQuery, setHarvestQuery] = useState<string>("");
  const [harvestTranslateTitles, setHarvestTranslateTitles] = useState(false);
  const [harvestUseCache, setHarvestUseCache] = useState(false);
  const [harvestOnlyMissing, setHarvestOnlyMissing] = useState(false);
  const [harvestRunning, setHarvestRunning] = useState(false);
  const [harvestError, setHarvestError] = useState<string | null>(null);
  const [harvestResult, setHarvestResult] = useState<HarvestRunResult | null>(
    null,
  );
  const [openingHarvestId, setOpeningHarvestId] = useState<string | null>(null);
  const [cacheOverview, setCacheOverview] =
    useState<HarvestCacheOverview | null>(null);
  const [activeHarvestJob, setActiveHarvestJob] =
    useState<HarvestJobStatus | null>(null);
  const [startingHarvestJob, setStartingHarvestJob] = useState(false);

  const loadHarvesterCacheSummary = useCallback(async () => {
    if (offlinePreview) {
      return;
    }
    try {
      const overview = await apiClient.getHarvesterCacheSummary();
      setCacheOverview(overview);
      const matchingActive = overview.active_jobs.find(
        (j) =>
          j.source === harvestSource &&
          j.year === harvestYear &&
          (j.status === "queued" || j.status === "running"),
      );
      if (matchingActive) {
        setActiveHarvestJob(matchingActive);
      }
    } catch {
      // Cache summary is optional when backend/harvester cache is unavailable
    }
  }, [offlinePreview, harvestSource, harvestYear]);

  useEffect(() => {
    void loadHarvesterCacheSummary();
  }, [loadHarvesterCacheSummary]);

  useEffect(() => {
    if (
      !activeHarvestJob ||
      (activeHarvestJob.status !== "queued" &&
        activeHarvestJob.status !== "running")
    ) {
      return;
    }
    const timer = window.setInterval(() => {
      void apiClient
        .getHarvestJobStatus(activeHarvestJob.job_id)
        .then((updated) => {
          setActiveHarvestJob(updated);
          if (
            updated.status === "completed" ||
            updated.status === "cancelled" ||
            updated.status === "failed"
          ) {
            void loadHarvesterCacheSummary();
          }
        })
        .catch(() => {
          // Keep polling on transient error
        });
    }, 2000);
    return () => window.clearInterval(timer);
  }, [activeHarvestJob, loadHarvesterCacheSummary]);

  const currentCacheEntry = useMemo(
    () =>
      cacheOverview?.entries.find(
        (e) => e.source === harvestSource && e.year === harvestYear,
      ) ?? null,
    [cacheOverview, harvestSource, harvestYear],
  );

  const handleRunHarvester = async (opts?: {
    page?: number;
    useCache?: boolean;
    onlyMissing?: boolean;
    translateTitles?: boolean;
  }) => {
    const targetPage = opts?.page ?? 1;
    const targetUseCache = opts?.useCache ?? harvestUseCache;
    const targetOnlyMissing = opts?.onlyMissing ?? harvestOnlyMissing;
    const targetTranslate = opts?.translateTitles ?? harvestTranslateTitles;
    setHarvestRunning(true);
    setHarvestError(null);
    try {
      const res = targetUseCache
        ? await apiClient.browseHarvesterCache({
            source: harvestSource,
            year: harvestYear,
            page: targetPage,
            limit: harvestLimit,
            query: harvestQuery.trim() || undefined,
            only_missing: targetOnlyMissing,
            translate_titles: targetTranslate,
          })
        : await apiClient.runHarvester({
            source: harvestSource,
            year: harvestYear,
            month: harvestSource === "ndl_japan" ? harvestMonth : null,
            limit: harvestLimit,
            page: targetPage,
            query: harvestQuery.trim(),
            translate_titles: targetTranslate,
            use_cache: false,
            only_missing: targetOnlyMissing,
          });
      setHarvestPage(res.page ?? targetPage);
      setHarvestResult(res);
    } catch (err) {
      setHarvestError(
        err instanceof Error
          ? err.message
          : "Harvester request failed. Check network or backend status.",
      );
    } finally {
      setHarvestRunning(false);
    }
  };

  const handleStartHarvestJob = async () => {
    setStartingHarvestJob(true);
    setHarvestError(null);
    try {
      const job = await apiClient.startHarvestJob({
        source: harvestSource,
        year: harvestYear,
        page_size: 100,
      });
      setActiveHarvestJob(job);
    } catch (err) {
      setHarvestError(
        err instanceof Error
          ? err.message
          : "Failed to start full-year cache sync job.",
      );
    } finally {
      setStartingHarvestJob(false);
    }
  };

  const handleCancelHarvestJob = async () => {
    if (!activeHarvestJob) {
      return;
    }
    try {
      const cancelled = await apiClient.cancelHarvestJob(activeHarvestJob.job_id);
      setActiveHarvestJob(cancelled);
      void loadHarvesterCacheSummary();
    } catch (err) {
      setHarvestError(
        err instanceof Error
          ? err.message
          : "Failed to cancel background harvest job.",
      );
    }
  };

  const handleOpenHarvestedDraft = async (record: HarvestedComicRecord) => {
    setOpeningHarvestId(record.source_record_id);
    try {
      const draft = await apiClient.harvestedToDraft(record);
      onOpenWorkbench(
        draft,
        `${record.series_title || record.title} (${record.source === "ndl_japan" ? "NDL Japan" : "BnF France"})`,
      );
    } catch (err) {
      setHarvestError(
        err instanceof Error
          ? err.message
          : "Failed to build draft from harvested record.",
      );
    } finally {
      setOpeningHarvestId(null);
    }
  };

  const loadDashboard = useCallback(async () => {
    setLoading(true);
    setErrorMsg(null);
    try {
      const [latestRes, historyRes, statusRes, collectionsRes] = await Promise.all([
        apiClient.getAuditLatest(),
        apiClient.getAuditHistory(),
        apiClient.getDumpStatus(),
        apiClient.listCollections().catch(() => [] as CollectionSummary[]),
      ]);
      setSummary(latestRes);
      setHistory(historyRes);
      setDumpStatus(statusRes);
      setCollections(collectionsRes);
      if (collectionsRes.length > 0) {
        setSelectedCollectionId((prev) =>
          prev && collectionsRes.some((c) => c.collection_id === prev)
            ? prev
            : collectionsRes[0].collection_id,
        );
      }
      onBackendReachable?.();
    } catch (err) {
      if (err instanceof ApiClientError && err.isNetworkError) {
        setSummary(SAMPLE_AUDIT_SUMMARY);
        setHistory(SAMPLE_HISTORY);
        setDumpStatus(SAMPLE_DUMP_STATUS);
        setCollections([SAMPLE_COLLECTION_SUMMARY]);
        setSelectedCollectionId(SAMPLE_COLLECTION_SUMMARY.collection_id);
      } else {
        setErrorMsg(
          err instanceof Error
            ? err.message
            : "Failed to load audit dashboard data.",
        );
      }
    } finally {
      setLoading(false);
    }
  }, [onBackendReachable]);

  const loadTargets = useCallback(async () => {
    if (offlinePreview) {
      return;
    }
    try {
      const res = await apiClient.getAuditTargets({
        publisher: publisherFilter || undefined,
        decade: decadeFilter || undefined,
        country: countryFilter || undefined,
        category: categoryFilter || undefined,
        effort: effortFilter || undefined,
        mode: queueMode,
        collection_id:
          onlyOwned && selectedCollectionId ? selectedCollectionId : undefined,
        limit: 50,
        offset: 0,
      });
      setTargets(res);
    } catch (err) {
      if (err instanceof ApiClientError && err.isNetworkError) {
        setTargets(SAMPLE_IMPACT_TARGETS);
      }
    }
  }, [
    offlinePreview,
    publisherFilter,
    decadeFilter,
    countryFilter,
    categoryFilter,
    effortFilter,
    queueMode,
    onlyOwned,
    selectedCollectionId,
  ]);

  useEffect(() => {
    void loadDashboard();
  }, [loadDashboard]);

  useEffect(() => {
    void loadTargets();
  }, [loadTargets]);

  const filteredTargets = useMemo(() => {
    const hasCustomFilters = Boolean(
      publisherFilter ||
        decadeFilter ||
        countryFilter ||
        categoryFilter ||
        effortFilter ||
        (onlyOwned && selectedCollectionId),
    );

    let source: ImpactTarget[];
    if (offlinePreview) {
      if (queueMode === "backlog") {
        source = summary.top_backlog_targets?.length
          ? summary.top_backlog_targets
          : SAMPLE_IMPACT_TARGETS.filter((t) => t.priority_mode === "backlog");
      } else if (queueMode === "precision") {
        source = summary.top_precision_targets?.length
          ? summary.top_precision_targets
          : SAMPLE_IMPACT_TARGETS.filter((t) => t.priority_mode === "precision");
      } else {
        source = SAMPLE_IMPACT_TARGETS;
      }
    } else if (!hasCustomFilters) {
      if (queueMode === "backlog" && summary.top_backlog_targets?.length) {
        source = summary.top_backlog_targets;
      } else if (
        queueMode === "precision" &&
        summary.top_precision_targets?.length
      ) {
        source = summary.top_precision_targets;
      } else {
        source = targets;
      }
    } else {
      source = targets;
    }

    return source.filter((t) => {
      if (
        queueMode !== "all" &&
        t.priority_mode !== (queueMode as PriorityMode)
      ) {
        return false;
      }
      if (!offlinePreview && hasCustomFilters) {
        return true;
      }
      if (publisherFilter) {
        const pf = publisherFilter.toLowerCase();
        const matchedPub = summary.by_publisher.find(
          (p) => p.key.toLowerCase() === pf || p.label.toLowerCase() === pf,
        );
        const pubName = t.publisher_name.toLowerCase();
        const matchesDirect = pubName === pf || pubName.includes(pf);
        const matchesDim = matchedPub
          ? pubName === matchedPub.label.toLowerCase() ||
            pubName.includes(matchedPub.label.toLowerCase()) ||
            matchedPub.label.toLowerCase().includes(pubName)
          : false;
        if (!matchesDirect && !matchesDim) return false;
      }
      if (decadeFilter) {
        const decadeNum = Number.parseInt(decadeFilter, 10);
        if (!Number.isNaN(decadeNum) && t.year) {
          const tDecade = Math.floor(t.year / 10) * 10;
          if (tDecade !== decadeNum) return false;
        }
      }
      if (countryFilter) {
        const cf = countryFilter.toLowerCase();
        const matchCode = (t.country_code || "").toLowerCase() === cf;
        const matchName = (t.country_name || "").toLowerCase() === cf;
        if (!matchCode && !matchName) return false;
      }
      if (categoryFilter && !t.missing_categories.includes(categoryFilter)) {
        return false;
      }
      if (onlyOwned && selectedCollectionId) {
        const ownedIds = new Set(
          SAMPLE_COLLECTION_ITEMS.map((item) => item.gcd_issue_id).filter(
            (id): id is number => Boolean(id),
          ),
        );
        if (!ownedIds.has(t.gcd_issue_id)) return false;
      }
      if (effortFilter && t.effort_tier !== effortFilter) {
        return false;
      }
      return true;
    });
  }, [
    offlinePreview,
    targets,
    summary.top_backlog_targets,
    summary.top_precision_targets,
    summary.by_publisher,
    queueMode,
    publisherFilter,
    decadeFilter,
    countryFilter,
    categoryFilter,
    effortFilter,
    onlyOwned,
    selectedCollectionId,
  ]);

  const activeDimensions: DimensionBreakdown[] = useMemo(() => {
    if (drilldownTab === "publisher") return summary.by_publisher;
    if (drilldownTab === "decade") return summary.by_decade;
    return summary.by_country;
  }, [drilldownTab, summary]);

  const filteredDimensions: DimensionBreakdown[] = useMemo(() => {
    const q = dimensionSearch.trim().toLowerCase();
    if (!q) return activeDimensions;
    return activeDimensions.filter(
      (d) =>
        d.label.toLowerCase().includes(q) || d.key.toLowerCase().includes(q),
    );
  }, [activeDimensions, dimensionSearch]);

  const visibleDimensions: DimensionBreakdown[] = useMemo(() => {
    if (dimensionSearch.trim() || showAllDimensions) {
      return filteredDimensions;
    }
    return filteredDimensions.slice(0, 12);
  }, [filteredDimensions, dimensionSearch, showAllDimensions]);

  const handleDimensionClick = (item: DimensionBreakdown) => {
    if (item.dimension === "publisher") {
      setPublisherFilter((prev) =>
        prev === item.key || prev === item.label ? "" : item.key,
      );
    } else if (item.dimension === "decade") {
      setDecadeFilter((prev) => (prev === item.key ? "" : item.key));
    } else if (item.dimension === "country") {
      setCountryFilter((prev) =>
        prev === item.key || prev === item.label ? "" : item.key,
      );
    }
  };

  const handleIndexNow = async (target: ImpactTarget) => {
    setOpeningIssueId(target.gcd_issue_id);
    try {
      const draft = await apiClient.getIssueDraft(target.gcd_issue_id);
      onOpenWorkbench(
        draft,
        `${target.series_name} #${target.issue_number}`,
      );
    } catch {
      const fallback = buildSampleDraftForTarget(target);
      onOpenWorkbench(
        fallback,
        `${target.series_name} #${target.issue_number} (Offline Preview)`,
      );
    } finally {
      setOpeningIssueId(null);
    }
  };

  const handleRequestVerification = async (target: ImpactTarget) => {
    setForumLoading(true);
    setForumModalReq(null);
    try {
      const res = await apiClient.createForumVerificationRequest(
        target.gcd_issue_id,
      );
      setForumModalReq(res);
    } catch {
      setForumModalReq(buildSampleForumRequest(target));
    } finally {
      setForumLoading(false);
    }
  };

  const handleIngestDump = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!dumpPathInput.trim()) return;
    setIngesting(true);
    setIngestFeedback(null);
    try {
      const res = await apiClient.ingestDump({ dump_path: dumpPathInput.trim() });
      setDumpStatus(res);
      setIngestFeedback(res.message || "Dump ingestion started.");
      void loadDashboard();
    } catch (err) {
      setIngestFeedback(
        err instanceof Error ? err.message : "Unable to ingest dump.",
      );
    } finally {
      setIngesting(false);
    }
  };

  const clearFilters = () => {
    setPublisherFilter("");
    setDecadeFilter("");
    setCountryFilter("");
    setCategoryFilter("");
    setEffortFilter("");
    setOnlyOwned(false);
  };

  const hasActiveFilters = Boolean(
    publisherFilter ||
      decadeFilter ||
      countryFilter ||
      categoryFilter ||
      effortFilter ||
      onlyOwned,
  );

  const official = summary.gcd_official_status;
  const activeCompletenessView = official ? completenessView : "precision";
  const officialPartialCount = official
    ? official.partial_no_pages_2 +
      official.partial_ten_percent_3 +
      official.cover_only_1
    : 0;

  const activeOverallPct =
    activeCompletenessView === "gcd_official" && official
      ? official.gcd_full_index_pct
      : summary.overall_completeness_pct;
  const activeCompleteCount =
    activeCompletenessView === "gcd_official" && official
      ? official.full_index_10
      : summary.complete_issues;
  const activePartialCount =
    activeCompletenessView === "gcd_official" && official
      ? officialPartialCount
      : summary.partial_issues;
  const activeSkeletonCount =
    activeCompletenessView === "gcd_official" && official
      ? official.skeleton_0
      : summary.skeleton_issues;

  const comparisonCaption = official
    ? activeCompletenessView === "gcd_official"
      ? `Gold-Standard Precision (strict page/barcode/creator/synopsis): ${summary.overall_completeness_pct.toFixed(1)}% (${summary.complete_issues.toLocaleString()} issues)`
      : `GCD Official Full Index (is_indexed = 10): ${official.gcd_full_index_pct.toFixed(1)}% (${official.full_index_10.toLocaleString()} issues)`
    : null;

  return (
    <div className="space-y-6">
      {/* Top KPI Cards */}
      <section aria-label="Completeness Overview" className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h1 className="text-sm font-semibold text-slate-900">
              Overall Completeness
            </h1>
            {comparisonCaption && (
              <p className="text-xs text-slate-500">{comparisonCaption}</p>
            )}
          </div>

          {official && (
            <div
              className="inline-flex rounded-lg border border-slate-200 bg-white p-1 shadow-xs"
              role="group"
              aria-label="Overall completeness metric mode"
            >
              <button
                type="button"
                onClick={() => setCompletenessView("gcd_official")}
                className={`rounded-md px-3 py-1.5 text-xs font-semibold transition ${
                  activeCompletenessView === "gcd_official"
                    ? "bg-slate-900 text-amber-300 shadow-xs"
                    : "text-slate-600 hover:text-slate-900"
                }`}
              >
                GCD Official (is_indexed)
              </button>
              <button
                type="button"
                onClick={() => setCompletenessView("precision")}
                className={`rounded-md px-3 py-1.5 text-xs font-semibold transition ${
                  activeCompletenessView === "precision"
                    ? "bg-slate-900 text-amber-300 shadow-xs"
                    : "text-slate-600 hover:text-slate-900"
                }`}
              >
                Gold-Standard Precision
              </button>
            </div>
          )}
        </div>

        <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
          <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
            <div className="text-xs font-medium text-slate-500">
              Overall Completeness
            </div>
            <div className="mt-1 text-2xl font-bold text-slate-900 tabular-nums">
              {activeOverallPct.toFixed(1)}%
            </div>
            <div className="mt-1 text-[11px] text-slate-500">
              {activeCompletenessView === "gcd_official"
                ? `${activeCompleteCount.toLocaleString()} · GCD Official Full Index (is_indexed = 10)`
                : `${activeCompleteCount.toLocaleString()} · Gold-Standard Complete`}
            </div>
          </div>

          <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
            <div className="text-xs font-medium text-slate-500">
              Total Issues
            </div>
            <div className="mt-1 text-2xl font-bold text-slate-900 tabular-nums">
              {summary.total_issues.toLocaleString()}
            </div>
            <div className="mt-1 text-[11px] text-slate-500">
              {summary.total_series.toLocaleString()} series
            </div>
          </div>

          <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
            <div className="text-xs font-medium text-slate-500">
              {activeCompletenessView === "gcd_official"
                ? "Partial / Cover (1–3)"
                : "Partial Issues"}
            </div>
            <div className="mt-1 text-2xl font-bold text-amber-600 tabular-nums">
              {activePartialCount.toLocaleString()}
            </div>
            <div className="mt-1 text-[11px] text-slate-500">
              {activeCompletenessView === "gcd_official"
                ? "is_indexed = 1, 2, or 3"
                : "Missing high-precision fields"}
            </div>
          </div>

          <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
            <div className="text-xs font-medium text-slate-500">
              {activeCompletenessView === "gcd_official"
                ? "Skeleton (0)"
                : "Skeleton / Unindexed"}
            </div>
            <div className="mt-1 text-2xl font-bold text-rose-600 tabular-nums">
              {activeSkeletonCount.toLocaleString()}
            </div>
            <div className="mt-1 text-[11px] text-slate-500">
              {activeCompletenessView === "gcd_official"
                ? "is_indexed = 0"
                : "0 sequences or unindexed"}
            </div>
          </div>

          <div className="col-span-2 rounded-xl border border-slate-200 bg-white p-4 shadow-xs sm:col-span-1">
            <div className="text-xs font-medium text-slate-500">
              Publishers & Stories
            </div>
            <div className="mt-1 text-2xl font-bold text-slate-900 tabular-nums">
              {summary.total_publishers.toLocaleString()}
            </div>
            <div className="mt-1 text-[11px] text-slate-500">
              {summary.total_stories.toLocaleString()} story sequences
            </div>
          </div>
        </div>
      </section>

      {errorMsg && (
        <div
          role="alert"
          className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800"
        >
          {errorMsg}
        </div>
      )}

      {/* Dual Completeness Comparison: GCD Official Index Status vs Gold-Standard Precision */}
      {summary.gcd_official_status && (
        <section
          aria-label="Dual Completeness Comparison"
          className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs"
        >
          <div className="mb-4 flex flex-col justify-between gap-2 sm:flex-row sm:items-center">
            <div>
              <h2 className="text-sm font-semibold text-slate-900">
                Dual Completeness Comparison: GCD Official Status vs. Gold-Standard Precision
              </h2>
              <p className="text-xs text-slate-500">
                GCD Official <code className="rounded bg-slate-100 px-1 py-0.5 font-mono text-[11px]">is_indexed</code> tracks basic indexing progress, while Gold-Standard Precision enforces page reconciliation, barcodes/ISBNs, indicia publisher, linked creators, and synopses.
              </p>
            </div>
          </div>

          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            {/* GCD Official Index Status */}
            <div className="rounded-xl border border-slate-200 bg-slate-50/60 p-4">
              <div className="flex items-center justify-between">
                <span className="text-xs font-bold uppercase tracking-wider text-slate-700">
                  GCD Official Index Status
                </span>
                <span className="text-sm font-bold text-emerald-700 tabular-nums">
                  {summary.gcd_official_status.gcd_full_index_pct.toFixed(1)}% Full Index (10)
                </span>
              </div>

              <div className="mt-2.5 flex h-3 w-full overflow-hidden rounded-full bg-slate-200">
                <div
                  className="bg-emerald-600"
                  style={{
                    width: `${summary.gcd_official_status.gcd_full_index_pct}%`,
                  }}
                  title={`Full Index (10): ${summary.gcd_official_status.gcd_full_index_pct.toFixed(1)}%`}
                />
                <div
                  className="bg-amber-500"
                  style={{
                    width: `${summary.gcd_official_status.gcd_partial_pct}%`,
                  }}
                  title={`Partial / Cover Only (1/2/3): ${summary.gcd_official_status.gcd_partial_pct.toFixed(1)}%`}
                />
                <div
                  className="bg-rose-500"
                  style={{
                    width: `${summary.gcd_official_status.gcd_skeleton_pct}%`,
                  }}
                  title={`Skeleton (0): ${summary.gcd_official_status.gcd_skeleton_pct.toFixed(1)}%`}
                />
              </div>

              <div className="mt-3 grid grid-cols-2 gap-2 text-xs sm:grid-cols-4">
                <div className="rounded-lg bg-white p-2 border border-slate-200">
                  <div className="text-[11px] text-slate-500">Full Index (10)</div>
                  <div className="mt-0.5 font-bold text-emerald-700 tabular-nums">
                    {summary.gcd_official_status.full_index_10.toLocaleString()}
                  </div>
                </div>
                <div className="rounded-lg bg-white p-2 border border-slate-200">
                  <div className="text-[11px] text-slate-500">Partial (2/3)</div>
                  <div className="mt-0.5 font-bold text-amber-700 tabular-nums">
                    {(
                      summary.gcd_official_status.partial_no_pages_2 +
                      summary.gcd_official_status.partial_ten_percent_3
                    ).toLocaleString()}
                  </div>
                </div>
                <div className="rounded-lg bg-white p-2 border border-slate-200">
                  <div className="text-[11px] text-slate-500">Cover Only (1)</div>
                  <div className="mt-0.5 font-bold text-orange-700 tabular-nums">
                    {summary.gcd_official_status.cover_only_1.toLocaleString()}
                  </div>
                </div>
                <div className="rounded-lg bg-white p-2 border border-slate-200">
                  <div className="text-[11px] text-slate-500">Skeleton (0)</div>
                  <div className="mt-0.5 font-bold text-rose-700 tabular-nums">
                    {summary.gcd_official_status.skeleton_0.toLocaleString()}
                  </div>
                </div>
              </div>
            </div>

            {/* Gold-Standard Precision */}
            <div className="rounded-xl border border-slate-200 bg-slate-50/60 p-4">
              <div className="flex items-center justify-between">
                <span className="text-xs font-bold uppercase tracking-wider text-slate-700">
                  Gold-Standard Precision
                </span>
                <span className="text-sm font-bold text-slate-900 tabular-nums">
                  {summary.overall_completeness_pct.toFixed(1)}% Complete
                </span>
              </div>

              {(() => {
                const total = Math.max(summary.total_issues, 1);
                const compPct = (summary.complete_issues / total) * 100;
                const partPct = (summary.partial_issues / total) * 100;
                const skelPct = (summary.skeleton_issues / total) * 100;
                return (
                  <div className="mt-2.5 flex h-3 w-full overflow-hidden rounded-full bg-slate-200">
                    <div
                      className="bg-emerald-600"
                      style={{ width: `${compPct}%` }}
                      title={`Complete: ${compPct.toFixed(1)}%`}
                    />
                    <div
                      className="bg-amber-500"
                      style={{ width: `${partPct}%` }}
                      title={`Partial: ${partPct.toFixed(1)}%`}
                    />
                    <div
                      className="bg-rose-500"
                      style={{ width: `${skelPct}%` }}
                      title={`Skeleton: ${skelPct.toFixed(1)}%`}
                    />
                  </div>
                );
              })()}

              <div className="mt-3 grid grid-cols-3 gap-2 text-xs">
                <div className="rounded-lg bg-white p-2 border border-slate-200">
                  <div className="text-[11px] text-slate-500">Complete</div>
                  <div className="mt-0.5 font-bold text-emerald-700 tabular-nums">
                    {summary.complete_issues.toLocaleString()}
                  </div>
                </div>
                <div className="rounded-lg bg-white p-2 border border-slate-200">
                  <div className="text-[11px] text-slate-500">Partial</div>
                  <div className="mt-0.5 font-bold text-amber-700 tabular-nums">
                    {summary.partial_issues.toLocaleString()}
                  </div>
                </div>
                <div className="rounded-lg bg-white p-2 border border-slate-200">
                  <div className="text-[11px] text-slate-500">Skeleton</div>
                  <div className="mt-0.5 font-bold text-rose-700 tabular-nums">
                    {summary.skeleton_issues.toLocaleString()}
                  </div>
                </div>
              </div>
            </div>
          </div>
        </section>
      )}

      {/* Charts Grid */}
      <section className="grid grid-cols-1 gap-5 lg:grid-cols-12">
        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs lg:col-span-5">
          <div className="mb-4 flex items-center justify-between">
            <div>
              <h2 className="text-sm font-semibold text-slate-900">
                Issue Completeness Breakdown
              </h2>
              <p className="text-[11px] text-slate-500">
                {activeCompletenessView === "gcd_official"
                  ? "GCD Official (is_indexed)"
                  : "Gold-Standard Precision"}
              </p>
            </div>
            <span className="text-xs text-slate-500">
              {summary.dump_date ?? "Latest snapshot"}
            </span>
          </div>
          <CompletenessDonutChart
            complete={activeCompleteCount}
            partial={activePartialCount}
            skeleton={activeSkeletonCount}
            overallPct={activeOverallPct}
            labels={
              activeCompletenessView === "gcd_official"
                ? {
                    complete: "Full Index (10)",
                    partial: "Partial / Cover (1–3)",
                    skeleton: "Skeleton (0)",
                    centerCaption: "Full Index",
                  }
                : {
                    complete: "Complete",
                    partial: "Partial",
                    skeleton: "Skeleton",
                    centerCaption: "Complete",
                  }
            }
          />
          {comparisonCaption && (
            <p className="mt-3 border-t border-slate-100 pt-2.5 text-[11px] text-slate-500">
              {comparisonCaption}
            </p>
          )}
        </div>

        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs lg:col-span-7">
          <div className="mb-4 flex items-center justify-between">
            <h2 className="text-sm font-semibold text-slate-900">
              Completeness Trend Across Dump Snapshots
            </h2>
            <button
              type="button"
              onClick={() => void loadDashboard()}
              disabled={loading}
              className="rounded-lg border border-slate-200 px-2.5 py-1 text-xs font-medium text-slate-600 hover:bg-slate-50 disabled:opacity-50"
            >
              {loading ? "Refreshing..." : "Refresh"}
            </button>
          </div>
          <SnapshotTrendChart history={history} />
        </div>
      </section>

      {/* Missing-Field Breakdown + Dimension Drilldown */}
      <section className="grid grid-cols-1 gap-5 lg:grid-cols-12">
        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs lg:col-span-5">
          <div className="mb-3 flex items-center justify-between">
            <div>
              <h2 className="text-sm font-semibold text-slate-900">
                Missing-Field Breakdown
              </h2>
              <p className="text-xs text-slate-500">
                Click a bar to filter the Impact Queue
              </p>
            </div>
            {categoryFilter && (
              <button
                type="button"
                onClick={() => setCategoryFilter("")}
                className="text-xs font-medium text-amber-700 hover:underline"
              >
                Clear
              </button>
            )}
          </div>
          <MissingFieldBarChart
            gaps={summary.field_gaps}
            selectedCategory={categoryFilter}
            onSelectCategory={setCategoryFilter}
          />
        </div>

        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs lg:col-span-7">
          <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-sm font-semibold text-slate-900">
                Dimension Drilldown
              </h2>
              <p className="text-xs text-slate-500">
                Click any publisher, decade, or country card below to filter the Impact Queue (click again to clear)
              </p>
            </div>
            <div className="inline-flex rounded-lg bg-slate-100 p-1">
              {(["publisher", "decade", "country"] as const).map((tab) => (
                <button
                  key={tab}
                  type="button"
                  onClick={() => {
                    setDrilldownTab(tab);
                    setDimensionSearch("");
                    setShowAllDimensions(false);
                  }}
                  className={`rounded-md px-3 py-1 text-xs font-semibold capitalize transition ${
                    drilldownTab === tab
                      ? "bg-white text-slate-900 shadow-xs"
                      : "text-slate-600 hover:text-slate-900"
                  }`}
                >
                  {tab}
                </button>
              ))}
            </div>
          </div>

          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <div className="relative flex-1 min-w-[200px]">
              <input
                type="search"
                value={dimensionSearch}
                onChange={(e) => setDimensionSearch(e.target.value)}
                placeholder={`Search ${drilldownTab}s (e.g. native or English/phonetic name)...`}
                aria-label={`Search ${drilldownTab}s`}
                className="w-full rounded-lg border border-slate-200 bg-slate-50 px-3 py-1.5 text-xs text-slate-800 placeholder:text-slate-400 focus:border-amber-500 focus:bg-white focus:outline-none"
              />
            </div>
            <div className="flex items-center gap-2 text-[11px] text-slate-500 tabular-nums">
              <span>
                Showing {visibleDimensions.length} of{" "}
                {filteredDimensions.length}
              </span>
              {!dimensionSearch.trim() && filteredDimensions.length > 12 && (
                <button
                  type="button"
                  onClick={() => setShowAllDimensions((prev) => !prev)}
                  className="font-semibold text-amber-700 hover:underline"
                >
                  {showAllDimensions ? "Show top 12" : "Show all"}
                </button>
              )}
            </div>
          </div>

          {visibleDimensions.length === 0 ? (
            <div className="rounded-xl border border-dashed border-slate-200 py-8 text-center text-xs text-slate-500">
              No {drilldownTab}s match &ldquo;{dimensionSearch}&rdquo;.
            </div>
          ) : (
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              {visibleDimensions.map((dim) => {
                const isSelected =
                  (dim.dimension === "publisher" &&
                    (publisherFilter === dim.key ||
                      publisherFilter === dim.label)) ||
                  (dim.dimension === "decade" && decadeFilter === dim.key) ||
                  (dim.dimension === "country" &&
                    (countryFilter === dim.key || countryFilter === dim.label));

                return (
                  <button
                    key={`${dim.dimension}-${dim.key}`}
                    type="button"
                    onClick={() => handleDimensionClick(dim)}
                    className={`rounded-xl border p-3.5 text-left transition ${
                      isSelected
                        ? "border-amber-500 bg-amber-50/70 ring-1 ring-amber-400"
                        : "border-slate-200 bg-slate-50/50 hover:border-slate-300 hover:bg-slate-50"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-sm font-semibold text-slate-900">
                        {dim.label}
                      </span>
                      <span className="shrink-0 text-sm font-bold text-slate-900 tabular-nums">
                        {dim.completeness_pct.toFixed(1)}%
                      </span>
                    </div>
                    <div className="mt-2 h-2 w-full overflow-hidden rounded-full bg-slate-200">
                      <div
                        className="h-full rounded-full bg-emerald-600"
                        style={{ width: `${dim.completeness_pct}%` }}
                      />
                    </div>
                    <div className="mt-2 flex items-center justify-between text-[11px] text-slate-500 tabular-nums">
                      <span>{dim.total_issues.toLocaleString()} issues</span>
                      <span>
                        {dim.skeleton_issues.toLocaleString()} skeleton
                      </span>
                    </div>
                  </button>
                );
              })}
            </div>
          )}
        </div>
      </section>

      {/* Highest-Value Contribution Impact Queue */}
      <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
        <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-base font-semibold text-slate-900">
              Highest-Value Contribution Impact Queue
            </h2>
            <p className="text-xs text-slate-500">
              Ranked by series completion leverage, collector demand, and effort tier
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {/* Backlog vs. Precision Mode Toggle */}
            <div
              className="inline-flex rounded-lg bg-slate-100 p-1"
              role="group"
              aria-label="Queue priority mode"
            >
              {(
                [
                  { id: "backlog", label: "GCD Backlog" },
                  { id: "precision", label: "Precision Polish" },
                  { id: "all", label: "All" },
                ] as const
              ).map((m) => (
                <button
                  key={m.id}
                  type="button"
                  onClick={() => setQueueMode(m.id)}
                  className={`rounded-md px-3 py-1 text-xs font-semibold transition ${
                    queueMode === m.id
                      ? "bg-slate-900 text-amber-300 shadow-xs"
                      : "text-slate-600 hover:text-slate-900"
                  }`}
                >
                  {m.label}
                </button>
              ))}
            </div>

            <select
              aria-label="Filter by publisher"
              value={publisherFilter}
              onChange={(e) => setPublisherFilter(e.target.value)}
              className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-slate-700"
            >
              <option value="">All Publishers</option>
              {summary.by_publisher.map((p) => (
                <option key={p.key} value={p.key}>
                  {p.label}
                </option>
              ))}
            </select>

            <select
              aria-label="Filter by decade"
              value={decadeFilter}
              onChange={(e) => setDecadeFilter(e.target.value)}
              className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-slate-700"
            >
              <option value="">All Decades</option>
              {summary.by_decade.map((d) => (
                <option key={d.key} value={d.key}>
                  {d.label}
                </option>
              ))}
            </select>

            <select
              aria-label="Filter by country"
              value={countryFilter}
              onChange={(e) => setCountryFilter(e.target.value)}
              className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-slate-700"
            >
              <option value="">All Countries</option>
              {summary.by_country.map((c) => (
                <option key={c.key} value={c.key}>
                  {c.label}
                </option>
              ))}
            </select>

            <select
              aria-label="Filter by effort tier"
              value={effortFilter}
              onChange={(e) =>
                setEffortFilter(e.target.value as EffortTier | "")
              }
              className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-slate-700"
            >
              <option value="">All Effort Tiers</option>
              <option value="quick_win">Quick Win</option>
              <option value="standard">Standard</option>
              <option value="deep_index">Deep Index</option>
            </select>

            {collections.length > 0 && (
              <div className="flex flex-wrap items-center gap-1.5 rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1">
                <label className="flex cursor-pointer items-center gap-1.5 text-xs font-semibold text-slate-800">
                  <input
                    type="checkbox"
                    checked={onlyOwned}
                    onChange={(e) => setOnlyOwned(e.target.checked)}
                    className="rounded border-slate-300 text-amber-600 focus:ring-amber-500"
                  />
                  Only Comics I Own
                </label>
                {onlyOwned && collections.length > 1 && (
                  <select
                    aria-label="Select owned collection"
                    value={selectedCollectionId}
                    onChange={(e) => setSelectedCollectionId(e.target.value)}
                    className="rounded border border-slate-200 bg-white px-2 py-0.5 text-[11px] text-slate-700"
                  >
                    {collections.map((c) => (
                      <option key={c.collection_id} value={c.collection_id}>
                        {c.name}
                      </option>
                    ))}
                  </select>
                )}
              </div>
            )}

            {hasActiveFilters && (
              <button
                type="button"
                onClick={clearFilters}
                className="rounded-lg border border-amber-200 bg-amber-50 px-2.5 py-1.5 text-xs font-semibold text-amber-800 hover:bg-amber-100"
              >
                Reset Filters
              </button>
            )}
          </div>
        </div>

        {filteredTargets.length === 0 ? (
          <div className="rounded-xl border border-dashed border-slate-200 py-10 text-center text-sm text-slate-500">
            No impact targets match the selected filters.
          </div>
        ) : (
          <div className="space-y-3">
            {filteredTargets.map((target) => {
              const effort = EFFORT_LABELS[target.effort_tier];
              const gcdStatus = formatGcdStatusBadge(target.gcd_is_indexed);
              return (
                <div
                  key={target.gcd_issue_id}
                  className="flex flex-col justify-between gap-4 rounded-xl border border-slate-200 bg-slate-50/40 p-4 transition hover:border-slate-300 hover:bg-white lg:flex-row lg:items-center"
                >
                  <div className="min-w-0 flex-1 space-y-1.5">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="inline-flex items-center rounded-md bg-slate-900 px-2 py-0.5 text-xs font-bold text-amber-300 tabular-nums">
                        Impact {target.impact_score.toFixed(1)}
                      </span>
                      <span
                        className={`inline-flex items-center rounded-md border px-2 py-0.5 text-[11px] font-semibold ${effort.className}`}
                      >
                        {effort.label}
                      </span>
                      <span
                        className={`inline-flex items-center rounded-md border px-2 py-0.5 text-[11px] font-semibold ${gcdStatus.className}`}
                      >
                        GCD: {gcdStatus.label}
                      </span>
                      <span className="rounded-md bg-slate-100 px-2 py-0.5 text-[11px] font-medium capitalize text-slate-700">
                        {target.completeness_status}
                      </span>
                      {(target.country_name || target.country_code) && (
                        <span className="rounded-md bg-sky-50 px-2 py-0.5 text-[11px] font-medium text-sky-800">
                          {target.country_name || target.country_code.toUpperCase()}
                        </span>
                      )}
                      <a
                        href={target.comics_org_url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="text-xs font-medium text-amber-700 hover:underline"
                      >
                        comics.org #{target.gcd_issue_id} ↗
                      </a>
                    </div>

                    <div className="text-sm font-semibold text-slate-900">
                      {target.series_name} #{target.issue_number}{" "}
                      <span className="font-normal text-slate-500">
                        · {target.publisher_name} · {target.publication_date}
                      </span>
                    </div>

                    <p className="text-xs text-slate-600">{target.rationale}</p>

                    <div className="flex flex-wrap items-center gap-1.5 pt-1">
                      {target.missing_categories.map((cat) => (
                        <span
                          key={cat}
                          className="rounded bg-rose-50 px-2 py-0.5 text-[11px] font-medium text-rose-700"
                        >
                          {cat.replace(/_/g, " ")}
                        </span>
                      ))}
                    </div>
                  </div>

                  <div className="flex flex-col gap-3 sm:flex-row sm:items-center lg:shrink-0">
                    <div className="w-40">
                      <div className="flex items-center justify-between text-[11px] text-slate-600">
                        <span>Series completion</span>
                        <span className="font-semibold text-slate-900 tabular-nums">
                          {target.series_completeness_pct.toFixed(1)}%
                        </span>
                      </div>
                      <div className="mt-1 h-1.5 w-full overflow-hidden rounded-full bg-slate-200">
                        <div
                          className="h-full rounded-full bg-emerald-600"
                          style={{
                            width: `${Math.min(100, target.series_completeness_pct)}%`,
                          }}
                        />
                      </div>
                      <div className="mt-0.5 text-[10px] text-slate-400">
                        {target.series_total_issues} total issues
                      </div>
                    </div>

                    <div className="flex items-center gap-2">
                      <button
                        type="button"
                        onClick={() => void handleRequestVerification(target)}
                        className="rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50"
                      >
                        Request Verification
                      </button>
                      <button
                        type="button"
                        onClick={() => void handleIndexNow(target)}
                        disabled={openingIssueId === target.gcd_issue_id}
                        className="rounded-lg bg-slate-900 px-3.5 py-2 text-xs font-semibold text-white hover:bg-slate-800 disabled:opacity-50"
                      >
                        {openingIssueId === target.gcd_issue_id
                          ? "Loading..."
                          : "Index Now"}
                      </button>
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </section>

      {/* Global Legal-Deposit Harvesters (Phase 2 & v2 — $0 Open Library Feeds) */}
      <section
        aria-label="Global Legal-Deposit Harvesters"
        className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs space-y-4"
      >
        <div className="flex flex-col justify-between gap-3 lg:flex-row lg:items-center">
          <div>
            <h2 className="text-base font-semibold text-slate-900">
              Global Legal-Deposit Harvesters ($0 Open Library Feeds)
            </h2>
            <p className="mt-0.5 text-xs text-slate-500">
              Bibliographic metadata from open national legal-deposit catalogs (CC0 / Public Domain); always verify with physical copy in hand before submitting to comics.org.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {currentCacheEntry && (
              <button
                type="button"
                onClick={() => {
                  setHarvestUseCache(true);
                  setHarvestPage(1);
                  void handleRunHarvester({ page: 1, useCache: true });
                }}
                className="inline-flex items-center gap-1.5 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-1.5 text-xs font-semibold text-emerald-800 hover:bg-emerald-100"
              >
                <span>
                  Cached {currentCacheEntry.year}:{" "}
                  {currentCacheEntry.total_cached.toLocaleString()} records ·{" "}
                  {currentCacheEntry.missing_pct.toFixed(0)}% missing — Browse
                  Offline
                </span>
              </button>
            )}

            <div
              className="inline-flex rounded-lg bg-slate-100 p-1"
              role="group"
              aria-label="Harvester source"
            >
              <button
                type="button"
                onClick={() => {
                  setHarvestSource("ndl_japan");
                  setHarvestPage(1);
                }}
                className={`rounded-md px-3 py-1.5 text-xs font-semibold transition ${
                  harvestSource === "ndl_japan"
                    ? "bg-slate-900 text-amber-300 shadow-xs"
                    : "text-slate-600 hover:text-slate-900"
                }`}
              >
                NDL Japan (Manga — NDC 726.1, CC0)
              </button>
              <button
                type="button"
                onClick={() => {
                  setHarvestSource("bnf_france");
                  setHarvestPage(1);
                }}
                className={`rounded-md px-3 py-1.5 text-xs font-semibold transition ${
                  harvestSource === "bnf_france"
                    ? "bg-slate-900 text-amber-300 shadow-xs"
                    : "text-slate-600 hover:text-slate-900"
                }`}
              >
                BnF France (Bandes Dessinées — Dépôt Légal SRU)
              </button>
            </div>
          </div>
        </div>

        <form
          onSubmit={(e) => {
            e.preventDefault();
            setHarvestPage(1);
            void handleRunHarvester({ page: 1 });
          }}
          className="space-y-3"
        >
          <div className="flex flex-wrap items-end gap-3">
            <div>
              <label
                htmlFor="harvest-year"
                className="block text-[11px] font-semibold text-slate-600"
              >
                Year
              </label>
              <input
                id="harvest-year"
                type="number"
                min={1950}
                max={2030}
                value={harvestYear}
                onChange={(e) =>
                  setHarvestYear(Number.parseInt(e.target.value, 10) || 2025)
                }
                className="mt-1 w-24 rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs text-slate-900"
              />
            </div>

            {harvestSource === "ndl_japan" && !harvestUseCache && (
              <div>
                <label
                  htmlFor="harvest-month"
                  className="block text-[11px] font-semibold text-slate-600"
                >
                  Month
                </label>
                <select
                  id="harvest-month"
                  value={harvestMonth === null ? "all" : String(harvestMonth)}
                  onChange={(e) => {
                    const val = e.target.value;
                    setHarvestMonth(
                      val === "all" ? null : Number.parseInt(val, 10),
                    );
                    setHarvestPage(1);
                  }}
                  className="mt-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-slate-900"
                >
                  <option value="all">All Months (Full Year)</option>
                  {[
                    "Jan",
                    "Feb",
                    "Mar",
                    "Apr",
                    "May",
                    "Jun",
                    "Jul",
                    "Aug",
                    "Sep",
                    "Oct",
                    "Nov",
                    "Dec",
                  ].map((label, idx) => (
                    <option key={idx + 1} value={idx + 1}>
                      {label} ({idx + 1})
                    </option>
                  ))}
                </select>
              </div>
            )}

            <div>
              <label
                htmlFor="harvest-limit"
                className="block text-[11px] font-semibold text-slate-600"
              >
                Page Size
              </label>
              <select
                id="harvest-limit"
                value={harvestLimit}
                onChange={(e) => {
                  setHarvestLimit(Number.parseInt(e.target.value, 10));
                  setHarvestPage(1);
                }}
                className="mt-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-slate-900"
              >
                <option value={25}>25 / page</option>
                <option value={50}>50 / page</option>
                <option value={100}>100 / page</option>
              </select>
            </div>

            <div className="min-w-[220px] flex-1">
              <label
                htmlFor="harvest-query"
                className="block text-[11px] font-semibold text-slate-600"
              >
                Search
              </label>
              <input
                id="harvest-query"
                type="text"
                value={harvestQuery}
                onChange={(e) => setHarvestQuery(e.target.value)}
                placeholder="Search title, publisher, creator, or ISBN..."
                className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-1.5 text-xs text-slate-900 placeholder:text-slate-400 focus:border-amber-500 focus:outline-none"
              />
            </div>

            {(currentCacheEntry || harvestUseCache) && (
              <div>
                <span className="block text-[11px] font-semibold text-slate-600">
                  Mode
                </span>
                <div
                  className="mt-1 inline-flex rounded-lg bg-slate-100 p-0.5"
                  role="group"
                  aria-label="Harvest mode"
                >
                  <button
                    type="button"
                    onClick={() => {
                      setHarvestUseCache(false);
                      setHarvestPage(1);
                    }}
                    className={`rounded-md px-2.5 py-1 text-xs font-semibold ${
                      !harvestUseCache
                        ? "bg-white text-slate-900 shadow-xs"
                        : "text-slate-600"
                    }`}
                  >
                    Live
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      setHarvestUseCache(true);
                      setHarvestPage(1);
                    }}
                    className={`rounded-md px-2.5 py-1 text-xs font-semibold ${
                      harvestUseCache
                        ? "bg-white text-emerald-800 shadow-xs"
                        : "text-slate-600"
                    }`}
                  >
                    Local Cache
                  </button>
                </div>
              </div>
            )}

            <button
              type="submit"
              disabled={harvestRunning}
              className="rounded-lg bg-slate-900 px-4 py-2 text-xs font-semibold text-white hover:bg-slate-800 disabled:opacity-50"
            >
              {harvestRunning
                ? "Harvesting..."
                : harvestUseCache
                  ? "Browse Local Cache"
                  : "Run Live Harvest"}
            </button>

            <button
              type="button"
              disabled={
                startingHarvestJob ||
                activeHarvestJob?.status === "queued" ||
                activeHarvestJob?.status === "running"
              }
              onClick={() => void handleStartHarvestJob()}
              className="rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50"
            >
              {startingHarvestJob
                ? "Starting Sync..."
                : "Sync Full Year to Cache"}
            </button>
          </div>

          <div className="flex flex-wrap items-center gap-4 text-xs text-slate-700">
            <label className="inline-flex cursor-pointer items-center gap-1.5 font-medium">
              <input
                type="checkbox"
                checked={harvestTranslateTitles}
                onChange={(e) => setHarvestTranslateTitles(e.target.checked)}
                className="h-3.5 w-3.5 rounded border-slate-300 text-amber-500 focus:ring-amber-500"
              />
              Translate Titles (EN)
            </label>
            <label className="inline-flex cursor-pointer items-center gap-1.5 font-medium">
              <input
                type="checkbox"
                checked={harvestOnlyMissing}
                onChange={(e) => setHarvestOnlyMissing(e.target.checked)}
                className="h-3.5 w-3.5 rounded border-slate-300 text-amber-500 focus:ring-amber-500"
              />
              Only Missing from GCD
            </label>
          </div>
        </form>

        {activeHarvestJob && (
          <div className="rounded-xl border border-slate-200 bg-slate-50 p-3.5 space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
              <div className="font-semibold text-slate-800">
                Full-Year Cache Sync ({activeHarvestJob.source === "ndl_japan" ? "NDL Japan" : "BnF France"}{" "}
                {activeHarvestJob.year}) —{" "}
                <span className="capitalize">{activeHarvestJob.status}</span>
                {activeHarvestJob.current_month != null &&
                  ` · Month ${activeHarvestJob.current_month}/12`}
              </div>
              <div className="flex items-center gap-2">
                <span className="font-mono text-[11px] text-slate-600 tabular-nums">
                  {activeHarvestJob.records_fetched.toLocaleString()} /{" "}
                  {activeHarvestJob.total_estimated.toLocaleString()} (
                  {activeHarvestJob.progress_pct.toFixed(1)}%)
                </span>
                {(activeHarvestJob.status === "queued" ||
                  activeHarvestJob.status === "running") && (
                  <button
                    type="button"
                    onClick={() => void handleCancelHarvestJob()}
                    className="rounded-md border border-rose-200 bg-rose-50 px-2.5 py-1 text-[11px] font-semibold text-rose-700 hover:bg-rose-100"
                  >
                    Cancel
                  </button>
                )}
                {(activeHarvestJob.status === "completed" ||
                  (activeHarvestJob.status === "cancelled" &&
                    activeHarvestJob.records_fetched > 0)) && (
                  <button
                    type="button"
                    onClick={() => {
                      setHarvestSource(activeHarvestJob.source);
                      setHarvestYear(activeHarvestJob.year);
                      setHarvestUseCache(true);
                      setHarvestPage(1);
                      void handleRunHarvester({ page: 1, useCache: true });
                    }}
                    className="rounded-md bg-emerald-700 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-emerald-600"
                  >
                    {activeHarvestJob.status === "completed"
                      ? "Browse Cached Full Year"
                      : "Browse Cached Records"}
                  </button>
                )}
              </div>
            </div>

            <div className="h-2 w-full overflow-hidden rounded-full bg-slate-200">
              <div
                className={`h-full transition-all ${
                  activeHarvestJob.status === "failed"
                    ? "bg-rose-500"
                    : activeHarvestJob.status === "completed"
                      ? "bg-emerald-500"
                      : "bg-amber-500"
                }`}
                style={{
                  width: `${Math.min(100, Math.max(0, activeHarvestJob.progress_pct))}%`,
                }}
              />
            </div>

            <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-600">
              <span>
                In GCD:{" "}
                <strong className="text-emerald-700">
                  {activeHarvestJob.already_in_gcd_count.toLocaleString()}
                </strong>{" "}
                · Missing:{" "}
                <strong className="text-amber-700">
                  {activeHarvestJob.missing_from_gcd_count.toLocaleString()}
                </strong>
              </span>
              {activeHarvestJob.error_message && (
                <span className="font-medium text-rose-700">
                  {activeHarvestJob.error_message}
                </span>
              )}
            </div>
          </div>
        )}

        {harvestError && (
          <div
            role="alert"
            className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs font-medium text-rose-800"
          >
            {harvestError}
          </div>
        )}

        {harvestResult && (
          <div className="space-y-3 border-t border-slate-200 pt-4">
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
              <div className="rounded-lg border border-slate-200 bg-slate-50 p-3">
                <div className="text-[11px] text-slate-500">
                  Total at National Library
                </div>
                <div className="mt-0.5 text-lg font-bold text-slate-900 tabular-nums">
                  {harvestResult.total_available_at_source.toLocaleString()}
                </div>
              </div>
              <div className="rounded-lg border border-slate-200 bg-slate-50 p-3">
                <div className="text-[11px] text-slate-500">
                  {harvestResult.from_cache ? "Cache Page" : "Sample Checked"}
                </div>
                <div className="mt-0.5 text-lg font-bold text-slate-900 tabular-nums">
                  {harvestResult.fetched_count.toLocaleString()}
                </div>
              </div>
              <div className="rounded-lg border border-slate-200 bg-slate-50 p-3">
                <div className="text-[11px] text-slate-500">In GCD</div>
                <div className="mt-0.5 text-lg font-bold text-emerald-700 tabular-nums">
                  {harvestResult.already_in_gcd_count.toLocaleString()}
                </div>
              </div>
              <div className="rounded-lg border border-slate-200 bg-slate-50 p-3">
                <div className="text-[11px] text-slate-500">
                  Missing from GCD
                </div>
                <div className="mt-0.5 text-lg font-bold text-amber-700 tabular-nums">
                  {harvestResult.missing_from_gcd_count.toLocaleString()} (
                  {harvestResult.missing_pct.toFixed(1)}%)
                </div>
              </div>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-2 text-xs text-slate-500">
                <span>{harvestResult.query_description}</span>
                {harvestResult.from_cache && (
                  <span className="rounded-md bg-emerald-50 px-2 py-0.5 text-[11px] font-semibold text-emerald-700">
                    Local Cache
                  </span>
                )}
                <span className="text-[11px] text-slate-400">
                  · English/Romaji shown for browsing only — Open Draft keeps original language per GCD rules.
                </span>
              </div>
            </div>

            <div className="overflow-x-auto rounded-xl border border-slate-200">
              <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
                <thead className="bg-slate-50 text-[11px] font-semibold text-slate-600">
                  <tr>
                    <th className="px-3 py-2">Title</th>
                    <th className="px-3 py-2">Publisher</th>
                    <th className="px-3 py-2">Date</th>
                    <th className="px-3 py-2">ISBN</th>
                    <th className="px-3 py-2">Pages</th>
                    <th className="px-3 py-2">Creators</th>
                    <th className="px-3 py-2">GCD Status</th>
                    <th className="px-3 py-2 text-right">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 bg-white">
                  {harvestResult.records.map((rec) => {
                    const romajiText =
                      rec.title_romaji || rec.title_transcription || "";
                    const secondaryParts: string[] = [];
                    if (rec.title_english) {
                      secondaryParts.push(rec.title_english);
                    }
                    if (
                      romajiText &&
                      (rec.source === "ndl_japan" || !rec.title_english) &&
                      romajiText !== rec.title_english
                    ) {
                      secondaryParts.push(romajiText);
                    }
                    const secondaryLine = secondaryParts.join(" · ");

                    return (
                      <tr
                        key={rec.source_record_id}
                        className="hover:bg-slate-50"
                      >
                        <td className="px-3 py-2 font-medium text-slate-900">
                          <div>{rec.title}</div>
                          {secondaryLine && (
                            <div
                              title="English/Romaji shown for browsing only — Open Draft keeps original language per GCD rules."
                              className="text-[11px] font-normal text-slate-500"
                            >
                              {secondaryLine}
                            </div>
                          )}
                        </td>
                        <td className="px-3 py-2 text-slate-700">
                          {rec.publisher || "—"}
                        </td>
                        <td className="px-3 py-2 text-slate-600 tabular-nums">
                          {rec.publication_date || "—"}
                        </td>
                        <td className="px-3 py-2 font-mono text-[11px] text-slate-700">
                          {rec.isbn || "—"}
                        </td>
                        <td className="px-3 py-2 text-slate-600 tabular-nums">
                          {rec.page_count ?? "—"}
                        </td>
                        <td className="px-3 py-2 text-slate-600">
                          {rec.creators.length > 0
                            ? rec.creators.join("; ")
                            : "—"}
                        </td>
                        <td className="px-3 py-2">
                          {rec.in_gcd ? (
                            <span className="inline-flex rounded-md border border-emerald-200 bg-emerald-50 px-2 py-0.5 text-[11px] font-semibold text-emerald-800">
                              In GCD #{rec.matched_gcd_issue_id}
                            </span>
                          ) : (
                            <span className="inline-flex rounded-md border border-amber-200 bg-amber-50 px-2 py-0.5 text-[11px] font-semibold text-amber-800">
                              Missing
                            </span>
                          )}
                        </td>
                        <td className="px-3 py-2 text-right whitespace-nowrap">
                          <div className="inline-flex items-center gap-2">
                            {rec.source_url && (
                              <a
                                href={rec.source_url}
                                target="_blank"
                                rel="noopener noreferrer"
                                className="font-semibold text-amber-700 hover:underline"
                              >
                                {rec.source === "ndl_japan" ? "NDL ↗" : "BnF ↗"}
                              </a>
                            )}
                            <button
                              type="button"
                              disabled={
                                openingHarvestId === rec.source_record_id
                              }
                              onClick={() =>
                                void handleOpenHarvestedDraft(rec)
                              }
                              className="rounded-md bg-slate-900 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-slate-800 disabled:opacity-50"
                            >
                              {openingHarvestId === rec.source_record_id
                                ? "Opening..."
                                : "Open Draft"}
                            </button>
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-slate-600">
              <span>
                Page {harvestResult.page ?? harvestPage} of{" "}
                {harvestResult.total_pages ?? 1}
              </span>
              <div className="inline-flex items-center gap-2">
                <button
                  type="button"
                  disabled={harvestRunning || !harvestResult.has_prev_page}
                  onClick={() => {
                    const prevPage = Math.max(
                      1,
                      (harvestResult.page ?? harvestPage) - 1,
                    );
                    void handleRunHarvester({ page: prevPage });
                  }}
                  className="rounded-lg border border-slate-200 bg-white px-3 py-1 font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-40"
                >
                  Prev
                </button>
                <button
                  type="button"
                  disabled={harvestRunning || !harvestResult.has_next_page}
                  onClick={() => {
                    const nextPage = (harvestResult.page ?? harvestPage) + 1;
                    void handleRunHarvester({ page: nextPage });
                  }}
                  className="rounded-lg border border-slate-200 bg-white px-3 py-1 font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-40"
                >
                  Next
                </button>
              </div>
            </div>
          </div>
        )}
      </section>

      {/* Dump Status & Re-Audit Controls */}
      <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
        <div className="flex flex-col justify-between gap-4 lg:flex-row lg:items-center">
          <div>
            <h2 className="text-sm font-semibold text-slate-900">
              SQLite Dump Status & Re-Audit Controls
            </h2>
            <p className="mt-0.5 text-xs text-slate-600">
              Active dump:{" "}
              <span className="font-mono font-medium text-slate-800">
                {dumpStatus.dump_filename ?? "None loaded"}
              </span>{" "}
              · Job:{" "}
              <span className="font-semibold capitalize">
                {dumpStatus.job_status}
              </span>{" "}
              ({dumpStatus.progress_pct}%)
            </p>
            <p className="mt-0.5 text-xs text-slate-500">{dumpStatus.message}</p>
          </div>

          <form
            onSubmit={(e) => void handleIngestDump(e)}
            className="flex flex-wrap items-center gap-2"
          >
            <input
              type="text"
              value={dumpPathInput}
              onChange={(e) => setDumpPathInput(e.target.value)}
              placeholder="/path/to/gcd_dump.db"
              aria-label="Local GCD SQLite dump path"
              className="w-64 rounded-lg border border-slate-200 px-3 py-2 text-xs text-slate-800 placeholder:text-slate-400 focus:border-amber-500 focus:outline-none"
            />
            <button
              type="submit"
              disabled={ingesting || !dumpPathInput.trim()}
              className="rounded-lg bg-amber-500 px-3.5 py-2 text-xs font-semibold text-slate-950 hover:bg-amber-400 disabled:opacity-50"
            >
              {ingesting ? "Ingesting..." : "Ingest & Audit"}
            </button>
            <button
              type="button"
              onClick={() => void loadDashboard()}
              className="rounded-lg border border-slate-200 px-3 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50"
            >
              Re-check Status
            </button>
          </form>
        </div>

        {ingestFeedback && (
          <p className="mt-2 text-xs font-medium text-slate-700">
            {ingestFeedback}
          </p>
        )}
      </section>

      <ForumVerificationModal
        request={forumModalReq}
        loading={forumLoading}
        onClose={() => {
          setForumModalReq(null);
          setForumLoading(false);
        }}
      />
    </div>
  );
}
