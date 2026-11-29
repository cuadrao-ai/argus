import { expect, test, type Page, type Route } from "@playwright/test";
import { createBusinessReportHttpFixture } from "../__tests__/fixtures/business-report-http-fixture";
import type { createFixtureBusinessDataSource } from "../components/business-app/fixture-data";
import type { BusinessApprovalOptions } from "../lib/business-api";
import { bandejaRows, installReceiptBusiness, reviewAction } from "./support/business-receipt-fixture";

const FILE = "Colmado Viaje.jpg";

type Source = ReturnType<typeof createFixtureBusinessDataSource>;
type Reports = ReturnType<typeof createBusinessReportHttpFixture>;
type Landed = { draftId: string; merchant: string };

function saveUpload(request: Route["request"], source: Source) {
  const filename = decodeURIComponent(request.headers()["x-document-filename"] ?? "");
  const picked = request.headers()["x-document-type"];
  const documentType = picked === "recibo" || picked === "venta" ? picked : undefined;
  const file = new File([new Uint8Array(request.postDataBuffer() ?? Buffer.alloc(0))], filename, {
    type: request.headers()["content-type"] ?? "image/jpeg",
  });
  return source.uploadReceipt(
    file,
    request.headers()["x-extraction-consent"] === "true",
    request.headers()["idempotency-key"],
    documentType,
  ).then((saved) => source.saveReview(saved.id, saved.version, {
    merchant: filename,
    occurred_on: "2026-11-20",
    amount: "1250.00",
    currency: "DOP",
    account_id: "acct-ops",
    category_id: null,
  }));
}

function recordApproval(request: Route["request"], draftId: string, source: Source, reports: Reports, landed: Landed | null) {
  const body = request.postDataJSON() as {
    version: number;
    action: "record_expense";
    accept_gaps?: BusinessApprovalOptions["acceptGaps"];
    suggestions?: BusinessApprovalOptions["suggestions"];
  };
  return source.approveDraft(draftId, body.version, request.headers()["idempotency-key"], body.action, {
    acceptGaps: body.accept_gaps,
    suggestions: body.suggestions,
  }).then((dossier) => {
    if (landed && draftId === landed.draftId) {
      const sample = reports.records.find((row) => row.family === "purchase" && row.currency === "DOP");
      if (!sample) throw new Error("report fixture has no purchase row");
      reports.records.unshift({
        ...sample,
        row_id: `draft:${landed.draftId}`,
        draft_id: landed.draftId,
        title: landed.merchant,
        counterparty: landed.merchant,
        report_date: "2026-11-20",
        gross_amount: "1250.00",
        recorded_amount: "1250.00",
        recorded_currency: "DOP",
      });
    }
    return dossier;
  });
}

async function installJourney(page: Page) {
  const reports = createBusinessReportHttpFixture();
  let landed: Landed | null = null;
  await installReceiptBusiness(page, (parts, route, source) => {
    const request = route.request();
    if (parts[0] === "receipts" && parts.length === 1 && request.method() === "POST") {
      return saveUpload(request, source).then((reviewed) => {
        if (!reviewed.draft_id) throw new Error("uploaded receipt has no draft");
        landed = { draftId: reviewed.draft_id, merchant: reviewed.title ?? FILE };
        return route.fulfill({ status: 201, json: reviewed }).then(() => null);
      });
    }
    if (parts[0] === "receipts" && parts[2] === "read") {
      const body = request.postDataJSON() as { completion_cursor: string };
      return source.markReceiptRead!(parts[1], body.completion_cursor);
    }
    if (parts[0] === "drafts" && parts[2] === "approve") {
      return recordApproval(request, parts[1], source, reports, landed);
    }
    if (parts[0] === "reports" || parts[0] === "report-views") {
      return reports.request(request.url(), {
        method: request.method(),
        headers: request.headers(),
        body: request.postData() ?? undefined,
      }).then(async (response) => {
        await route.fulfill({
          status: response.status,
          headers: Object.fromEntries(response.headers),
          body: Buffer.from(await response.arrayBuffer()),
        });
        return null;
      });
    }
    return undefined;
  });
}

test("a signed-in owner uploads a receipt, accepts it, and finds it in Registros", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await installJourney(page);
  await page.goto("/biz?view=inbox");
  await expect(page.getByTestId("workspace-panel-region")).toBeVisible();

  await page.getByTestId("business-primary-upload").click();
  const dialog = page.getByRole("dialog", { name: "Agregar documentos", exact: true });
  await dialog.locator('input[type="file"]').first().setInputFiles({
    name: FILE,
    mimeType: "image/jpeg",
    buffer: Buffer.from("synthetic fixture"),
  });
  await expect(dialog.getByRole("button", { name: "Revisar 1 documento", exact: true })).toBeEnabled({ timeout: 15_000 });
  await dialog.getByRole("button", { name: "Cerrar", exact: true }).click();

  const row = bandejaRows(page).getByTestId("reception-row").filter({ hasText: FILE });
  await expect(row).toBeVisible();
  await reviewAction(page, /Colmado Viaje/).click();
  await expect(page.getByTestId("business-record-review")).toBeVisible();
  await expect(page.locator("#receipt-review-title")).toHaveText(FILE);

  await page.getByTestId("receipt-review-footer").getByRole("button", { name: /^Aceptar(?: (?:Ctrl ↵|⌘↵))?$/ }).click();
  await expect(page.getByText("Pasó a Registros", { exact: true })).toHaveCount(1);
  await page.getByTestId("business-sidebar-nav").getByRole("button", { name: "Registros", exact: true }).click();
  await expect(page).toHaveURL(/view=transactions/);
  const recorded = page.getByRole("grid", { name: "Registros" }).getByRole("row").filter({ hasText: "1,250.00" });
  await expect(recorded).toContainText("20 Nov 2026");
  await recorded.click();
  await expect(page.locator("#receipt-review-title")).toHaveText(FILE);
});
