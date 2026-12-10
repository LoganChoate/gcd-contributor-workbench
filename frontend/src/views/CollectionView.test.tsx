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
});
