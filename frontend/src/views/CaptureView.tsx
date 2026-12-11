import { useEffect, useState } from "react";
import { apiClient, ApiClientError } from "../api/client";
import { buildSampleExtractionResult } from "../data/sampleData";
import type {
  CaptureSlotId,
  ExtractorProvider,
  ExtractorStatus,
  UploadedScanImage,
  WorkbenchLaunchPayload,
} from "../types/gcd";

interface CaptureViewProps {
  offlinePreview: boolean;
  onLaunchWorkbench: (payload: WorkbenchLaunchPayload) => void;
}

interface CaptureCardSpec {
  id: CaptureSlotId;
  title: string;
  hint: string;
}

const CAPTURE_SLOTS: CaptureCardSpec[] = [
  {
    id: "cover",
    title: "Front Cover",
    hint: "Captures issue number, cover price, brand emblem, and cover credits.",
  },
  {
    id: "barcode",
    title: "UPC / Direct Barcode",
    hint: "Reads 12/17-digit UPC/EAN and variant/print-run suffix.",
  },
  {
    id: "indicia",
    title: "Indicia / Copyright Box",
    hint: "Extracts legal indicia publisher, publication date, frequency, and volume.",
  },
  {
    id: "credits",
    title: "Credits / Title Page",
    hint: "Extracts story titles, script/pencils/inks/colors/letters/editing credits.",
  },
];

const EXTRA_PAGE_LABELS = [
  "Back Cover",
  "Letters Page",
  "Backup Story",
  "Pinup",
  "Extra Credits",
  "Other Page",
] as const;

const MAX_EXTRA_PAGES = 6;

interface ExtraScanPhoto extends UploadedScanImage {
  label: string;
}

async function rotateImageFile90(file: File): Promise<{ file: File; url: string }> {
  const objectUrl = URL.createObjectURL(file);
  try {
    const img = await new Promise<HTMLImageElement>((resolve, reject) => {
      const el = new Image();
      el.onload = () => resolve(el);
      el.onerror = () => reject(new Error("Could not decode image for rotation."));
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
        (b) => (b ? resolve(b) : reject(new Error("Failed to encode rotated image."))),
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

export function CaptureView({
  offlinePreview,
  onLaunchWorkbench,
}: CaptureViewProps) {
  const [photos, setPhotos] = useState<
    Partial<Record<CaptureSlotId, UploadedScanImage>>
  >({});
  const [extraPhotos, setExtraPhotos] = useState<ExtraScanPhoto[]>([]);
  const [gcdIssueIdInput, setGcdIssueIdInput] = useState("");
  const [seedFromPrevious, setSeedFromPrevious] = useState(false);
  const [provider, setProvider] = useState<ExtractorProvider>("local_ocr");
  const [extractorStatus, setExtractorStatus] =
    useState<ExtractorStatus | null>(null);
  const [geminiApiKey, setGeminiApiKey] = useState("");
  const [showCustomByok, setShowCustomByok] = useState(false);
  const [extracting, setExtracting] = useState(false);
  const [statusMessage, setStatusMessage] = useState<string | null>(null);

  useEffect(() => {
    if (offlinePreview) return;
    let active = true;
    apiClient
      .getExtractorStatus()
      .then((status) => {
        if (!active) return;
        setExtractorStatus(status);
        setProvider(status.default_provider);
      })
      .catch(() => {
        // Ignore status probe failures gracefully
      });
    return () => {
      active = false;
    };
  }, [offlinePreview]);

  const handleFileChange = (
    slot: CaptureSlotId,
    fileList: FileList | null,
  ) => {
    const file = fileList?.[0];
    if (!file) return;
    const url = URL.createObjectURL(file);
    setPhotos((prev) => {
      const existing = prev[slot];
      if (existing?.url.startsWith("blob:")) {
        URL.revokeObjectURL(existing.url);
      }
      return {
        ...prev,
        [slot]: {
          id: slot,
          slot,
          name: file.name,
          url,
          file,
        },
      };
    });
    setStatusMessage(null);
  };

  const handleRemove = (slot: CaptureSlotId) => {
    setPhotos((prev) => {
      const existing = prev[slot];
      if (existing?.url.startsWith("blob:")) {
        URL.revokeObjectURL(existing.url);
      }
      const next = { ...prev };
      delete next[slot];
      return next;
    });
  };

  const handleRotateCore = async (slot: CaptureSlotId) => {
    const existing = photos[slot];
    if (!existing?.file) return;
    try {
      const rotated = await rotateImageFile90(existing.file);
      setPhotos((prev) => {
        const current = prev[slot];
        if (!current) {
          URL.revokeObjectURL(rotated.url);
          return prev;
        }
        if (current.url.startsWith("blob:")) {
          URL.revokeObjectURL(current.url);
        }
        return {
          ...prev,
          [slot]: {
            ...current,
            file: rotated.file,
            url: rotated.url,
          },
        };
      });
    } catch {
      setStatusMessage("Unable to rotate image in this browser.");
    }
  };

  const handleRotateExtra = async (id: string) => {
    const existing = extraPhotos.find((p) => p.id === id);
    if (!existing?.file) return;
    try {
      const rotated = await rotateImageFile90(existing.file);
      setExtraPhotos((prev) =>
        prev.map((p) => {
          if (p.id !== id) return p;
          if (p.url.startsWith("blob:")) {
            URL.revokeObjectURL(p.url);
          }
          return { ...p, file: rotated.file, url: rotated.url };
        }),
      );
    } catch {
      setStatusMessage("Unable to rotate image in this browser.");
    }
  };

  const handleAddExtraPages = (fileList: FileList | null) => {
    // Snapshot live DOM FileList synchronously BEFORE caller resets input.value = ""!
    const snapshot = fileList ? Array.from(fileList) : [];
    if (snapshot.length === 0) return;
    setExtraPhotos((prev) => {
      const remaining = Math.max(0, MAX_EXTRA_PAGES - prev.length);
      const selected = snapshot.slice(0, remaining);
      const added: ExtraScanPhoto[] = selected.map((file, idx) => ({
        id: `extra-${Date.now()}-${idx}`,
        name: file.name,
        url: URL.createObjectURL(file),
        file,
        label: "Back Cover",
      }));
      return [...prev, ...added];
    });
    setStatusMessage(null);
  };

  const handleExtraLabelChange = (id: string, label: string) => {
    setExtraPhotos((prev) =>
      prev.map((p) => (p.id === id ? { ...p, label } : p)),
    );
  };

  const handleRemoveExtra = (id: string) => {
    setExtraPhotos((prev) => {
      const target = prev.find((p) => p.id === id);
      if (target?.url.startsWith("blob:")) {
        URL.revokeObjectURL(target.url);
      }
      return prev.filter((p) => p.id !== id);
    });
  };

  const coreCapturedEntries = CAPTURE_SLOTS.map((slot) => ({
    slot,
    image: photos[slot.id],
  })).filter(
    (entry): entry is { slot: CaptureCardSpec; image: UploadedScanImage } =>
      Boolean(entry.image),
  );

  const allCapturedImages: UploadedScanImage[] = [
    ...coreCapturedEntries.map((e) => e.image),
    ...extraPhotos,
  ];
  const allImageLabels: string[] = [
    ...coreCapturedEntries.map((e) => e.slot.title),
    ...extraPhotos.map((e) => e.label),
  ];

  const handleExtractAndOpen = async () => {
    const files = allCapturedImages
      .map((p) => p.file)
      .filter((f): f is File => Boolean(f));

    if (files.length === 0) {
      setStatusMessage("Capture or upload at least one photo first.");
      return;
    }

    const parsedIssueId = gcdIssueIdInput.trim()
      ? Number.parseInt(gcdIssueIdInput.trim(), 10)
      : null;
    const hasValidIssueId =
      parsedIssueId !== null && !Number.isNaN(parsedIssueId);

    setExtracting(true);
    setStatusMessage(null);
    try {
      if (offlinePreview) {
        const fallback = buildSampleExtractionResult(
          provider,
          hasValidIssueId ? parsedIssueId : null,
        );
        onLaunchWorkbench({
          draft: fallback.draft,
          images: allCapturedImages,
          confidences: fallback.confidences,
          detectedBarcodes: fallback.detected_barcodes,
          warnings: fallback.warnings,
          sourceLabel: `Captured Offline Preview (${allCapturedImages.length} photos)`,
        });
        return;
      }

      const result = await apiClient.extractFromImages(files, {
        gcdIssueId: hasValidIssueId ? parsedIssueId : null,
        provider,
        geminiApiKey:
          provider === "gemini" && geminiApiKey.trim()
            ? geminiApiKey.trim()
            : undefined,
        imageLabels: allImageLabels,
        seedFromPrevious: hasValidIssueId && seedFromPrevious,
      });
      onLaunchWorkbench({
        draft: result.draft,
        images: allCapturedImages,
        confidences: result.confidences,
        detectedBarcodes: result.detected_barcodes,
        warnings: result.warnings,
        sourceLabel: `Captured (${allCapturedImages.length} photos · ${result.provider})`,
      });
    } catch (err) {
      if (err instanceof ApiClientError && err.isNetworkError) {
        const fallback = buildSampleExtractionResult(
          provider,
          hasValidIssueId ? parsedIssueId : null,
        );
        onLaunchWorkbench({
          draft: fallback.draft,
          images: allCapturedImages,
          confidences: fallback.confidences,
          detectedBarcodes: fallback.detected_barcodes,
          warnings: fallback.warnings,
          sourceLabel: `Captured Offline Preview (${allCapturedImages.length} photos)`,
        });
      } else {
        setStatusMessage(
          err instanceof Error
            ? err.message
            : "Extraction failed. Check image format and size.",
        );
      }
    } finally {
      setExtracting(false);
    }
  };

  return (
    <div className="mx-auto max-w-4xl space-y-6">
      <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-xs">
        <div className="flex flex-col justify-between gap-4 sm:flex-row sm:items-center">
          <div>
            <h1 className="text-lg font-bold text-slate-900">
              Mobile Comic Capture Flow
            </h1>
            <p className="mt-0.5 text-xs text-slate-600">
              Photograph the physical comic pages with your rear camera, then
              extract a pre-filled GCD draft directly into the 3-Pane Workbench.
            </p>
          </div>
          <span className="inline-flex shrink-0 items-center rounded-full bg-slate-100 px-3 py-1 text-xs font-semibold text-slate-700">
            {coreCapturedEntries.length} / 4 core
            {extraPhotos.length > 0 ? ` + ${extraPhotos.length} extra` : ""}
          </span>
        </div>

        <div className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div>
            <label
              htmlFor="capture-issue-id"
              className="block text-xs font-semibold text-slate-700"
            >
              Target GCD Issue ID (optional — auto-detected from barcode/cover)
            </label>
            <input
              id="capture-issue-id"
              type="number"
              inputMode="numeric"
              value={gcdIssueIdInput}
              onChange={(e) => setGcdIssueIdInput(e.target.value)}
              placeholder="Leave blank to auto-detect (e.g. 41892)"
              className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-2 text-sm text-slate-900 focus:border-amber-500 focus:outline-none"
            />
            <p className="mt-1 text-[10px] text-slate-500">
              Leave blank to auto-infer the GCD Issue ID from your barcode or cover photos using the local GCD dump.
            </p>
            <label
              className={`mt-2 flex items-start gap-2 text-[11px] ${
                gcdIssueIdInput.trim()
                  ? "cursor-pointer text-slate-700"
                  : "cursor-not-allowed text-slate-400"
              }`}
            >
              <input
                type="checkbox"
                disabled={!gcdIssueIdInput.trim()}
                checked={seedFromPrevious}
                onChange={(e) => setSeedFromPrevious(e.target.checked)}
                className="mt-0.5 rounded border-slate-300"
              />
              <span>
                <strong>Seed recurring series defaults from previous issue (review before submitting)</strong>
                <span className="block text-[10px] text-slate-500">
                  Only fills blank recurring fields (indicia_publisher, brand, frequency, feature, genre) without overwriting existing GCD data.
                </span>
              </span>
            </label>
          </div>

          <div>
            <label
              htmlFor="capture-provider"
              className="block text-xs font-semibold text-slate-700"
            >
              Extraction Provider
            </label>
            <select
              id="capture-provider"
              value={provider}
              onChange={(e) => setProvider(e.target.value as ExtractorProvider)}
              className="mt-1 w-full rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm text-slate-900 focus:border-amber-500 focus:outline-none"
            >
              <option value="local_ocr">Local OCR + Barcode (Private)</option>
              <option value="ollama">Local Ollama Vision</option>
              <option value="gemini">Gemini Vision (Optional)</option>
              <option value="none">Manual Only (No Extraction)</option>
            </select>
          </div>
        </div>

        {/* Extractor Readiness Strip */}
        {extractorStatus && (
          <div
            aria-label="Extractor Readiness"
            className="mt-3 flex flex-wrap items-center gap-2 rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-[11px]"
          >
            <span
              className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 font-semibold ${
                extractorStatus.barcode_layer_ready
                  ? "border-emerald-200 bg-emerald-50 text-emerald-800"
                  : "border-slate-200 bg-white text-slate-500"
              }`}
            >
              Barcode:{" "}
              {extractorStatus.barcode_layer_ready
                ? `${extractorStatus.barcode_backend || "zxing-cpp"} Active`
                : "Unavailable"}
            </span>

            <span
              className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 font-semibold ${
                extractorStatus.gemini_server_key_configured
                  ? "border-emerald-200 bg-emerald-50 text-emerald-800"
                  : "border-amber-200 bg-amber-50 text-amber-800"
              }`}
            >
              Gemini Vision:{" "}
              {extractorStatus.gemini_server_key_configured
                ? "Server Key Ready"
                : "BYOK Supported"}
            </span>

            <span
              className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 font-semibold ${
                extractorStatus.local_ocr_ready
                  ? "border-emerald-200 bg-emerald-50 text-emerald-800"
                  : "border-slate-200 bg-white text-slate-600"
              }`}
            >
              Local OCR:{" "}
              {extractorStatus.local_ocr_ready
                ? "Tesseract Ready"
                : "Not Installed"}
            </span>

            {extractorStatus.ollama_configured && (
              <span className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-white px-2 py-0.5 font-semibold text-slate-700">
                Ollama: Self-Hosted ({extractorStatus.ollama_model})
              </span>
            )}
          </div>
        )}

        {/* Session-only BYOK Gemini Key Input */}
        {provider === "gemini" &&
          (!extractorStatus?.gemini_server_key_configured || showCustomByok) && (
            <div className="mt-3 rounded-xl border border-amber-200 bg-amber-50/70 p-3">
              <label
                htmlFor="capture-byok-gemini"
                className="block text-xs font-semibold text-amber-950"
              >
                Your Gemini API Key (BYOK — memory only, never saved to browser storage or server)
              </label>
              <input
                id="capture-byok-gemini"
                type="password"
                autoComplete="off"
                value={geminiApiKey}
                onChange={(e) => setGeminiApiKey(e.target.value)}
                placeholder="Enter Gemini API key for this request only..."
                className="mt-1.5 w-full rounded-lg border border-amber-300 bg-white px-3 py-1.5 text-xs text-slate-900 focus:border-amber-500 focus:outline-none"
              />
            </div>
          )}

        {provider === "gemini" &&
          extractorStatus?.gemini_server_key_configured && (
            <div className="mt-2 flex items-center justify-between text-[11px] text-slate-600">
              <span>Server Gemini key configured ({extractorStatus.gemini_model}).</span>
              <button
                type="button"
                onClick={() => setShowCustomByok((prev) => !prev)}
                className="font-semibold text-amber-700 hover:underline"
              >
                {showCustomByok ? "Hide custom BYOK key" : "Use custom BYOK key"}
              </button>
            </div>
          )}
      </div>

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        {CAPTURE_SLOTS.map((slot) => {
          const captured = photos[slot.id];
          return (
            <div
              key={slot.id}
              className="flex flex-col justify-between rounded-2xl border border-slate-200 bg-white p-4 shadow-xs"
            >
              <div>
                <div className="flex items-center justify-between">
                  <h2 className="text-sm font-semibold text-slate-900">
                    {slot.title}
                  </h2>
                  {captured && (
                    <span className="rounded-full bg-emerald-100 px-2 py-0.5 text-[11px] font-semibold text-emerald-800">
                      Ready
                    </span>
                  )}
                </div>
                <p className="mt-1 text-xs text-slate-500">{slot.hint}</p>
              </div>

              <div className="mt-4">
                {captured ? (
                  <div className="space-y-3">
                    <div className="relative aspect-[4/3] overflow-hidden rounded-xl border border-slate-200 bg-slate-100">
                      <img
                        src={captured.url}
                        alt={slot.title}
                        className="h-full w-full object-contain"
                      />
                    </div>
                    <div className="flex items-center justify-between gap-2">
                      <span className="truncate text-xs text-slate-500">
                        {captured.name}
                      </span>
                      <div className="flex shrink-0 gap-2">
                        <button
                          type="button"
                          onClick={() => void handleRotateCore(slot.id)}
                          title="Rotate 90° clockwise"
                          className="rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
                        >
                          ↻ 90°
                        </button>
                        <label className="cursor-pointer rounded-lg border border-slate-200 px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50">
                          Retake
                          <input
                            type="file"
                            accept="image/*"
                            capture="environment"
                            className="sr-only"
                            onChange={(e) => {
                              handleFileChange(slot.id, e.target.files);
                              e.target.value = "";
                            }}
                          />
                        </label>
                        <button
                          type="button"
                          onClick={() => handleRemove(slot.id)}
                          className="rounded-lg border border-rose-200 px-3 py-1.5 text-xs font-semibold text-rose-700 hover:bg-rose-50"
                        >
                          Remove
                        </button>
                      </div>
                    </div>
                  </div>
                ) : (
                  <label className="flex min-h-36 cursor-pointer flex-col items-center justify-center rounded-xl border-2 border-dashed border-slate-300 bg-slate-50 p-4 text-center transition hover:border-amber-500 hover:bg-amber-50/40 active:scale-[0.99]">
                    <span className="mb-1.5 flex h-10 w-10 items-center justify-center rounded-full bg-slate-900 text-amber-300">
                      <svg
                        className="h-5 w-5"
                        fill="none"
                        viewBox="0 0 24 24"
                        stroke="currentColor"
                        strokeWidth={2}
                      >
                        <path
                          strokeLinecap="round"
                          strokeLinejoin="round"
                          d="M3 9a2 2 0 012-2h.93a2 2 0 001.664-.89l.812-1.22A2 2 0 0110.07 4h3.86a2 2 0 011.664.89l.812 1.22A2 2 0 0018.07 7H19a2 2 0 012 2v9a2 2 0 01-2 2H5a2 2 0 01-2-2V9z"
                        />
                        <path
                          strokeLinecap="round"
                          strokeLinejoin="round"
                          d="M15 13a3 3 0 11-6 0 3 3 0 016 0z"
                        />
                      </svg>
                    </span>
                    <span className="text-xs font-semibold text-slate-800">
                      Tap to Capture {slot.title}
                    </span>
                    <span className="mt-0.5 text-[11px] text-slate-500">
                      Uses rear camera or photo library
                    </span>
                    <input
                      type="file"
                      accept="image/*"
                      capture="environment"
                      className="sr-only"
                      onChange={(e) =>
                        handleFileChange(slot.id, e.target.files)
                      }
                    />
                  </label>
                )}
              </div>
            </div>
          );
        })}
      </div>

      {/* Additional Pages (Optional) */}
      <section
        aria-label="Additional Pages"
        className="rounded-2xl border border-slate-200 bg-white p-5 shadow-xs space-y-3"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-sm font-semibold text-slate-900">
              Additional Pages (Optional: Back Cover, Letters Page, Backup Story, Pinup — up to {MAX_EXTRA_PAGES} extra photos)
            </h2>
            <p className="text-xs text-slate-500">
              Attach extra interior or back-cover pages so multi-sequence credits and pinups are extracted together.
            </p>
          </div>
          {extraPhotos.length < MAX_EXTRA_PAGES && (
            <label className="cursor-pointer rounded-lg border border-slate-200 bg-slate-50 px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-100">
              + Add Extra Pages ({extraPhotos.length}/{MAX_EXTRA_PAGES})
              <input
                type="file"
                multiple
                accept="image/*"
                aria-label="Add Additional Pages"
                className="sr-only"
                onChange={(e) => {
                  handleAddExtraPages(e.target.files);
                  e.target.value = "";
                }}
              />
            </label>
          )}
        </div>

        {extraPhotos.length > 0 && (
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 md:grid-cols-3">
            {extraPhotos.map((extra) => (
              <div
                key={extra.id}
                className="flex flex-col gap-2 rounded-xl border border-slate-200 bg-slate-50 p-3"
              >
                <div className="aspect-[4/3] overflow-hidden rounded-lg border border-slate-200 bg-white">
                  <img
                    src={extra.url}
                    alt={extra.label}
                    className="h-full w-full object-contain"
                  />
                </div>
                <div className="flex items-center gap-2">
                  <select
                    aria-label={`Label for ${extra.name}`}
                    value={extra.label}
                    onChange={(e) =>
                      handleExtraLabelChange(extra.id, e.target.value)
                    }
                    className="flex-1 rounded-lg border border-slate-200 bg-white px-2 py-1 text-xs text-slate-800"
                  >
                    {EXTRA_PAGE_LABELS.map((lbl) => (
                      <option key={lbl} value={lbl}>
                        {lbl}
                      </option>
                    ))}
                  </select>
                  <button
                    type="button"
                    onClick={() => void handleRotateExtra(extra.id)}
                    title="Rotate 90° clockwise"
                    className="rounded-lg border border-slate-200 bg-white px-2 py-1 text-xs font-semibold text-slate-700 hover:bg-slate-100"
                  >
                    ↻ 90°
                  </button>
                  <button
                    type="button"
                    onClick={() => handleRemoveExtra(extra.id)}
                    className="rounded-lg border border-rose-200 bg-white px-2.5 py-1 text-xs font-semibold text-rose-700 hover:bg-rose-50"
                  >
                    Remove
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </section>

      {statusMessage && (
        <div
          role="alert"
          className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-xs font-medium text-amber-900"
        >
          {statusMessage}
        </div>
      )}

      <div className="flex flex-col gap-3 rounded-2xl border border-slate-200 bg-white p-4 shadow-xs sm:flex-row sm:items-center sm:justify-between">
        <div className="text-xs text-slate-600">
          Photos stay local on your machine or configured backend extractor.
        </div>
        <button
          type="button"
          onClick={() => void handleExtractAndOpen()}
          disabled={extracting || allCapturedImages.length === 0}
          className="w-full rounded-xl bg-slate-900 px-5 py-3 text-sm font-semibold text-white hover:bg-slate-800 disabled:opacity-50 sm:w-auto"
        >
          {extracting
            ? "Extracting Draft..."
            : "Extract Draft & Open in Workbench →"}
        </button>
      </div>
    </div>
  );
}
