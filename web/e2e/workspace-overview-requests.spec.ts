import { expect, test } from "@playwright/test";
import { createBusinessReportHttpFixture } from "../__tests__/fixtures/business-report-http-fixture";
import { installReceiptBusiness } from "./support/business-receipt-fixture";

const screens = [
  ["Inicio", "", '[data-testid="home-month-body"][data-state="ready"]'],
  ["Bandeja", "?view=inbox", '[data-testid="reception-row"]'],
  ["Registros", "?view=transactions", "[data-record-id]"],
  ["Actividad", "?view=activity", '[data-surface-block="history"] li:has-text("Persona sintética")'],
] as const;

for (const [screen, query, ready] of screens) {
  test(`${screen} loads without a Business overview request in live mode`, async ({ page }) => {
    let overviews = 0;
    page.on("request", request => {
      if (request.method() === "GET" && new URL(request.url()).pathname.endsWith("/business/overview")) overviews++;
    });
    const reports = createBusinessReportHttpFixture();
    await installReceiptBusiness(page, (parts, route) => {
      if (parts[0] === "activity") return Promise.resolve({
        items: [{ id: "activity-1", occurred_at: "2026-10-20T12:00:00Z", actor: { kind: "member", shown_as: "name", display_name: "Persona sintética" }, action: "approve_expense", area: "records", group: "approvals", object: null }],
        actors: [], areas: ["records"], action_groups: ["approvals"], next_cursor: null,
      });
      if (parts[0] !== "reports" && parts[0] !== "report-views") return undefined;
      const request = route.request();
      return reports.request(request.url(), { method: request.method(), headers: request.headers(), body: request.postData() ?? undefined }).then(async response => {
        await route.fulfill({ status: response.status, headers: Object.fromEntries(response.headers), body: Buffer.from(await response.arrayBuffer()) });
        return null;
      });
    });
    await page.clock.setFixedTime(new Date("2026-10-20T15:00:00Z"));
    await page.goto(`/biz${query}`);
    await expect(page.locator(ready).first()).toBeVisible();
    expect(overviews, `${screen} GET /business/overview count`).toBe(0);
  });
}
