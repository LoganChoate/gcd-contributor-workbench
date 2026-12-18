import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { apiClient, ApiClientError } from "../api/client";
import {
  buildSampleExtractionResult,
  createEmptySequence,
  generateOfflineStructuredBundle,
  generateOfflineTsvBundle,
  SAMPLE_ISSUE_DRAFT,
  SAMPLE_SEARCH_RESULTS,
  validateDraftOffline,
} from "../data/sampleData";
import type {
  BenchmarkApprovalStatus,
  BenchmarkEntry,
  BenchmarkStatusSource,
  BenchmarkSummary,
  CreatorLinkPreviewResponse,
  CreatorLookupEntry,
  CreditRole,
  ExtractorProvider,
  FieldConfidence,
  GcdSearchResult,
  IssueDraft,
  SavedDraftSummary,
  SequenceDraft,
  StoryType,
  StructuredExportBundle,
  TsvExportBundle,
  UploadedScanImage,
  ValidationReport,
  WorkbenchLaunchPayload,
} from "../types/gcd";

interface WorkbenchViewProps {
  initialPayload?: WorkbenchLaunchPayload | null;
  offlinePreview: boolean;
}

const STORY_TYPES: StoryType[] = [
  "cover",
  "comic story",
  "text story",
  "text article",
  "letters page",
  "advertisement",
  "pinup",
  "cover reprint",
  "cartoon",
  "credits, title page",
  "blank page(s)",
  "promo (ad from the publisher)",
  "statement of ownership",
  "illustration",
  "other",
];

const CREDIT_ROLES: CreditRole[] = [
  "script",
  "pencils",
  "inks",
  "colors",
  "letters",
  "editing",
];

function downloadUtf8File(
  filename: string,
  content: string,
  mimeType = "text/tab-separated-values;charset=utf-8",
): void {
  const blob = new Blob([content], { type: mimeType });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
}

const OFFLINE_DRAFTS_KEY = "gcd_workbench_offline_drafts_v1";
const OFFLINE_BENCHMARKS_KEY = "gcd_workbench_offline_benchmarks_v1";

function formatElapsedTime(totalSeconds: number): string {
  const mins = Math.floor(totalSeconds / 60);
  const secs = Math.floor(totalSeconds % 60);
  return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
}

function readOfflineBenchmarks(): BenchmarkEntry[] {
  try {
    const raw = window.localStorage.getItem(OFFLINE_BENCHMARKS_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? (parsed as BenchmarkEntry[]) : [];
  } catch {
    return [];
  }
}

function writeOfflineBenchmarks(entries: BenchmarkEntry[]): void {
  try {
    window.localStorage.setItem(OFFLINE_BENCHMARKS_KEY, JSON.stringify(entries));
  } catch {
    // Ignore storage quota errors
  }
}

function summarizeOfflineBenchmarks(entries: BenchmarkEntry[]): BenchmarkSummary {
  const total_logged = entries.length;
  const approved_count = entries.filter(
    (e) => e.approval_status === "approved",
  ).length;
  const submitted_count = entries.filter(
    (e) => e.approval_status === "submitted",
  ).length;
  const revision_requested_count = entries.filter(
    (e) => e.approval_status === "revision_requested",
  ).length;
  const sorted = [...entries].map((e) => e.elapsed_seconds).sort((a, b) => a - b);
  const avg_seconds_per_issue =
    total_logged > 0
      ? sorted.reduce((acc, v) => acc + v, 0) / total_logged
      : 0;
  const median_seconds_per_issue =
    total_logged === 0
      ? 0
      : total_logged % 2 === 1
        ? sorted[Math.floor(total_logged / 2)]
        : (sorted[total_logged / 2 - 1] + sorted[total_logged / 2]) / 2;
  const denom = approved_count + revision_requested_count;
  const first_pass_approval_rate_pct =
    denom > 0 ? Math.round((approved_count / denom) * 1000) / 10 : 0;
  return {
    total_logged,
    approved_count,
    submitted_count,
    revision_requested_count,
    avg_seconds_per_issue: Math.round(avg_seconds_per_issue * 10) / 10,
    median_seconds_per_issue: Math.round(median_seconds_per_issue * 10) / 10,
    first_pass_approval_rate_pct,
    entries,
  };
}

function createEmptyIssueDraft(): IssueDraft {
  return {
    draft_id: null,
    gcd_issue_id: null,
    gcd_series_id: null,
    series_name: "",
    publisher_name: "",
    number: "",
    volume: "",
    no_volume: false,
    indicia_publisher: "",
    brand: "",
    publication_date: "",
    key_date: "",
    indicia_frequency: "",
    price: "",
    page_count: null,
    page_count_uncertain: false,
    editing: "",
    no_editing: false,
    barcode: "",
    no_barcode: false,
    isbn: "",
    no_isbn: false,
    on_sale_date: "",
    notes: "",
    sequences: [],
    updated_at: null,
  };
}

async function rotateImageFile90(
  file: File,
): Promise<{ file: File; url: string }> {
  const objectUrl = URL.createObjectURL(file);
  try {
    const img = await new Promise<HTMLImageElement>((resolve, reject) => {
      const el = new Image();
      el.onload = () => resolve(el);
      el.onerror = () =>
        reject(new Error("Could not decode image for rotation."));
      el.src = objectUrl;
    });
    const canvas = document.createElement("canvas");
    canvas.width = img.naturalHeight || img.height;
    canvas.height = img.naturalWidth || img.width;
    const ctx = canvas.getContext("2d");
    if (!ctx) {
      throw new Error("Canvas 2D context unavailable.");
    }
    ctx.translate(canvas.width / 2, canvas.height / 2);
    ctx.rotate(Math.PI / 2);
    ctx.drawImage(img, -img.width / 2, -img.height / 2);

    const mime =
      file.type === "image/png" || file.type === "image/webp"
        ? file.type
        : "image/jpeg";
    const blob = await new Promise<Blob>((resolve, reject) => {
      canvas.toBlob(
        (b) =>
          b ? resolve(b) : reject(new Error("Failed to encode rotated image.")),
        mime,
        0.92,
      );
    });
    const rotatedFile = new File([blob], file.name, {
      type: mime,
      lastModified: Date.now(),
    });
    return { file: rotatedFile, url: URL.createObjectURL(rotatedFile) };
  } finally {
    URL.revokeObjectURL(objectUrl);
  }
}

function readOfflineDrafts(): IssueDraft[] {
  try {
    const raw = window.localStorage.getItem(OFFLINE_DRAFTS_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? (parsed as IssueDraft[]) : [];
  } catch {
    return [];
  }
}

function writeOfflineDrafts(drafts: IssueDraft[]): void {
  try {
    window.localStorage.setItem(OFFLINE_DRAFTS_KEY, JSON.stringify(drafts));
  } catch {
    // Ignore storage quota errors
  }
}

function toDraftSummary(d: IssueDraft): SavedDraftSummary {
  const report = validateDraftOffline(d);
  return {
    draft_id: d.draft_id ?? `offline-${Date.now()}`,
    gcd_issue_id: d.gcd_issue_id ?? null,
    gcd_series_id: d.gcd_series_id ?? null,
    series_name: d.series_name,
    publisher_name: d.publisher_name,
    number: d.number,
    publication_date: d.publication_date,
    sequence_count: d.sequences.length,
    error_count: report.error_count,
    warning_count: report.warning_count,
    updated_at: d.updated_at ?? new Date().toISOString(),
  };
}

function ConfidenceBadge({ conf }: { conf?: FieldConfidence }) {
  if (!conf) return null;
  const pct = Math.round(conf.confidence * 100);
  const isHigh = !conf.needs_review && conf.confidence >= 0.85;
  return (
    <span
      title={`Source: ${conf.source} (${pct}% confidence)`}
      className={`ml-1.5 inline-flex items-center rounded px-1.5 py-0.5 text-[10px] font-semibold tabular-nums ${
        isHigh
          ? "bg-emerald-100 text-emerald-800"
          : "bg-amber-100 text-amber-800"
      }`}
    >
      {pct}% {conf.source}
    </span>
  );
}

export function WorkbenchView({
  initialPayload,
  offlinePreview,
}: WorkbenchViewProps) {
  const [draft, setDraft] = useState<IssueDraft>(
    () =>
      initialPayload?.draft ??
      (offlinePreview
        ? structuredClone(SAMPLE_ISSUE_DRAFT)
        : createEmptyIssueDraft()),
  );
  const [images, setImages] = useState<UploadedScanImage[]>(
    () => initialPayload?.images ?? [],
  );
  const [activeImageIdx, setActiveImageIdx] = useState(0);
  const [confidences, setConfidences] = useState<FieldConfidence[]>(
    () => initialPayload?.confidences ?? [],
  );
  const [detectedBarcodes, setDetectedBarcodes] = useState<string[]>(
    () => initialPayload?.detectedBarcodes ?? [],
  );
  const [extractWarnings, setExtractWarnings] = useState<string[]>(
    () => initialPayload?.warnings ?? [],
  );

  // Sync when launched from Dashboard or Capture
  useEffect(() => {
    if (!initialPayload) return;
    setDraft(initialPayload.draft);
    setElapsedSeconds(0);
    if (initialPayload.images) {
      setImages(initialPayload.images);
      setActiveImageIdx(0);
    }
    setConfidences(initialPayload.confidences ?? []);
    setDetectedBarcodes(initialPayload.detectedBarcodes ?? []);
    setExtractWarnings(initialPayload.warnings ?? []);
  }, [initialPayload]);

  // Mobile pane switcher
  const [mobilePane, setMobilePane] = useState<"photo" | "editor" | "coach">(
    "editor",
  );
  // Center editor tab
  const [editorTab, setEditorTab] = useState<"issue" | "sequences">("issue");

  // Left pane: viewer & extraction state
  const [zoom, setZoom] = useState(1);
  const [showOverlays, setShowOverlays] = useState(true);
  const [provider, setProvider] = useState<ExtractorProvider>("local_ocr");
  const [extracting, setExtracting] = useState(false);
  const [isDragging, setIsDragging] = useState(false);

  // Search autocomplete state
  const [searchQuery, setSearchQuery] = useState("");
  const [searchResults, setSearchResults] = useState<GcdSearchResult[]>([]);
  const [searching, setSearching] = useState(false);
  const [searchOpen, setSearchOpen] = useState(false);

  // Validation & Export state
  const [validation, setValidation] = useState<ValidationReport>(() =>
    validateDraftOffline(draft),
  );
  const [exportFormat, setExportFormat] = useState<"tsv" | "json" | "yaml">(
    "tsv",
  );
  const [tsvBundle, setTsvBundle] = useState<TsvExportBundle>(() =>
    generateOfflineTsvBundle(draft, validateDraftOffline(draft)),
  );
  const [structuredBundle, setStructuredBundle] =
    useState<StructuredExportBundle>(() =>
      generateOfflineStructuredBundle(
        draft,
        "json",
        validateDraftOffline(draft),
      ),
    );
  const [tsvTab, setTsvTab] = useState<"issue" | "sequences">("issue");
  const [validating, setValidating] = useState(false);
  const [actionStatus, setActionStatus] = useState<string | null>(
    initialPayload?.sourceLabel ?? null,
  );

  // Saved Drafts state
  const [savedDrafts, setSavedDrafts] = useState<SavedDraftSummary[]>([]);
  const [draftsOpen, setDraftsOpen] = useState(false);
  const [savingDraft, setSavingDraft] = useState(false);
  const [loadingDrafts, setLoadingDrafts] = useState(false);
  const [isDirty, setIsDirty] = useState(false);
  const [lastSavedLabel, setLastSavedLabel] = useState<string | null>(null);

  // Creator Auto-Linking Preview state
  const [creatorPreviewOpen, setCreatorPreviewOpen] = useState(false);
  const [creatorPreviewLoading, setCreatorPreviewLoading] = useState(false);
  const [creatorPreview, setCreatorPreview] =
    useState<CreatorLinkPreviewResponse | null>(null);

  // Session Benchmark Timer & Log state
  const [elapsedSeconds, setElapsedSeconds] = useState(0);
  const [timerPaused, setTimerPaused] = useState(false);
  const [benchmarksOpen, setBenchmarksOpen] = useState(false);
  const [loggingBenchmark, setLoggingBenchmark] = useState(false);
  const [benchmarkSummary, setBenchmarkSummary] =
    useState<BenchmarkSummary | null>(null);
  const [reconcilingDump, setReconcilingDump] = useState(false);
  const [emailSyncOpen, setEmailSyncOpen] = useState(false);
  const [emailSubject, setEmailSubject] = useState("");
  const [emailBody, setEmailBody] = useState("");
  const [syncingEmail, setSyncingEmail] = useState(false);

  const lastActivityRef = useRef<number>(Date.now());
  const tsvIssueInputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    const markActive = () => {
      lastActivityRef.current = Date.now();
      if (
        typeof document === "undefined" ||
        document.visibilityState !== "hidden"
      ) {
        setTimerPaused(false);
      }
    };
    const handleVisibility = () => {
      if (document.visibilityState === "hidden") {
        setTimerPaused(true);
      } else {
        lastActivityRef.current = Date.now();
        setTimerPaused(false);
      }
    };

    window.addEventListener("mousemove", markActive, { passive: true });
    window.addEventListener("keydown", markActive, { passive: true });
    window.addEventListener("pointerdown", markActive, { passive: true });
    document.addEventListener("visibilitychange", handleVisibility);

    const timer = window.setInterval(() => {
      const hidden =
        typeof document !== "undefined" &&
        document.visibilityState === "hidden";
      const idle = Date.now() - lastActivityRef.current >= 60000;
      if (hidden || idle) {
        setTimerPaused(true);
        return;
      }
      setTimerPaused(false);
      setElapsedSeconds((prev) => prev + 1);
    }, 1000);

    return () => {
      window.clearInterval(timer);
      window.removeEventListener("mousemove", markActive);
      window.removeEventListener("keydown", markActive);
      window.removeEventListener("pointerdown", markActive);
      document.removeEventListener("visibilitychange", handleVisibility);
    };
  }, []);

  const refreshBenchmarks = useCallback(async () => {
    try {
      if (offlinePreview) {
        setBenchmarkSummary(summarizeOfflineBenchmarks(readOfflineBenchmarks()));
        return;
      }
      const res = await apiClient.listBenchmarks(100);
      setBenchmarkSummary(res);
    } catch (err) {
      if (err instanceof ApiClientError && err.isNetworkError) {
        setBenchmarkSummary(summarizeOfflineBenchmarks(readOfflineBenchmarks()));
      }
    }
  }, [offlinePreview]);

  useEffect(() => {
    void refreshBenchmarks();
  }, [refreshBenchmarks]);

  const updateDraft = useCallback(
    (updater: IssueDraft | ((prev: IssueDraft) => IssueDraft)) => {
      setDraft(updater);
      setIsDirty(true);
    },
    [],
  );

  const refreshSavedDrafts = useCallback(async () => {
    setLoadingDrafts(true);
    try {
      if (offlinePreview) {
        setSavedDrafts(readOfflineDrafts().map(toDraftSummary));
        return;
      }
      const list = await apiClient.listDrafts(50, 0);
      setSavedDrafts(list);
    } catch (err) {
      if (err instanceof ApiClientError && err.isNetworkError) {
        setSavedDrafts(readOfflineDrafts().map(toDraftSummary));
      }
    } finally {
      setLoadingDrafts(false);
    }
  }, [offlinePreview]);

  useEffect(() => {
    void refreshSavedDrafts();
  }, [refreshSavedDrafts]);

  useEffect(() => {
    if (offlinePreview) return;
    let cancelled = false;
    apiClient
      .getExtractorStatus()
      .then((status) => {
        if (!cancelled && status.default_provider) {
          setProvider(status.default_provider);
        }
      })
      .catch(() => {
        // Ignore if backend unreachable; keep default dropdown value
      });
    return () => {
      cancelled = true;
    };
  }, [offlinePreview]);

  const confidenceByPath = useMemo(() => {
    const map = new Map<string, FieldConfidence>();
    for (const c of confidences) {
      map.set(c.field_path, c);
    }
    return map;
  }, [confidences]);

  const getIssueConfidence = useCallback(
    (field: string): FieldConfidence | undefined =>
      confidenceByPath.get(`issue.${field}`) ?? confidenceByPath.get(field),
    [confidenceByPath],
  );

  const runValidationAndTsv = useCallback(
    async (
      targetDraft: IssueDraft,
      fmt: "tsv" | "json" | "yaml" = exportFormat,
    ) => {
      setValidating(true);
      const offlineReport = validateDraftOffline(targetDraft);
      if (offlinePreview) {
        setValidation(offlineReport);
        if (fmt === "tsv") {
          setTsvBundle(generateOfflineTsvBundle(targetDraft, offlineReport));
        } else {
          setStructuredBundle(
            generateOfflineStructuredBundle(targetDraft, fmt, offlineReport),
          );
        }
        setValidating(false);
        return;
      }
      try {
        if (fmt === "tsv") {
          const [valRes, tsvRes] = await Promise.all([
            apiClient.validateDraft(targetDraft),
            apiClient.exportTsv(targetDraft),
          ]);
          setValidation(valRes);
          setTsvBundle(tsvRes);
        } else {
          const [valRes, structRes] = await Promise.all([
            apiClient.validateDraft(targetDraft),
            apiClient.exportStructured(targetDraft, fmt),
          ]);
          setValidation(valRes);
          setStructuredBundle(structRes);
        }
      } catch {
        setValidation(offlineReport);
        if (fmt === "tsv") {
          setTsvBundle(generateOfflineTsvBundle(targetDraft, offlineReport));
        } else {
          setStructuredBundle(
            generateOfflineStructuredBundle(targetDraft, fmt, offlineReport),
          );
        }
      } finally {
        setValidating(false);
      }
    },
    [offlinePreview, exportFormat],
  );

  // Debounced live validation + export preview
  useEffect(() => {
    const timer = window.setTimeout(() => {
      void runValidationAndTsv(draft, exportFormat);
    }, 320);
    return () => window.clearTimeout(timer);
  }, [draft, exportFormat, runValidationAndTsv]);

  // Debounced GCD search
  useEffect(() => {
    const q = searchQuery.trim();
    if (q.length < 2) {
      setSearchResults([]);
      return;
    }
    const timer = window.setTimeout(async () => {
      setSearching(true);
      try {
        const res = await apiClient.searchGcd(q, "", 12);
        setSearchResults(res);
      } catch {
        const filtered = SAMPLE_SEARCH_RESULTS.filter(
          (r) =>
            r.label.toLowerCase().includes(q.toLowerCase()) ||
            r.subtitle.toLowerCase().includes(q.toLowerCase()),
        );
        setSearchResults(filtered);
      } finally {
        setSearching(false);
        setSearchOpen(true);
      }
    }, 250);
    return () => window.clearTimeout(timer);
  }, [searchQuery]);

  // Keyboard shortcuts
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
        e.preventDefault();
        void runValidationAndTsv(draft);
      } else if (e.altKey && e.key === "1") {
        e.preventDefault();
        setEditorTab("issue");
      } else if (e.altKey && e.key === "2") {
        e.preventDefault();
        setEditorTab("sequences");
      } else if (e.altKey && e.key.toLowerCase() === "n") {
        e.preventDefault();
        setEditorTab("sequences");
        setDraft((prev) => ({
          ...prev,
          sequences: [
            ...prev.sequences,
            createEmptySequence(prev.sequences.length),
          ],
        }));
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [draft, runValidationAndTsv]);

  const addFilesToViewer = (fileList: FileList | null) => {
    if (!fileList || fileList.length === 0) return;
    const added: UploadedScanImage[] = Array.from(fileList).map((file, i) => ({
      id: `${Date.now()}-${i}`,
      name: file.name,
      url: URL.createObjectURL(file),
      file,
    }));
    setImages((prev) => {
      const next = [...prev, ...added];
      setActiveImageIdx(prev.length);
      return next;
    });
  };

  const handleRotateActiveImage = async () => {
    const current = images[activeImageIdx];
    if (!current?.file) return;
    try {
      const { file: rotatedFile, url: rotatedUrl } = await rotateImageFile90(
        current.file,
      );
      setImages((prev) =>
        prev.map((img, i) =>
          i === activeImageIdx
            ? { ...img, file: rotatedFile, url: rotatedUrl }
            : img,
        ),
      );
      setActionStatus(`Rotated "${current.name}" 90° clockwise.`);
    } catch {
      setActionStatus(`Could not rotate "${current.name}".`);
    }
  };

  const handleRemoveActiveImage = () => {
    if (images.length === 0) return;
    setImages((prev) => {
      const next = prev.filter((_, i) => i !== activeImageIdx);
      setActiveImageIdx((cur) => Math.max(0, Math.min(cur, next.length - 1)));
      return next;
    });
  };

  const handleExtractFromViewer = async () => {
    const files = images
      .map((img) => img.file)
      .filter((f): f is File => Boolean(f));

    if (files.length === 0) {
      if (offlinePreview) {
        const sample = buildSampleExtractionResult(provider, draft.gcd_issue_id);
        setDraft(sample.draft);
        setConfidences(sample.confidences);
        setDetectedBarcodes(sample.detected_barcodes);
        setExtractWarnings(sample.warnings);
        setActionStatus("Populated sample OCR/barcode extraction preview.");
      } else {
        setActionStatus("Attach or drop at least one comic scan image first.");
      }
      return;
    }

    setExtracting(true);
    try {
      if (offlinePreview) {
        const sample = buildSampleExtractionResult(provider, draft.gcd_issue_id);
        setDraft(sample.draft);
        setConfidences(sample.confidences);
        setDetectedBarcodes(sample.detected_barcodes);
        setExtractWarnings(sample.warnings);
        setActionStatus("Populated sample OCR/barcode extraction preview.");
        return;
      }

      const imageLabels = images
        .filter((img) => Boolean(img.file))
        .map((img) => img.slot || img.name);
      const res = await apiClient.extractFromImages(files, {
        gcdIssueId: draft.gcd_issue_id ?? null,
        provider,
        imageLabels,
      });
      setDraft(res.draft);
      setElapsedSeconds(0);
      setConfidences(res.confidences);
      setDetectedBarcodes(res.detected_barcodes);
      setExtractWarnings(res.warnings);
      setActionStatus(`Extracted draft via ${res.provider}.`);
      void runCreatorPreview(res.draft, false);
    } catch (err) {
      if (err instanceof ApiClientError && err.isNetworkError) {
        const sample = buildSampleExtractionResult(provider, draft.gcd_issue_id);
        setDraft(sample.draft);
        setConfidences(sample.confidences);
        setDetectedBarcodes(sample.detected_barcodes);
        setExtractWarnings(sample.warnings);
        setActionStatus("Backend unreachable — populated sample OCR/barcode preview.");
      } else {
        setActionStatus(
          err instanceof Error
            ? err.message
            : "Extraction failed. Check image format and provider settings.",
        );
      }
    } finally {
      setExtracting(false);
    }
  };

  const handleClonePrevious = async () => {
    const id = draft.gcd_issue_id;
    if (!id) {
      setActionStatus("Enter or load a GCD Issue ID before cloning previous issue.");
      return;
    }
    try {
      if (offlinePreview) {
        setDraft((prev) => ({
          ...prev,
          editing: prev.editing || "Stan Lee",
          indicia_frequency: prev.indicia_frequency || "monthly",
          notes: `${prev.notes ? prev.notes + " " : ""}[Cloned recurring series metadata in Offline Preview]`,
        }));
        setActionStatus("Applied Offline Preview clone from previous issue.");
        return;
      }
      const cloned = await apiClient.clonePreviousIssue(id);
      setDraft(cloned);
      setActionStatus(`Cloned recurring credits from issue prior to #${id}.`);
    } catch (err) {
      if (err instanceof ApiClientError && err.isNetworkError) {
        setDraft((prev) => ({
          ...prev,
          editing: prev.editing || "Stan Lee",
          indicia_frequency: prev.indicia_frequency || "monthly",
          notes: `${prev.notes ? prev.notes + " " : ""}[Cloned recurring series metadata in Offline Preview]`,
        }));
        setActionStatus("Backend unreachable — applied Offline Preview clone.");
      } else {
        setActionStatus(
          err instanceof Error ? err.message : "Failed to clone previous issue.",
        );
      }
    }
  };

  const handleSelectSearchResult = async (res: GcdSearchResult) => {
    setSearchOpen(false);
    setSearchQuery(res.label);
    if (res.entity_type === "issue") {
      try {
        if (offlinePreview) {
          setDraft((prev) => ({
            ...prev,
            gcd_issue_id: res.gcd_id,
            series_name: res.label.split("#")[0].trim(),
          }));
          setActionStatus(`Selected ${res.label} (Offline Preview)`);
          return;
        }
        const loaded = await apiClient.getIssueDraft(res.gcd_id);
        setDraft(loaded);
        setElapsedSeconds(0);
        setActionStatus(`Loaded GCD Issue #${res.gcd_id}: ${res.label}`);
      } catch (err) {
        if (err instanceof ApiClientError && err.isNetworkError) {
          setDraft((prev) => ({
            ...prev,
            gcd_issue_id: res.gcd_id,
            series_name: res.label.split("#")[0].trim(),
          }));
          setActionStatus(`Selected ${res.label} (Offline Preview)`);
        } else {
          setActionStatus(
            err instanceof Error ? err.message : "Failed to load issue draft.",
          );
        }
      }
    } else if (res.entity_type === "indicia_publisher") {
      setDraft((prev) => ({ ...prev, indicia_publisher: res.label }));
    } else if (res.entity_type === "brand") {
      setDraft((prev) => ({ ...prev, brand: res.label }));
    } else if (res.entity_type === "series") {
      setDraft((prev) => ({
        ...prev,
        gcd_series_id: res.gcd_id,
        series_name: res.label,
      }));
    } else if (res.entity_type === "creator") {
      try {
        await navigator.clipboard.writeText(res.label);
        setActionStatus(`Copied creator "${res.label}" to clipboard.`);
      } catch {
        setActionStatus(`Selected creator: ${res.label}`);
      }
    }
  };

  const handleImportTsvFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const lower = file.name.toLowerCase();
    const isStructured =
      lower.endsWith(".json") ||
      lower.endsWith(".yaml") ||
      lower.endsWith(".yml");
    try {
      const imported = isStructured
        ? await apiClient.importStructured(file)
        : await apiClient.importTsv(file);
      updateDraft(imported);
      setActionStatus(`Imported ${file.name} into Workbench.`);
    } catch (err) {
      if (err instanceof ApiClientError && err.isNetworkError) {
        setActionStatus(
          isStructured
            ? "Structured import requires the backend /api/import/structured endpoint (backend unreachable)."
            : "TSV import requires the backend /api/import/tsv endpoint (backend unreachable).",
        );
      } else {
        setActionStatus(
          err instanceof Error ? err.message : `Failed to import ${file.name}.`,
        );
      }
    } finally {
      e.target.value = "";
    }
  };

  const handleSaveDraft = async () => {
    setSavingDraft(true);
    const nowTime = new Date().toLocaleTimeString([], {
      hour: "2-digit",
      minute: "2-digit",
    });
    try {
      if (offlinePreview) {
        const nextId = draft.draft_id || `offline-${Date.now()}`;
        const saved: IssueDraft = {
          ...draft,
          draft_id: nextId,
          updated_at: new Date().toISOString(),
        };
        const existing = readOfflineDrafts().filter(
          (d) => d.draft_id !== nextId,
        );
        writeOfflineDrafts([saved, ...existing]);
        setDraft(saved);
        setSavedDrafts([saved, ...existing].map(toDraftSummary));
        setIsDirty(false);
        setLastSavedLabel(`Saved at ${nowTime} (Offline)`);
        setActionStatus(`Saved draft "${saved.series_name} #${saved.number}" locally.`);
        return;
      }

      const saved = await apiClient.saveDraft(draft);
      setDraft(saved);
      setIsDirty(false);
      setLastSavedLabel(`Saved at ${nowTime}`);
      setActionStatus(`Saved draft "${saved.series_name} #${saved.number}".`);
      await refreshSavedDrafts();
      void autoUpsertBenchmark("draft", "auto_timer", saved);
    } catch (err) {
      if (err instanceof ApiClientError && err.isNetworkError) {
        const nextId = draft.draft_id || `offline-${Date.now()}`;
        const saved: IssueDraft = {
          ...draft,
          draft_id: nextId,
          updated_at: new Date().toISOString(),
        };
        const existing = readOfflineDrafts().filter(
          (d) => d.draft_id !== nextId,
        );
        writeOfflineDrafts([saved, ...existing]);
        setDraft(saved);
        setSavedDrafts([saved, ...existing].map(toDraftSummary));
        setIsDirty(false);
        setLastSavedLabel(`Saved at ${nowTime} (Offline)`);
        setActionStatus("Backend unreachable — saved draft to browser storage.");
      } else {
        setActionStatus(
          err instanceof Error ? err.message : "Failed to save draft.",
        );
      }
    } finally {
      setSavingDraft(false);
    }
  };

  const handleLoadSavedDraft = async (draftId: string) => {
    try {
      if (offlinePreview) {
        const found = readOfflineDrafts().find((d) => d.draft_id === draftId);
        if (found) {
          setDraft(found);
          setIsDirty(false);
          setDraftsOpen(false);
          setActionStatus(`Loaded draft "${found.series_name} #${found.number}".`);
        }
        return;
      }
      const loaded = await apiClient.getDraft(draftId);
      setDraft(loaded);
      setIsDirty(false);
      setDraftsOpen(false);
      setActionStatus(`Loaded draft "${loaded.series_name} #${loaded.number}".`);
    } catch (err) {
      setActionStatus(
        err instanceof Error ? err.message : "Failed to load saved draft.",
      );
    }
  };

  const handleDeleteSavedDraft = async (draftId: string) => {
    try {
      if (offlinePreview) {
        const remaining = readOfflineDrafts().filter(
          (d) => d.draft_id !== draftId,
        );
        writeOfflineDrafts(remaining);
        setSavedDrafts(remaining.map(toDraftSummary));
        setActionStatus("Deleted offline saved draft.");
        return;
      }
      await apiClient.deleteDraft(draftId);
      setSavedDrafts((prev) => prev.filter((d) => d.draft_id !== draftId));
      setActionStatus("Deleted saved draft.");
    } catch (err) {
      setActionStatus(
        err instanceof Error ? err.message : "Failed to delete draft.",
      );
    }
  };

  const runCreatorPreview = useCallback(
    async (targetDraft: IssueDraft, openDrawer: boolean) => {
      if (openDrawer) {
        setCreatorPreviewOpen(true);
      }
      setCreatorPreviewLoading(true);
      try {
        if (offlinePreview) {
          setCreatorPreview({
            dump_loaded: false,
            total_credits: 0,
            exact_matches: 0,
            ambiguous_matches: 0,
            unmatched_count: 0,
            entries: [],
          });
          return;
        }
        const res = await apiClient.previewCreatorLinks(targetDraft);
        setCreatorPreview(res);
      } catch (err) {
        if (err instanceof ApiClientError && err.isNetworkError) {
          setCreatorPreview({
            dump_loaded: false,
            total_credits: 0,
            exact_matches: 0,
            ambiguous_matches: 0,
            unmatched_count: 0,
            entries: [],
          });
        } else if (openDrawer) {
          setActionStatus(
            err instanceof Error
              ? err.message
              : "Failed to preview creator links.",
          );
        }
      } finally {
        setCreatorPreviewLoading(false);
      }
    },
    [offlinePreview],
  );

  const handlePreviewCreatorLinks = useCallback(
    async (targetDraft: IssueDraft = draft) => {
      await runCreatorPreview(targetDraft, true);
    },
    [draft, runCreatorPreview],
  );

  const creditSignature = useMemo(
    () =>
      JSON.stringify({
        editing: draft.no_editing ? "" : draft.editing,
        seqs: draft.sequences.map((s) => ({
          script: s.no_script ? "" : s.script,
          pencils: s.no_pencils ? "" : s.pencils,
          inks: s.no_inks ? "" : s.inks,
          colors: s.no_colors ? "" : s.colors,
          letters: s.no_letters ? "" : s.letters,
          editing: s.no_editing ? "" : s.editing,
        })),
      }),
    [draft.editing, draft.no_editing, draft.sequences],
  );

  useEffect(() => {
    if (offlinePreview) return;
    const hasAnyCredit =
      (!draft.no_editing && draft.editing.trim().length > 0) ||
      draft.sequences.some(
        (s) =>
          (!s.no_script && s.script.trim()) ||
          (!s.no_pencils && s.pencils.trim()) ||
          (!s.no_inks && s.inks.trim()) ||
          (!s.no_colors && s.colors.trim()) ||
          (!s.no_letters && s.letters.trim()) ||
          (!s.no_editing && s.editing.trim()),
      );
    if (!hasAnyCredit) return;
    const timer = window.setTimeout(() => {
      void runCreatorPreview(draft, false);
    }, 1000);
    return () => window.clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [creditSignature, offlinePreview, runCreatorPreview]);

  const handleFixCreatorName = (entry: CreatorLookupEntry) => {
    if (!entry.suggested_name) return;
    const replaceToken = (raw: string): string =>
      raw
        .split(";")
        .map((part) => {
          const trimmed = part.trim();
          const nameOnly = trimmed.replace(/\s*\([^)]*\)\s*$/, "").trim();
          if (nameOnly.toLowerCase() === entry.parsed_name.toLowerCase()) {
            return entry.role_qualifier
              ? `${entry.suggested_name} (${entry.role_qualifier})`
              : entry.suggested_name;
          }
          return trimmed;
        })
        .join("; ");

    let updated: IssueDraft = draft;
    if (entry.field_path === "issue.editing") {
      updated = { ...draft, editing: replaceToken(draft.editing) };
    } else {
      const match = /^sequences\[(\d+)\]\.(script|pencils|inks|colors|letters|editing)$/.exec(
        entry.field_path,
      );
      if (match) {
        const seqIdx = Number.parseInt(match[1], 10);
        const role = match[2] as CreditRole;
        updated = {
          ...draft,
          sequences: draft.sequences.map((seq, i) =>
            i === seqIdx ? { ...seq, [role]: replaceToken(seq[role]) } : seq,
          ),
        };
      }
    }
    updateDraft(updated);
    setActionStatus(
      `Updated "${entry.parsed_name}" -> "${entry.suggested_name}".`,
    );
    void handlePreviewCreatorLinks(updated);
  };

  const autoUpsertBenchmark = useCallback(
    async (
      status: BenchmarkApprovalStatus,
      statusSource: BenchmarkStatusSource,
      targetDraft: IssueDraft = draft,
    ) => {
      const payload = {
        gcd_issue_id: targetDraft.gcd_issue_id ?? null,
        series_name: targetDraft.series_name,
        number: targetDraft.number,
        publisher_name: targetDraft.publisher_name,
        photo_count: images.length,
        provider,
        elapsed_seconds: elapsedSeconds,
        validation_errors: validation.error_count,
        validation_warnings: validation.warning_count,
        approval_status: status,
        status_source: statusSource,
        upsert_by_issue: true,
      };
      try {
        if (offlinePreview) {
          const existing = readOfflineBenchmarks();
          const idx = existing.findIndex(
            (b) =>
              targetDraft.gcd_issue_id &&
              b.gcd_issue_id === targetDraft.gcd_issue_id,
          );
          if (idx >= 0) {
            const cur = existing[idx];
            const nextStatus =
              cur.approval_status === "approved" &&
              (status === "draft" || status === "exported")
                ? "approved"
                : status;
            existing[idx] = {
              ...cur,
              ...payload,
              approval_status: nextStatus,
            };
            writeOfflineBenchmarks(existing);
            setBenchmarkSummary(summarizeOfflineBenchmarks(existing));
          } else {
            const entry: BenchmarkEntry = {
              benchmark_id: `bench-${Date.now()}`,
              gcd_issue_id: payload.gcd_issue_id,
              changeset_id: null,
              series_name: payload.series_name,
              number: payload.number,
              publisher_name: payload.publisher_name,
              photo_count: payload.photo_count,
              provider: payload.provider,
              elapsed_seconds: payload.elapsed_seconds,
              validation_errors: payload.validation_errors,
              validation_warnings: payload.validation_warnings,
              approval_status: status,
              changeset_url: "",
              approver_name: "",
              latest_editor_comment: "",
              status_source: statusSource,
              last_synced_at: null,
              notes: "",
              created_at: new Date().toISOString(),
            };
            const updated = [entry, ...existing];
            writeOfflineBenchmarks(updated);
            setBenchmarkSummary(summarizeOfflineBenchmarks(updated));
          }
          return;
        }
        await apiClient.createBenchmark(payload);
        await refreshBenchmarks();
      } catch {
        // Silent auto-upsert never blocks Save or Export
      }
    },
    [
      draft,
      images.length,
      provider,
      elapsedSeconds,
      validation.error_count,
      validation.warning_count,
      offlinePreview,
      refreshBenchmarks,
    ],
  );

  const handleLogBenchmark = async () => {
    setLoggingBenchmark(true);
    try {
      const payload = {
        gcd_issue_id: draft.gcd_issue_id ?? null,
        series_name: draft.series_name,
        number: draft.number,
        publisher_name: draft.publisher_name,
        photo_count: images.length,
        provider,
        elapsed_seconds: elapsedSeconds,
        validation_errors: validation.error_count,
        validation_warnings: validation.warning_count,
        approval_status: "draft" as BenchmarkApprovalStatus,
        status_source: "manual" as BenchmarkStatusSource,
        upsert_by_issue: true,
      };
      if (offlinePreview) {
        const entry: BenchmarkEntry = {
          benchmark_id: `bench-${Date.now()}`,
          gcd_issue_id: payload.gcd_issue_id,
          changeset_id: null,
          series_name: payload.series_name,
          number: payload.number,
          publisher_name: payload.publisher_name,
          photo_count: payload.photo_count,
          provider: payload.provider,
          elapsed_seconds: payload.elapsed_seconds,
          validation_errors: payload.validation_errors,
          validation_warnings: payload.validation_warnings,
          approval_status: "draft",
          changeset_url: "",
          approver_name: "",
          latest_editor_comment: "",
          status_source: "manual",
          last_synced_at: null,
          notes: "",
          created_at: new Date().toISOString(),
        };
        const updated = [entry, ...readOfflineBenchmarks()];
        writeOfflineBenchmarks(updated);
        setBenchmarkSummary(summarizeOfflineBenchmarks(updated));
        setBenchmarksOpen(true);
        setActionStatus(
          `Logged session (${formatElapsedTime(elapsedSeconds)}) locally.`,
        );
        return;
      }
      await apiClient.createBenchmark(payload);
      await refreshBenchmarks();
      setBenchmarksOpen(true);
      setActionStatus(
        `Logged session (${formatElapsedTime(elapsedSeconds)}) for ${draft.series_name || "Untitled"} #${draft.number || "?"}.`,
      );
    } catch (err) {
      setActionStatus(
        err instanceof Error ? err.message : "Failed to log benchmark session.",
      );
    } finally {
      setLoggingBenchmark(false);
    }
  };

  const handleReconcileDump = async () => {
    if (offlinePreview) {
      setActionStatus("Dump reconcile requires live backend connection.");
      return;
    }
    setReconcilingDump(true);
    try {
      const res = await apiClient.reconcileBenchmarksWithDump();
      await refreshBenchmarks();
      setActionStatus(
        res.message ||
          `Reconciled ${res.reconciled_approved_count} of ${res.checked_count} benchmarks against GCD dump.`,
      );
    } catch (err) {
      setActionStatus(
        err instanceof Error ? err.message : "Failed to reconcile dump.",
      );
    } finally {
      setReconcilingDump(false);
    }
  };

  const handleSyncGcdEmail = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!emailBody.trim()) return;
    if (offlinePreview) {
      setActionStatus("GCD Email Sync requires live backend connection.");
      return;
    }
    setSyncingEmail(true);
    try {
      const res = await apiClient.syncBenchmarkEmail({
        subject: emailSubject.trim(),
        body: emailBody.trim(),
      });
      await refreshBenchmarks();
      setEmailSubject("");
      setEmailBody("");
      setEmailSyncOpen(false);
      setActionStatus(
        res.message ||
          `Synced email (${res.parsed_status ?? "updated"}) for ${res.series_name} #${res.number}.`,
      );
    } catch (err) {
      setActionStatus(
        err instanceof Error ? err.message : "Failed to sync GCD email.",
      );
    } finally {
      setSyncingEmail(false);
    }
  };

  const handleUpdateBenchmarkStatus = async (
    benchmarkId: string,
    status: BenchmarkApprovalStatus,
  ) => {
    try {
      if (offlinePreview) {
        const updated = readOfflineBenchmarks().map((b) =>
          b.benchmark_id === benchmarkId ? { ...b, approval_status: status } : b,
        );
        writeOfflineBenchmarks(updated);
        setBenchmarkSummary(summarizeOfflineBenchmarks(updated));
        return;
      }
      await apiClient.updateBenchmark(benchmarkId, { approval_status: status });
      await refreshBenchmarks();
    } catch (err) {
      setActionStatus(
        err instanceof Error ? err.message : "Failed to update benchmark status.",
      );
    }
  };

  const handleDeleteBenchmark = async (benchmarkId: string) => {
    try {
      if (offlinePreview) {
        const remaining = readOfflineBenchmarks().filter(
          (b) => b.benchmark_id !== benchmarkId,
        );
        writeOfflineBenchmarks(remaining);
        setBenchmarkSummary(summarizeOfflineBenchmarks(remaining));
        return;
      }
      await apiClient.deleteBenchmark(benchmarkId);
      await refreshBenchmarks();
    } catch (err) {
      setActionStatus(
        err instanceof Error ? err.message : "Failed to delete benchmark entry.",
      );
    }
  };

  const updateSequence = (
    idx: number,
    patch: Partial<SequenceDraft>,
  ) => {
    setDraft((prev) => ({
      ...prev,
      sequences: prev.sequences.map((seq, i) =>
        i === idx ? { ...seq, ...patch } : seq,
      ),
    }));
  };

  const moveSequence = (idx: number, delta: -1 | 1) => {
    setDraft((prev) => {
      const nextIdx = idx + delta;
      if (nextIdx < 0 || nextIdx >= prev.sequences.length) return prev;
      const copy = [...prev.sequences];
      const [moved] = copy.splice(idx, 1);
      copy.splice(nextIdx, 0, moved);
      return {
        ...prev,
        sequences: copy.map((s, i) => ({ ...s, sequence_number: i })),
      };
    });
  };

  const removeSequence = (idx: number) => {
    setDraft((prev) => ({
      ...prev,
      sequences: prev.sequences
        .filter((_, i) => i !== idx)
        .map((s, i) => ({ ...s, sequence_number: i })),
    }));
  };

  const addSequence = () => {
    setEditorTab("sequences");
    setDraft((prev) => ({
      ...prev,
      sequences: [
        ...prev.sequences,
        createEmptySequence(prev.sequences.length),
      ],
    }));
  };

  const activeImage = images[activeImageIdx];
  const activeSlotKey = activeImage?.slot ?? "cover";
  const activeOverlays = confidences.filter(
    (c) => c.bbox && (!activeImage?.slot || c.bbox.image_id === activeSlotKey),
  );

  return (
    <div className="space-y-3">
      {/* Session Benchmark Timer & Log Bar */}
      <div className="rounded-xl border border-slate-200 bg-white px-4 py-2.5 shadow-xs">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-3 text-xs">
            <span className="font-semibold text-slate-700">
              Session Timer:
            </span>
            <span
              data-testid="session-timer"
              className="rounded-md bg-slate-900 px-2 py-0.5 font-mono text-xs font-bold text-amber-300 tabular-nums"
            >
              {formatElapsedTime(elapsedSeconds)}
            </span>
            {timerPaused && (
              <span className="rounded bg-amber-100 px-1.5 py-0.5 text-[10px] font-semibold text-amber-800">
                Paused
              </span>
            )}
            <span className="rounded bg-emerald-50 px-1.5 py-0.5 text-[10px] font-medium text-emerald-700">
              Auto-tracked
            </span>
            <button
              type="button"
              onClick={() => setElapsedSeconds(0)}
              className="rounded-md border border-slate-200 px-2 py-0.5 text-[11px] font-semibold text-slate-600 hover:bg-slate-50"
            >
              Reset
            </button>
            <button
              type="button"
              disabled={loggingBenchmark}
              onClick={() => void handleLogBenchmark()}
              className="rounded-md border border-emerald-300 bg-emerald-50 px-2.5 py-1 text-[11px] font-semibold text-emerald-800 hover:bg-emerald-100 disabled:opacity-50"
            >
              {loggingBenchmark ? "Logging..." : "Log Session"}
            </button>
          </div>

          <button
            type="button"
            onClick={() => {
              setBenchmarksOpen((prev) => !prev);
              if (!benchmarksOpen) void refreshBenchmarks();
            }}
            className={`rounded-lg border px-2.5 py-1 text-xs font-semibold transition ${
              benchmarksOpen
                ? "border-amber-400 bg-amber-50 text-amber-900"
                : "border-slate-200 text-slate-700 hover:bg-slate-50"
            }`}
          >
            Benchmarks ({benchmarkSummary?.total_logged ?? 0})
          </button>
        </div>

        {benchmarksOpen && benchmarkSummary && (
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
              <p className="text-center text-[11px] text-slate-500 py-2">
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
                            void handleUpdateBenchmarkStatus(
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
                          onClick={() => void handleDeleteBenchmark(b.benchmark_id)}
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
        )}
      </div>

      {/* Mobile Pane Switcher */}
      <div className="grid grid-cols-3 gap-1 rounded-xl border border-slate-200 bg-white p-1 lg:hidden">
        {(
          [
            { id: "photo", label: "1. Photo" },
            { id: "editor", label: "2. Editor" },
            { id: "coach", label: "3. Coach & TSV" },
          ] as const
        ).map((pane) => (
          <button
            key={pane.id}
            type="button"
            onClick={() => setMobilePane(pane.id)}
            className={`rounded-lg py-2 text-xs font-semibold ${
              mobilePane === pane.id
                ? "bg-slate-900 text-white"
                : "text-slate-600"
            }`}
          >
            {pane.label}
          </button>
        ))}
      </div>

      {/* 3-Pane Studio */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
        {/* LEFT PANE: Photo / Scan Viewer */}
        <section
          aria-label="Comic Photo Viewer"
          className={`flex flex-col rounded-xl border border-slate-200 bg-white shadow-xs lg:col-span-3 lg:h-[calc(100vh-11rem)] ${
            mobilePane === "photo" ? "block" : "hidden lg:flex"
          }`}
        >
          <div className="flex items-center justify-between border-b border-slate-200 px-3.5 py-2.5">
            <div className="flex items-center gap-2">
              <h2 className="text-xs font-bold uppercase tracking-wider text-slate-700">
                Scan & Photo Viewer
              </h2>
              {images.length > 0 && (
                <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-semibold text-slate-600 tabular-nums">
                  {activeImageIdx + 1} / {images.length}
                </span>
              )}
            </div>
            <div className="flex items-center gap-1">
              {activeImage?.file && (
                <button
                  type="button"
                  onClick={() => void handleRotateActiveImage()}
                  className="rounded border border-slate-200 px-1.5 py-0.5 text-[11px] font-semibold text-slate-700 hover:bg-slate-50"
                  title="Rotate current photo 90° clockwise"
                >
                  ↻ 90°
                </button>
              )}
              {activeImage && (
                <button
                  type="button"
                  onClick={handleRemoveActiveImage}
                  className="rounded border border-slate-200 px-1.5 py-0.5 text-[11px] font-semibold text-rose-600 hover:bg-rose-50"
                  title="Remove current photo"
                >
                  ✕
                </button>
              )}
              <button
                type="button"
                onClick={() => setZoom((z) => Math.max(0.5, z - 0.25))}
                className="rounded border border-slate-200 px-2 py-0.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
                title="Zoom out"
              >
                -
              </button>
              <span className="w-10 text-center text-[11px] font-medium text-slate-600 tabular-nums">
                {Math.round(zoom * 100)}%
              </span>
              <button
                type="button"
                onClick={() => setZoom((z) => Math.min(3, z + 0.25))}
                className="rounded border border-slate-200 px-2 py-0.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
                title="Zoom in"
              >
                +
              </button>
              <button
                type="button"
                onClick={() => setZoom(1)}
                className="rounded border border-slate-200 px-1.5 py-0.5 text-[11px] text-slate-600 hover:bg-slate-50"
              >
                Reset
              </button>
            </div>
          </div>

          <div
            onDragOver={(e) => {
              e.preventDefault();
              setIsDragging(true);
            }}
            onDragLeave={() => setIsDragging(false)}
            onDrop={(e) => {
              e.preventDefault();
              setIsDragging(false);
              addFilesToViewer(e.dataTransfer.files);
            }}
            className={`workbench-scroll relative flex-1 overflow-auto bg-slate-900/95 p-3 ${
              isDragging ? "ring-2 ring-inset ring-amber-400" : ""
            }`}
          >
            {activeImage ? (
              <div className="flex min-h-full items-center justify-center">
                <div
                  className="relative inline-block origin-center transition-transform"
                  style={{ transform: `scale(${zoom})` }}
                >
                  <img
                    src={activeImage.url}
                    alt={activeImage.name}
                    className="max-h-[420px] rounded shadow-lg"
                  />
                  {showOverlays &&
                    activeOverlays.map((conf) =>
                      conf.bbox ? (
                        <div
                          key={conf.field_path}
                          title={`${conf.field_path}: ${conf.value} (${Math.round(
                            conf.confidence * 100,
                          )}%)`}
                          style={{
                            left: `${conf.bbox.x * 100}%`,
                            top: `${conf.bbox.y * 100}%`,
                            width: `${conf.bbox.width * 100}%`,
                            height: `${conf.bbox.height * 100}%`,
                          }}
                          className={`absolute rounded border-2 ${
                            conf.needs_review
                              ? "border-amber-400 bg-amber-400/15"
                              : "border-emerald-400 bg-emerald-400/15"
                          }`}
                        />
                      ) : null,
                    )}
                </div>
              </div>
            ) : (
              <label className="flex h-64 cursor-pointer flex-col items-center justify-center rounded-xl border-2 border-dashed border-slate-600 p-4 text-center text-slate-300 hover:border-amber-400">
                <span className="text-xs font-semibold">
                  Drop comic scans here or click to upload
                </span>
                <span className="mt-1 text-[11px] text-slate-400">
                  Cover, barcode, indicia, or credits pages
                </span>
                <input
                  type="file"
                  accept="image/*"
                  multiple
                  className="sr-only"
                  onChange={(e) => {
                    addFilesToViewer(e.target.files);
                    e.target.value = "";
                  }}
                />
              </label>
            )}
          </div>

          {images.length > 0 && (
            <div className="flex items-center gap-1.5 overflow-x-auto border-t border-slate-200 bg-slate-50 px-3 py-2">
              {images.map((img, idx) => (
                <button
                  key={img.id}
                  type="button"
                  onClick={() => setActiveImageIdx(idx)}
                  className={`h-10 w-10 shrink-0 overflow-hidden rounded border ${
                    idx === activeImageIdx
                      ? "border-amber-500 ring-2 ring-amber-400"
                      : "border-slate-300 opacity-75 hover:opacity-100"
                  }`}
                >
                  <img
                    src={img.url}
                    alt={img.name}
                    className="h-full w-full object-cover"
                  />
                </button>
              ))}
              <label className="flex h-10 w-10 shrink-0 cursor-pointer items-center justify-center rounded border border-dashed border-slate-300 text-sm font-bold text-slate-500 hover:border-amber-500 hover:text-amber-700">
                +
                <input
                  type="file"
                  accept="image/*"
                  multiple
                  className="sr-only"
                  onChange={(e) => {
                    addFilesToViewer(e.target.files);
                    e.target.value = "";
                  }}
                />
              </label>
            </div>
          )}

          <div className="space-y-2.5 border-t border-slate-200 p-3">
            <div className="flex flex-wrap items-center justify-between gap-1.5 text-xs">
              <label className="flex items-center gap-1.5 text-slate-700">
                <input
                  type="checkbox"
                  checked={showOverlays}
                  onChange={(e) => setShowOverlays(e.target.checked)}
                  className="rounded border-slate-300"
                />
                Confidence overlays
              </label>
              <div className="flex items-center gap-1.5">
                {draft.gcd_issue_id ? (
                  <a
                    href={`https://www.comics.org/issue/${draft.gcd_issue_id}/`}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex items-center rounded-md border border-emerald-200 bg-emerald-50 px-2 py-0.5 text-[11px] font-semibold text-emerald-800 hover:bg-emerald-100"
                  >
                    GCD #{draft.gcd_issue_id} ↗
                  </a>
                ) : (
                  <span className="inline-flex items-center rounded-md border border-slate-200 bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-500">
                    Unlinked Draft
                  </span>
                )}
                {detectedBarcodes.length > 0 && (
                  <span className="rounded bg-slate-100 px-2 py-0.5 font-mono text-[11px] text-slate-800">
                    UPC: {detectedBarcodes[0]}
                  </span>
                )}
              </div>
            </div>

            <div className="flex items-center gap-2">
              <select
                aria-label="Extraction provider"
                value={provider}
                onChange={(e) =>
                  setProvider(e.target.value as ExtractorProvider)
                }
                className="flex-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-slate-800"
              >
                <option value="local_ocr">Local OCR + Barcode</option>
                <option value="ollama">Ollama Vision</option>
                <option value="gemini">Gemini Vision</option>
                <option value="none">Manual</option>
              </select>
              <button
                type="button"
                onClick={() => void handleExtractFromViewer()}
                disabled={extracting}
                className="rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-semibold text-white hover:bg-slate-800 disabled:opacity-50"
              >
                {extracting ? "Extracting..." : "Extract Draft"}
              </button>
            </div>

            {extractWarnings.length > 0 && (
              <p className="text-[11px] text-amber-700">
                {extractWarnings[0]}
              </p>
            )}
          </div>
        </section>

        {/* CENTER PANE: Keyboard-First Issue & Sequences Editor */}
        <section
          aria-label="Issue and Sequences Editor"
          className={`flex flex-col rounded-xl border border-slate-200 bg-white shadow-xs lg:col-span-5 lg:h-[calc(100vh-11rem)] ${
            mobilePane === "editor" ? "block" : "hidden lg:flex"
          }`}
        >
          {/* Top toolbar: Search + Clone + Import */}
          <div className="space-y-2.5 border-b border-slate-200 p-3.5">
            <div className="relative">
              <input
                type="text"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                onFocus={() => searchResults.length > 0 && setSearchOpen(true)}
                placeholder="Search GCD FTS5 (series, issue, creator, indicia, brand)..."
                aria-label="Search GCD entities"
                className="w-full rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-900 placeholder:text-slate-400 focus:border-amber-500 focus:bg-white focus:outline-none"
              />
              {searching && (
                <span className="absolute right-3 top-2 text-[11px] text-slate-400">
                  Searching...
                </span>
              )}
              {searchOpen && searchResults.length > 0 && (
                <div className="absolute z-20 mt-1 max-h-56 w-full overflow-auto rounded-xl border border-slate-200 bg-white shadow-lg">
                  {searchResults.map((res) => (
                    <button
                      key={`${res.entity_type}-${res.gcd_id}`}
                      type="button"
                      onClick={() => void handleSelectSearchResult(res)}
                      className="flex w-full items-center justify-between border-b border-slate-100 px-3 py-2 text-left text-xs last:border-b-0 hover:bg-amber-50"
                    >
                      <div>
                        <div className="font-semibold text-slate-900">
                          {res.label}
                        </div>
                        <div className="text-[11px] text-slate-500">
                          {res.subtitle}
                        </div>
                      </div>
                      <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-semibold uppercase text-slate-600">
                        {res.entity_type}
                      </span>
                    </button>
                  ))}
                </div>
              )}
            </div>

            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="inline-flex rounded-lg bg-slate-100 p-1">
                <button
                  type="button"
                  onClick={() => setEditorTab("issue")}
                  className={`rounded-md px-3 py-1 text-xs font-semibold transition ${
                    editorTab === "issue"
                      ? "bg-white text-slate-900 shadow-xs"
                      : "text-slate-600 hover:text-slate-900"
                  }`}
                >
                  Issue Metadata
                </button>
                <button
                  type="button"
                  onClick={() => setEditorTab("sequences")}
                  className={`rounded-md px-3 py-1 text-xs font-semibold transition ${
                    editorTab === "sequences"
                      ? "bg-white text-slate-900 shadow-xs"
                      : "text-slate-600 hover:text-slate-900"
                  }`}
                >
                  Sequences ({draft.sequences.length})
                </button>
              </div>

              <div className="flex flex-wrap items-center gap-1.5">
                <button
                  type="button"
                  disabled={savingDraft}
                  onClick={() => void handleSaveDraft()}
                  className="rounded-lg bg-slate-900 px-2.5 py-1.5 text-xs font-semibold text-white hover:bg-slate-800 disabled:opacity-50"
                >
                  {savingDraft ? "Saving..." : "Save Draft"}
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setDraftsOpen((prev) => !prev);
                    if (!draftsOpen) void refreshSavedDrafts();
                  }}
                  className={`rounded-lg border px-2.5 py-1.5 text-xs font-semibold transition ${
                    draftsOpen
                      ? "border-amber-400 bg-amber-50 text-amber-900"
                      : "border-slate-200 text-slate-700 hover:bg-slate-50"
                  }`}
                >
                  Saved Drafts ({savedDrafts.length})
                </button>
                <button
                  type="button"
                  onClick={() =>
                    creatorPreviewOpen
                      ? setCreatorPreviewOpen(false)
                      : void handlePreviewCreatorLinks()
                  }
                  className={`rounded-lg border px-2.5 py-1.5 text-xs font-semibold transition ${
                    creatorPreviewOpen
                      ? "border-emerald-400 bg-emerald-50 text-emerald-900"
                      : "border-slate-200 text-slate-700 hover:bg-slate-50"
                  }`}
                >
                  Check Creator Links
                  {creatorPreview && creatorPreview.dump_loaded && (
                    <span
                      className={`ml-1.5 rounded px-1.5 py-0.5 text-[10px] font-bold tabular-nums ${
                        creatorPreview.unmatched_count === 0 &&
                        creatorPreview.ambiguous_matches === 0
                          ? "bg-emerald-100 text-emerald-800"
                          : "bg-amber-100 text-amber-800"
                      }`}
                    >
                      Creators: {creatorPreview.exact_matches}/
                      {creatorPreview.total_credits}{" "}
                      {creatorPreview.unmatched_count === 0 &&
                      creatorPreview.ambiguous_matches === 0
                        ? "✓"
                        : "!"}
                    </span>
                  )}
                </button>
                <button
                  type="button"
                  onClick={() => void handleClonePrevious()}
                  className="rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
                >
                  Clone Previous
                </button>
                <button
                  type="button"
                  onClick={() => tsvIssueInputRef.current?.click()}
                  className="rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
                >
                  Import
                </button>
                <input
                  ref={tsvIssueInputRef}
                  type="file"
                  accept=".tsv,.txt,.json,.yaml,.yml"
                  className="sr-only"
                  onChange={(e) => void handleImportTsvFile(e)}
                />
              </div>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
              <div className="flex items-center gap-2">
                {draft.gcd_issue_id ? (
                  <a
                    href={`https://www.comics.org/issue/${draft.gcd_issue_id}/`}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex items-center rounded-md border border-emerald-200 bg-emerald-50 px-2 py-0.5 font-semibold text-emerald-800 hover:bg-emerald-100"
                  >
                    GCD #{draft.gcd_issue_id} ↗
                  </a>
                ) : (
                  <span className="inline-flex items-center rounded-md border border-slate-200 bg-slate-100 px-2 py-0.5 font-medium text-slate-500">
                    Unlinked Draft
                  </span>
                )}
                {(isDirty || lastSavedLabel) && (
                  <span
                    className={`font-medium ${
                      isDirty ? "text-amber-700" : "text-emerald-700"
                    }`}
                  >
                    {isDirty
                      ? "Unsaved changes"
                      : lastSavedLabel ?? "Saved"}
                  </span>
                )}
              </div>
              {draft.draft_id && (
                <span className="font-mono text-[10px] text-slate-400">
                  ID: {draft.draft_id.slice(0, 12)}
                </span>
              )}
            </div>

            {creatorPreviewOpen && (
              <div className="max-h-60 space-y-2 overflow-y-auto rounded-xl border border-slate-200 bg-slate-50 p-3 text-xs">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-semibold text-slate-700">
                    Creator Auto-Linking Preview
                  </span>
                  <div className="flex items-center gap-1.5">
                    {creatorPreviewLoading ? (
                      <span className="text-[11px] text-slate-500">
                        Checking local GCD...
                      </span>
                    ) : creatorPreview && creatorPreview.dump_loaded ? (
                      <>
                        <span className="rounded bg-emerald-100 px-1.5 py-0.5 text-[10px] font-semibold text-emerald-800">
                          {creatorPreview.exact_matches} exact
                        </span>
                        <span className="rounded bg-amber-100 px-1.5 py-0.5 text-[10px] font-semibold text-amber-800">
                          {creatorPreview.ambiguous_matches} ambiguous
                        </span>
                        <span className="rounded bg-rose-100 px-1.5 py-0.5 text-[10px] font-semibold text-rose-800">
                          {creatorPreview.unmatched_count} unmatched
                        </span>
                      </>
                    ) : null}
                    <button
                      type="button"
                      onClick={() => setCreatorPreviewOpen(false)}
                      className="text-[11px] font-semibold text-slate-500 hover:text-slate-800"
                    >
                      Close
                    </button>
                  </div>
                </div>

                {creatorPreview && !creatorPreview.dump_loaded ? (
                  <p className="text-[11px] text-slate-600">
                    GCD dump not loaded — offline creator preview unavailable.
                  </p>
                ) : creatorPreview ? (
                  <div className="space-y-1.5">
                    {creatorPreview.entries
                      .filter((e) => e.status !== "skipped")
                      .map((entry, idx) => {
                        const badgeClass =
                          entry.status === "exact"
                            ? "bg-emerald-100 text-emerald-800"
                            : entry.status === "ambiguous"
                              ? "bg-amber-100 text-amber-800"
                              : "bg-rose-100 text-rose-800";
                        return (
                          <div
                            key={`${entry.field_path}-${entry.parsed_name}-${idx}`}
                            className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5"
                          >
                            <div className="min-w-0">
                              <span
                                className={`mr-1.5 inline-block rounded px-1.5 py-0.5 text-[10px] font-semibold uppercase ${badgeClass}`}
                              >
                                {entry.status}
                              </span>
                              <span className="font-semibold text-slate-900">
                                {entry.parsed_name}
                              </span>
                              {entry.role_qualifier && (
                                <span className="ml-1 text-[11px] text-slate-500">
                                  ({entry.role_qualifier})
                                </span>
                              )}
                              <span className="ml-2 font-mono text-[10px] text-slate-400">
                                {entry.field_path}
                              </span>
                            </div>

                            {entry.suggested_name && (
                              <button
                                type="button"
                                onClick={() => handleFixCreatorName(entry)}
                                className="shrink-0 rounded-md bg-amber-500 px-2 py-1 text-[11px] font-semibold text-slate-950 hover:bg-amber-400"
                              >
                                Fix → {entry.suggested_name}
                              </button>
                            )}
                          </div>
                        );
                      })}
                  </div>
                ) : null}
              </div>
            )}

            {draftsOpen && (
              <div className="max-h-52 space-y-1.5 overflow-y-auto rounded-xl border border-slate-200 bg-slate-50 p-2.5">
                <div className="flex items-center justify-between text-[11px] font-semibold text-slate-600">
                  <span>Saved Drafts</span>
                  {loadingDrafts && <span>Refreshing...</span>}
                </div>
                {savedDrafts.length === 0 ? (
                  <p className="py-2 text-center text-[11px] text-slate-500">
                    No saved drafts yet. Click &ldquo;Save Draft&rdquo; to store work in progress.
                  </p>
                ) : (
                  savedDrafts.map((d) => (
                    <div
                      key={d.draft_id}
                      className="flex items-center justify-between gap-2 rounded-lg border border-slate-200 bg-white px-2.5 py-2 text-xs"
                    >
                      <div className="min-w-0">
                        <div className="truncate font-semibold text-slate-900">
                          {d.series_name || "Untitled"} #{d.number || "?"}
                        </div>
                        <div className="text-[10px] text-slate-500 tabular-nums">
                          {d.sequence_count} seq · {d.error_count} err / {d.warning_count} warn ·{" "}
                          {new Date(d.updated_at).toLocaleString([], {
                            month: "short",
                            day: "numeric",
                            hour: "2-digit",
                            minute: "2-digit",
                          })}
                        </div>
                      </div>
                      <div className="flex shrink-0 items-center gap-1">
                        <button
                          type="button"
                          onClick={() => void handleLoadSavedDraft(d.draft_id)}
                          className="rounded bg-slate-900 px-2 py-1 text-[11px] font-semibold text-white hover:bg-slate-800"
                        >
                          Load
                        </button>
                        <button
                          type="button"
                          onClick={() => void handleDeleteSavedDraft(d.draft_id)}
                          className="rounded border border-rose-200 px-2 py-1 text-[11px] font-semibold text-rose-700 hover:bg-rose-50"
                        >
                          Delete
                        </button>
                      </div>
                    </div>
                  ))
                )}
              </div>
            )}

            {actionStatus && (
              <div className="rounded-lg bg-slate-100 px-2.5 py-1.5 text-[11px] font-medium text-slate-700">
                {actionStatus}
              </div>
            )}
          </div>

          {/* Scrollable Editor Body */}
          <div className="workbench-scroll flex-1 overflow-y-auto p-4">
            {editorTab === "issue" ? (
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div className="sm:col-span-2">
                  <label className="block text-xs font-semibold text-slate-700">
                    Series Name
                  </label>
                  <input
                    type="text"
                    value={draft.series_name}
                    onChange={(e) =>
                      setDraft({ ...draft, series_name: e.target.value })
                    }
                    className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-1.5 text-sm focus:border-amber-500 focus:outline-none"
                  />
                </div>

                <div>
                  <label className="block text-xs font-semibold text-slate-700">
                    Publisher
                  </label>
                  <input
                    type="text"
                    value={draft.publisher_name}
                    onChange={(e) =>
                      setDraft({ ...draft, publisher_name: e.target.value })
                    }
                    className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-1.5 text-sm focus:border-amber-500 focus:outline-none"
                  />
                </div>

                <div>
                  <label className="block text-xs font-semibold text-slate-700">
                    Issue Number
                    <ConfidenceBadge conf={getIssueConfidence("number")} />
                  </label>
                  <input
                    type="text"
                    value={draft.number}
                    onChange={(e) =>
                      setDraft({ ...draft, number: e.target.value })
                    }
                    className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-1.5 text-sm focus:border-amber-500 focus:outline-none"
                  />
                </div>

                <div>
                  <label className="block text-xs font-semibold text-slate-700">
                    Volume
                  </label>
                  <div className="mt-1 flex items-center gap-2">
                    <input
                      type="text"
                      disabled={draft.no_volume}
                      value={draft.volume}
                      onChange={(e) =>
                        setDraft({ ...draft, volume: e.target.value })
                      }
                      className="w-full rounded-lg border border-slate-200 px-3 py-1.5 text-sm disabled:bg-slate-100 focus:border-amber-500 focus:outline-none"
                    />
                    <label className="flex shrink-0 items-center gap-1 text-[11px] text-slate-600">
                      <input
                        type="checkbox"
                        checked={draft.no_volume}
                        onChange={(e) =>
                          setDraft({ ...draft, no_volume: e.target.checked })
                        }
                      />
                      None
                    </label>
                  </div>
                </div>

                <div>
                  <label className="block text-xs font-semibold text-slate-700">
                    Price (with currency)
                    <ConfidenceBadge conf={getIssueConfidence("price")} />
                  </label>
                  <input
                    type="text"
                    value={draft.price}
                    placeholder="0.12 USD"
                    onChange={(e) =>
                      setDraft({ ...draft, price: e.target.value })
                    }
                    className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-1.5 text-sm focus:border-amber-500 focus:outline-none"
                  />
                </div>

                <div>
                  <label className="block text-xs font-semibold text-slate-700">
                    Publication Date
                    <ConfidenceBadge
                      conf={getIssueConfidence("publication_date")}
                    />
                  </label>
                  <input
                    type="text"
                    value={draft.publication_date}
                    placeholder="April 1965"
                    onChange={(e) =>
                      setDraft({ ...draft, publication_date: e.target.value })
                    }
                    className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-1.5 text-sm focus:border-amber-500 focus:outline-none"
                  />
                </div>

                <div>
                  <label className="block text-xs font-semibold text-slate-700">
                    Key Date (YYYY-MM-DD)
                  </label>
                  <input
                    type="text"
                    value={draft.key_date}
                    placeholder="1965-04-00"
                    onChange={(e) =>
                      setDraft({ ...draft, key_date: e.target.value })
                    }
                    className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-1.5 text-sm focus:border-amber-500 focus:outline-none"
                  />
                </div>

                <div>
                  <label className="block text-xs font-semibold text-slate-700">
                    Indicia Publisher
                    <ConfidenceBadge
                      conf={getIssueConfidence("indicia_publisher")}
                    />
                  </label>
                  <input
                    type="text"
                    value={draft.indicia_publisher}
                    onChange={(e) =>
                      setDraft({ ...draft, indicia_publisher: e.target.value })
                    }
                    className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-1.5 text-sm focus:border-amber-500 focus:outline-none"
                  />
                </div>

                <div>
                  <label className="block text-xs font-semibold text-slate-700">
                    Brand Emblem
                  </label>
                  <input
                    type="text"
                    value={draft.brand}
                    onChange={(e) =>
                      setDraft({ ...draft, brand: e.target.value })
                    }
                    className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-1.5 text-sm focus:border-amber-500 focus:outline-none"
                  />
                </div>

                <div>
                  <label className="block text-xs font-semibold text-slate-700">
                    Page Count
                  </label>
                  <div className="mt-1 flex items-center gap-2">
                    <input
                      type="number"
                      value={draft.page_count ?? ""}
                      onChange={(e) =>
                        setDraft({
                          ...draft,
                          page_count: e.target.value
                            ? Number.parseFloat(e.target.value)
                            : null,
                        })
                      }
                      className="w-full rounded-lg border border-slate-200 px-3 py-1.5 text-sm focus:border-amber-500 focus:outline-none"
                    />
                    <label className="flex shrink-0 items-center gap-1 text-[11px] text-slate-600">
                      <input
                        type="checkbox"
                        checked={draft.page_count_uncertain}
                        onChange={(e) =>
                          setDraft({
                            ...draft,
                            page_count_uncertain: e.target.checked,
                          })
                        }
                      />
                      Uncertain
                    </label>
                  </div>
                </div>

                <div>
                  <label className="block text-xs font-semibold text-slate-700">
                    Issue Editing
                  </label>
                  <div className="mt-1 flex items-center gap-2">
                    <input
                      type="text"
                      disabled={draft.no_editing}
                      value={draft.editing}
                      onChange={(e) =>
                        setDraft({ ...draft, editing: e.target.value })
                      }
                      className="w-full rounded-lg border border-slate-200 px-3 py-1.5 text-sm disabled:bg-slate-100 focus:border-amber-500 focus:outline-none"
                    />
                    <label className="flex shrink-0 items-center gap-1 text-[11px] text-slate-600">
                      <input
                        type="checkbox"
                        checked={draft.no_editing}
                        onChange={(e) =>
                          setDraft({ ...draft, no_editing: e.target.checked })
                        }
                      />
                      None
                    </label>
                  </div>
                </div>

                <div>
                  <label className="block text-xs font-semibold text-slate-700">
                    Barcode (UPC / EAN)
                  </label>
                  <div className="mt-1 flex items-center gap-2">
                    <input
                      type="text"
                      disabled={draft.no_barcode}
                      value={draft.barcode}
                      onChange={(e) =>
                        setDraft({ ...draft, barcode: e.target.value })
                      }
                      className="w-full rounded-lg border border-slate-200 px-3 py-1.5 text-sm disabled:bg-slate-100 focus:border-amber-500 focus:outline-none"
                    />
                    <label className="flex shrink-0 items-center gap-1 text-[11px] text-slate-600">
                      <input
                        type="checkbox"
                        checked={draft.no_barcode}
                        onChange={(e) =>
                          setDraft({ ...draft, no_barcode: e.target.checked })
                        }
                      />
                      None
                    </label>
                  </div>
                </div>

                <div>
                  <label className="block text-xs font-semibold text-slate-700">
                    ISBN
                  </label>
                  <div className="mt-1 flex items-center gap-2">
                    <input
                      type="text"
                      disabled={draft.no_isbn}
                      value={draft.isbn}
                      onChange={(e) =>
                        setDraft({ ...draft, isbn: e.target.value })
                      }
                      className="w-full rounded-lg border border-slate-200 px-3 py-1.5 text-sm disabled:bg-slate-100 focus:border-amber-500 focus:outline-none"
                    />
                    <label className="flex shrink-0 items-center gap-1 text-[11px] text-slate-600">
                      <input
                        type="checkbox"
                        checked={draft.no_isbn}
                        onChange={(e) =>
                          setDraft({ ...draft, no_isbn: e.target.checked })
                        }
                      />
                      None
                    </label>
                  </div>
                </div>

                <div>
                  <label className="block text-xs font-semibold text-slate-700">
                    Indicia Frequency
                  </label>
                  <input
                    type="text"
                    value={draft.indicia_frequency}
                    onChange={(e) =>
                      setDraft({ ...draft, indicia_frequency: e.target.value })
                    }
                    className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-1.5 text-sm focus:border-amber-500 focus:outline-none"
                  />
                </div>

                <div>
                  <label className="block text-xs font-semibold text-slate-700">
                    On-Sale Date
                  </label>
                  <input
                    type="text"
                    value={draft.on_sale_date}
                    placeholder="YYYY-MM-DD"
                    onChange={(e) =>
                      setDraft({ ...draft, on_sale_date: e.target.value })
                    }
                    className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-1.5 text-sm focus:border-amber-500 focus:outline-none"
                  />
                </div>

                <div>
                  <label
                    htmlFor="issue-variant-name"
                    className="block text-xs font-semibold text-slate-700"
                  >
                    Variant Name
                  </label>
                  <input
                    id="issue-variant-name"
                    type="text"
                    value={draft.variant_name ?? ""}
                    placeholder="e.g. Cover A"
                    onChange={(e) =>
                      setDraft({ ...draft, variant_name: e.target.value })
                    }
                    className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-1.5 text-sm focus:border-amber-500 focus:outline-none"
                  />
                </div>

                <div>
                  <label
                    htmlFor="issue-rating"
                    className="block text-xs font-semibold text-slate-700"
                  >
                    Age Guidelines (Rating)
                  </label>
                  <div className="mt-1 flex items-center gap-2">
                    <input
                      id="issue-rating"
                      type="text"
                      disabled={Boolean(draft.no_rating)}
                      value={draft.rating ?? ""}
                      placeholder="e.g. RATED T / TEEN"
                      onChange={(e) =>
                        setDraft({ ...draft, rating: e.target.value })
                      }
                      className="w-full rounded-lg border border-slate-200 px-3 py-1.5 text-sm disabled:bg-slate-100 focus:border-amber-500 focus:outline-none"
                    />
                    <label className="flex shrink-0 items-center gap-1 text-[11px] text-slate-600">
                      <input
                        type="checkbox"
                        checked={Boolean(draft.no_rating)}
                        onChange={(e) =>
                          setDraft({ ...draft, no_rating: e.target.checked })
                        }
                      />
                      None
                    </label>
                  </div>
                </div>

                <div className="sm:col-span-2">
                  <label className="inline-flex items-center gap-2 text-xs font-medium text-slate-700">
                    <input
                      type="checkbox"
                      checked={Boolean(draft.indicia_printer_not_printed)}
                      onChange={(e) =>
                        setDraft({
                          ...draft,
                          indicia_printer_not_printed: e.target.checked,
                        })
                      }
                      className="rounded border-slate-300"
                    />
                    Indicia printer not printed
                  </label>
                </div>

                <div className="sm:col-span-2">
                  <label className="block text-xs font-semibold text-slate-700">
                    Issue Notes
                  </label>
                  <textarea
                    rows={2}
                    value={draft.notes}
                    onChange={(e) =>
                      setDraft({ ...draft, notes: e.target.value })
                    }
                    className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-1.5 text-sm focus:border-amber-500 focus:outline-none"
                  />
                </div>
              </div>
            ) : (
              <div className="space-y-4">
                <div className="flex items-center justify-between">
                  <span className="text-xs text-slate-500">
                    Shortcut: <kbd className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[10px]">Alt+N</kbd> to add sequence
                  </span>
                  <button
                    type="button"
                    onClick={addSequence}
                    className="rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-semibold text-white hover:bg-slate-800"
                  >
                    + Add Sequence
                  </button>
                </div>

                {draft.sequences.map((seq, idx) => (
                  <div
                    key={idx}
                    className="rounded-xl border border-slate-200 bg-slate-50/60 p-3.5"
                  >
                    <div className="mb-3 flex items-center justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <span className="rounded bg-slate-900 px-2 py-0.5 text-xs font-bold text-amber-300 tabular-nums">
                          Seq #{seq.sequence_number}
                        </span>
                        <select
                          aria-label={`Sequence ${seq.sequence_number} type`}
                          value={seq.story_type}
                          onChange={(e) =>
                            updateSequence(idx, {
                              story_type: e.target.value as StoryType,
                            })
                          }
                          className="rounded-lg border border-slate-200 bg-white px-2 py-1 text-xs font-medium text-slate-800"
                        >
                          {STORY_TYPES.map((st) => (
                            <option key={st} value={st}>
                              {st}
                            </option>
                          ))}
                        </select>
                      </div>

                      <div className="flex items-center gap-1">
                        <button
                          type="button"
                          disabled={idx === 0}
                          onClick={() => moveSequence(idx, -1)}
                          className="rounded border border-slate-200 bg-white px-2 py-1 text-[11px] font-semibold text-slate-600 hover:bg-slate-50 disabled:opacity-40"
                          title="Move up"
                        >
                          ↑
                        </button>
                        <button
                          type="button"
                          disabled={idx === draft.sequences.length - 1}
                          onClick={() => moveSequence(idx, 1)}
                          className="rounded border border-slate-200 bg-white px-2 py-1 text-[11px] font-semibold text-slate-600 hover:bg-slate-50 disabled:opacity-40"
                          title="Move down"
                        >
                          ↓
                        </button>
                        <button
                          type="button"
                          onClick={() => removeSequence(idx)}
                          className="rounded border border-rose-200 bg-white px-2 py-1 text-[11px] font-semibold text-rose-700 hover:bg-rose-50"
                        >
                          Remove
                        </button>
                      </div>
                    </div>

                    <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                      <div>
                        <label className="block text-[11px] font-semibold text-slate-700">
                          Title
                        </label>
                        <div className="mt-1 flex items-center gap-2">
                          <input
                            type="text"
                            value={seq.title}
                            onChange={(e) =>
                              updateSequence(idx, { title: e.target.value })
                            }
                            className="w-full rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-xs focus:border-amber-500 focus:outline-none"
                          />
                          <label className="flex shrink-0 items-center gap-1 text-[11px] text-slate-600">
                            <input
                              type="checkbox"
                              checked={seq.title_inferred}
                              onChange={(e) =>
                                updateSequence(idx, {
                                  title_inferred: e.target.checked,
                                })
                              }
                            />
                            Inferred
                          </label>
                        </div>
                      </div>

                      <div>
                        <label className="block text-[11px] font-semibold text-slate-700">
                          Feature / Pages
                        </label>
                        <div className="mt-1 flex items-center gap-2">
                          <input
                            type="text"
                            placeholder="Feature"
                            value={seq.feature}
                            onChange={(e) =>
                              updateSequence(idx, { feature: e.target.value })
                            }
                            className="w-full rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-xs focus:border-amber-500 focus:outline-none"
                          />
                          <input
                            type="number"
                            placeholder="Pg"
                            value={seq.page_count ?? ""}
                            onChange={(e) =>
                              updateSequence(idx, {
                                page_count: e.target.value
                                  ? Number.parseFloat(e.target.value)
                                  : null,
                              })
                            }
                            className="w-16 rounded-lg border border-slate-200 bg-white px-2 py-1 text-xs focus:border-amber-500 focus:outline-none"
                          />
                        </div>
                      </div>

                      {CREDIT_ROLES.map((role) => {
                        const noKey = `no_${role}` as keyof SequenceDraft;
                        const isNone = Boolean(seq[noKey]);
                        return (
                          <div key={role}>
                            <label className="block text-[11px] font-semibold capitalize text-slate-700">
                              {role}
                              <ConfidenceBadge
                                conf={confidenceByPath.get(
                                  `sequences[${idx}].${role}`,
                                )}
                              />
                            </label>
                            <div className="mt-1 flex items-center gap-2">
                              <input
                                type="text"
                                disabled={isNone}
                                value={seq[role]}
                                placeholder={isNone ? "none" : "?"}
                                onChange={(e) =>
                                  updateSequence(idx, {
                                    [role]: e.target.value,
                                  } as Partial<SequenceDraft>)
                                }
                                className="w-full rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-xs disabled:bg-slate-100 focus:border-amber-500 focus:outline-none"
                              />
                              <label className="flex shrink-0 items-center gap-1 text-[10px] text-slate-600">
                                <input
                                  type="checkbox"
                                  checked={isNone}
                                  onChange={(e) =>
                                    updateSequence(idx, {
                                      [noKey]: e.target.checked,
                                    } as Partial<SequenceDraft>)
                                  }
                                />
                                none
                              </label>
                            </div>
                          </div>
                        );
                      })}

                      <div>
                        <label className="block text-[11px] font-semibold text-slate-700">
                          Genre
                        </label>
                        <input
                          type="text"
                          value={seq.genre}
                          onChange={(e) =>
                            updateSequence(idx, { genre: e.target.value })
                          }
                          className="mt-1 w-full rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-xs focus:border-amber-500 focus:outline-none"
                        />
                      </div>

                      <div>
                        <label className="block text-[11px] font-semibold text-slate-700">
                          Characters
                        </label>
                        <input
                          type="text"
                          value={seq.characters}
                          onChange={(e) =>
                            updateSequence(idx, { characters: e.target.value })
                          }
                          className="mt-1 w-full rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-xs focus:border-amber-500 focus:outline-none"
                        />
                      </div>

                      <div className="sm:col-span-2">
                        <label className="block text-[11px] font-semibold text-slate-700">
                          Synopsis
                        </label>
                        <textarea
                          rows={2}
                          value={seq.synopsis}
                          onChange={(e) =>
                            updateSequence(idx, { synopsis: e.target.value })
                          }
                          className="mt-1 w-full rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-xs focus:border-amber-500 focus:outline-none"
                        />
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </section>

        {/* RIGHT PANE: GCD Rule Coach + Real-time UTF-8 TSV Preview */}
        <section
          aria-label="GCD Rule Coach and TSV Preview"
          className={`flex flex-col rounded-xl border border-slate-200 bg-white shadow-xs lg:col-span-4 lg:h-[calc(100vh-11rem)] ${
            mobilePane === "coach" ? "block" : "hidden lg:flex"
          }`}
        >
          <div className="flex items-center justify-between border-b border-slate-200 px-3.5 py-2.5">
            <div>
              <h2 className="text-xs font-bold uppercase tracking-wider text-slate-700">
                GCD Rule Coach
              </h2>
              <p className="text-[11px] text-slate-500">
                <span className="font-semibold text-rose-600">
                  {validation.error_count} errors
                </span>{" "}
                ·{" "}
                <span className="font-semibold text-amber-600">
                  {validation.warning_count} warnings
                </span>{" "}
                ·{" "}
                <span className="text-slate-600">
                  {validation.info_count} tips
                </span>
              </p>
            </div>
            <button
              type="button"
              onClick={() => void runValidationAndTsv(draft)}
              disabled={validating}
              className="rounded-lg border border-slate-200 px-2.5 py-1 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50"
            >
              {validating ? "Checking..." : "Re-check"}
            </button>
          </div>

          <div className="workbench-scroll flex-1 space-y-2.5 overflow-y-auto p-3.5">
            {validation.issues.map((issue, idx) => {
              const badgeStyles =
                issue.severity === "error"
                  ? "border-rose-200 bg-rose-50 text-rose-900"
                  : issue.severity === "warning"
                    ? "border-amber-200 bg-amber-50 text-amber-900"
                    : "border-emerald-200 bg-emerald-50 text-emerald-900";

              return (
                <div
                  key={`${issue.rule_id}-${idx}`}
                  className={`rounded-xl border p-3 text-xs ${badgeStyles}`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-mono text-[11px] font-bold">
                      {issue.rule_id} · {issue.field_path}
                    </span>
                    <span className="uppercase text-[10px] font-bold">
                      {issue.severity}
                    </span>
                  </div>
                  <p className="mt-1 font-medium">{issue.message}</p>
                  {issue.coach_tip && (
                    <p className="mt-1 text-[11px] opacity-90">
                      Tip: {issue.coach_tip}
                    </p>
                  )}
                  {issue.example_fix && (
                    <div className="mt-1.5 rounded bg-white/75 px-2 py-1 font-mono text-[11px]">
                      Example: {issue.example_fix}
                    </div>
                  )}
                </div>
              );
            })}
          </div>

          {/* UTF-8 TSV / JSON / YAML Preview & Download */}
          <div className="border-t border-slate-200 bg-slate-50 p-3.5">
            <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
              <div className="inline-flex rounded-lg bg-slate-200/70 p-0.5">
                <button
                  type="button"
                  onClick={() => setTsvTab("issue")}
                  className={`rounded-md px-2.5 py-1 text-[11px] font-semibold ${
                    tsvTab === "issue"
                      ? "bg-white text-slate-900 shadow-xs"
                      : "text-slate-600"
                  }`}
                >
                  {exportFormat === "tsv"
                    ? "issue.tsv"
                    : exportFormat === "json"
                      ? "issue.json"
                      : "issue.yaml"}
                </button>
                <button
                  type="button"
                  onClick={() => setTsvTab("sequences")}
                  className={`rounded-md px-2.5 py-1 text-[11px] font-semibold ${
                    tsvTab === "sequences"
                      ? "bg-white text-slate-900 shadow-xs"
                      : "text-slate-600"
                  }`}
                >
                  {exportFormat === "tsv"
                    ? "sequences.tsv"
                    : exportFormat === "json"
                      ? "sequences.json"
                      : "sequences.yaml"}
                </button>
              </div>

              <div
                className="inline-flex rounded-lg bg-slate-200/70 p-0.5"
                role="group"
                aria-label="Export format"
              >
                {(["tsv", "json", "yaml"] as const).map((fmt) => (
                  <button
                    key={fmt}
                    type="button"
                    onClick={() => setExportFormat(fmt)}
                    className={`rounded-md px-2 py-0.5 text-[10px] font-bold uppercase ${
                      exportFormat === fmt
                        ? "bg-slate-900 text-amber-300 shadow-xs"
                        : "text-slate-600 hover:text-slate-900"
                    }`}
                  >
                    {fmt}
                  </button>
                ))}
              </div>
            </div>

            <pre className="workbench-scroll max-h-32 overflow-auto rounded-lg border border-slate-200 bg-slate-900 p-2.5 font-mono text-[10px] leading-relaxed text-slate-100">
              {exportFormat === "tsv"
                ? tsvTab === "issue"
                  ? tsvBundle.issue_tsv_content
                  : tsvBundle.sequences_tsv_content
                : tsvTab === "issue"
                  ? structuredBundle.issue_content
                  : structuredBundle.sequences_content}
            </pre>

            <div className="mt-2.5 rounded-lg border border-sky-200 bg-sky-50 px-2.5 py-2 text-[11px] leading-snug text-sky-900">
              <strong>comics.org import tip:</strong> Upload ONLY{" "}
              <code className="font-mono font-semibold">issue.tsv</code> into{" "}
              <strong>Import Issue (TSV)</strong> — it already includes both
              issue metadata and all sequences (uploading{" "}
              <code className="font-mono">sequences.tsv</code> afterward
              duplicates sequences). Then click the red{" "}
              <strong>Migrate Editing / Migrate Credits</strong> buttons on
              comics.org to link creators.
            </div>

            <div className="mt-2.5 grid grid-cols-2 gap-2">
              <button
                type="button"
                onClick={() => {
                  if (exportFormat === "tsv") {
                    downloadUtf8File(
                      tsvBundle.issue_tsv_filename,
                      tsvBundle.issue_tsv_content,
                    );
                  } else {
                    downloadUtf8File(
                      structuredBundle.issue_filename,
                      structuredBundle.issue_content,
                      exportFormat === "json"
                        ? "application/json;charset=utf-8"
                        : "text/yaml;charset=utf-8",
                    );
                  }
                  void autoUpsertBenchmark("exported", "auto_export");
                }}
                className="rounded-lg bg-slate-900 px-3 py-2 text-xs font-semibold text-white hover:bg-slate-800"
              >
                Download{" "}
                {exportFormat === "tsv"
                  ? "issue.tsv"
                  : structuredBundle.issue_filename}
              </button>
              <button
                type="button"
                onClick={() => {
                  if (exportFormat === "tsv") {
                    downloadUtf8File(
                      tsvBundle.sequences_tsv_filename,
                      tsvBundle.sequences_tsv_content,
                    );
                  } else {
                    downloadUtf8File(
                      structuredBundle.sequences_filename,
                      structuredBundle.sequences_content,
                      exportFormat === "json"
                        ? "application/json;charset=utf-8"
                        : "text/yaml;charset=utf-8",
                    );
                  }
                  void autoUpsertBenchmark("exported", "auto_export");
                }}
                className="rounded-lg bg-amber-500 px-3 py-2 text-xs font-semibold text-slate-950 hover:bg-amber-400"
              >
                Download{" "}
                {exportFormat === "tsv"
                  ? "sequences.tsv"
                  : structuredBundle.sequences_filename}
              </button>
            </div>
          </div>
        </section>
      </div>
    </div>
  );
}
