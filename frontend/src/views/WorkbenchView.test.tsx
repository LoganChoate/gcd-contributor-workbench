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
});
