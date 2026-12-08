import { useState } from "react";
import type { ForumVerificationRequest } from "../types/gcd";

interface ForumVerificationModalProps {
  request: ForumVerificationRequest | null;
  loading?: boolean;
  onClose: () => void;
}

export function ForumVerificationModal({
  request,
  loading = false,
  onClose,
}: ForumVerificationModalProps) {
  const [format, setFormat] = useState<"markdown" | "plain">("markdown");
  const [copied, setCopied] = useState(false);

  if (!request && !loading) {
    return null;
  }

  const content = request
    ? format === "markdown"
      ? request.markdown_post
      : request.plain_text_post
    : "";

  const handleCopy = async () => {
    if (!content) return;
    try {
      await navigator.clipboard.writeText(content);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      // Fallback if clipboard API is unavailable
      setCopied(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/60 p-4 backdrop-blur-xs"
      role="dialog"
      aria-modal="true"
      aria-labelledby="forum-modal-title"
    >
      <div className="w-full max-w-2xl rounded-2xl border border-slate-200 bg-white shadow-2xl">
        <div className="flex items-start justify-between border-b border-slate-200 px-5 py-4">
          <div>
            <h2
              id="forum-modal-title"
              className="text-base font-semibold text-slate-900"
            >
              Forum Verification Request
            </h2>
            {request && (
              <p className="mt-0.5 text-xs text-slate-500">
                {request.series_name} #{request.issue_number} ({request.publisher_name})
              </p>
            )}
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
            aria-label="Close modal"
          >
            <svg className="h-5 w-5" viewBox="0 0 20 20" fill="currentColor">
              <path
                fillRule="evenodd"
                d="M4.293 4.293a1 1 0 011.414 0L10 8.586l4.293-4.293a1 1 0 111.414 1.414L11.414 10l4.293 4.293a1 1 0 01-1.414 1.414L10 11.414l-4.293 4.293a1 1 0 01-1.414-1.414L8.586 10 4.293 5.707a1 1 0 010-1.414z"
                clipRule="evenodd"
              />
            </svg>
          </button>
        </div>

        <div className="p-5">
          {loading ? (
            <div className="py-10 text-center text-sm text-slate-500">
              Generating verification post...
            </div>
          ) : (
            request && (
              <>
                <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                  <div className="inline-flex rounded-lg bg-slate-100 p-1">
                    <button
                      type="button"
                      onClick={() => setFormat("markdown")}
                      className={`rounded-md px-3 py-1.5 text-xs font-medium transition ${
                        format === "markdown"
                          ? "bg-white text-slate-900 shadow-xs"
                          : "text-slate-600 hover:text-slate-900"
                      }`}
                    >
                      Markdown
                    </button>
                    <button
                      type="button"
                      onClick={() => setFormat("plain")}
                      className={`rounded-md px-3 py-1.5 text-xs font-medium transition ${
                        format === "plain"
                          ? "bg-white text-slate-900 shadow-xs"
                          : "text-slate-600 hover:text-slate-900"
                      }`}
                    >
                      Plain Text
                    </button>
                  </div>

                  <a
                    href={request.comics_org_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="text-xs font-medium text-amber-700 hover:text-amber-800 hover:underline"
                  >
                    Open on comics.org ↗
                  </a>
                </div>

                <textarea
                  readOnly
                  value={content}
                  rows={9}
                  className="w-full rounded-xl border border-slate-200 bg-slate-50 p-3 font-mono text-xs text-slate-800 focus:border-amber-500 focus:outline-none"
                />

                <div className="mt-4 flex items-center justify-end gap-2">
                  <button
                    type="button"
                    onClick={onClose}
                    className="rounded-lg border border-slate-200 px-4 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50"
                  >
                    Close
                  </button>
                  <button
                    type="button"
                    onClick={handleCopy}
                    className="rounded-lg bg-slate-900 px-4 py-2 text-xs font-semibold text-white hover:bg-slate-800"
                  >
                    {copied ? "Copied!" : `Copy ${format === "markdown" ? "Markdown" : "Plain Text"}`}
                  </button>
                </div>
              </>
            )
          )}
        </div>
      </div>
    </div>
  );
}
