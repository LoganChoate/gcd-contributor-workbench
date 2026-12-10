import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { apiClient } from "../api/client";
import {
  SAMPLE_AUDIT_SUMMARY,
  SAMPLE_COLLECTION_SUMMARY,
  SAMPLE_DUMP_STATUS,
  SAMPLE_HISTORY,
  SAMPLE_IMPACT_TARGETS,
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
});
