import { expect, test, type Page } from "@playwright/test";
import { dossierFixtureIds } from "../components/business-app/dossier-fixtures";
import { installReceiptBusiness, openReceipt } from "./support/business-receipt-fixture";
import { expectTopLayer } from "./support/top-layer";

const facts = (page: Page, key: string) => page.locator(`[data-fact="${key}"]`);
async function evidence(page: Page, state: string) {
  const pass = process.env.UI_INTERACTION_EVIDENCE;
  if (pass !== "before" && pass !== "after") return;
  await page.screenshot({ path: `../temp/calendar-fix/${pass}-${state}-${test.info().project.name}.png` });
}

const month = (page: Page) => page.getByTestId("date-picker-month");
const calendar = (page: Page) => page.getByTestId("date-picker-dialog").or(page.getByRole("dialog").filter({ has: month(page) })).last();

async function open(page: Page, draft: string, { sale = false, problems = false } = {}) {
  let changed = false;
  await installReceiptBusiness(page, (parts, route, source) => {
    if (parts.join("/") === "fiscal-profile/fields") return source.dgiiFields();
    if ((!sale && !problems) || parts.join("/") !== `drafts/${draft}/dossier` || route.request().method() !== "GET") return;
    return (async () => {
      const dossier = await source.dossier(draft);
      if (problems) return {
        ...dossier,
        bandeja_group: { group: "attention", reason: "missing_date", label: "needs_attention" },
        listo_gaps: ["missing_date", "missing_ncf"],
        blockers: [],
        confirmable: ["missing_ncf"],
      };
      if (!changed && dossier.document_type !== "venta") {
        changed = true;
        await source.setDocumentType(draft, dossier.version, "venta");
      }
      return source.dossier(draft);
    })();
  }, test.info().project.name === "dark" ? "dark" : "light");
  await page.goto(`/biz?draft=${draft}`);
  await expect(page.getByTestId("receipt-review-fields")).toBeVisible();
}

const calendarCases = [
  { name: "a date problem opens a calendar above the flashed row", owner: "web/components/business-app/foundation/DatePicker.tsx", markers: 2, async run(page: Page) {
    await open(page, dossierFixtureIds.fiscalBlocked);
    const chooser = page.getByTestId("dossier-problems");
    if (await chooser.isVisible()) {
      await chooser.click();
      await page.locator('[data-reason="missing_date"]').click();
    } else {
      await page.getByTestId("dossier-reason").click();
    }
    const row = facts(page, "occurred_on");
    await expect(row).toHaveAttribute("data-flash", /a|b/);
    await row.locator("[data-row-value]").click();
    await row.getByRole("button", { name: "Abrir calendario" }).click();
    await evidence(page, "flashed-date");
    await expectTopLayer(calendar(page));
    await month(page).locator("button[data-day]").nth(12).click();
    await expect(row.locator("input")).not.toHaveValue("");
    await expect(row).not.toHaveAttribute("data-flash", /a|b/, { timeout: 3500 });
  } },
  { name: "the last withholding date can open its entire calendar", owner: "web/components/business-app/foundation/DatePicker.tsx", async run(page: Page) {
    await open(page, dossierFixtureIds.fiscal, { sale: true });
    await page.getByRole("tab", { name: "Datos fiscales" }).click();
    const editor = page.getByTestId("fiscal-declaration");
    await editor.getByRole("button", { name: "Agregar retención" }).click();
    const row = facts(page, "withheld_on");
    await row.locator("[data-row-value]").click();
    await row.evaluate((element) => element.scrollIntoView({ block: "end" }));
    await row.getByRole("button", { name: "Abrir calendario" }).click();
    await evidence(page, "withholding-date");
    await expectTopLayer(calendar(page));
    await month(page).locator("button[data-day]").nth(12).click();
    await expect(row.locator("input")).not.toHaveValue("");
  } },
];
for (const entry of calendarCases) test(entry.name, ({ page }) => entry.run(page));

const dossierLayers = [
  { name: "Dossier More", owner: "web/components/business-app/ReceiptReviewFooter.tsx", markers: 2, trigger: (page: Page) => page.getByTestId("receipt-more").getByRole("button", { name: "Más", exact: true }), layer: (page: Page) => page.getByRole("menu", { name: "Más" }) },
  { name: "Dossier expense type", owner: "web/components/business-app/dossier/DossierParts.tsx", markers: 2, trigger: (page: Page) => facts(page, "category").getByRole("button", { expanded: false }), layer: (page: Page) => facts(page, "category").getByRole("listbox") },
  { name: "Dossier payment", owner: "web/components/business-app/dossier/DossierParts.tsx", trigger: (page: Page) => facts(page, "payment_method").getByRole("button", { expanded: false }), layer: (page: Page) => facts(page, "payment_method").getByRole("listbox") },
  { name: "Dossier currency", owners: ["web/components/business-app/ReceiptAmounts.tsx", "web/components/business-app/dossier/DossierParts.tsx"], trigger: (page: Page) => page.getByTestId("montos-currency"), layer: (page: Page) => page.getByTestId("montos-currency").locator("..").getByRole("listbox") },
];

for (const entry of dossierLayers) {
  test(entry.name, async ({ page }) => {
    await open(page, dossierFixtureIds.fiscal);
    await entry.trigger(page).click();
    await expectTopLayer(entry.layer(page));
    await page.keyboard.press("Escape");
    await expect(entry.layer(page)).toBeHidden();
  });
}

const headerCases = [
  { name: "Dossier review issues", owner: "web/components/business-app/dossier/DossierHeader.tsx", markers: 4, layer: "dossier-problem-list", setup: async (page: Page) => {
    await open(page, dossierFixtureIds.ready, { problems: true });
    await page.getByTestId("dossier-problems").click({ timeout: 5500 });
  } },
  { name: "Dossier jump list", owner: "web/components/business-app/dossier/DossierHeader.tsx", layer: "dossier-jump-card", setup: async (page: Page) => {
    await installReceiptBusiness(page, undefined, test.info().project.name === "dark" ? "dark" : "light");
    await openReceipt(page, /Imprenta Caribe/);
    await page.getByTestId("dossier-jump").click({ timeout: 5500 });
  } },
];
for (const entry of headerCases) {
  test(entry.name, async ({ page }) => {
    await entry.setup(page);
    await expectTopLayer(page.getByTestId(entry.layer));
  });
}
