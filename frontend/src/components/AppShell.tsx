import type { ReactNode } from "react";
import type { DumpStatusResponse, HealthResponse } from "../types/gcd";

export type AppRoute = "dashboard" | "collection" | "workbench" | "capture";

interface AppShellProps {
  activeRoute: AppRoute;
  onNavigate: (route: AppRoute) => void;
  health: HealthResponse | null;
  dumpStatus?: DumpStatusResponse | null;
  offlinePreview: boolean;
  statusBanner?: string | null;
  onRetryConnection?: () => void;
  children: ReactNode;
}

const NAV_ITEMS: Array<{ id: AppRoute; label: string; shortLabel: string }> = [
  { id: "dashboard", label: "Analytics & Queue", shortLabel: "Dashboard" },
  { id: "collection", label: "My Collection", shortLabel: "Collection" },
  { id: "workbench", label: "Indexing Studio", shortLabel: "Workbench" },
  { id: "capture", label: "Mobile Capture", shortLabel: "Capture" },
];

export function AppShell({
  activeRoute,
  onNavigate,
  health,
  dumpStatus,
  offlinePreview,
  statusBanner,
  onRetryConnection,
  children,
}: AppShellProps) {
  return (
    <div className="flex min-h-screen flex-col bg-slate-50 text-slate-900">
      <header className="sticky top-0 z-30 border-b border-slate-200 bg-slate-900 text-white">
        <div className="mx-auto flex max-w-[1600px] flex-wrap items-center justify-between gap-2 px-4 py-3 sm:gap-4 sm:px-6">
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={() => onNavigate("dashboard")}
              className="flex items-center gap-2.5 text-left focus:outline-none"
            >
              <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-amber-400 text-sm font-black text-slate-950">
                GCD
              </span>
              <div>
                <div className="text-sm font-semibold leading-tight tracking-tight">
                  Contributor Workbench
                </div>
                <div className="text-[11px] text-slate-400">
                  Gap Analytics · Guided Indexing · TSV Export
                </div>
              </div>
            </button>

            <nav className="ml-6 hidden items-center gap-1 md:flex" aria-label="Main">
              {NAV_ITEMS.map((item) => {
                const active = activeRoute === item.id;
                return (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => onNavigate(item.id)}
                    className={`rounded-lg px-3.5 py-1.5 text-xs font-semibold transition ${
                      active
                        ? "bg-amber-400 text-slate-950"
                        : "text-slate-300 hover:bg-slate-800 hover:text-white"
                    }`}
                  >
                    {item.label}
                  </button>
                );
              })}
            </nav>
          </div>

          <div className="flex items-center gap-2.5">
            {offlinePreview ? (
              <span className="inline-flex items-center gap-1.5 rounded-full border border-amber-400/40 bg-amber-500/15 px-2.5 py-1 text-[11px] font-medium text-amber-200">
                <span className="h-2 w-2 rounded-full bg-amber-400" />
                Offline Preview
              </span>
            ) : (
              <>
                <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-400/40 bg-emerald-500/15 px-2.5 py-1 text-[11px] font-medium text-emerald-200">
                  <span className="h-2 w-2 rounded-full bg-emerald-400" />
                  {health?.gcd_dump_loaded
                    ? dumpStatus?.dump_date
                      ? `Dump Loaded · ${dumpStatus.dump_date}`
                      : "Dump Loaded"
                    : "API Connected"}
                </span>
                {dumpStatus?.update_due && (
                  <a
                    href={
                      dumpStatus.download_url ||
                      "https://www.comics.org/download/"
                    }
                    target="_blank"
                    rel="noopener noreferrer"
                    title="Save the official .zip into data/dumps/ — the Workbench auto-unzips, rebuilds FTS5, refreshes Analytics, and reconciles Benchmarks automatically."
                    className="inline-flex items-center gap-1 rounded-full border border-amber-400 bg-amber-400 px-2.5 py-1 text-[11px] font-bold text-slate-950 hover:bg-amber-300"
                  >
                    Dump Update Due ↗
                  </a>
                )}
              </>
            )}
          </div>
        </div>
      </header>

      {(offlinePreview || statusBanner) && (
        <div className="border-b border-amber-200 bg-amber-50 px-4 py-2 text-xs text-amber-900 sm:px-6">
          <div className="mx-auto flex max-w-[1600px] flex-wrap items-center justify-between gap-2">
            <p>
              {statusBanner ||
                "Backend API is not reachable — showing built-in Offline Preview sample data. All Workbench editing, Rule Coach checks, and UTF-8 TSV exports remain functional."}
            </p>
            {onRetryConnection && (
              <button
                type="button"
                onClick={onRetryConnection}
                className="rounded-md border border-amber-300 bg-white px-2.5 py-1 font-semibold text-amber-900 hover:bg-amber-100"
              >
                Retry API
              </button>
            )}
          </div>
        </div>
      )}

      <main className="mx-auto w-full max-w-[1600px] flex-1 px-4 py-5 pb-6 sm:px-6">
        {children}
      </main>

      <footer className="border-t border-slate-200 bg-white px-4 py-4 pb-20 text-center text-[11px] text-slate-500 sm:px-6 md:pb-4">
        <div className="mx-auto flex max-w-[1600px] flex-col items-center justify-between gap-1.5 sm:flex-row">
          <p>
            Data derived from the{" "}
            <a
              href="https://www.comics.org/download/"
              target="_blank"
              rel="noopener noreferrer"
              className="font-semibold text-slate-700 hover:text-amber-700 hover:underline"
            >
              Grand Comics Database (CC BY-SA 4.0)
            </a>
            . No cover scans redistributed.
          </p>
          <p>
            Open-source code licensed under{" "}
            <span className="font-semibold text-slate-700">
              GPL-3.0-or-later
            </span>
            .
          </p>
        </div>
      </footer>

      {/* Mobile bottom navigation bar */}
      <nav
        className="fixed inset-x-0 bottom-0 z-30 grid grid-cols-4 border-t border-slate-200 bg-white md:hidden"
        aria-label="Mobile Navigation"
      >
        {NAV_ITEMS.map((item) => {
          const active = activeRoute === item.id;
          return (
            <button
              key={item.id}
              type="button"
              onClick={() => onNavigate(item.id)}
              className={`flex flex-col items-center justify-center py-2.5 text-xs font-semibold ${
                active ? "text-amber-700" : "text-slate-500"
              }`}
            >
              <span
                className={`mb-1 h-1 w-8 rounded-full ${
                  active ? "bg-amber-500" : "bg-transparent"
                }`}
              />
              {item.shortLabel}
            </button>
          );
        })}
      </nav>
    </div>
  );
}
