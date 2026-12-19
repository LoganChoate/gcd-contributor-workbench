import type {
  AuditSnapshotHistoryPoint,
  AuditSnapshotSummary,
  AuditTargetsQuery,
  BenchmarkCreateRequest,
  BenchmarkEntry,
  BenchmarkSummary,
  BenchmarkUpdateRequest,
  CollectionConfirmMatchRequest,
  CollectionConfirmSeriesRequest,
  CollectionConfirmSeriesResponse,
  CollectionItemRecord,
  CollectionItemsPage,
  CollectionItemsQuery,
  CollectionSummary,
  CollectionSyncResult,
  CreatorLinkPreviewResponse,
  DumpReconcileResult,
  DumpStatusResponse,
  ExtractionResult,
  ExtractorProvider,
  ExtractorStatus,
  ForumVerificationRequest,
  GcdEmailSyncRequest,
  GcdEmailSyncResult,
  GcdSearchResult,
  GlobalGapReport,
  HarvestCacheOverview,
  HarvestedComicRecord,
  HarvesterSource,
  HarvestJobRequest,
  HarvestJobStatus,
  HarvestRequest,
  HarvestRunResult,
  HealthResponse,
  ImpactTarget,
  IssueDraft,
  SavedDraftSummary,
  StructuredExportBundle,
  StructuredExportFormat,
  TsvExportBundle,
  ValidationReport,
} from "../types/gcd";

const RAW_BASE_URL = import.meta.env.VITE_API_BASE_URL || "/api";
export const API_BASE_URL = RAW_BASE_URL.replace(/\/+$/, "");

export class ApiClientError extends Error {
  readonly status: number;
  readonly code: string;
  readonly detail: string;
  readonly isNetworkError: boolean;

  constructor(options: {
    message: string;
    status?: number;
    code?: string;
    detail?: string;
    isNetworkError?: boolean;
  }) {
    super(options.message);
    this.name = "ApiClientError";
    this.status = options.status ?? 0;
    this.code = options.code ?? "API_ERROR";
    this.detail = options.detail ?? options.message;
    this.isNetworkError = options.isNetworkError ?? false;
  }
}

async function requestJson<T>(
  path: string,
  init?: RequestInit & { timeoutMs?: number },
): Promise<T> {
  const { timeoutMs = 15000, ...fetchInit } = init ?? {};
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), timeoutMs);
  const url = `${API_BASE_URL}${path.startsWith("/") ? path : `/${path}`}`;

  try {
    const response = await fetch(url, {
      ...fetchInit,
      signal: controller.signal,
      headers: {
        ...(fetchInit.body instanceof FormData
          ? {}
          : { "Content-Type": "application/json" }),
        ...(fetchInit.headers ?? {}),
      },
    });

    if (!response.ok) {
      let detail = response.statusText || `HTTP ${response.status}`;
      let code = `HTTP_${response.status}`;
      try {
        const errBody = (await response.json()) as {
          error?: { code?: string; message?: string; details?: unknown };
          detail?: unknown;
          code?: string;
          message?: string;
        };
        if (errBody.error && typeof errBody.error === "object") {
          if (typeof errBody.error.message === "string") {
            detail = errBody.error.message;
          }
          if (typeof errBody.error.code === "string") {
            code = errBody.error.code;
          }
        } else if (typeof errBody.detail === "string") {
          detail = errBody.detail;
        } else if (errBody.detail !== undefined) {
          detail = JSON.stringify(errBody.detail);
        } else if (typeof errBody.message === "string") {
          detail = errBody.message;
        }
        if (typeof errBody.code === "string") {
          code = errBody.code;
        }
      } catch {
        // Response body was not JSON; keep statusText
      }
      throw new ApiClientError({
        message: `Request failed (${response.status}): ${detail}`,
        status: response.status,
        code,
        detail,
        isNetworkError: false,
      });
    }

    return (await response.json()) as T;
  } catch (err) {
    if (err instanceof ApiClientError) {
      throw err;
    }
    const isAbort = err instanceof DOMException && err.name === "AbortError";
    throw new ApiClientError({
      message: isAbort
        ? "Backend request timed out."
        : "Unable to reach GCD Workbench backend.",
      status: 0,
      code: isAbort ? "TIMEOUT" : "NETWORK_ERROR",
      detail: err instanceof Error ? err.message : String(err),
      isNetworkError: true,
    });
  } finally {
    window.clearTimeout(timer);
  }
}

export const apiClient = {
  getHealth(): Promise<HealthResponse> {
    return requestJson<HealthResponse>("/health", { timeoutMs: 4000 });
  },

  ingestDump(payload: { dump_path?: string; file?: File }): Promise<DumpStatusResponse> {
    if (payload.file) {
      const form = new FormData();
      form.append("file", payload.file);
      return requestJson<DumpStatusResponse>("/dumps/ingest", {
        method: "POST",
        body: form,
        timeoutMs: 60000,
      });
    }
    return requestJson<DumpStatusResponse>("/dumps/ingest", {
      method: "POST",
      body: JSON.stringify({ dump_path: payload.dump_path ?? "" }),
      timeoutMs: 30000,
    });
  },

  getDumpStatus(): Promise<DumpStatusResponse> {
    return requestJson<DumpStatusResponse>("/dumps/status");
  },

  scanDumpsWatchDir(): Promise<DumpStatusResponse> {
    return requestJson<DumpStatusResponse>("/dumps/scan", {
      method: "POST",
    });
  },

  getAuditLatest(): Promise<AuditSnapshotSummary> {
    return requestJson<AuditSnapshotSummary>("/audit/latest");
  },

  getAuditHistory(): Promise<AuditSnapshotHistoryPoint[]> {
    return requestJson<AuditSnapshotHistoryPoint[]>("/audit/history");
  },

  getAuditTargets(params: AuditTargetsQuery = {}): Promise<ImpactTarget[]> {
    const query = new URLSearchParams();
    if (params.publisher) query.set("publisher", params.publisher);
    if (params.decade) query.set("decade", params.decade);
    if (params.country) query.set("country", params.country);
    if (params.category) query.set("category", params.category);
    if (params.effort) query.set("effort", params.effort);
    if (params.mode) query.set("mode", params.mode);
    if (params.collection_id) query.set("collection_id", params.collection_id);
    query.set("limit", String(params.limit ?? 50));
    query.set("offset", String(params.offset ?? 0));
    return requestJson<ImpactTarget[]>(`/audit/targets?${query.toString()}`);
  },

  createForumVerificationRequest(
    gcdIssueId: number,
  ): Promise<ForumVerificationRequest> {
    return requestJson<ForumVerificationRequest>(
      `/audit/targets/${gcdIssueId}/forum-request`,
      { method: "POST" },
    );
  },

  searchGcd(
    q: string,
    entityType = "",
    limit = 20,
  ): Promise<GcdSearchResult[]> {
    const query = new URLSearchParams();
    query.set("q", q);
    if (entityType) query.set("entity_type", entityType);
    query.set("limit", String(limit));
    return requestJson<GcdSearchResult[]>(`/gcd/search?${query.toString()}`);
  },

  getIssueDraft(gcdIssueId: number): Promise<IssueDraft> {
    return requestJson<IssueDraft>(`/gcd/issues/${gcdIssueId}/draft`);
  },

  clonePreviousIssue(gcdIssueId: number): Promise<IssueDraft> {
    return requestJson<IssueDraft>(
      `/gcd/issues/${gcdIssueId}/clone-previous`,
    );
  },

  validateDraft(draft: IssueDraft): Promise<ValidationReport> {
    return requestJson<ValidationReport>("/validate", {
      method: "POST",
      body: JSON.stringify(draft),
    });
  },

  getExtractorStatus(): Promise<ExtractorStatus> {
    return requestJson<ExtractorStatus>("/extract/status");
  },

  extractFromImages(
    files: File[],
    options: {
      gcdIssueId?: number | null;
      provider?: ExtractorProvider;
      geminiApiKey?: string;
      imageLabels?: string[];
      seedFromPrevious?: boolean;
    } = {},
  ): Promise<ExtractionResult> {
    const form = new FormData();
    for (const file of files) {
      form.append("images", file);
    }
    if (options.imageLabels) {
      for (const label of options.imageLabels) {
        form.append("image_labels", label);
      }
    }
    if (options.gcdIssueId !== undefined && options.gcdIssueId !== null) {
      form.append("gcd_issue_id", String(options.gcdIssueId));
    }
    if (options.provider) {
      form.append("provider", options.provider);
    }
    if (options.seedFromPrevious) {
      form.append("seed_from_previous", "true");
    }
    const headers: Record<string, string> = {};
    if (options.geminiApiKey?.trim()) {
      headers["X-Gemini-Api-Key"] = options.geminiApiKey.trim();
    }
    return requestJson<ExtractionResult>("/extract", {
      method: "POST",
      body: form,
      headers,
      timeoutMs: 75000,
    });
  },

  exportTsv(draft: IssueDraft): Promise<TsvExportBundle> {
    return requestJson<TsvExportBundle>("/export/tsv", {
      method: "POST",
      body: JSON.stringify(draft),
    });
  },

  importTsv(issueTsv: File, sequencesTsv?: File): Promise<IssueDraft> {
    const form = new FormData();
    form.append("issue_tsv", issueTsv);
    if (sequencesTsv) {
      form.append("sequences_tsv", sequencesTsv);
    }
    return requestJson<IssueDraft>("/import/tsv", {
      method: "POST",
      body: form,
    });
  },

  exportStructured(
    draft: IssueDraft,
    format: StructuredExportFormat,
  ): Promise<StructuredExportBundle> {
    return requestJson<StructuredExportBundle>(
      `/export/structured?format=${encodeURIComponent(format)}`,
      {
        method: "POST",
        body: JSON.stringify(draft),
      },
    );
  },

  importStructured(file: File): Promise<IssueDraft> {
    const form = new FormData();
    form.append("file", file);
    return requestJson<IssueDraft>("/import/structured", {
      method: "POST",
      body: form,
    });
  },

  listDrafts(limit = 50, offset = 0): Promise<SavedDraftSummary[]> {
    const query = new URLSearchParams({
      limit: String(limit),
      offset: String(offset),
    });
    return requestJson<SavedDraftSummary[]>(`/drafts?${query.toString()}`);
  },

  saveDraft(draft: IssueDraft): Promise<IssueDraft> {
    if (draft.draft_id) {
      return requestJson<IssueDraft>(
        `/drafts/${encodeURIComponent(draft.draft_id)}`,
        {
          method: "PUT",
          body: JSON.stringify(draft),
        },
      );
    }
    return requestJson<IssueDraft>("/drafts", {
      method: "POST",
      body: JSON.stringify(draft),
    });
  },

  getDraft(draftId: string): Promise<IssueDraft> {
    return requestJson<IssueDraft>(
      `/drafts/${encodeURIComponent(draftId)}`,
    );
  },

  deleteDraft(
    draftId: string,
  ): Promise<{ deleted: boolean; draft_id: string }> {
    return requestJson<{ deleted: boolean; draft_id: string }>(
      `/drafts/${encodeURIComponent(draftId)}`,
      { method: "DELETE" },
    );
  },

  importCollection(
    file: File,
    options: { name?: string; ephemeral?: boolean } = {},
  ): Promise<CollectionSummary> {
    const form = new FormData();
    form.append("file", file);
    if (options.name?.trim()) {
      form.append("name", options.name.trim());
    }
    form.append("ephemeral", options.ephemeral ? "true" : "false");
    return requestJson<CollectionSummary>("/collections/import", {
      method: "POST",
      body: form,
      timeoutMs: 120000,
    });
  },

  syncCollection(
    collectionId: string,
    file: File,
  ): Promise<CollectionSyncResult> {
    const form = new FormData();
    form.append("file", file);
    return requestJson<CollectionSyncResult>(
      `/collections/${encodeURIComponent(collectionId)}/sync`,
      {
        method: "POST",
        body: form,
        timeoutMs: 120000,
      },
    );
  },

  listCollections(): Promise<CollectionSummary[]> {
    return requestJson<CollectionSummary[]>("/collections");
  },

  getCollection(collectionId: string): Promise<CollectionSummary> {
    return requestJson<CollectionSummary>(
      `/collections/${encodeURIComponent(collectionId)}`,
    );
  },

  getCollectionItems(
    collectionId: string,
    params: CollectionItemsQuery = {},
  ): Promise<CollectionItemsPage> {
    const query = new URLSearchParams();
    if (params.match_status) query.set("match_status", params.match_status);
    if (params.priority_mode) query.set("priority_mode", params.priority_mode);
    if (params.effort) query.set("effort", params.effort);
    if (params.discrepancy_field) {
      query.set("discrepancy_field", params.discrepancy_field);
    }
    if (params.publisher) query.set("publisher", params.publisher);
    if (params.q) query.set("q", params.q);
    if (params.barcode_ready !== undefined) {
      query.set("barcode_ready", params.barcode_ready ? "true" : "false");
    }
    query.set("limit", String(params.limit ?? 50));
    query.set("offset", String(params.offset ?? 0));
    return requestJson<CollectionItemsPage>(
      `/collections/${encodeURIComponent(collectionId)}/items?${query.toString()}`,
    );
  },

  confirmCollectionMatch(
    collectionId: string,
    itemId: string,
    gcdIssueId: number,
  ): Promise<CollectionItemRecord> {
    const payload: CollectionConfirmMatchRequest = { gcd_issue_id: gcdIssueId };
    return requestJson<CollectionItemRecord>(
      `/collections/${encodeURIComponent(collectionId)}/items/${encodeURIComponent(itemId)}/confirm`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
    );
  },

  confirmCollectionSeries(
    collectionId: string,
    seriesRaw: string,
  ): Promise<CollectionConfirmSeriesResponse> {
    const payload: CollectionConfirmSeriesRequest = { series_raw: seriesRaw };
    return requestJson<CollectionConfirmSeriesResponse>(
      `/collections/${encodeURIComponent(collectionId)}/series/confirm`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
    );
  },

  getCollectionExportUrl(
    collectionId: string,
    format: "csv" | "json",
    onlyActionable = true,
  ): string {
    const query = new URLSearchParams({
      format,
      only_actionable: onlyActionable ? "true" : "false",
    });
    return `${API_BASE_URL}/collections/${encodeURIComponent(collectionId)}/export?${query.toString()}`;
  },

  deleteCollection(
    collectionId: string,
  ): Promise<{ deleted: boolean; collection_id: string }> {
    return requestJson<{ deleted: boolean; collection_id: string }>(
      `/collections/${encodeURIComponent(collectionId)}`,
      { method: "DELETE" },
    );
  },

  previewCreatorLinks(draft: IssueDraft): Promise<CreatorLinkPreviewResponse> {
    return requestJson<CreatorLinkPreviewResponse>("/creators/preview", {
      method: "POST",
      body: JSON.stringify(draft),
    });
  },

  listBenchmarks(limit = 100): Promise<BenchmarkSummary> {
    return requestJson<BenchmarkSummary>(
      `/benchmarks?limit=${encodeURIComponent(String(limit))}`,
    );
  },

  createBenchmark(payload: BenchmarkCreateRequest): Promise<BenchmarkEntry> {
    return requestJson<BenchmarkEntry>("/benchmarks", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  updateBenchmark(
    benchmarkId: string,
    patch: BenchmarkUpdateRequest,
  ): Promise<BenchmarkEntry> {
    return requestJson<BenchmarkEntry>(
      `/benchmarks/${encodeURIComponent(benchmarkId)}`,
      {
        method: "PATCH",
        body: JSON.stringify(patch),
      },
    );
  },

  deleteBenchmark(
    benchmarkId: string,
  ): Promise<{ deleted: boolean; benchmark_id: string }> {
    return requestJson<{ deleted: boolean; benchmark_id: string }>(
      `/benchmarks/${encodeURIComponent(benchmarkId)}`,
      { method: "DELETE" },
    );
  },

  syncBenchmarkEmail(payload: GcdEmailSyncRequest): Promise<GcdEmailSyncResult> {
    return requestJson<GcdEmailSyncResult>("/benchmarks/sync/email", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  reconcileBenchmarksWithDump(): Promise<DumpReconcileResult> {
    return requestJson<DumpReconcileResult>("/benchmarks/reconcile-dump", {
      method: "POST",
    });
  },

  runHarvester(payload: HarvestRequest): Promise<HarvestRunResult> {
    return requestJson<HarvestRunResult>("/harvesters/run", {
      method: "POST",
      body: JSON.stringify(payload),
      timeoutMs: 60000,
    });
  },

  harvestedToDraft(record: HarvestedComicRecord): Promise<IssueDraft> {
    return requestJson<IssueDraft>("/harvesters/to-draft", {
      method: "POST",
      body: JSON.stringify(record),
    });
  },

  getHarvesterCacheSummary(): Promise<HarvestCacheOverview> {
    return requestJson<HarvestCacheOverview>("/harvesters/cache/summary");
  },

  browseHarvesterCache(params: {
    source: HarvesterSource;
    year: number;
    page?: number;
    limit?: number;
    query?: string;
    only_missing?: boolean;
    translate_titles?: boolean;
  }): Promise<HarvestRunResult> {
    const search = new URLSearchParams();
    search.set("source", params.source);
    search.set("year", String(params.year));
    search.set("page", String(params.page ?? 1));
    search.set("limit", String(params.limit ?? 25));
    if (params.query) search.set("query", params.query);
    if (params.only_missing) search.set("only_missing", "true");
    if (params.translate_titles) search.set("translate_titles", "true");
    return requestJson<HarvestRunResult>(
      `/harvesters/cache/browse?${search.toString()}`,
      { timeoutMs: 60000 },
    );
  },

  startHarvestJob(payload: HarvestJobRequest): Promise<HarvestJobStatus> {
    return requestJson<HarvestJobStatus>("/harvesters/jobs/start", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  getHarvestJobStatus(jobId: string): Promise<HarvestJobStatus> {
    return requestJson<HarvestJobStatus>(
      `/harvesters/jobs/${encodeURIComponent(jobId)}`
    );
  },

  cancelHarvestJob(jobId: string): Promise<HarvestJobStatus> {
    return requestJson<HarvestJobStatus>(
      `/harvesters/jobs/${encodeURIComponent(jobId)}/cancel`,
      { method: "POST" }
    );
  },

  getHarvesterGapReport(params?: {
    year?: number;
    collection_id?: string;
  }): Promise<GlobalGapReport> {
    const search = new URLSearchParams();
    if (params?.year !== undefined) search.set("year", String(params.year));
    if (params?.collection_id) search.set("collection_id", params.collection_id);
    const qs = search.toString();
    return requestJson<GlobalGapReport>(
      `/harvesters/gap-report${qs ? `?${qs}` : ""}`,
    );
  },

  getHarvesterGapReportExportUrl(params: {
    format: "csv" | "json" | "markdown";
    year?: number;
    collection_id?: string;
  }): string {
    const search = new URLSearchParams();
    search.set("format", params.format);
    if (params.year !== undefined) search.set("year", String(params.year));
    if (params.collection_id) search.set("collection_id", params.collection_id);
    return `${API_BASE_URL}/harvesters/gap-report/export?${search.toString()}`;
  },
};
