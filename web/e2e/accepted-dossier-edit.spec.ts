import { expect, test } from "@playwright/test";
import { createBusinessReportHttpFixture } from "../__tests__/fixtures/business-report-http-fixture";
import { dossierFixtureIds } from "../components/business-app/dossier-fixtures";
import { installReceiptBusiness, reviewAction } from "./support/business-receipt-fixture";

test("an accepted record opened from Bandeja saves a correction and shows the dated approval and revision in Historial", async ({ page }, testInfo) => {
  const id = dossierFixtureIds.recordedThenMarked;
  const source = await installReceiptBusiness(page, ([resource, draft, action], route, data) => {
    if (resource === "receipts" && draft === "rcpt-confirmed" && !action) {
      return data.receipt(draft).then(receipt => ({ ...receipt, draft_id: id }));
    }
    if (resource !== "drafts" || draft !== id || action !== "review") return;
    const request = route.request();
    expect(request.method()).toBe("PATCH");
    const { version, facts } = request.postDataJSON();
    return data.reviewDraft(id, version, facts, request.headers()["idempotency-key"]);
  });
  const original = await source.dossier(id);
  const approval = original.approval_result;
  if (approval?.status !== "recorded") throw new Error("Expected an accepted fixture with a recorded approval");
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/biz?view=inbox");
  await page.getByRole("tab", { name: /^Todos/ }).click();
  await reviewAction(page, /Nube Hosting/).click();

  const drawer = page.getByTestId("side-drawer");
  const row = drawer.locator('[data-fact="counterparty"]');
  await row.getByRole("button", { name: /^Editar/ }).click();
  await expect(row.getByRole("button", { name: /^Cancelar/ })).toBeVisible();
  await expect(drawer.getByRole("button", { name: /^Aceptar\b|^Reabrir$/ })).toHaveCount(0);
  await expect(drawer.getByText("Aceptado", { exact: true }).filter({ visible: true })).toHaveCount(0);
  await row.getByRole("textbox").fill("Ferretería Central de Prueba");
  await page.screenshot({ path: testInfo.outputPath("accepted-edit.png"), animations: "disabled" });
  await row.getByRole("button", { name: /^Guardar/ }).click();
  await expect(row).toContainText("Ferretería Central de Prueba");

  await drawer.getByRole("tab", { name: "Historial" }).click();
  const history = drawer.getByTestId("receipt-history");
  const diff = history.getByTestId("history-diff").filter({ hasText: "Ferretería Central de Prueba" });
  await expect(diff.locator("del")).toHaveText(original.facts.counterparty.value!);
  await expect(diff.locator("ins")).toHaveText("Ferretería Central de Prueba");
  const accepted = history.getByRole("listitem").filter({ hasText: "Aceptado" });
  await expect(accepted.locator("time")).toHaveAttribute("datetime", approval.approved_at);
  await page.screenshot({ path: testInfo.outputPath("accepted-history.png"), animations: "disabled" });
});

test("a correction saved on an accepted record opened from Registros shows in its Registros row", async ({ page }) => {
  const id = dossierFixtureIds.recordedThenMarked;
  const receiptId = "rcpt-confirmed";
  const corrected = "Ferretería Central de Prueba";
  const reports = createBusinessReportHttpFixture();
  const [record] = reports.records.splice(4, 1);
  const draftId = record.draft_id;
  if (!draftId) throw new Error("The report fixture must name a draft.");
  record.gross_amount = record.recorded_amount = "123.45";
  // With an RNC the row names its counterparty beside it, so a saved name is on the row.
  record.counterparty_key = record.counterparty_id = "101123456";
  record.attachment_sources = [{ source_id: draftId, receipt_id: receiptId, filename: "factura.pdf", media_type: "application/pdf", source_available: true, download_available: true }];
  reports.records.splice(0, reports.records.length, record, reports.records[5]);
  const source = await installReceiptBusiness(page, (parts, route, data) => {
    const request = route.request();
    if (parts[0] === "reports" || parts[0] === "report-views") {
      return reports.request(request.url(), { method: request.method(), headers: request.headers(), body: request.postData() ?? undefined }).then(async (response) => {
        await route.fulfill({ status: response.status, headers: Object.fromEntries(response.headers), body: Buffer.from(await response.arrayBuffer()) });
        return null;
      });
    }
    if (parts[0] === "receipts" && parts[1] === receiptId && parts.length === 2) return data.receipt(receiptId).then((receipt) => ({ ...receipt, draft_id: draftId }));
    if (parts[0] !== "drafts" || ![draftId, receiptId].includes(parts[1])) return undefined;
    if (parts[2] === "dossier") return data.dossier(id).then((dossier) => ({ ...dossier, draft_id: parts[1] }));
    if (parts[2] !== "review") return undefined;
    expect(request.method()).toBe("PATCH");
    const { version, facts } = request.postDataJSON();
    return data.reviewDraft(id, version, facts, request.headers()["idempotency-key"]).then((dossier) => {
      record.counterparty = dossier.facts.counterparty.value;
      return { ...dossier, draft_id: parts[1] };
    });
  });
  record.counterparty = (await source.dossier(id)).facts.counterparty.value;
  await page.clock.setFixedTime(new Date("2026-10-20T15:00:00Z"));
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/biz?view=transactions");

  const registros = page.getByRole("grid", { name: "Registros" });
  const recordRow = registros.getByRole("row").filter({ has: page.getByRole("gridcell", { name: "123.45", exact: true }) });
  await expect(recordRow).not.toContainText(corrected);
  await recordRow.click();
  const drawer = page.getByTestId("side-drawer");
  const row = drawer.locator('[data-fact="counterparty"]');
  await row.getByRole("button", { name: /^Editar/ }).click();
  await row.getByRole("textbox").fill(corrected);
  await row.getByRole("button", { name: /^Guardar/ }).click();
  await expect(row).toContainText(corrected);
  await expect(recordRow).toContainText(corrected);
});

test("a record accepted from Registros shows the server's answer in its Registros row", async ({ page }) => {
  const id = dossierFixtureIds.ready;
  const reports = createBusinessReportHttpFixture();
  const [record] = reports.records.splice(4, 1);
  const draftId = record.draft_id;
  if (!draftId) throw new Error("The report fixture must name a draft.");
  record.gross_amount = record.recorded_amount = "123.45";
  record.ready = false;
  record.missing = ["expense_type_missing"];
  reports.records.splice(0, reports.records.length, record, reports.records[5]);
  await installReceiptBusiness(page, (parts, route, data) => {
    const request = route.request();
    if (parts[0] === "reports" || parts[0] === "report-views") {
      return reports.request(request.url(), { method: request.method(), headers: request.headers(), body: request.postData() ?? undefined }).then(async (response) => {
        await route.fulfill({ status: response.status, headers: Object.fromEntries(response.headers), body: Buffer.from(await response.arrayBuffer()) });
        return null;
      });
    }
    if (parts[0] !== "drafts" || parts[1] !== draftId) return undefined;
    if (parts[2] === "dossier") return data.dossier(id).then((dossier) => ({ ...dossier, draft_id: draftId }));
    if (parts[2] !== "approve") return undefined;
    const { version, action } = request.postDataJSON();
    return data.approveDraft(id, version, request.headers()["idempotency-key"], action).then((dossier) => {
      record.ready = true;
      record.missing = [];
      return { ...dossier, draft_id: draftId };
    });
  });
  await page.clock.setFixedTime(new Date("2026-10-20T15:00:00Z"));
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/biz?view=transactions");

  const registros = page.getByRole("grid", { name: "Registros" });
  const recordRow = registros.getByRole("row").filter({ has: page.getByRole("gridcell", { name: "123.45", exact: true }) });
  const missing = recordRow.locator("[data-record-status=missing]");
  await expect(missing).toBeVisible();
  await recordRow.click();
  await page.locator("button[data-review-primary]").click();
  await expect(missing).toHaveCount(0);
});
