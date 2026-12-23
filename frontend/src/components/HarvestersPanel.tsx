import { useCallback, useEffect, useMemo, useState } from "react";
import { apiClient } from "../api/client";
import type {
  GlobalGapReport,
  HarvestCacheOverview,
  HarvestedComicRecord,
  HarvesterSource,
  HarvestJobStatus,
  HarvestRunResult,
  IssueDraft,
} from "../types/gcd";

interface HarvestersPanelProps {
  offlinePreview: boolean;
  selectedCollectionId?: string;
  onOpenWorkbench: (draft: IssueDraft, sourceLabel?: string) => void;
}

const SOURCE_SHORT_LABEL: Record<HarvesterSource, string> = {
  ndl_japan: "NDL Japan",
  bnf_france: "BnF France",
  dnb_germany: "DNB Germany",
};

const SOURCE_LINK_LABEL: Record<HarvesterSource, string> = {
  ndl_japan: "NDL ↗",
  bnf_france: "BnF ↗",
  dnb_germany: "DNB ↗",
};

export function HarvestersPanel({
  offlinePreview,
  selectedCollectionId,
  onOpenWorkbench,
}: HarvestersPanelProps) {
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

  const [gapReportOpen, setGapReportOpen] = useState(false);
  const [gapReportLoading, setGapReportLoading] = useState(false);
  const [gapReportError, setGapReportError] = useState<string | null>(null);
  const [gapReport, setGapReport] = useState<GlobalGapReport | null>(null);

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
    let consecutiveErrors = 0;
    const timer = window.setInterval(() => {
      void apiClient
        .getHarvestJobStatus(activeHarvestJob.job_id)
        .then((updated) => {
          consecutiveErrors = 0;
          setActiveHarvestJob(updated);
          if (
            updated.status === "completed" ||
            updated.status === "cancelled" ||
            updated.status === "failed"
          ) {
            void loadHarvesterCacheSummary();
          }
        })
        .catch((err) => {
          consecutiveErrors += 1;
          if (consecutiveErrors >= 5) {
            window.clearInterval(timer);
            setHarvestError(
              err instanceof Error
                ? `Stopped polling harvest job after 5 errors: ${err.message}`
                : "Stopped polling harvest job after 5 consecutive errors.",
            );
          }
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

  const loadGapReport = useCallback(async () => {
    if (offlinePreview) {
      return;
    }
    setGapReportLoading(true);
    setGapReportError(null);
    try {
      const res = await apiClient.getHarvesterGapReport({
        collection_id: selectedCollectionId || undefined,
      });
      setGapReport(res);
    } catch (err) {
      setGapReportError(
        err instanceof Error
          ? err.message
          : "Failed to load global coverage gap report.",
      );
    } finally {
      setGapReportLoading(false);
    }
  }, [offlinePreview, selectedCollectionId]);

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
        `${record.series_title || record.title} (${SOURCE_SHORT_LABEL[record.source]})`,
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

  return (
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
            Bibliographic metadata from open national legal-deposit catalogs (NDL Japan (CC0) · DNB Germany (CC0) · BnF France (Licence Ouverte 2.0)); always verify with physical copy in hand before submitting to comics.org.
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

          <button
            type="button"
            onClick={() => {
              const next = !gapReportOpen;
              setGapReportOpen(next);
              if (next) {
                void loadGapReport();
              }
            }}
            className={`rounded-lg border px-3 py-1.5 text-xs font-semibold transition ${
              gapReportOpen
                ? "border-amber-400 bg-amber-50 text-amber-900"
                : "border-slate-200 bg-white text-slate-700 hover:bg-slate-50"
            }`}
          >
            Global Gap Report
          </button>

          <div
            className="flex w-full flex-col gap-1 rounded-lg bg-slate-100 p-1 sm:inline-flex sm:w-auto sm:flex-row sm:flex-wrap"
            role="group"
            aria-label="Harvester source"
          >
            <button
              type="button"
              onClick={() => {
                setHarvestSource("ndl_japan");
                setHarvestPage(1);
              }}
              className={`w-full rounded-md px-3 py-1.5 text-left text-xs font-semibold transition sm:w-auto sm:text-center ${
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
              className={`w-full rounded-md px-3 py-1.5 text-left text-xs font-semibold transition sm:w-auto sm:text-center ${
                harvestSource === "bnf_france"
                  ? "bg-slate-900 text-amber-300 shadow-xs"
                  : "text-slate-600 hover:text-slate-900"
              }`}
            >
              BnF France (Bandes Dessinées — Dépôt Légal SRU)
            </button>
            <button
              type="button"
              onClick={() => {
                setHarvestSource("dnb_germany");
                setHarvestPage(1);
              }}
              className={`w-full rounded-md px-3 py-1.5 text-left text-xs font-semibold transition sm:w-auto sm:text-center ${
                harvestSource === "dnb_germany"
                  ? "bg-slate-900 text-amber-300 shadow-xs"
                  : "text-slate-600 hover:text-slate-900"
              }`}
            >
              DNB Germany (Comics &amp; Manga — DDC 741.5, CC0)
            </button>
          </div>
        </div>
      </div>

      {gapReportOpen && (
        <div className="space-y-3 rounded-xl border border-slate-200 bg-slate-50 p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="text-sm font-semibold text-slate-900">
                Global Coverage Gap Report
              </h3>
              <p className="text-[11px] text-slate-500">
                Aggregated across locally cached national legal-deposit catalogs vs. GCD dump
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                disabled={gapReportLoading}
                onClick={() => void loadGapReport()}
                className="rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50"
              >
                {gapReportLoading ? "Loading..." : "Refresh Report"}
              </button>
              <a
                href={apiClient.getHarvesterGapReportExportUrl({
                  format: "csv",
                  collection_id: selectedCollectionId || undefined,
                })}
                download
                className="rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-xs font-semibold text-slate-700 hover:bg-slate-50"
              >
                Export CSV
              </a>
              <a
                href={apiClient.getHarvesterGapReportExportUrl({
                  format: "json",
                  collection_id: selectedCollectionId || undefined,
                })}
                download
                className="rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-xs font-semibold text-slate-700 hover:bg-slate-50"
              >
                Export JSON
              </a>
              <a
                href={apiClient.getHarvesterGapReportExportUrl({
                  format: "markdown",
                  collection_id: selectedCollectionId || undefined,
                })}
                download
                className="rounded-lg bg-slate-900 px-2.5 py-1 text-xs font-semibold text-amber-300 hover:bg-slate-800"
              >
                Export Markdown (gcd-tech)
              </a>
            </div>
          </div>

          {gapReportError && (
            <div
              role="alert"
              className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs font-medium text-rose-800"
            >
              {gapReportError}
            </div>
          )}

          {gapReport && (
            <div className="space-y-3">
              <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                <div className="rounded-lg border border-slate-200 bg-white p-3">
                  <div className="text-[11px] text-slate-500">Total Cached</div>
                  <div className="mt-0.5 text-lg font-bold text-slate-900 tabular-nums">
                    {gapReport.total_cached_records.toLocaleString()}
                  </div>
                </div>
                <div className="rounded-lg border border-slate-200 bg-white p-3">
                  <div className="text-[11px] text-slate-500">In GCD</div>
                  <div className="mt-0.5 text-lg font-bold text-emerald-700 tabular-nums">
                    {gapReport.total_in_gcd.toLocaleString()}
                  </div>
                </div>
                <div className="rounded-lg border border-slate-200 bg-white p-3">
                  <div className="text-[11px] text-slate-500">Missing from GCD</div>
                  <div className="mt-0.5 text-lg font-bold text-amber-700 tabular-nums">
                    {gapReport.total_missing.toLocaleString()} (
                    {gapReport.overall_missing_pct.toFixed(1)}%)
                  </div>
                </div>
                <div className="rounded-lg border border-slate-200 bg-white p-3">
                  <div className="text-[11px] text-slate-500">
                    Collection Overlap
                  </div>
                  <div className="mt-0.5 text-lg font-bold text-slate-900 tabular-nums">
                    {gapReport.owned_missing_overlap_count.toLocaleString()}
                  </div>
                </div>
              </div>

              {gapReport.sources.length === 0 ? (
                <p className="text-xs text-slate-500">
                  No cached harvester catalogs yet. Run &ldquo;Sync Full Year to Cache&rdquo; to build the global gap report.
                </p>
              ) : (
                <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
                  {gapReport.sources.map((src) => (
                    <div
                      key={`${src.source}-${src.year}`}
                      className="rounded-lg border border-slate-200 bg-white p-3 space-y-2"
                    >
                      <div className="flex items-center justify-between gap-2 text-xs">
                        <span className="font-semibold text-slate-900">
                          {src.source_label} ({src.year})
                        </span>
                        <span className="font-mono text-[11px] text-amber-700 tabular-nums">
                          {src.missing_count.toLocaleString()} missing (
                          {src.missing_pct.toFixed(1)}%)
                        </span>
                      </div>
                      <div className="text-[11px] text-slate-500">
                        Cached: {src.total_cached.toLocaleString()} · In GCD:{" "}
                        {src.in_gcd_count.toLocaleString()} · Owned Overlap:{" "}
                        {src.owned_in_collection_count.toLocaleString()}
                      </div>
                      {src.top_publishers.length > 0 && (
                        <div className="space-y-1 border-t border-slate-100 pt-2">
                          <div className="text-[10px] font-semibold uppercase tracking-wider text-slate-500">
                            Top Publishers by Missing Count
                          </div>
                          <div className="space-y-1">
                            {src.top_publishers.slice(0, 5).map((pub) => (
                              <div
                                key={pub.publisher}
                                className="flex items-center justify-between text-[11px]"
                              >
                                <span className="truncate text-slate-700">
                                  {pub.publisher}
                                </span>
                                <span className="shrink-0 font-mono text-slate-600 tabular-nums">
                                  {pub.missing_count.toLocaleString()} /{" "}
                                  {pub.total_cached.toLocaleString()} (
                                  {pub.missing_pct.toFixed(0)}%)
                                </span>
                              </div>
                            ))}
                          </div>
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>
      )}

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
        <div className="space-y-2 rounded-xl border border-slate-200 bg-slate-50 p-3.5">
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
            <div className="font-semibold text-slate-800">
              Full-Year Cache Sync ({SOURCE_SHORT_LABEL[activeHarvestJob.source]}{" "}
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
                              {SOURCE_LINK_LABEL[rec.source]}
                            </a>
                          )}
                          <button
                            type="button"
                            disabled={
                              openingHarvestId === rec.source_record_id
                            }
                            onClick={() => void handleOpenHarvestedDraft(rec)}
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
  );
}
