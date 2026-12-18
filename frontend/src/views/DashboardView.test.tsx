import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { apiClient } from "../api/client";
import {
  SAMPLE_AUDIT_SUMMARY,
  SAMPLE_COLLECTION_SUMMARY,
  SAMPLE_DUMP_STATUS,
  SAMPLE_HISTORY,
  SAMPLE_IMPACT_TARGETS,
  SAMPLE_ISSUE_DRAFT,
} from "../data/sampleData";
import { DashboardView } from "./DashboardView";

describe("DashboardView", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it("switches between GCD Official (is_indexed) and Gold-Standard Precision views", async () => {
    render(
      <DashboardView offlinePreview={true} onOpenWorkbench={vi.fn()} />,
    );

    // Defaults to GCD Official (is_indexed): 63.0% in sampleData
    expect((await screen.findAllByText("63.0%")).length).toBeGreaterThan(0);

    const precisionBtn = screen.getByRole("button", {
      name: /Gold-Standard Precision/i,
    });
    fireEvent.click(precisionBtn);

    expect((await screen.findAllByText("59.6%")).length).toBeGreaterThan(0);
  });

  it("toggles Only Comics I Own and forwards collection_id to getAuditTargets", async () => {
    vi.spyOn(apiClient, "getAuditLatest").mockResolvedValue(SAMPLE_AUDIT_SUMMARY);
    vi.spyOn(apiClient, "getAuditHistory").mockResolvedValue(SAMPLE_HISTORY);
    vi.spyOn(apiClient, "getDumpStatus").mockResolvedValue(SAMPLE_DUMP_STATUS);
    vi.spyOn(apiClient, "listCollections").mockResolvedValue([
      SAMPLE_COLLECTION_SUMMARY,
    ]);
    const targetsSpy = vi
      .spyOn(apiClient, "getAuditTargets")
      .mockResolvedValue(SAMPLE_IMPACT_TARGETS);

    render(
      <DashboardView offlinePreview={false} onOpenWorkbench={vi.fn()} />,
    );

    const ownCheckbox = await screen.findByLabelText(/Only Comics I Own/i);
    fireEvent.click(ownCheckbox);

    await waitFor(() => {
      expect(targetsSpy).toHaveBeenCalledWith(
        expect.objectContaining({
          collection_id: SAMPLE_COLLECTION_SUMMARY.collection_id,
        }),
      );
    });
  });

  it("runs Global Legal-Deposit Harvester, displays missing-from-GCD counts, and opens draft", async () => {
    vi.spyOn(apiClient, "getAuditLatest").mockResolvedValue(SAMPLE_AUDIT_SUMMARY);
    vi.spyOn(apiClient, "getAuditHistory").mockResolvedValue(SAMPLE_HISTORY);
    vi.spyOn(apiClient, "getDumpStatus").mockResolvedValue(SAMPLE_DUMP_STATUS);
    vi.spyOn(apiClient, "listCollections").mockResolvedValue([]);
    vi.spyOn(apiClient, "getAuditTargets").mockResolvedValue([]);

    const runSpy = vi.spyOn(apiClient, "runHarvester").mockResolvedValue({
      source: "ndl_japan",
      source_label: "NDL Japan (Manga — NDC 726.1, CC0)",
      query_description: "NDC 726.1 · 2025-11",
      total_available_at_source: 1288,
      fetched_count: 25,
      already_in_gcd_count: 4,
      missing_from_gcd_count: 21,
      missing_pct: 84.0,
      gcd_dump_loaded: true,
      harvested_at: "2026-12-17T20:00:00Z",
      warnings: [],
      records: [
        {
          source: "ndl_japan",
          source_record_id: "ndl-123",
          source_url: "https://ndlsearch.ndl.go.jp/books/R100000002-I123",
          country_code: "jp",
          language_code: "ja",
          title: "ダンダダン 17",
          title_transcription: "Dandadan 17",
          series_title: "ダンダダン",
          volume_or_number: "17",
          publisher: "集英社",
          publication_date: "2025-11",
          isbn: "9784088840000",
          page_count: 192,
          creators: ["龍幸伸"],
          in_gcd: false,
          matched_gcd_issue_id: null,
          match_method: "none",
        },
      ],
    });
    const toDraftSpy = vi
      .spyOn(apiClient, "harvestedToDraft")
      .mockResolvedValue(SAMPLE_ISSUE_DRAFT);
    const onOpenWorkbench = vi.fn();

    render(
      <DashboardView
        offlinePreview={false}
        onOpenWorkbench={onOpenWorkbench}
      />,
    );

    const runBtn = await screen.findByRole("button", {
      name: /Run Live Harvest/i,
    });
    fireEvent.click(runBtn);

    await waitFor(() => {
      expect(runSpy).toHaveBeenCalledWith({
        source: "ndl_japan",
        year: 2025,
        month: 11,
        limit: 25,
      });
    });

    expect(await screen.findByText("1,288")).toBeInTheDocument();
    expect(screen.getByText(/21 \(84\.0%\)/)).toBeInTheDocument();
    expect(screen.getByText("ダンダダン 17")).toBeInTheDocument();
    expect(screen.getByText("Dandadan 17")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Open Draft/i }));
    await waitFor(() => {
      expect(toDraftSpy).toHaveBeenCalledTimes(1);
    });
    expect(onOpenWorkbench).toHaveBeenCalledTimes(1);
  });
});
