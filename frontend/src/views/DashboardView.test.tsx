import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { apiClient } from "../api/client";
import {
  buildSampleForumRequest,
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
    vi.spyOn(apiClient, "getHarvesterCacheSummary").mockResolvedValue({
      entries: [],
      active_jobs: [],
    });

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
      page: 1,
      page_size: 25,
      total_pages: 1,
      has_next_page: false,
      has_prev_page: false,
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
        page: 1,
        query: "",
        translate_titles: false,
        use_cache: false,
        only_missing: false,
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

  it("renders double-decker titles, supports All Months, search, and pagination", async () => {
    vi.spyOn(apiClient, "getAuditLatest").mockResolvedValue(SAMPLE_AUDIT_SUMMARY);
    vi.spyOn(apiClient, "getAuditHistory").mockResolvedValue(SAMPLE_HISTORY);
    vi.spyOn(apiClient, "getDumpStatus").mockResolvedValue(SAMPLE_DUMP_STATUS);
    vi.spyOn(apiClient, "listCollections").mockResolvedValue([]);
    vi.spyOn(apiClient, "getAuditTargets").mockResolvedValue([]);
    vi.spyOn(apiClient, "getHarvesterCacheSummary").mockResolvedValue({
      entries: [],
      active_jobs: [],
    });

    const runSpy = vi
      .spyOn(apiClient, "runHarvester")
      .mockResolvedValueOnce({
        source: "ndl_japan",
        source_label: "NDL Japan (Manga — NDC 726.1, CC0)",
        query_description: "NDC 726.1 · 2025 (All Months)",
        total_available_at_source: 50,
        fetched_count: 1,
        already_in_gcd_count: 0,
        missing_from_gcd_count: 1,
        missing_pct: 100,
        gcd_dump_loaded: true,
        harvested_at: "2026-12-17T20:00:00Z",
        page: 1,
        page_size: 25,
        total_pages: 2,
        has_next_page: true,
        has_prev_page: false,
        warnings: [],
        records: [
          {
            source: "ndl_japan",
            source_record_id: "ndl-dd-1",
            source_url: "https://ndlsearch.ndl.go.jp/books/R100000002-I999",
            country_code: "jp",
            language_code: "ja",
            title: "進撃の巨人 1",
            title_transcription: "",
            title_romaji: "Shingeki no Kyojin 1",
            title_english: "Attack on Titan Vol. 1",
            translation_source: "gemini",
            series_title: "進撃の巨人",
            volume_or_number: "1",
            publisher: "講談社",
            publication_date: "2025-04",
            isbn: "9784063842760",
            page_count: 192,
            creators: ["諫山創"],
            in_gcd: false,
            matched_gcd_issue_id: null,
            match_method: "none",
          },
        ],
      })
      .mockResolvedValueOnce({
        source: "ndl_japan",
        source_label: "NDL Japan (Manga — NDC 726.1, CC0)",
        query_description: "NDC 726.1 · 2025 (All Months)",
        total_available_at_source: 50,
        fetched_count: 1,
        already_in_gcd_count: 0,
        missing_from_gcd_count: 1,
        missing_pct: 100,
        gcd_dump_loaded: true,
        harvested_at: "2026-12-17T20:00:00Z",
        page: 2,
        page_size: 25,
        total_pages: 2,
        has_next_page: false,
        has_prev_page: true,
        warnings: [],
        records: [],
      });

    render(
      <DashboardView offlinePreview={false} onOpenWorkbench={vi.fn()} />,
    );

    const monthSelect = await screen.findByLabelText("Month");
    fireEvent.change(monthSelect, { target: { value: "all" } });

    const searchInput = screen.getByPlaceholderText(
      /Search title, publisher, creator, or ISBN/i,
    );
    fireEvent.change(searchInput, { target: { value: "Attack" } });

    fireEvent.click(screen.getByLabelText(/Translate Titles \(EN\)/i));
    fireEvent.click(screen.getByRole("button", { name: /Run Live Harvest/i }));

    await waitFor(() => {
      expect(runSpy).toHaveBeenNthCalledWith(1, {
        source: "ndl_japan",
        year: 2025,
        month: null,
        limit: 25,
        page: 1,
        query: "Attack",
        translate_titles: true,
        use_cache: false,
        only_missing: false,
      });
    });

    expect(await screen.findByText("進撃の巨人 1")).toBeInTheDocument();
    expect(
      screen.getByText("Attack on Titan Vol. 1 · Shingeki no Kyojin 1"),
    ).toBeInTheDocument();
    expect(screen.getByText("Page 1 of 2")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Next" }));

    await waitFor(() => {
      expect(runSpy).toHaveBeenNthCalledWith(
        2,
        expect.objectContaining({ page: 2, month: null, query: "Attack" }),
      );
    });
    expect(await screen.findByText("Page 2 of 2")).toBeInTheDocument();
  });

  it("starts and cancels Full-Year Cache Sync background job", async () => {
    vi.spyOn(apiClient, "getAuditLatest").mockResolvedValue(SAMPLE_AUDIT_SUMMARY);
    vi.spyOn(apiClient, "getAuditHistory").mockResolvedValue(SAMPLE_HISTORY);
    vi.spyOn(apiClient, "getDumpStatus").mockResolvedValue(SAMPLE_DUMP_STATUS);
    vi.spyOn(apiClient, "listCollections").mockResolvedValue([]);
    vi.spyOn(apiClient, "getAuditTargets").mockResolvedValue([]);
    vi.spyOn(apiClient, "getHarvesterCacheSummary").mockResolvedValue({
      entries: [],
      active_jobs: [],
    });

    const startSpy = vi.spyOn(apiClient, "startHarvestJob").mockResolvedValue({
      job_id: "job-ndl-2025",
      source: "ndl_japan",
      year: 2025,
      status: "running",
      current_month: 3,
      total_estimated: 5000,
      records_fetched: 1200,
      pages_fetched: 12,
      already_in_gcd_count: 500,
      missing_from_gcd_count: 700,
      progress_pct: 24.0,
      started_at: "2026-12-17T20:00:00Z",
      updated_at: "2026-12-17T20:00:02Z",
      completed_at: null,
      error_message: "",
    });
    const cancelSpy = vi
      .spyOn(apiClient, "cancelHarvestJob")
      .mockResolvedValue({
        job_id: "job-ndl-2025",
        source: "ndl_japan",
        year: 2025,
        status: "cancelled",
        current_month: 3,
        total_estimated: 5000,
        records_fetched: 1200,
        pages_fetched: 12,
        already_in_gcd_count: 500,
        missing_from_gcd_count: 700,
        progress_pct: 24.0,
        started_at: "2026-12-17T20:00:00Z",
        updated_at: "2026-12-17T20:00:03Z",
        completed_at: null,
        error_message: "",
      });

    render(
      <DashboardView offlinePreview={false} onOpenWorkbench={vi.fn()} />,
    );

    const syncBtn = await screen.findByRole("button", {
      name: /Sync Full Year to Cache/i,
    });
    fireEvent.click(syncBtn);

    await waitFor(() => {
      expect(startSpy).toHaveBeenCalledWith({
        source: "ndl_japan",
        year: 2025,
        page_size: 100,
      });
    });

    expect(await screen.findByText(/Month 3\/12/i)).toBeInTheDocument();
    expect(screen.getByText(/1,200 \/ 5,000 \(24\.0%\)/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await waitFor(() => {
      expect(cancelSpy).toHaveBeenCalledWith("job-ndl-2025");
    });
    expect(await screen.findByText(/cancelled/i)).toBeInTheDocument();
  });

  it("supports dimension drilldowns, Backlog vs Precision queue mode, and Forum Verification Modal", async () => {
    vi.spyOn(apiClient, "getAuditLatest").mockResolvedValue(SAMPLE_AUDIT_SUMMARY);
    vi.spyOn(apiClient, "getAuditHistory").mockResolvedValue(SAMPLE_HISTORY);
    vi.spyOn(apiClient, "getDumpStatus").mockResolvedValue(SAMPLE_DUMP_STATUS);
    vi.spyOn(apiClient, "listCollections").mockResolvedValue([]);
    vi.spyOn(apiClient, "getHarvesterCacheSummary").mockResolvedValue({
      entries: [],
      active_jobs: [],
    });

    const sampleTarget = SAMPLE_IMPACT_TARGETS[0];
    const targetsSpy = vi
      .spyOn(apiClient, "getAuditTargets")
      .mockResolvedValue([sampleTarget]);
    const forumReq = buildSampleForumRequest(sampleTarget);
    const forumSpy = vi
      .spyOn(apiClient, "createForumVerificationRequest")
      .mockResolvedValue(forumReq);

    render(
      <DashboardView offlinePreview={false} onOpenWorkbench={vi.fn()} />,
    );

    // Switch drilldown tab to Decade and click first decade row
    const decadeTab = await screen.findByRole("button", { name: /^Decade$/i });
    fireEvent.click(decadeTab);
    const firstDecade = SAMPLE_AUDIT_SUMMARY.by_decade[0].label;
    fireEvent.click(screen.getByRole("button", { name: new RegExp(firstDecade) }));

    await waitFor(() => {
      expect(targetsSpy).toHaveBeenCalledWith(
        expect.objectContaining({ decade: firstDecade }),
      );
    });

    // Switch queue mode to Precision Polish
    fireEvent.click(screen.getByRole("button", { name: /Precision Polish/i }));
    await waitFor(() => {
      expect(targetsSpy).toHaveBeenCalledWith(
        expect.objectContaining({ mode: "precision" }),
      );
    });

    // Open & close Forum Verification Modal
    fireEvent.click(
      await screen.findByRole("button", { name: /Request Verification/i }),
    );
    await waitFor(() => {
      expect(forumSpy).toHaveBeenCalledWith(sampleTarget.gcd_issue_id);
    });
    expect(
      await screen.findByText(/Forum Verification Request/i),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /^Close$/i }));
    await waitFor(() => {
      expect(
        screen.queryByText(/Forum Verification Request/i),
      ).not.toBeInTheDocument();
    });
  });

  it("supports DNB Germany harvester source and Global Coverage Gap Report panel + exports", async () => {
    vi.spyOn(apiClient, "getAuditLatest").mockResolvedValue(SAMPLE_AUDIT_SUMMARY);
    vi.spyOn(apiClient, "getAuditHistory").mockResolvedValue(SAMPLE_HISTORY);
    vi.spyOn(apiClient, "getDumpStatus").mockResolvedValue(SAMPLE_DUMP_STATUS);
    vi.spyOn(apiClient, "listCollections").mockResolvedValue([]);
    vi.spyOn(apiClient, "getAuditTargets").mockResolvedValue([]);
    vi.spyOn(apiClient, "getHarvesterCacheSummary").mockResolvedValue({
      entries: [],
      active_jobs: [],
    });

    const runSpy = vi.spyOn(apiClient, "runHarvester").mockResolvedValue({
      source: "dnb_germany",
      source_label: "DNB Germany (Comics & Manga — DDC 741.5, CC0)",
      query_description: "sgt=741.5 and jhr=2025 and mat=books",
      total_available_at_source: 5642,
      fetched_count: 1,
      already_in_gcd_count: 0,
      missing_from_gcd_count: 1,
      missing_pct: 100.0,
      gcd_dump_loaded: true,
      harvested_at: "2026-12-19T15:30:00Z",
      page: 1,
      page_size: 25,
      total_pages: 226,
      has_next_page: true,
      has_prev_page: false,
      warnings: [],
      records: [
        {
          source: "dnb_germany",
          source_record_id: "135790001",
          source_url: "https://d-nb.info/135790001",
          country_code: "de",
          language_code: "ger",
          title: "Die Chroniken von Azur",
          title_transcription: "",
          title_romaji: "",
          title_english: "The Chronicles of Azure",
          translation_source: "gemini",
          series_title: "Die Chroniken von Azur",
          volume_or_number: "1",
          publisher: "Carlsen Comics",
          publication_date: "2025",
          isbn: "9783551789001",
          page_count: 144,
          creators: ["Max Mustermann"],
          in_gcd: false,
          matched_gcd_issue_id: null,
          match_method: "none",
        },
      ],
    });

    const gapReportSpy = vi
      .spyOn(apiClient, "getHarvesterGapReport")
      .mockResolvedValue({
        generated_at: "2026-12-19T15:30:00Z",
        year: null,
        gcd_dump_loaded: true,
        collection_id: null,
        total_cached_records: 1000,
        total_in_gcd: 400,
        total_missing: 600,
        overall_missing_pct: 60.0,
        owned_missing_overlap_count: 12,
        sources: [
          {
            source: "dnb_germany",
            source_label: "DNB Germany (Comics & Manga — DDC 741.5, CC0)",
            country_code: "de",
            year: 2025,
            total_cached: 1000,
            in_gcd_count: 400,
            missing_count: 600,
            missing_pct: 60.0,
            owned_in_collection_count: 12,
            top_publishers: [
              {
                publisher: "Carlsen Comics",
                total_cached: 200,
                in_gcd_count: 50,
                missing_count: 150,
                missing_pct: 75.0,
              },
            ],
          },
        ],
      });

    render(
      <DashboardView offlinePreview={false} onOpenWorkbench={vi.fn()} />,
    );

    const dnbBtn = await screen.findByRole("button", {
      name: /DNB Germany/i,
    });
    fireEvent.click(dnbBtn);
    fireEvent.click(screen.getByRole("button", { name: /Run Live Harvest/i }));

    await waitFor(() => {
      expect(runSpy).toHaveBeenCalledWith(
        expect.objectContaining({ source: "dnb_germany", month: null }),
      );
    });
    expect(await screen.findByText("Die Chroniken von Azur")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "DNB ↗" })).toHaveAttribute(
      "href",
      "https://d-nb.info/135790001",
    );

    fireEvent.click(
      screen.getByRole("button", { name: /Global Gap Report/i }),
    );
    await waitFor(() => {
      expect(gapReportSpy).toHaveBeenCalledTimes(1);
    });

    expect(
      await screen.findByText(/Global Coverage Gap Report/i),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/BnF France \(Licence Ouverte 2\.0\)/i),
    ).toBeInTheDocument();
    expect(screen.getByText(/600 \(60\.0%\)/)).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: /Export Markdown \(gcd-tech\)/i }),
    ).toHaveAttribute(
      "href",
      expect.stringContaining("/harvesters/gap-report/export?format=markdown"),
    );
    expect(screen.getByRole("link", { name: /Export CSV/i })).toHaveAttribute(
      "href",
      expect.stringContaining("/harvesters/gap-report/export?format=csv"),
    );
    expect(screen.getByRole("link", { name: /Export JSON/i })).toHaveAttribute(
      "href",
      expect.stringContaining("/harvesters/gap-report/export?format=json"),
    );
  });
});
