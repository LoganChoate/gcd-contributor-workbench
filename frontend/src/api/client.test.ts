import { afterEach, describe, expect, it, vi } from "vitest";
import { apiClient, ApiClientError } from "./client";

describe("apiClient", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.useRealTimers();
  });

  it("parses structured HTTP 4xx/5xx error responses into ApiClientError", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(
        JSON.stringify({
          error: {
            code: "HARVEST_JOB_NOT_FOUND",
            message: "Harvest job does not exist.",
          },
        }),
        { status: 404, statusText: "Not Found" },
      ),
    );

    await expect(apiClient.getHarvestJobStatus("missing-id")).rejects.toMatchObject({
      name: "ApiClientError",
      status: 404,
      code: "HARVEST_JOB_NOT_FOUND",
      detail: "Harvest job does not exist.",
      isNetworkError: false,
    });
  });

  it("marks network failures with isNetworkError=true", async () => {
    vi.spyOn(globalThis, "fetch").mockRejectedValue(
      new TypeError("Failed to fetch"),
    );

    let caught: unknown;
    try {
      await apiClient.getHealth();
    } catch (err) {
      caught = err;
    }

    expect(caught).toBeInstanceOf(ApiClientError);
    expect(caught).toMatchObject({
      status: 0,
      code: "NETWORK_ERROR",
      isNetworkError: true,
    });
  });

  it("aborts and throws TIMEOUT ApiClientError when request exceeds timeoutMs", async () => {
    vi.useFakeTimers();

    vi.spyOn(globalThis, "fetch").mockImplementation(
      (_input, init) =>
        new Promise((_resolve, reject) => {
          init?.signal?.addEventListener("abort", () => {
            reject(new DOMException("Aborted", "AbortError"));
          });
        }),
    );

    const promise = apiClient.getHealth();
    const assertion = expect(promise).rejects.toMatchObject({
      name: "ApiClientError",
      status: 0,
      code: "TIMEOUT",
      isNetworkError: true,
    });

    await vi.advanceTimersByTimeAsync(4100);
    await assertion;
  });

  it("sends X-Gemini-Api-Key header and FormData fields in extractFromImages without touching localStorage", async () => {
    const getItemSpy = vi.spyOn(Storage.prototype, "getItem");
    const setItemSpy = vi.spyOn(Storage.prototype, "setItem");

    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(
        JSON.stringify({
          provider_used: "gemini",
          draft: {},
          field_confidence: {},
          warnings: [],
        }),
        { status: 200 },
      ),
    );

    const file = new File(["img-bytes"], "cover.jpg", { type: "image/jpeg" });
    await apiClient.extractFromImages([file], {
      gcdIssueId: 4242,
      provider: "gemini",
      geminiApiKey: "  AIzaTestSecretKey  ",
      imageLabels: ["cover"],
      seedFromPrevious: true,
    });

    expect(getItemSpy).not.toHaveBeenCalled();
    expect(setItemSpy).not.toHaveBeenCalled();

    expect(fetchSpy).toHaveBeenCalledTimes(1);
    const [url, init] = fetchSpy.mock.calls[0];
    expect(url).toBe("/api/extract");
    expect(init?.headers).toEqual({
      "X-Gemini-Api-Key": "AIzaTestSecretKey",
    });
    expect(init?.body).toBeInstanceOf(FormData);
    const form = init?.body as FormData;
    expect(form.getAll("images")).toHaveLength(1);
    expect(form.getAll("image_labels")).toEqual(["cover"]);
    expect(form.get("gcd_issue_id")).toBe("4242");
    expect(form.get("provider")).toBe("gemini");
    expect(form.get("seed_from_previous")).toBe("true");
  });

  it("encodes browseHarvesterCache query params and uses 60s timeout for runHarvester and browseHarvesterCache", async () => {
    vi.useFakeTimers();
    const setTimeoutSpy = vi.spyOn(window, "setTimeout");

    vi.spyOn(globalThis, "fetch").mockImplementation(() =>
      Promise.resolve(
        new Response(JSON.stringify({ records: [], warnings: [] }), { status: 200 }),
      ),
    );

    await apiClient.browseHarvesterCache({
      source: "ndl_japan",
      year: 2025,
      page: 2,
      limit: 50,
      query: "Dandadan 17",
      only_missing: true,
      translate_titles: true,
    });

    const firstCallUrl = vi.mocked(globalThis.fetch).mock.calls[0][0] as string;
    expect(firstCallUrl).toBe(
      "/api/harvesters/cache/browse?source=ndl_japan&year=2025&page=2&limit=50&query=Dandadan+17&only_missing=true&translate_titles=true",
    );
    expect(setTimeoutSpy).toHaveBeenCalledWith(expect.any(Function), 60000);

    setTimeoutSpy.mockClear();

    await apiClient.runHarvester({
      source: "bnf_france",
      year: 2025,
      month: null,
      limit: 25,
      page: 1,
    });

    expect(setTimeoutSpy).toHaveBeenCalledWith(expect.any(Function), 60000);
  });
});
