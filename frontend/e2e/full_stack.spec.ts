import { expect, test, type Page } from "@playwright/test";

function attachRuntimeGuards(page: Page) {
  const consoleErrors: string[] = [];
  const httpErrors: string[] = [];

  page.on("console", (msg) => {
    if (msg.type() === "error") {
      consoleErrors.push(msg.text());
    }
  });
  page.on("response", (res) => {
    if (res.status() >= 400) {
      httpErrors.push(`${res.status()} ${res.url()}`);
    }
  });

  return {
    assertClean: () => {
      expect(consoleErrors, `Console errors: ${consoleErrors.join("; ")}`).toEqual([]);
      expect(httpErrors, `HTTP 4xx/5xx errors: ${httpErrors.join("; ")}`).toEqual([]);
    },
  };
}

test.describe("GCD Contributor Workbench Full-Stack E2E", () => {
  test("1. Dashboard audit stats, precision toggle, dimension drilldown, and Forum Verification modal", async ({
    page,
  }) => {
    const guards = attachRuntimeGuards(page);
    await page.goto("/");

    await expect(page.getByRole("heading", { name: "Overall Completeness" })).toBeVisible();
    await expect(page.getByText(/Dump Loaded/i)).toBeVisible();

    await page.getByRole("button", { name: "Gold-Standard Precision" }).click();
    await page.getByRole("button", { name: "GCD Official (is_indexed)" }).click();

    await page.getByRole("button", { name: /^Decade$/i }).click();
    const firstDecadeRow = page.locator("section").filter({ hasText: "Dimension Drilldown" }).locator("button").filter({ hasText: /19|20/ }).first();
    await firstDecadeRow.click();

    await page.getByRole("button", { name: /Request Verification/i }).first().click();
    await expect(page.getByRole("heading", { name: "Forum Verification Request" })).toBeVisible();
    await page.getByRole("button", { name: /^Close$/i }).click();
    await expect(page.getByRole("heading", { name: "Forum Verification Request" })).toBeHidden();

    guards.assertClean();
  });

  test("2. Global Legal-Deposit Harvesters v2: double-decker titles, pagination, cache sync/cancel, and original-language Open Draft", async ({
    page,
  }) => {
    const guards = attachRuntimeGuards(page);
    await page.goto("/");

    const translateCheckbox = page.getByLabel(/Translate Titles \(EN\)/i);
    await translateCheckbox.check();
    await page.getByRole("button", { name: /Run Live Harvest/i }).click();

    await expect(page.getByText("進撃の巨人 1")).toBeVisible();
    await expect(page.getByText(/Attack on Titan Vol\. 1/i)).toBeVisible();
    await expect(page.getByText(/Shingeki No Kyojin 1/i)).toBeVisible();

    await page.getByRole("button", { name: "Next" }).click();
    await expect(page.getByText("Page 2 of 2")).toBeVisible();

    await page.getByRole("button", { name: /Sync Full Year to Cache/i }).click();
    await expect(page.getByText(/Full-Year Cache Sync/i)).toBeVisible();
    const cancelBtn = page.getByRole("button", { name: /^Cancel$/i });
    const browseBtn = page.getByRole("button", { name: /Browse Cached Full Year/i });
    await expect(cancelBtn.or(browseBtn)).toBeVisible();
    if (await cancelBtn.isVisible()) {
      await cancelBtn.click();
    }
    await expect(page.getByText(/Cached 2025:/i)).toBeVisible();

    await page.getByRole("button", { name: /Open Draft/i }).first().click();
    await expect(page.getByLabel(/^Series Name$/i)).toHaveValue(/進撃の巨人/);

    guards.assertClean();
  });

  test("3. My Collection CSV upload, match table rendering, and Barcode-Ready filter", async ({
    page,
  }) => {
    const guards = attachRuntimeGuards(page);
    await page.goto("/");

    await page.getByRole("button", { name: "My Collection" }).click();
    await expect(page.getByText(/My Collection — GCD Parity/i)).toBeVisible();

    const csvContent = [
      "Series,Issue,Publisher,Cover Date,Barcode",
      "Starlight Chronicles,1,Vista Publications,1994,75960602450100111",
    ].join("\n");

    const fileInput = page.locator('input[type="file"][accept*=".csv"]');
    await fileInput.setInputFiles({
      name: "e2e_collection.csv",
      mimeType: "text/csv",
      buffer: Buffer.from(csvContent, "utf-8"),
    });

    await expect(page.getByText(/Starlight Chronicles/i).first()).toBeVisible();
    await page.getByRole("button", { name: /Barcode-Ready \(In-Hand\)/i }).click();
    await expect(page.getByText(/GCD Comic-in-Hand Policy Reminder:/i)).toBeVisible();

    guards.assertClean();
  });

  test("4. Indexing Studio: draft editing, issue.tsv preview, save/reopen from SQLite, creator links, and Benchmarks drawer", async ({
    page,
  }) => {
    const guards = attachRuntimeGuards(page);
    await page.goto("/");

    await page.getByRole("button", { name: "Indexing Studio" }).click();
    const notesField = page.getByLabel(/^Issue Notes$/i);
    await notesField.fill("E2E verified physical copy");

    await expect(page.locator("pre").filter({ hasText: "E2E verified physical copy" })).toBeVisible();

    await page.getByRole("button", { name: /^Save Draft$/i }).click();
    await expect(page.getByRole("button", { name: /Saved Drafts \(1\)/i })).toBeVisible();

    await page.getByRole("button", { name: /Saved Drafts \(1\)/i }).click();
    await page.getByRole("button", { name: /^Load$/i }).first().click();

    await page.getByRole("button", { name: /Check Creator Links/i }).click();
    await expect(page.getByText(/Creator Auto-Linking Preview/i)).toBeVisible();

    await page.getByRole("button", { name: /Benchmarks \(/i }).click();
    await expect(page.getByRole("button", { name: /Reconcile Dump/i })).toBeVisible();

    guards.assertClean();
  });

  test("5. Mobile 390x844 viewport has zero horizontal overflow across all 4 views", async ({
    page,
  }) => {
    const guards = attachRuntimeGuards(page);
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto("/");
    await expect(
      page.getByRole("heading", { name: "Overall Completeness" }),
    ).toBeVisible();

    const checkNoOverflow = async (label: string) => {
      const dims = await page.evaluate(() => ({
        scrollWidth: document.documentElement.scrollWidth,
        innerWidth: window.innerWidth,
      }));
      expect(
        dims.scrollWidth,
        `Horizontal overflow on ${label}: scrollWidth=${dims.scrollWidth} > innerWidth=${dims.innerWidth}`,
      ).toBeLessThanOrEqual(dims.innerWidth);
    };

    await checkNoOverflow("Dashboard");

    const mobileNav = page.getByRole("navigation", {
      name: "Mobile Navigation",
    });
    await mobileNav.getByRole("button", { name: "Collection" }).click();
    await expect(page.getByText(/My Collection — GCD Parity/i)).toBeVisible();
    await checkNoOverflow("Collection");

    await mobileNav.getByRole("button", { name: "Workbench" }).click();
    await expect(page.getByLabel(/^Series Name$/i)).toBeVisible();
    await checkNoOverflow("Workbench");

    await mobileNav.getByRole("button", { name: "Capture" }).click();
    await expect(page.getByText(/Mobile Comic Capture Flow/i)).toBeVisible();
    await checkNoOverflow("Capture");

    guards.assertClean();
  });
});
