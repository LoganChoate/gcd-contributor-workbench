import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AppShell } from "../AppShell";
import { ErrorBoundary } from "../ErrorBoundary";
import { SAMPLE_DUMP_STATUS } from "../../data/sampleData";

function ThrowingChild({ shouldThrow }: { shouldThrow: boolean }) {
  if (shouldThrow) {
    throw new Error("Simulated render crash");
  }
  return <div>Recovered Content</div>;
}

describe("ErrorBoundary and AppShell", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("catches child render errors in ErrorBoundary and recovers on Reload View", () => {
    vi.spyOn(console, "error").mockImplementation(() => {});

    const { rerender } = render(
      <ErrorBoundary title="Workbench Crashed">
        <ThrowingChild shouldThrow={true} />
      </ErrorBoundary>,
    );

    expect(screen.getByRole("alert")).toBeInTheDocument();
    expect(screen.getByText("Workbench Crashed")).toBeInTheDocument();
    expect(screen.getByText("Simulated render crash")).toBeInTheDocument();

    rerender(
      <ErrorBoundary title="Workbench Crashed">
        <ThrowingChild shouldThrow={false} />
      </ErrorBoundary>,
    );
    fireEvent.click(screen.getByRole("button", { name: /Reload View/i }));

    expect(screen.getByText("Recovered Content")).toBeInTheDocument();
  });

  it("renders AppShell navigation tabs and Dump Update Due pill", () => {
    const onNavigate = vi.fn();

    render(
      <AppShell
        activeRoute="dashboard"
        onNavigate={onNavigate}
        health={{
          status: "ok",
          version: "0.1.0",
          gcd_dump_loaded: true,
          gemini_configured: false,
          ollama_configured: true,
          latest_snapshot_at: null,
        }}
        dumpStatus={{
          ...SAMPLE_DUMP_STATUS,
          dump_date: "2026-11-01",
          update_due: true,
          download_url: "https://www.comics.org/download/",
        }}
        offlinePreview={false}
      >
        <div>Main Body</div>
      </AppShell>,
    );

    expect(screen.getByText("Dump Loaded · 2026-11-01")).toBeInTheDocument();
    const updateLink = screen.getByRole("link", { name: /Dump Update Due/i });
    expect(updateLink).toHaveAttribute(
      "href",
      "https://www.comics.org/download/",
    );

    fireEvent.click(screen.getByRole("button", { name: "Indexing Studio" }));
    expect(onNavigate).toHaveBeenCalledWith("workbench");

    fireEvent.click(screen.getByRole("button", { name: "My Collection" }));
    expect(onNavigate).toHaveBeenCalledWith("collection");

    expect(
      screen.getByRole("link", {
        name: /Grand Comics Database \(CC BY-SA 4\.0\)/i,
      }),
    ).toHaveAttribute("href", "https://www.comics.org/download/");
    expect(screen.getByText(/GPL-3\.0-or-later/i)).toBeInTheDocument();
  });
});
