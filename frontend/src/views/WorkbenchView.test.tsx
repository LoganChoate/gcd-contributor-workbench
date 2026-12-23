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
      changeset_id: null,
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
      approver_name: "",
      latest_editor_comment: "",
      status_source: "manual" as const,
      last_synced_at: null,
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

  it("silently auto-upserts benchmark on Save Draft and Download issue.tsv", async () => {
    if (!URL.createObjectURL) {
      URL.createObjectURL = vi.fn(() => "blob:mock-tsv");
    } else {
      vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:mock-tsv");
    }
    if (!URL.revokeObjectURL) {
      URL.revokeObjectURL = vi.fn();
    } else {
      vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {});
    }

    const draft = structuredClone(SAMPLE_ISSUE_DRAFT);
    vi.spyOn(apiClient, "listDrafts").mockResolvedValue([]);
    vi.spyOn(apiClient, "saveDraft").mockResolvedValue({
      ...draft,
      draft_id: "auto-saved-1",
      updated_at: "2026-12-17T12:00:00Z",
    });
    vi.spyOn(apiClient, "listBenchmarks").mockResolvedValue({
      total_logged: 1,
      approved_count: 0,
      submitted_count: 0,
      revision_requested_count: 0,
      avg_seconds_per_issue: 5,
      median_seconds_per_issue: 5,
      first_pass_approval_rate_pct: 0,
      entries: [],
    });
    const createBenchSpy = vi
      .spyOn(apiClient, "createBenchmark")
      .mockResolvedValue({
        benchmark_id: "bench-auto-1",
        gcd_issue_id: 41892,
        changeset_id: null,
        series_name: "Tales of Suspense",
        number: "64",
        publisher_name: "Marvel",
        photo_count: 0,
        provider: "local_ocr",
        elapsed_seconds: 5,
        validation_errors: 0,
        validation_warnings: 0,
        approval_status: "draft",
        changeset_url: "",
        approver_name: "",
        latest_editor_comment: "",
        status_source: "auto_timer",
        last_synced_at: null,
        notes: "",
        created_at: "2026-12-17T12:00:00Z",
      });

    render(
      <WorkbenchView offlinePreview={false} initialPayload={{ draft }} />,
    );

    fireEvent.click(screen.getByRole("button", { name: /^Save Draft$/i }));

    await waitFor(() => {
      expect(createBenchSpy).toHaveBeenCalledWith(
        expect.objectContaining({
          approval_status: "draft",
          status_source: "auto_timer",
          upsert_by_issue: true,
        }),
      );
    });

    fireEvent.click(
      screen.getByRole("button", { name: /Download issue\.tsv/i }),
    );

    await waitFor(() => {
      expect(createBenchSpy).toHaveBeenCalledWith(
        expect.objectContaining({
          approval_status: "exported",
          status_source: "auto_export",
          upsert_by_issue: true,
        }),
      );
    });
  });

  it("supports Reconcile Dump and Sync GCD Email inside Benchmarks drawer", async () => {
    vi.spyOn(apiClient, "listDrafts").mockResolvedValue([]);
    vi.spyOn(apiClient, "listBenchmarks").mockResolvedValue({
      total_logged: 1,
      approved_count: 1,
      submitted_count: 0,
      revision_requested_count: 0,
      avg_seconds_per_issue: 120,
      median_seconds_per_issue: 120,
      first_pass_approval_rate_pct: 100,
      entries: [
        {
          benchmark_id: "bench-sync-1",
          gcd_issue_id: 2170806,
          changeset_id: 8647715,
          series_name: "Seven to Eternity",
          number: "14",
          publisher_name: "Image",
          photo_count: 4,
          provider: "gemini",
          elapsed_seconds: 120,
          validation_errors: 0,
          validation_warnings: 0,
          approval_status: "approved",
          changeset_url: "https://www.comics.org/changeset/8647715/compare/",
          approver_name: "Hunter Johnson",
          latest_editor_comment: "Looks great!",
          status_source: "email_sync",
          last_synced_at: "2026-12-17T12:00:00Z",
          notes: "",
          created_at: "2026-12-17T11:50:00Z",
        },
      ],
    });
    const reconcileSpy = vi
      .spyOn(apiClient, "reconcileBenchmarksWithDump")
      .mockResolvedValue({
        checked_count: 1,
        reconciled_approved_count: 1,
        updated_benchmark_ids: ["bench-sync-1"],
        message: "Promoted 1 benchmark to approved from GCD dump.",
      });
    const syncEmailSpy = vi
      .spyOn(apiClient, "syncBenchmarkEmail")
      .mockResolvedValue({
        matched: true,
        created_new: false,
        parsed_status: "approved",
        changeset_id: 8647715,
        changeset_url: "https://www.comics.org/changeset/8647715/compare/",
        approver_name: "Hunter Johnson",
        series_name: "Seven to Eternity",
        number: "14",
        variant_name: "Cover A",
        editor_comment: "Looks great!",
        entry: null,
        message: "Synced email (approved) for Seven to Eternity #14.",
      });

    render(<WorkbenchView offlinePreview={false} />);

    fireEvent.click(
      await screen.findByRole("button", { name: /Benchmarks \(1\)/i }),
    );
    expect(screen.getByText(/Hunter Johnson/i)).toBeInTheDocument();
    expect(screen.getByText(/Changeset #8647715/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Reconcile Dump/i }));
    await waitFor(() => {
      expect(reconcileSpy).toHaveBeenCalledTimes(1);
    });

    fireEvent.click(screen.getByRole("button", { name: /Sync GCD Email/i }));
    fireEvent.change(screen.getByLabelText(/GCD Email Subject/i), {
      target: { value: "GCD change approved with a comment" },
    });
    fireEvent.change(screen.getByLabelText(/GCD Email Body/i), {
      target: {
        value:
          'Your change for "Seven to Eternity (2016 series) #14 [Cover A]" was approved by GCD editor Hunter Johnson.',
      },
    });
    fireEvent.click(
      screen.getByRole("button", { name: /Parse & Sync Email/i }),
    );

    await waitFor(() => {
      expect(syncEmailSpy).toHaveBeenCalledWith({
        subject: "GCD change approved with a comment",
        body: 'Your change for "Seven to Eternity (2016 series) #14 [Cover A]" was approved by GCD editor Hunter Johnson.',
      });
    });
  });

  it("auto-tracks Session Timer, resets, logs session, and fixes creator names via Creator Auto-Linking Preview", async () => {
    vi.spyOn(apiClient, "listDrafts").mockResolvedValue([]);
    vi.spyOn(apiClient, "listBenchmarks").mockResolvedValue({
      total_logged: 0,
      avg_seconds_per_issue: 0,
      median_seconds_per_issue: 0,
      first_pass_approval_rate_pct: 0,
      status_counts: {
        draft: 0,
        exported: 0,
        pending_review: 0,
        under_review: 0,
        revision_requested: 0,
        approved: 0,
      },
      entries: [],
    });
    vi.spyOn(apiClient, "validateDraft").mockResolvedValue({
      is_valid: true,
      error_count: 0,
      warning_count: 0,
      info_count: 0,
      issues: [],
    });
    vi.spyOn(apiClient, "exportTsv").mockResolvedValue({
      issue_tsv_filename: "issue.tsv",
      sequences_tsv_filename: "sequences.tsv",
      issue_tsv_content: "",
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
    const createBenchSpy = vi
      .spyOn(apiClient, "createBenchmark")
      .mockResolvedValue({
        benchmark_id: "bench-timer-1",
        series_name: SAMPLE_ISSUE_DRAFT.series_name,
        number: SAMPLE_ISSUE_DRAFT.number,
        variant_name: "",
        gcd_issue_id: SAMPLE_ISSUE_DRAFT.gcd_issue_id ?? null,
        duration_seconds: 12,
        status: "draft",
        status_source: "manual",
        changeset_id: null,
        changeset_url: "",
        approver_name: "",
        editor_comment: "",
        notes: "",
        created_at: "2026-12-19T15:00:00Z",
      });
    const creatorSpy = vi
      .spyOn(apiClient, "previewCreatorLinks")
      .mockResolvedValue({
        dump_loaded: true,
        total_credits: 1,
        exact_matches: 0,
        ambiguous_matches: 1,
        unmatched_count: 0,
        entries: [
          {
            field_path: "issue.editing",
            raw_credit: "J. Remender",
            parsed_name: "J. Remender",
            role_qualifier: "",
            status: "ambiguous",
            candidates: [{ id: 101, gcd_official_name: "Rick Remender", disambiguation: "" }],
            suggested_name: "Rick Remender",
          },
        ],
      });

    const initialDraft = structuredClone(SAMPLE_ISSUE_DRAFT);
    initialDraft.editing = "J. Remender";

    render(
      <WorkbenchView
        offlinePreview={false}
        initialPayload={{ draft: initialDraft }}
      />,
    );

    // Session Timer controls
    fireEvent.click(screen.getAllByRole("button", { name: /^Reset$/i })[0]);
    fireEvent.click(screen.getByRole("button", { name: /^Log Session$/i }));
    await waitFor(() => {
      expect(createBenchSpy).toHaveBeenCalledTimes(1);
    });

    // Creator Auto-Linking Preview + 1-click Fix ->
    fireEvent.click(
      screen.getByRole("button", { name: /Check Creator Links/i }),
    );
    await waitFor(() => {
      expect(creatorSpy).toHaveBeenCalledTimes(1);
    });

    const fixBtn = await screen.findByRole("button", {
      name: /Fix → Rick Remender/i,
    });
    fireEvent.click(fixBtn);

    expect(
      await screen.findByText(/Updated "J\. Remender" -> "Rick Remender"/i),
    ).toBeInTheDocument();

    // Verify htmlFor/id accessibility on Issue Metadata labels
    expect(screen.getByLabelText(/^Series Name$/i)).toHaveValue(
      initialDraft.series_name,
    );
    expect(screen.getByLabelText(/^Issue Notes$/i)).toBeInTheDocument();

    // Verify htmlFor/id accessibility on Sequence Card labels
    fireEvent.click(screen.getByRole("button", { name: /^Sequences \(/i }));
    expect(screen.getAllByLabelText(/^Title$/i)[0]).toBeInTheDocument();
    expect(screen.getAllByLabelText(/^Genre$/i)[0]).toBeInTheDocument();
    expect(screen.getAllByLabelText(/^Synopsis$/i)[0]).toBeInTheDocument();
  });
});
