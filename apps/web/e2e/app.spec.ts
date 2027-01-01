import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

const PAGES = [
  { name: "overview", path: "/", heading: /Nigeria's weather, straight from the models/ },
  { name: "forecast", path: "/forecast", heading: /Lagos/ },
  { name: "maps", path: "/maps", heading: /^Maps$/ },
  { name: "models", path: "/models", heading: /Models & runs/ },
  { name: "data", path: "/data", heading: /Data & methodology/ },
  { name: "not-found", path: "/this-page-does-not-exist", heading: /Page not found/ },
] as const;

function collectPageErrors(page: Page): string[] {
  const errors: string[] = [];
  page.on("pageerror", (err) => errors.push(`pageerror: ${err.message}`));
  page.on("console", (msg) => {
    if (msg.type() === "error") errors.push(`console.error: ${msg.text()}`);
  });
  return errors;
}

async function waitForPageReady(page: Page, heading: RegExp) {
  await expect(page.getByRole("heading", { level: 1, name: heading })).toBeVisible();
  await expect(page.locator(".feedback--loading")).toHaveCount(0, { timeout: 20_000 });
}

test.describe("overview and navigation", () => {
  test("overview loads live API data, chart alternative and map preview", async ({ page }) => {
    const errors = collectPageErrors(page);
    await page.goto("/");
    await waitForPageReady(page, /Nigeria's weather, straight from the models/);

    await expect(page.getByText("National snapshot", { exact: false })).toBeVisible();
    await expect(page.getByText("Forecast, not observed")).toBeVisible();
    await expect(page.getByText("Mean 2 m temperature")).toBeVisible();
    await expect(page.getByText("Mean relative humidity")).toBeVisible();
    await expect(page.getByRole("img", { name: /Chart of national mean 2 m temperature/ })).toBeVisible();
    await expect(page.getByRole("region", { name: /Preview map of 2 metre temperature/ })).toBeVisible();
    await expect(page.locator(".feedback--error")).toHaveCount(0);

    // Complete page has exactly one h1 and a skip link in the tab order.
    await expect(page.locator("h1")).toHaveCount(1);
    await page.keyboard.press("Tab");
    await expect(page.getByRole("link", { name: "Skip to main content" })).toBeFocused();

    // Primary navigation marks the current page.
    await expect(
      page.getByRole("navigation", { name: "Primary navigation" }).getByRole("link", { name: "Overview", exact: true }),
    ).toHaveAttribute("aria-current", "page");
    expect(errors.filter((e) => !/favicon|Failed to load resource.*404/.test(e))).toEqual([]);
  });

  test("location search selects Kano and navigates to its forecast", async ({ page }) => {
    const errors = collectPageErrors(page);
    await page.goto("/");
    const search = page.getByRole("combobox", { name: "Search states, cities and towns" });
    await search.fill("Kano");
    const listbox = page.getByRole("listbox", { name: "Search results" });
    await expect(listbox).toBeVisible();
    await expect(listbox.getByRole("option").first()).toContainText(/Kano/i);
    await listbox.getByRole("option").first().click();

    await expect(page).toHaveURL(/\/forecast$/);
    await expect(page.getByRole("heading", { level: 1, name: /Kano/ })).toBeVisible();
    await expect(page.getByText("Step 0 · forecast, not observation")).toBeVisible();
    await expect(page.getByText("Native-step forecast — next 7 days")).toBeVisible();
    expect(errors.filter((e) => !/favicon/.test(e))).toEqual([]);
  });

  test("keyboard skip link moves focus to main content", async ({ page }) => {
    await page.goto("/");
    await page.keyboard.press("Tab");
    const skip = page.getByRole("link", { name: "Skip to main content" });
    await expect(skip).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(page.locator("#main-content")).toBeFocused();
  });

  test("security headers are present on pages and proxied API responses", async ({ page }) => {
    const response = await page.goto("/");
    expect(response).not.toBeNull();
    const headers = response!.headers();
    expect(headers["x-content-type-options"]).toBe("nosniff");
    expect(headers["x-frame-options"]).toBe("DENY");
    expect(headers["referrer-policy"]).toBe("strict-origin-when-cross-origin");
    expect(headers["strict-transport-security"]).toBe("max-age=31536000");
    expect(headers["permissions-policy"]).toContain("geolocation=()");

    const api = await page.request.get("/api/v1/health");
    expect(api.status()).toBe(200);
    const apiHeaders = api.headers();
    expect(apiHeaders["strict-transport-security"]).toBe("max-age=31536000");
    expect(apiHeaders["x-content-type-options"]).toBe("nosniff");
    expect(apiHeaders["x-frame-options"]).toBe("DENY");
  });
});

test.describe("forecast", () => {
  test("native-step tables and model switching", async ({ page }) => {
    const errors = collectPageErrors(page);
    await page.goto("/forecast");
    await waitForPageReady(page, /Lagos/);

    await expect(page.getByText("1-hour to 120 h, then 3-hour native steps").first()).toBeVisible();
    await expect(page.getByText("Daily forecast — WAT calendar days")).toBeVisible();
    await expect(page.locator("article.day-card")).toHaveCount(8);
    // Exact-only daily rainfall: ECMWF cannot derive daily totals; GFS day 1 is partial.
    await expect(page.locator("article.day-card").first()).toContainText("Partial");

    await page.getByRole("button", { name: "ECMWF IFS" }).click();
    await expect(page.getByRole("button", { name: "ECMWF IFS" })).toHaveAttribute("aria-pressed", "true");
    await expect(page.getByText("3-hour to 144 h, then 6-hour native steps").first()).toBeVisible();
    await expect(page.getByText(/Derived from 2 m dewpoint and temperature/)).toBeVisible();

    // Open accessible native-step table: 7-day ECMWF synthetic fixture has 53 steps.
    await page.getByText("Full native-step table (accessible alternative)").click();
    const rows = page.locator(".data-details table.data-table tbody tr");
    await expect(rows).toHaveCount(53);
    await expect(page.locator(".data-details table.data-table caption")).toContainText("3-hour to 144 h, then 6-hour native steps");

    // Chart variable tab switches and reports selection state.
    const rainTab = page.getByRole("tab", { name: "Rainfall" });
    await rainTab.click();
    await expect(rainTab).toHaveAttribute("aria-selected", "true");
    await expect(page.getByText(/Step 0 h has\s+no interval/)).toBeVisible();
    await expect(page.locator(".feedback--error")).toHaveCount(0);
    expect(errors.filter((e) => !/favicon/.test(e))).toEqual([]);
  });
});

test.describe("maps", () => {
  test("single-model frames, timeline, layers and legend", async ({ page }) => {
    const errors = collectPageErrors(page);
    await page.goto("/maps");
    await waitForPageReady(page, /^Maps$/);

    await expect(page.getByRole("region", { name: /Temperature \(2 m\) map for Nigeria from NOAA GFS/ })).toBeVisible();
    await expect(page.locator(".maplibregl-canvas")).toBeVisible();
    await expect(page.getByLabel(/Legend for Temperature \(2 m\)/)).toBeVisible();
    await expect(page.getByText(/Frame 1 of 57/)).toBeVisible();

    await page.getByRole("button", { name: "Next frame" }).click();
    await expect(page.getByText(/Frame 2 of 57/)).toBeVisible();
    await expect(page.getByText(/Lead 3 h/).first()).toBeVisible();

    // Switch to the wind layer (adds wind arrows checkbox).
    await page.getByRole("group", { name: "Layer" }).getByRole("button", { name: /Wind/ }).click();
    await expect(page.getByRole("checkbox", { name: /Wind flow arrows/ })).toBeVisible();
    await expect(page.getByLabel(/Legend for Wind speed \(10 m\)/)).toBeVisible();

    // Accessible table alternative lists major cities.
    await page.getByText("Values at major cities — accessible table alternative").click();
    await expect(page.locator(".data-details table.data-table tbody tr").first()).toBeVisible();
    await expect(page.locator(".feedback--error")).toHaveCount(0);
    expect(errors.filter((e) => !/favicon/.test(e))).toEqual([]);
  });

  test("compare mode shows both models on common valid times", async ({ page }) => {
    const errors = collectPageErrors(page);
    await page.goto("/maps?model=compare");
    await waitForPageReady(page, /^Maps$/);

    await expect(page.getByRole("group", { name: "Model" }).getByRole("button", { name: "Compare" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    await expect(page.getByRole("region", { name: /comparison map for NOAA GFS/ })).toBeVisible();
    await expect(page.getByRole("region", { name: /comparison map for ECMWF IFS/ })).toBeVisible();
    await expect(page.getByText("About this comparison")).toBeVisible();
    await expect(page.getByText(/Common 3-hourly|Comparison uses valid times common/)).toBeVisible();
    await expect(page.locator(".maplibregl-canvas")).toHaveCount(2);

    // Advance one common valid time.
    const before = await page.locator(".timeline__time").innerText();
    await page.getByRole("button", { name: "Next frame" }).click();
    await expect(page.locator(".timeline__time")).not.toHaveText(before);

    // Rainfall layer in compare mode shows the lead-0 GFS gap note.
    await page.getByRole("group", { name: "Layer" }).getByRole("button", { name: /Rainfall/ }).click();
    await expect(page.getByText(/GFS has no accumulation at lead 0 h/)).toBeVisible();
    await expect(page.locator(".feedback--error")).toHaveCount(0);
    expect(errors.filter((e) => !/favicon/.test(e))).toEqual([]);
  });

  test("reduced motion disables automatic playback", async ({ page }) => {
    await page.emulateMedia({ reducedMotion: "reduce" });
    await page.goto("/maps");
    await waitForPageReady(page, /^Maps$/);
    const play = page.getByRole("button", { name: /Play/ });
    await expect(play).toBeDisabled();
    await expect(page.getByText(/Reduced-motion preference detected/)).toBeVisible();
  });
});

test.describe("models and data transparency", () => {
  test("models and runs page lists both models, comparability and run history", async ({ page }) => {
    const errors = collectPageErrors(page);
    await page.goto("/models");
    await waitForPageReady(page, /Models & runs/);

    await expect(page.getByRole("heading", { name: /NOAA GFS/ })).toBeVisible();
    await expect(page.getByRole("heading", { name: /ECMWF IFS/ })).toBeVisible();
    await expect(page.getByText("Comparable", { exact: true })).toBeVisible();
    await expect(page.getByRole("rowheader", { name: "gfs-20261227T12Z" })).toBeVisible();
    await expect(page.getByRole("rowheader", { name: "gfs-20261220T00Z" })).toBeVisible();
    await expect(page.getByText("FAILED", { exact: true })).toBeVisible();
    expect(errors.filter((e) => !/favicon/.test(e))).toEqual([]);
  });

  test("data page reports licences, missing LGA dataset honestly and units", async ({ page }) => {
    const errors = collectPageErrors(page);
    await page.goto("/data");
    await waitForPageReady(page, /Data & methodology/);

    await expect(page.getByText(/LGA boundaries not available/)).toBeVisible();
    await expect(page.getByText(/HTTP 501/).first()).toBeVisible();
    await expect(page.getByText(/CC BY 4\.0/).first()).toBeVisible();
    await expect(page.getByRole("table", { name: /Canonical parameters served by the API/ })).toBeVisible();
    await expect(page.getByText(/Forecast disclaimer/)).toBeVisible();
    // The page deliberately probes /api/v1/locations/lgas, which returns HTTP 501
    // to document that no LGA boundary dataset is published; the browser logs
    // that expected non-2xx response as a console error.
    expect(
      errors.filter(
        (e) => !/favicon/.test(e) && !/status of 501 \(Not Implemented\)/.test(e),
      ),
    ).toEqual([]);
  });
});

test.describe("accessibility (axe WCAG 2.2 AA rules)", () => {
  for (const spec of PAGES) {
    test(`${spec.name} has no axe violations`, async ({ page }) => {
      await page.goto(spec.path);
      await waitForPageReady(page, spec.heading);
      // Give dynamic map/chart components time to settle.
      await page.waitForTimeout(1200);
      const results = await new AxeBuilder({ page })
        .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
        .analyze();
      const summary = results.violations.map((v) => ({
        id: v.id,
        impact: v.impact,
        help: v.help,
        nodes: v.nodes.slice(0, 5).map((n) => ({ target: n.target, summary: n.failureSummary })),
      }));
      expect(summary, JSON.stringify(summary, null, 2)).toEqual([]);
    });
  }

  test("compare map has no axe violations", async ({ page }) => {
    await page.goto("/maps?model=compare");
    await waitForPageReady(page, /^Maps$/);
    await page.waitForTimeout(1500);
    const results = await new AxeBuilder({ page })
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
      .analyze();
    const summary = results.violations.map((v) => ({
      id: v.id,
      impact: v.impact,
      help: v.help,
      nodes: v.nodes.slice(0, 5).map((n) => ({ target: n.target, summary: n.failureSummary })),
    }));
    expect(summary, JSON.stringify(summary, null, 2)).toEqual([]);
  });
});

test.describe("mobile responsiveness", () => {
  test.use({ viewport: { width: 390, height: 844 } });

  for (const path of ["/", "/forecast", "/maps", "/models", "/data"] as const) {
    test(`${path} fits a 390px viewport without horizontal page overflow`, async ({ page }) => {
      await page.goto(path);
      await expect(page.locator("h1")).toBeVisible();
      await expect(page.locator(".feedback--loading")).toHaveCount(0, { timeout: 20_000 });
      await page.waitForTimeout(600);
      const metrics = await page.evaluate(() => ({
        scrollWidth: document.documentElement.scrollWidth,
        innerWidth: window.innerWidth,
      }));
      expect(metrics.scrollWidth).toBeLessThanOrEqual(metrics.innerWidth + 1);
    });
  }
});
