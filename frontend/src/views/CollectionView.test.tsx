import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { apiClient } from "../api/client";
import {
  SAMPLE_COLLECTION_ITEMS,
  SAMPLE_COLLECTION_SUMMARY,
} from "../data/sampleData";
import { CollectionView } from "./CollectionView";

describe("CollectionView", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it("renders preferred format order (1. XML -> 2. CSV / TSV -> 3. TXT, max 50 MB)", async () => {
    render(
      <CollectionView offlinePreview={true} onOpenWorkbench={vi.fn()} />,
    );

    expect(await screen.findByText(/max 50 MB/i)).toBeInTheDocument();
    expect(screen.getByText(/1\. XML/i)).toBeInTheDocument();
    expect(screen.getByText(/2\. CSV \/ TSV/i)).toBeInTheDocument();
    expect(screen.getByText(/3\. TXT/i)).toBeInTheDocument();
  });

  it("toggles Barcode-Ready (In-Hand) filter and displays GCD Comic-in-Hand Policy Reminder", async () => {
    const liveSummary = {
      ...SAMPLE_COLLECTION_SUMMARY,
      collection_id: "col-live-test-1",
    };
    const getItemsSpy = vi
      .spyOn(apiClient, "getCollectionItems")
      .mockResolvedValue({
        collection_id: liveSummary.collection_id,
        total: 1,
        limit: 50,
        offset: 0,
        items: [SAMPLE_COLLECTION_ITEMS[0]],
      });
    vi.spyOn(apiClient, "listCollections").mockResolvedValue([liveSummary]);

    render(
      <CollectionView offlinePreview={false} onOpenWorkbench={vi.fn()} />,
    );

    const barcodeCard = await screen.findByRole("button", {
      name: /Barcode-Ready \(In-Hand\)/i,
    });
    fireEvent.click(barcodeCard);

    expect(
      await screen.findByText(/GCD Comic-in-Hand Policy Reminder:/i),
    ).toBeInTheDocument();

    await waitFor(() => {
      expect(getItemsSpy).toHaveBeenCalledWith(
        liveSummary.collection_id,
        expect.objectContaining({ barcode_ready: true }),
      );
    });
  });

  it("displays Sync diff banner when syncCollection succeeds", async () => {
    vi.spyOn(apiClient, "listCollections").mockResolvedValue([
      SAMPLE_COLLECTION_SUMMARY,
    ]);
    vi.spyOn(apiClient, "getCollectionItems").mockResolvedValue({
      collection_id: SAMPLE_COLLECTION_SUMMARY.collection_id,
      total: SAMPLE_COLLECTION_ITEMS.length,
      limit: 50,
      offset: 0,
      items: SAMPLE_COLLECTION_ITEMS,
    });
    const syncSpy = vi.spyOn(apiClient, "syncCollection").mockResolvedValue({
      summary: SAMPLE_COLLECTION_SUMMARY,
      added_count: 14,
      removed_count: 2,
      unchanged_count: 5859,
      preserved_overrides_count: 7,
    });

    const { container } = render(
      <CollectionView offlinePreview={false} onOpenWorkbench={vi.fn()} />,
    );

    await screen.findByRole("button", { name: /Sync \/ Update File/i });
    const fileInputs = container.querySelectorAll('input[type="file"]');
    const syncInput = fileInputs[0] as HTMLInputElement;
    const xmlFile = new File(["<comicinfo/>"], "updated.xml", {
      type: "application/xml",
    });

    fireEvent.change(syncInput, { target: { files: [xmlFile] } });

    await waitFor(() => {
      expect(syncSpy).toHaveBeenCalledWith(
        SAMPLE_COLLECTION_SUMMARY.collection_id,
        xmlFile,
      );
    });

    expect(
      await screen.findByText(
        /\+14 added, -2 removed, 5859 unchanged, 7 manual overrides preserved/i,
      ),
    ).toBeInTheDocument();
  });

  it("inspects parity discrepancies, confirms single & series matches, and exposes Action CSV export", async () => {
    const verifyItem = {
      ...SAMPLE_COLLECTION_ITEMS[0],
      item_id: "item-verify-1",
      match_status: "likely_verify" as const,
      series_raw: "Saga",
      issue_raw: "1",
      gcd_issue_id: 9001,
      discrepancies: [
        {
          field: "cover_date",
          user_value: "March 2012",
          gcd_value: "March 2012 [2012-03]",
          severity: "info" as const,
          explanation: "GCD stores normalized key_date alongside display date.",
        },
      ],
      candidate_matches: [
        {
          gcd_issue_id: 9001,
          series_name: "Saga",
          issue_number: "1",
          publisher_name: "Image Comics",
          series_year_began: 2012,
          publication_date: "March 2012",
          confidence: 0.94,
          rationale: "Series + Issue #1 exact match",
        },
      ],
    };

    const liveSummary = {
      ...SAMPLE_COLLECTION_SUMMARY,
      collection_id: "col-live-test-2",
    };
    vi.spyOn(apiClient, "listCollections").mockResolvedValue([liveSummary]);
    vi.spyOn(apiClient, "getCollectionItems").mockResolvedValue({
      collection_id: liveSummary.collection_id,
      total: 1,
      limit: 50,
      offset: 0,
      items: [verifyItem],
    });
    const confirmMatchSpy = vi
      .spyOn(apiClient, "confirmCollectionMatch")
      .mockResolvedValue({
        ...verifyItem,
        match_status: "exact",
      });
    const confirmSeriesSpy = vi
      .spyOn(apiClient, "confirmCollectionSeries")
      .mockResolvedValue({
        collection_id: liveSummary.collection_id,
        series_raw: "Saga",
        confirmed_count: 1,
      });

    render(
      <CollectionView offlinePreview={false} onOpenWorkbench={vi.fn()} />,
    );

    await screen.findByText(/^Saga/i);
    const exportCsvLink = screen.getByRole("link", {
      name: /Export Action CSV/i,
    });
    expect(exportCsvLink).toHaveAttribute(
      "href",
      expect.stringContaining(
        `/collections/${liveSummary.collection_id}/export?format=csv`,
      ),
    );
    fireEvent.click(
      screen.getAllByRole("button", { name: /Inspect Parity/i })[0],
    );
    expect(
      await screen.findByText(/GCD stores normalized key_date/i),
    ).toBeInTheDocument();

    fireEvent.click(
      screen.getByRole("button", { name: /Confirm All in Series/i }),
    );
    await waitFor(() => {
      expect(confirmSeriesSpy).toHaveBeenCalledWith(
        liveSummary.collection_id,
        "Saga",
      );
    });

    fireEvent.click(screen.getByRole("button", { name: /Confirm Match/i }));
    await waitFor(() => {
      expect(confirmMatchSpy).toHaveBeenCalledWith(
        liveSummary.collection_id,
        "item-verify-1",
        9001,
      );
    });
  });
});
