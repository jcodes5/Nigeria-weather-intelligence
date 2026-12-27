import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import path from "node:path";

import { expect, test, type Page } from "@playwright/test";

/**
 * Lab performance probe (not field data).
 *
 * Measures Largest Contentful Paint, Cumulative Layout Shift, TTFB and resource
 * transfer size for each page against the local production build and the
 * deterministic fixture API. Thresholds are deliberately loose guardrails to
 * catch gross regressions on a local/CI machine; they are not budgets for real
 * users on mobile networks.
 */

const PAGES = [
  { path: "/", heading: /Nigeria's weather, straight from the models/ },
  { path: "/forecast", heading: /Lagos/ },
  { path: "/maps", heading: /^Maps$/ },
  { path: "/models", heading: /Models & runs/ },
  { path: "/data", heading: /Data & methodology/ },
] as const;

interface VitalsRecord {
  path: string;
  lcp_ms: number;
  cls: number;
  ttfb_ms: number;
  dom_content_loaded_ms: number;
  load_ms: number;
  resource_count: number;
  transfer_bytes: number;
  js_transfer_bytes: number;
}

function persist(record: VitalsRecord) {
  const outDir = path.resolve(process.cwd(), "test-results");
  const outPath = path.join(outDir, "vitals.json");
  mkdirSync(outDir, { recursive: true });
  let existing: VitalsRecord[] = [];
  try {
    existing = JSON.parse(readFileSync(outPath, "utf8")) as VitalsRecord[];
  } catch {
    existing = [];
  }
  const order = PAGES.map((p) => p.path);
  const merged = [...existing.filter((r) => r.path !== record.path), record].sort(
    (a, b) => order.indexOf(a.path as (typeof order)[number]) - order.indexOf(b.path as (typeof order)[number]),
  );
  writeFileSync(outPath, JSON.stringify(merged, null, 2));
}

async function installObservers(page: Page) {
  await page.addInitScript(() => {
    const store = { lcp: 0, cls: 0 };
    (window as unknown as { __nwiVitals?: typeof store }).__nwiVitals = store;
    try {
      new PerformanceObserver((list) => {
        for (const entry of list.getEntries()) {
          store.lcp = Math.max(store.lcp, entry.startTime);
        }
      }).observe({ type: "largest-contentful-paint", buffered: true });
    } catch {
      // Unsupported entry type: LCP remains 0 and is reported as missing.
    }
    try {
      new PerformanceObserver((list) => {
        for (const entry of list.getEntries()) {
          const shift = entry as PerformanceEntry & { value?: number; hadRecentInput?: boolean };
          if (!shift.hadRecentInput && typeof shift.value === "number") {
            store.cls += shift.value;
          }
        }
      }).observe({ type: "layout-shift", buffered: true });
    } catch {
      // Unsupported entry type: CLS remains 0.
    }
  });
}

async function readVitals(page: Page, pathName: string): Promise<VitalsRecord> {
  return page.evaluate((route) => {
    const store =
      (window as unknown as { __nwiVitals?: { lcp: number; cls: number } }).__nwiVitals ?? {
        lcp: 0,
        cls: 0,
      };
    const nav = performance.getEntriesByType("navigation")[0] as PerformanceNavigationTiming | undefined;
    const resources = performance.getEntriesByType("resource") as PerformanceResourceTiming[];
    const sum = (items: PerformanceResourceTiming[]) =>
      items.reduce((total, item) => total + (item.transferSize || 0), 0);
    const js = resources.filter((item) => /\.js(\?|$)/.test(item.name) || item.initiatorType === "script");
    return {
      path: route,
      lcp_ms: Math.round(store.lcp),
      cls: Number(store.cls.toFixed(4)),
      ttfb_ms: Math.round(nav?.responseStart ?? 0),
      dom_content_loaded_ms: Math.round(nav?.domContentLoadedEventEnd ?? 0),
      load_ms: Math.round(nav?.loadEventEnd ?? 0),
      resource_count: resources.length,
      transfer_bytes: sum(resources),
      js_transfer_bytes: sum(js),
    };
  }, pathName);
}

test.describe("lab web vitals", () => {
  for (const spec of PAGES) {
    test(`${spec.path} reports LCP, CLS and transfer size`, async ({ page }, testInfo) => {
      await installObservers(page);
      await page.goto(spec.path, { waitUntil: "load" });
      await expect(page.getByRole("heading", { level: 1, name: spec.heading })).toBeVisible();
      await expect(page.locator(".feedback--loading")).toHaveCount(0, { timeout: 20_000 });
      // Allow charts/maps and late API data to settle so LCP/CLS are captured.
      await page.waitForTimeout(1500);

      const record = await readVitals(page, spec.path);
      persist(record);
      await testInfo.attach("vitals", {
        body: JSON.stringify(record, null, 2),
        contentType: "application/json",
      });

      expect(record.lcp_ms, JSON.stringify(record)).toBeGreaterThan(0);
      expect(record.lcp_ms, JSON.stringify(record)).toBeLessThan(6000);
      expect(record.cls, JSON.stringify(record)).toBeLessThan(0.25);
    });
  }

});
