import { expect, test } from "@playwright/test";
import { createBusinessReportHttpFixture } from "../__tests__/fixtures/business-report-http-fixture";
import { searchRow } from "../__tests__/fixtures/grouped-business-search";
import type { BusinessCapture } from "../lib/business-api";
import spanish from "../public/locales/es-419/common.json";
import { installReceiptBusiness } from "./support/business-receipt-fixture";
import { monthCloseWire } from "./support/month-close-wire";

const screens = ["all", "attention", "listos", "eliminados", "transactions", "overview"] as const;
const unavailable = spanish.business.lifecycle.errors.business_unavailable;
const receivedAt = new Date().toISOString();
const deletedNote: BusinessCapture = {
  draft_id: "deleted-note",
  source_id: "deleted-source",
  version: 2,
  revision: 1,
  text: "Nota de prueba archivada",
  received_at: receivedAt,
  review_state: "open",
  bandeja_group: { group: "eliminados", reason: null, label: null, draft_id: "deleted-note", version: 2 },
  deleted: {
    key: "delete-test",
    actor: { actor_id: "owner", display_name: "María", shown_as: "name" },
    at: receivedAt,
    purge_at: new Date(Date.now() + 86_400_000).toISOString(),
    previous_state: { group: "attention", state: "open" },
  },
};

for (const width of [1440, 390]) {
  for (const screen of screens) test(`a refused Business drops its loaded ${screen} data at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
    let revoked = false;
    let refusals = 0;
    const reports = createBusinessReportHttpFixture();
    await installReceiptBusiness(page, (parts, route) => {
      const request = route.request();
      const url = new URL(request.url());
      const path = parts.join("/");
      const deleted = path === "captures" && url.searchParams.get("view") === "eliminados";
      const polled = path === "receipts" && url.searchParams.get("view") === "inbox";
      const target = screen === "eliminados" ? deleted : screen === "overview" ? path === "month-close"
        : screen === "transactions" ? path === "reports/query" : polled;
      if (revoked && target) {
        refusals++;
        return route.fulfill({ status: width === 390 ? 404 : 403, json: { code: width === 390 ? "business_unavailable" : "business_grant_not_live" } }).then(() => null);
      }
      if (parts[0] === "guide-cards" && parts[2] === "dismiss") return Promise.resolve({ dismissed: true });
      if (deleted) return Promise.resolve({ items: [deletedNote] });
      if (path === "month-close") return Promise.resolve({ ...monthCloseWire(url.searchParams.get("month")!), earliest_month: "2020-01" });
      if (parts[0] === "reports" || parts[0] === "report-views") return reports.request(request.url(), { method: request.method(), headers: request.headers(), body: request.postData() ?? undefined }).then(async response => {
        await route.fulfill({ status: response.status, headers: Object.fromEntries(response.headers), body: Buffer.from(await response.arrayBuffer()) });
        return null;
      });
      return undefined;
    });
    const isInbox = screen !== "transactions" && screen !== "overview";
    if (screen === "transactions") await page.clock.setFixedTime(new Date("2026-10-20T15:00:00Z"));
    await page.goto(isInbox ? `/biz?view=inbox&receptionView=${screen}` : `/biz?view=${screen}`);
    const privateRows = screen === "transactions" ? page.locator("[data-record-id]")
      : screen === "overview" ? page.getByTestId("home-month-net")
      : page.getByTestId(screen === "eliminados" ? "deleted-document-row" : "reception-row");
    await expect(privateRows.filter({ visible: true }).first()).toBeVisible();
    const dismissGuide = page.getByRole("button", { name: spanish.business.guide_cards.placeholder.dismiss, exact: true });
    if (await dismissGuide.isVisible()) await dismissGuide.click();
    if (screen === "eliminados") await page.locator("#reception-tab-all").click();
    revoked = true;
    if (screen === "eliminados") await page.locator("#reception-tab-eliminados").click();
    else if (screen === "overview") await page.getByTestId("month-close-month-prev").click();
    else if (screen === "transactions") await page.getByRole("button", { name: spanish.business.transactions.pagination.next, exact: true }).click();
    else await page.evaluate(() => window.dispatchEvent(new Event("focus")));
    await expect.poll(() => refusals).toBeGreaterThan(0);
    await expect(page.getByText(unavailable, { exact: true })).toBeVisible();
    await expect(privateRows).toHaveCount(0);
    await expect(page.getByTestId("home-attention-title")).toHaveCount(0);
    await expect(page.getByRole("button", { name: spanish.common.retry, exact: true })).toHaveCount(0);
  });
}

for (const screen of ["activity", "search", "dossier"] as const) {
  test(`a refusal inside ${screen} retires the workspace and its detail rows`, async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    const privateLabel = "Cuenta de prueba privada";
    let revoked = false;
    let refused = false;
    await installReceiptBusiness(page, (parts, route) => {
      const path = parts.join("/");
      const target = screen === "activity" ? path === "activity"
        : screen === "search" ? path === "search" : parts[0] === "drafts" && parts[2] === "dossier";
      if (revoked && target) {
        refused = true;
        return route.fulfill({ status: 404, json: { code: "business_unavailable" } }).then(() => null);
      }
      if (path === "search") return Promise.resolve({ groups: [{ kind: "accounts", total: 1, rows: [searchRow("accounts", "synthetic-account", { title: privateLabel, currency: "DOP" })] }] });
      if (path === "activity") return Promise.resolve({
        items: Array.from({ length: 25 }, (_, index) => ({
          id: `synthetic-activity-${index}`,
          occurred_at: new Date().toISOString(),
          actor: { kind: "member", shown_as: "name", display_name: privateLabel },
          action: "approve_expense",
          object: { id: "synthetic-receipt", kind: "receipt", label: privateLabel },
        })),
        next_cursor: "next",
      });
      return undefined;
    });
    await page.goto(screen === "activity" ? "/biz?view=activity" : screen === "dossier" ? "/biz?view=inbox&receptionView=listos" : "/biz");
    if (screen === "dossier") {
      const record = page.getByTestId("reception-row").first();
      await expect(record).toBeVisible();
      revoked = true;
      await record.getByRole("button", { name: "Abrir", exact: true }).click();
    } else if (screen === "activity") {
      await expect(page.getByText(privateLabel, { exact: true }).first()).toBeVisible();
      revoked = true;
      await page.locator('[data-surface-block="history"] li').last().scrollIntoViewIfNeeded();
    } else {
      await page.getByTestId("header-search").click();
      const query = page.getByPlaceholder(spanish.business.search.placeholder);
      await query.fill("Cuenta");
      await expect(page.getByText(privateLabel, { exact: true }).first()).toBeVisible();
      revoked = true;
      await query.fill("Cuenta de prueba");
    }
    await expect.poll(() => refused).toBe(true);
    await expect(page.getByText(unavailable, { exact: true })).toBeVisible();
    await expect(page.getByText(privateLabel, { exact: true })).toHaveCount(0);
    await expect(page.getByTestId("reception-row")).toHaveCount(0);
    await expect(page.getByTestId("side-drawer")).toHaveCount(0);
  });
}
