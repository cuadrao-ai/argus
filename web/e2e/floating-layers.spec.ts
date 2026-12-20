import { expect, test, type Page } from "@playwright/test";
import { dossierFixtureIds } from "../components/business-app/dossier-fixtures";
import { installReceiptBusiness, openReceipt } from "./support/business-receipt-fixture";
import { expectTopLayer } from "./support/top-layer";

const facts = (page: Page, key: string) => page.locator(`[data-fact="${key}"]`);
const observerErrors: string[] = [];
test.beforeEach(({ page }) => {
  observerErrors.length = 0;
  page.on("console", message => { if (/ResizeObserver loop/i.test(message.text())) observerErrors.push(message.text()); });
  page.on("pageerror", error => { if (/ResizeObserver loop/i.test(error.message)) observerErrors.push(error.message); });
  return page.addInitScript(() => window.addEventListener("error", event => {
    if (/ResizeObserver loop/i.test(event.message)) console.error(event.message);
  }));
});
test.afterEach(() => expect(observerErrors).toEqual([]));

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
    if (parts.join("/") === "workspace") return source.workspace().then(workspace => ({ ...workspace, typed_notes_available: true }));
    if (parts.join("/") === "fiscal-profile/fields") return source.dgiiFields();
    if (parts.join("/") === `drafts/${draft}/review` && route.request().method() === "PATCH") {
      const { version, document_type } = route.request().postDataJSON();
      return source.setDocumentType(draft, version, document_type);
    }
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
    const layer = page.getByTestId(entry.layer);
    await expectTopLayer(layer);
    await page.keyboard.press("Escape");
    await expect(layer).toBeHidden();
    await expect(page.getByTestId(entry.layer === "dossier-jump-card" ? "dossier-jump" : "dossier-problems")).toBeFocused();
  });
}

test("Más closes before Venta confirmation takes the pointer", async ({ page }) => {
  await open(page, dossierFixtureIds.fiscalDeclared);
  await page.getByTestId("receipt-more").getByRole("button", { name: "Más", exact: true }).click();
  await page.getByTestId("receipt-mark-sale").click();
  const dialog = page.getByRole("alertdialog");
  await expect(dialog).toBeVisible();
  await expect(page.getByRole("menu", { name: "Más" })).toBeHidden();
  await expectTopLayer(dialog.getByRole("button", { name: "Guardar" }));
  await expectTopLayer(dialog.getByRole("button", { name: "Cancelar" }));
  if (process.env.UI_INTERACTION_EVIDENCE === "after" && ["drawer", "phone"].includes(test.info().project.name)) {
    await page.screenshot({ path: `../temp/calendar-fix/round-2/mas-venta-confirm-${test.info().project.name}.png` });
  }
});

test("reduced motion keeps the date wash during the flash", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await open(page, dossierFixtureIds.fiscalBlocked);
  const chooser = page.getByTestId("dossier-problems");
  if (await chooser.isVisible()) {
    await chooser.click();
    await page.locator('[data-reason="missing_date"]').click();
  } else await page.getByTestId("dossier-reason").click();
  const row = facts(page, "occurred_on");
  await expect(row).toHaveAttribute("data-flash", /a|b/);
  await expect.poll(() => row.evaluate(node => getComputedStyle(node, "::before").left)).toBe("-6px");
  if (process.env.UI_INTERACTION_EVIDENCE === "after" && test.info().project.name === "drawer") {
    await page.screenshot({ path: "../temp/calendar-fix/round-2/head-dossier-reduced.png" });
  }
  await expect(row).not.toHaveAttribute("data-flash", /a|b/, { timeout: 4000 });
});

test("Más closes before the note editor takes the pointer", async ({ page }) => {
  await open(page, dossierFixtureIds.fiscal);
  await page.getByTestId("receipt-more").getByRole("button", { name: "Más", exact: true }).click();
  await page.getByRole("menuitem", { name: "Agregar nota", exact: true }).click();
  const note = page.getByRole("textbox", { name: "Nota original", exact: true });
  await expect(page.getByRole("menu", { name: "Más" })).toBeHidden();
  await note.scrollIntoViewIfNeeded();
  await expectTopLayer(note);
  await note.click();
  await expect(note).toBeFocused();
});

async function scrollAnchorOut(page: Page, anchor: string) {
  await facts(page, anchor).evaluate(node => {
    const spacer = document.createElement("div");
    spacer.style.cssText = "height: 100vh; flex: none;";
    node.closest('[role="tabpanel"]')!.append(spacer);
    let panel = node.parentElement!;
    while (panel.parentElement && (!["auto", "scroll"].includes(getComputedStyle(panel).overflowY) || panel.scrollHeight <= panel.clientHeight)) {
      panel = panel.parentElement;
    }
    panel.scrollTop = panel.scrollHeight;
  });
}

for (const field of ["occurred_on", "category", "payment_method", "currency"]) {
  test(`a layer closes after its ${field} anchor scrolls out`, async ({ page }) => {
    if (field === "occurred_on") test.skip(test.info().project.name === "phone", "The phone calendar is a separate BottomSheet.");
    await open(page, dossierFixtureIds.fiscal);
    const row = facts(page, field);
    if (field === "occurred_on") await row.locator("[data-row-value]").click();
    const trigger = field === "occurred_on" ? row.getByRole("button", { name: "Abrir calendario" })
      : field === "currency" ? row : row.getByRole("button", { expanded: false });
    await trigger.click();
    const overlay = field === "occurred_on" ? calendar(page) : page.getByRole("listbox").last();
    await expect(overlay).toBeVisible();
    await scrollAnchorOut(page, field);
    await expect(overlay).toBeHidden();
  });
}

test("a result toast does not take the open dossier popover's pointer", async ({ page }) => {
  await open(page, dossierFixtureIds.fiscalDeclared);
  const more = page.getByTestId("receipt-more").getByRole("button", { name: "Más", exact: true });
  await more.click();
  await page.getByTestId("receipt-mark-sale").click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Guardar", exact: true }).click();
  await expect(page.getByTestId("toast-viewport")).toContainText("Ahora es una venta.");
  await more.click();
  await expectTopLayer(page.getByRole("menu", { name: "Más" }));
});

test("observer deliveries defer floating-layer measurement out of the callback", async ({ page }) => {
  await page.addInitScript(() => {
    const NativeObserver = window.ResizeObserver;
    const nativeFrame = window.requestAnimationFrame.bind(window);
    let checking = false;
    const counts = { delivered: 0, scheduled: 0 };
    Object.assign(window, { floatingMeasureCounts: counts });
    window.requestAnimationFrame = (callback) => {
      if (checking) counts.scheduled += 1;
      return nativeFrame(callback);
    };
    window.ResizeObserver = class extends NativeObserver {
      constructor(callback: ResizeObserverCallback) {
        super((entries, observer) => {
          checking = entries.some(entry => entry.target.hasAttribute("data-floating-layer"));
          if (checking) counts.delivered += 1;
          try { callback(entries, observer); } finally { checking = false; }
        });
      }
    };
  });
  await open(page, dossierFixtureIds.fiscal);
  await facts(page, "category").getByRole("button", { expanded: false }).click();
  const read = () => page.evaluate(() => (window as Window & { floatingMeasureCounts?: { delivered: number; scheduled: number } }).floatingMeasureCounts!);
  await expect.poll(async () => (await read()).delivered).toBeGreaterThan(0);
  const { delivered, scheduled } = await read();
  expect(scheduled).toBe(delivered);
});
