import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { apiClient } from "../api/client";
import { SAMPLE_ISSUE_DRAFT } from "../data/sampleData";
import { WorkbenchView } from "./WorkbenchView";

describe("WorkbenchView", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    window.localStorage.clear();
  });

  it("saves and loads drafts via the Saved Drafts drawer", async () => {
    const savedDraft = {
      ...structuredClone(SAMPLE_ISSUE_DRAFT),
      draft_id: "draft-uuid-123",
      updated_at: "2026-12-10T12:00:00Z",
    };

    const listSpy = vi.spyOn(apiClient, "listDrafts").mockResolvedValue([
      {
        draft_id: "draft-uuid-123",
        gcd_issue_id: savedDraft.gcd_issue_id,
        gcd_series_id: savedDraft.gcd_series_id,
        series_name: savedDraft.series_name,
        publisher_name: savedDraft.publisher_name,
        number: savedDraft.number,
        publication_date: savedDraft.publication_date,
        sequence_count: savedDraft.sequences.length,
        error_count: 0,
        warning_count: 1,
        updated_at: "2026-12-10T12:00:00Z",
      },
    ]);
    const saveSpy = vi
      .spyOn(apiClient, "saveDraft")
      .mockResolvedValue(savedDraft);
    const getSpy = vi.spyOn(apiClient, "getDraft").mockResolvedValue(savedDraft);

    vi.spyOn(apiClient, "validateDraft").mockResolvedValue({
      is_valid: true,
      error_count: 0,
      warning_count: 0,
      info_count: 1,
      issues: [],
    });
    vi.spyOn(apiClient, "exportTsv").mockResolvedValue({
      issue_tsv_filename: "issue.tsv",
      sequences_tsv_filename: "sequences.tsv",
      issue_tsv_content: "64\t\tVista Publications, Inc.",
      sequences_tsv_content: "",
      encoding: "utf-8",
      validation_report: {
        is_valid: true,
        error_count: 0,
        warning_count: 0,
        info_count: 0,
        issues: [],
      },
    });

    render(<WorkbenchView offlinePreview={false} />);

    const saveBtn = screen.getByRole("button", { name: /^Save Draft$/i });
    fireEvent.click(saveBtn);

    await waitFor(() => {
      expect(saveSpy).toHaveBeenCalledTimes(1);
    });

    const drawerBtn = await screen.findByRole("button", {
      name: /Saved Drafts \(1\)/i,
    });
    fireEvent.click(drawerBtn);

    const loadBtn = await screen.findByRole("button", { name: /^Load$/i });
    fireEvent.click(loadBtn);

    await waitFor(() => {
      expect(getSpy).toHaveBeenCalledWith("draft-uuid-123");
    });
    expect(listSpy).toHaveBeenCalled();
  });

  it("switches between TSV, JSON, and YAML export tabs cleanly and shows GCD Issue badge", async () => {
    render(<WorkbenchView offlinePreview={true} />);

    expect(
      screen.getAllByRole("link", { name: /GCD #41892/i }).length,
    ).toBeGreaterThanOrEqual(2);

    expect(
      screen.getByRole("button", { name: /Download issue\.tsv/i }),
    ).toBeInTheDocument();

    // New Issue Metadata editor fields & comics.org upload tip banner
    expect(screen.getByLabelText(/Variant Name/i)).toBeInTheDocument();
    expect(
      screen.getByLabelText(/Age Guidelines \(Rating\)/i),
    ).toBeInTheDocument();
    expect(
      screen.getByLabelText(/Indicia printer not printed/i),
    ).toBeInTheDocument();
    expect(screen.getByText(/comics\.org import tip:/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /^json$/i }));
    expect(
      await screen.findByRole("button", { name: /Download issue\.json/i }),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /^yaml$/i }));
    expect(
      await screen.findByRole("button", { name: /Download issue\.yaml/i }),
    ).toBeInTheDocument();
  });

  it("runs Creator Auto-Linking Preview and applies 1-click Fix suggestion", async () => {
    const initialDraft = structuredClone(SAMPLE_ISSUE_DRAFT);
    initialDraft.sequences[1].pencils = "Jerome Opena";

    const previewSpy = vi
      .spyOn(apiClient, "previewCreatorLinks")
      .mockResolvedValueOnce({
        dump_loaded: true,
        total_credits: 2,
        exact_matches: 1,
        ambiguous_matches: 0,
        unmatched_count: 1,
        entries: [
          {
            field_path: "sequences[1].script",
            raw_credit: "Stan Lee",
            parsed_name: "Stan Lee",
            role_qualifier: "",
            status: "exact",
            candidates: [],
            suggested_name: "",
          },
          {
            field_path: "sequences[1].pencils",
            raw_credit: "Jerome Opena",
            parsed_name: "Jerome Opena",
            role_qualifier: "",
            status: "unmatched",
            candidates: [],
            suggested_name: "Jerome Opeña",
          },
        ],
      })
      .mockResolvedValueOnce({
        dump_loaded: true,
        total_credits: 2,
        exact_matches: 2,
        ambiguous_matches: 0,
        unmatched_count: 0,
        entries: [
          {
            field_path: "sequences[1].script",
            raw_credit: "Stan Lee",
            parsed_name: "Stan Lee",
            role_qualifier: "",
            status: "exact",
            candidates: [],
            suggested_name: "",
          },
          {
            field_path: "sequences[1].pencils",
            raw_credit: "Jerome Opeña",
            parsed_name: "Jerome Opeña",
            role_qualifier: "",
            status: "exact",
            candidates: [],
            suggested_name: "",
          },
        ],
      });

    vi.spyOn(apiClient, "listDrafts").mockResolvedValue([]);
    vi.spyOn(apiClient, "listBenchmarks").mockResolvedValue({
      total_logged: 0,
      approved_count: 0,
      submitted_count: 0,
      revision_requested_count: 0,
      avg_seconds_per_issue: 0,
      median_seconds_per_issue: 0,
      first_pass_approval_rate_pct: 0,
      entries: [],
    });

    render(
      <WorkbenchView
        offlinePreview={false}
        initialPayload={{ draft: initialDraft }}
      />,
    );

    fireEvent.click(
      screen.getByRole("button", { name: /Check Creator Links/i }),
    );

    const fixBtn = await screen.findByRole("button", {
      name: /Fix → Jerome Opeña/i,
    });
    fireEvent.click(fixBtn);

    await waitFor(() => {
      expect(previewSpy).toHaveBeenCalledTimes(2);
    });
    expect(
      await screen.findByText(/Updated "Jerome Opena" -> "Jerome Opeña"/i),
    ).toBeInTheDocument();
  });

  it("logs a Benchmark session and updates status in the Benchmarks drawer", async () => {
    const createdEntry = {
      benchmark_id: "bench-1",
      gcd_issue_id: 41892,
      series_name: "Tales of Suspense",
      number: "64",
      publisher_name: "Marvel",
      photo_count: 0,
      provider: "local_ocr",
      elapsed_seconds: 12,
      validation_errors: 0,
      validation_warnings: 1,
      approval_status: "draft" as const,
      changeset_url: "",
      notes: "",
      created_at: "2026-12-17T12:00:00Z",
    };

    vi.spyOn(apiClient, "listDrafts").mockResolvedValue([]);
    const listBenchSpy = vi
      .spyOn(apiClient, "listBenchmarks")
      .mockResolvedValueOnce({
        total_logged: 0,
        approved_count: 0,
        submitted_count: 0,
        revision_requested_count: 0,
        avg_seconds_per_issue: 0,
        median_seconds_per_issue: 0,
        first_pass_approval_rate_pct: 0,
        entries: [],
      })
      .mockResolvedValueOnce({
        total_logged: 1,
        approved_count: 0,
        submitted_count: 0,
        revision_requested_count: 0,
        avg_seconds_per_issue: 12,
        median_seconds_per_issue: 12,
        first_pass_approval_rate_pct: 0,
        entries: [createdEntry],
      })
      .mockResolvedValueOnce({
        total_logged: 1,
        approved_count: 1,
        submitted_count: 0,
        revision_requested_count: 0,
        avg_seconds_per_issue: 12,
        median_seconds_per_issue: 12,
        first_pass_approval_rate_pct: 100,
        entries: [{ ...createdEntry, approval_status: "approved" }],
      });
    const createBenchSpy = vi
      .spyOn(apiClient, "createBenchmark")
      .mockResolvedValue(createdEntry);
    const updateBenchSpy = vi
      .spyOn(apiClient, "updateBenchmark")
      .mockResolvedValue({ ...createdEntry, approval_status: "approved" });

    render(
      <WorkbenchView
        offlinePreview={false}
        initialPayload={{ draft: structuredClone(SAMPLE_ISSUE_DRAFT) }}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: /^Log Session$/i }));

    await waitFor(() => {
      expect(createBenchSpy).toHaveBeenCalledTimes(1);
    });
    expect(
      await screen.findByText(/First-Pass Approval:/i),
    ).toBeInTheDocument();

    const statusSelect = await screen.findByLabelText(
      /Status for Tales of Suspense #64/i,
    );
    fireEvent.change(statusSelect, { target: { value: "approved" } });

    await waitFor(() => {
      expect(updateBenchSpy).toHaveBeenCalledWith("bench-1", {
        approval_status: "approved",
      });
    });
    expect(listBenchSpy).toHaveBeenCalledTimes(3);
  });
});
