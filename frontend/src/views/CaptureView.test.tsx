import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { apiClient } from "../api/client";
import { SAMPLE_ISSUE_DRAFT } from "../data/sampleData";
import { CaptureView } from "./CaptureView";

describe("CaptureView", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    window.localStorage.clear();
    if (!URL.createObjectURL) {
      URL.createObjectURL = vi.fn(() => "blob:mock-preview");
    } else {
      vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:mock-preview");
    }
    if (!URL.revokeObjectURL) {
      URL.revokeObjectURL = vi.fn();
    } else {
      vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {});
    }
  });

  it("renders capability pills from getExtractorStatus and auto-selects default_provider", async () => {
    vi.spyOn(apiClient, "getExtractorStatus").mockResolvedValue({
      default_provider: "gemini",
      barcode_layer_ready: true,
      barcode_backend: "zxing-cpp",
      local_ocr_ready: false,
      ollama_configured: false,
      ollama_model: "qwen2.5vl",
      gemini_server_key_configured: true,
      gemini_model: "gemini-3.5-flash",
      gemini_byok_supported: true,
    });

    render(<CaptureView offlinePreview={false} onLaunchWorkbench={vi.fn()} />);

    expect(await screen.findByText(/zxing-cpp Active/i)).toBeInTheDocument();
    expect(screen.getByText(/Server Key Ready/i)).toBeInTheDocument();
    expect(screen.getByText(/Not Installed/i)).toBeInTheDocument();

    const select = screen.getByLabelText(
      /Extraction Provider/i,
    ) as HTMLSelectElement;
    expect(select.value).toBe("gemini");
    expect(
      screen.queryByLabelText(/Your Gemini API Key/i),
    ).not.toBeInTheDocument();
  });

  it("shows BYOK password input without server key, forwards geminiApiKey, and does not write to localStorage", async () => {
    vi.spyOn(apiClient, "getExtractorStatus").mockResolvedValue({
      default_provider: "local_ocr",
      barcode_layer_ready: true,
      barcode_backend: "zxing-cpp",
      local_ocr_ready: true,
      ollama_configured: true,
      ollama_model: "qwen2.5vl",
      gemini_server_key_configured: false,
      gemini_model: "gemini-3.5-flash",
      gemini_byok_supported: true,
    });

    const extractSpy = vi
      .spyOn(apiClient, "extractFromImages")
      .mockResolvedValue({
        provider: "gemini",
        draft: SAMPLE_ISSUE_DRAFT,
        confidences: [],
        detected_barcodes: [],
        warnings: [],
      });
    const onLaunch = vi.fn();

    const { container } = render(
      <CaptureView offlinePreview={false} onLaunchWorkbench={onLaunch} />,
    );

    expect(await screen.findByText(/BYOK Supported/i)).toBeInTheDocument();
    expect(screen.getByText(/Tesseract Ready/i)).toBeInTheDocument();

    const select = screen.getByLabelText(/Extraction Provider/i);
    fireEvent.change(select, { target: { value: "gemini" } });

    const byokInput = (await screen.findByLabelText(
      /Your Gemini API Key/i,
    )) as HTMLInputElement;
    expect(byokInput.type).toBe("password");
    expect(byokInput.autocomplete).toBe("off");

    const testByok = "byok-session-only-token";
    fireEvent.change(byokInput, { target: { value: testByok } });

    const fileInput = container.querySelector(
      'input[type="file"]',
    ) as HTMLInputElement;
    const coverFile = new File(["img"], "cover.jpg", { type: "image/jpeg" });
    fireEvent.change(fileInput, { target: { files: [coverFile] } });

    const extractBtn = screen.getByRole("button", {
      name: /Extract Draft & Open in Workbench/i,
    });
    fireEvent.click(extractBtn);

    await waitFor(() => {
      expect(extractSpy).toHaveBeenCalledWith(
        [coverFile],
        expect.objectContaining({
          provider: "gemini",
          geminiApiKey: testByok,
        }),
      );
    });
    expect(window.localStorage.length).toBe(0);
    expect(onLaunch).toHaveBeenCalledTimes(1);
  });

  it("uploads additional pages with labels, toggles seedFromPrevious, and forwards both to extractFromImages", async () => {
    vi.spyOn(apiClient, "getExtractorStatus").mockResolvedValue({
      default_provider: "gemini",
      barcode_layer_ready: true,
      barcode_backend: "zxing-cpp",
      local_ocr_ready: true,
      ollama_configured: false,
      ollama_model: "qwen2.5vl",
      gemini_server_key_configured: true,
      gemini_model: "gemini-3.5-flash",
      gemini_byok_supported: true,
    });

    const extractSpy = vi
      .spyOn(apiClient, "extractFromImages")
      .mockResolvedValue({
        provider: "gemini",
        draft: SAMPLE_ISSUE_DRAFT,
        confidences: [],
        detected_barcodes: [],
        warnings: [],
      });
    const onLaunch = vi.fn();

    const { container } = render(
      <CaptureView offlinePreview={false} onLaunchWorkbench={onLaunch} />,
    );

    await screen.findByText(/Server Key Ready/i);

    // Verify auto-detected optional copy is visible
    expect(
      screen.getByText(/auto-detected from barcode\/cover/i),
    ).toBeInTheDocument();

    // Enter GCD Issue ID and check seedFromPrevious
    const issueIdInput = screen.getByLabelText(/Target GCD Issue ID/i);
    fireEvent.change(issueIdInput, { target: { value: "41892" } });

    const seedCheckbox = screen.getByLabelText(
      /Seed recurring series defaults from previous issue/i,
    );
    fireEvent.click(seedCheckbox);

    // Upload Front Cover
    const coverInput = container.querySelector(
      'input[type="file"]',
    ) as HTMLInputElement;
    const coverFile = new File(["cover"], "cover.jpg", { type: "image/jpeg" });
    fireEvent.change(coverInput, { target: { files: [coverFile] } });

    // Upload Additional Page and change its label to Letters Page
    const extraInput = screen.getByLabelText(/Add Additional Pages/i);
    const extraFile = new File(["letters"], "letters.jpg", {
      type: "image/jpeg",
    });
    fireEvent.change(extraInput, { target: { files: [extraFile] } });

    const labelSelect = await screen.findByLabelText(/Label for letters\.jpg/i);
    fireEvent.change(labelSelect, { target: { value: "Letters Page" } });

    fireEvent.click(
      screen.getByRole("button", { name: /Extract Draft & Open in Workbench/i }),
    );

    await waitFor(() => {
      expect(extractSpy).toHaveBeenCalledWith(
        [coverFile, extraFile],
        expect.objectContaining({
          gcdIssueId: 41892,
          provider: "gemini",
          imageLabels: ["Front Cover", "Letters Page"],
          seedFromPrevious: true,
        }),
      );
    });

    expect(onLaunch).toHaveBeenCalledWith(
      expect.objectContaining({
        images: expect.arrayContaining([
          expect.objectContaining({ name: "cover.jpg" }),
          expect.objectContaining({ name: "letters.jpg" }),
        ]),
      }),
    );
  });
});
