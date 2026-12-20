import { expect, test, type Page } from "@playwright/test";
import { createBusinessReportHttpFixture, fixtureId } from "../__tests__/fixtures/business-report-http-fixture";
import { defaultReportRequest, reportLocation } from "../lib/business-reporting-wire";
import { dossierFixtureIds } from "../components/business-app/dossier-fixtures";
import { atMidMonth, installReceiptBusiness } from "./support/business-receipt-fixture";

const stale = "draft:stale-list-anchor";
const ready = dossierFixtureIds.ready;
const anchor = `draft:${ready}`;
const toast = (page: Page) => page.getByTestId("toast");

async function setup(page: Page, removed = false, rowId?: string) {
  const reports = createBusinessReportHttpFixture();
  const selected = reports.records.find(row => rowId ? row.row_id === rowId : row.family === "purchase" && row.report_date === "2026-10-20")!;
  selected.draft_id = ready;
  selected.row_id = `draft:${ready}`;
  selected.note = "Verificar la orden de compra.";
  reports.controls.presentation = { ...reports.controls.presentation, hidden: reports.controls.presentation.hidden.filter(column => column !== "note") };
  await atMidMonth(page);
  const source = await installReceiptBusiness(page, (parts, route, fixture) => {
    if (removed && parts.join("/") === `drafts/${ready}/dossier`) {
      return route.fulfill({ status: 404, json: { code: "draft_not_found" } }).then(() => null);
    }
    if (parts[0] === "drafts" && parts[1] === ready) {
      if (parts[2] === "dossier") return fixture.dossier(ready).then(dossier => ({ ...dossier, space_id: "fixture-space", current_note: selected.note, note_edit_available: true }));
      if (parts[2] === "current-note") {
        const { note } = route.request().postDataJSON();
        selected.note = note;
        return fixture.dossier(ready).then(dossier => {
          const version = dossier.version + 1;
          return { result: { draft_id: ready, version, note }, dossier: { ...dossier, space_id: "fixture-space", version, current_note: note, note_edit_available: true } };
        });
      }
    }
    if (parts[0] !== "reports" && parts[0] !== "report-views") return undefined;
    const request = route.request();
    return reports.request(request.url(), { method: request.method(), headers: request.headers(), body: request.postData() ?? undefined })
      .then(async response => route.fulfill({ status: response.status, headers: Object.fromEntries(response.headers), body: Buffer.from(await response.arrayBuffer()) }))
      .then(() => null);
  });
  await source.approveDraft(ready, 2, "records-list", "record_expense");
}

test.use({ viewport: { width: 1440, height: 1000 } });

for (const step of ["page", "filter", "sort"] as const) {
  test(`changing the Registros ${step} does not infer that the record is gone`, async ({ page }) => {
    await setup(page);
    await page.goto("/biz?view=transactions");
    await page.locator(`[data-record-key="draft:${ready}"]`).click();
    const drawer = page.getByTestId("side-drawer");
    await expect(drawer).toBeVisible();
    if (process.env.RECORDS_LIST_EVIDENCE && step === "page") {
      await expect(drawer.getByRole("button", { name: "Más", exact: true })).toBeVisible();
      await page.screenshot({ path: `${process.env.RECORDS_LIST_EVIDENCE}/open-record.png`, animations: "disabled" });
    }
    await drawer.getByRole("button", { name: "Cerrar", exact: true }).click();
    await expect(drawer).toHaveCount(0);
    if (step === "page") {
      await page.getByRole("button", { name: "Página siguiente", exact: true }).click();
      await expect(page.getByTestId("records-pagination")).toHaveAttribute("data-page", "2");
    } else if (step === "filter") {
      await page.getByRole("button", { name: "Filtros", exact: true }).click();
      const filter = page.getByRole("dialog", { name: "Filtros", exact: true });
      await filter.getByRole("tab", { name: "Adjunto", exact: true }).click();
      await filter.getByRole("radio", { name: "Sin documento", exact: true }).check();
      await filter.getByRole("button", { name: "Aplicar", exact: true }).click();
      await expect(page.getByTestId("records-preview-filter-chips")).toContainText("Sin documento");
    } else {
      const date = page.getByRole("columnheader", { name: "Fecha", exact: true });
      await date.getByRole("button").click();
      await expect(date).toHaveAttribute("aria-sort", "ascending");
    }
    await expect(page).not.toHaveURL(/report_row=/);
    await expect(toast(page)).toHaveCount(0);
    if (process.env.RECORDS_LIST_EVIDENCE) {
      await page.screenshot({ path: `${process.env.RECORDS_LIST_EVIDENCE}/after-${step}.png` });
    }
  });
}

// A DOP purchase in the second page of the report fixture.
const pageTwoRow = `draft:${fixtureId(55)}`;

test("Back restores the page-two anchor and Forward returns to page one without it", async ({ page }) => {
  await setup(page, false, pageTwoRow);
  await page.goto("/biz?view=transactions");
  const pagination = page.getByTestId("records-pagination");
  await page.getByRole("button", { name: "Página siguiente", exact: true }).click();
  await expect(pagination).toHaveAttribute("data-page", "2");
  const row = page.locator(`[data-record-key="${anchor}"]`);
  await row.click();
  const drawer = page.getByTestId("side-drawer");
  await drawer.getByRole("button", { name: "Cerrar", exact: true }).click();
  await expect(drawer).toHaveCount(0);
  await expect(row).toBeFocused();
  await page.getByRole("button", { name: "Página anterior", exact: true }).click();
  await expect(pagination).toHaveAttribute("data-page", "1");
  await expect(page).not.toHaveURL(/report_row=/);

  await page.goBack();
  await expect(pagination).toHaveAttribute("data-page", "2");
  await expect(page).toHaveURL(/report_row=/);
  await expect(row).toBeFocused();
  await expect(toast(page)).toHaveCount(0);

  await page.goForward();
  await expect(pagination).toHaveAttribute("data-page", "1");
  await expect(page).not.toHaveURL(/report_row=/);
  await expect(toast(page)).toHaveCount(0);
});

test("a legacy Registros link keeps its page and anchor through the first load", async ({ page }) => {
  await setup(page, false, pageTwoRow);
  const request = { ...defaultReportRequest(), page: 2 };
  await page.goto(`/biz?view=transactions&${reportLocation(request, anchor)}`);
  await expect(page.getByTestId("records-pagination")).toHaveAttribute("data-page", "2");
  await expect(page).toHaveURL(/report_row=/);
  await expect(page.locator(`[data-record-key="${anchor}"]`)).toBeFocused();
  await expect(toast(page)).toHaveCount(0);
});

test("editing the open record out of a filtered list keeps the dossier open", async ({ page }) => {
  await setup(page);
  const initial = defaultReportRequest();
  const request = { ...initial, filters: { ...initial.filters, q: "orden de compra" } };
  await page.goto(`/biz?view=transactions&report=${encodeURIComponent(JSON.stringify(request))}`);
  const row = page.locator(`[data-record-key="draft:${ready}"]`);
  await row.locator("button[data-record-note]").click();
  const drawer = page.getByTestId("side-drawer");
  const note = drawer.getByRole("textbox", { name: "Nota", exact: true });
  await note.fill("Revisión terminada.");
  await drawer.getByRole("button", { name: "Guardar", exact: true }).click();
  await expect(drawer.getByTestId("dossier-note")).toContainText("Revisión terminada.");
  await expect(row).toHaveCount(0);
  await expect(drawer).toBeVisible();
  await expect(toast(page)).toHaveCount(0);
});

test("a stale focus anchor on arrival does not announce a deletion", async ({ page }) => {
  await setup(page);
  await page.goto(`/biz?view=transactions&report_row=${encodeURIComponent(stale)}`);
  await expect(page.getByTestId("records-pagination")).toBeVisible();
  await expect(toast(page)).toHaveCount(0);
});

test("a direct dossier 404 still announces a gone document", async ({ page }) => {
  await setup(page, true);
  await page.goto(`/biz?draft=${ready}`);
  await expect(toast(page)).toContainText("Ese documento ya no está.");
});
