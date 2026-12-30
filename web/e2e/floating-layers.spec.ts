import { expect, test, type Locator, type Page } from "@playwright/test";
import { dossierFixtureIds } from "../components/business-app/dossier-fixtures";
import { openCustomers } from "./support/business-customers-fixture";
import { openIssuedInvoice, openNewInvoice } from "./support/business-invoices-fixture";
import { installReceiptBusiness, openReceipt, type BusinessOverride } from "./support/business-receipt-fixture";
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

async function open(page: Page, draft: string, { sale = false, problems = false, override }: { sale?: boolean; problems?: boolean; override?: BusinessOverride } = {}) {
  let changed = false;
  await installReceiptBusiness(page, (parts, route, source) => {
    const custom = override?.(parts, route, source);
    if (custom !== undefined) return custom;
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

/** An open record with one reason that says whose document it is. */
const whose = (draft: string, reason: string, detail: { field: string | null; party?: { name: string | null; tax_id: string } }): BusinessOverride => (parts, route, source) =>
  parts.join("/") !== `drafts/${draft}/dossier` || route.request().method() !== "GET" ? undefined : source.dossier(draft).then(dossier => ({
    ...dossier,
    bandeja_group: { group: "attention", reason, label: "needs_attention" },
    listo_gaps: [reason],
    confirmable: [reason],
    reasons: { [reason]: { words: `business.dossier.gap.${reason}.title`, ...detail } },
  }));

const headerCases = [
  { name: "Dossier other Business", owner: "web/components/business-app/dossier/DossierHeader.tsx", layer: "dossier-problem-list", trigger: "dossier-reason", setup: async (page: Page) => {
    const party = { name: "Distribuidora de Productos Agropecuarios y Ferreteros del Cibao Central & Asociados, SRL", tax_id: "130000018" };
    await open(page, dossierFixtureIds.ready, { override: whose(dossierFixtureIds.ready, "made_out_to_other", { field: null, party }) });
    await page.getByTestId("dossier-reason").press("Enter", { timeout: 5500 });
    const line = page.getByTestId("dossier-problem-list").getByText("1-30-00001-8");
    await expect(line).toHaveText(`Está a nombre de ${party.name}\n1-30-00001-8`, { useInnerText: true });
    expect(await line.evaluate(element => element.scrollWidth <= element.clientWidth)).toBe(true);
  } },
  { name: "Dossier review issues", owner: "web/components/business-app/dossier/DossierHeader.tsx", markers: 4, layer: "dossier-problem-list", trigger: "dossier-problems", setup: async (page: Page) => {
    await open(page, dossierFixtureIds.ready, { problems: true });
    await page.getByTestId("dossier-problems").click({ timeout: 5500 });
  } },
  { name: "Dossier jump list", owner: "web/components/business-app/dossier/DossierHeader.tsx", layer: "dossier-jump-card", trigger: "dossier-jump", setup: async (page: Page) => {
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
    await expect(page.getByTestId(entry.trigger)).toBeFocused();
  });
}

const openCustomer = (page: Page) => page.getByTestId("customers-view").getByRole("button", { name: /Colmado Aurora/ }).filter({ visible: true }).click();
/** The details of a new invoice, with the options of a product open. */
const openProduct = async (page: Page) => {
  await page.getByRole("combobox", { name: "Cliente", exact: true }).click();
  await page.getByRole("option", { name: /Colmado Aurora/ }).click();
  await page.getByRole("button", { name: "Producto", exact: true }).click();
  await page.getByRole("button", { name: "Producto · ITBIS 18%", exact: true }).click();
};
const invoicingLayers: { name: string; owner?: string; markers?: number; open?: (page: Page, options: { theme: "light" | "dark" }) => Promise<void>; within?: (page: Page) => Promise<void>; trigger: (page: Page) => Locator; layer: (page: Page) => Locator }[] = [
  { name: "Customer add dialog", trigger: (page: Page) => page.getByRole("button", { name: "Agregar cliente", exact: true }), layer: (page: Page) => page.getByRole("dialog", { name: "Agregar cliente" }) },
  { name: "Customer list settings", trigger: (page: Page) => page.getByTestId("transacciones-view-options").filter({ visible: true }), layer: (page: Page) => page.getByRole("dialog").filter({ hasText: "Restaurar valores iniciales" }) },
  { name: "Customer More", within: openCustomer, trigger: (page: Page) => page.getByTestId("customer-more").getByRole("button", { name: "Más", exact: true }), layer: (page: Page) => page.getByRole("menu", { name: "Más" }) },
  { name: "Invoice More", open: openIssuedInvoice, trigger: (page: Page) => page.getByTestId("invoice-more").getByRole("button", { name: "Más", exact: true }), layer: (page: Page) => page.getByRole("menu", { name: "Más" }) },
  { name: "Invoice customer list", owner: "web/components/business-app/invoicing/InvoiceCustomerField.tsx", markers: 2, open: openNewInvoice, trigger: (page: Page) => page.getByRole("combobox", { name: "Cliente", exact: true }), layer: (page: Page) => page.getByRole("listbox", { name: "Cliente", exact: true }) },
  { name: "Invoice unit list", owner: "web/components/business-app/invoicing/InvoiceUnitField.tsx", markers: 2, open: openNewInvoice, within: openProduct, trigger: (page: Page) => page.getByRole("combobox", { name: "Unidad de medida", exact: true }), layer: (page: Page) => page.getByRole("listbox", { name: "Unidad de medida", exact: true }) },
];
for (const entry of invoicingLayers) {
  test(entry.name, async ({ page }) => {
    await (entry.open ?? openCustomers)(page, { theme: test.info().project.name === "dark" ? "dark" : "light" });
    await entry.within?.(page);
    await entry.trigger(page).click();
    await expectTopLayer(entry.layer(page));
    await page.keyboard.press("Escape");
    await expect(entry.layer(page)).toBeHidden();
    await expect(entry.trigger(page)).toBeFocused();
  });
}

test("a refused customer keeps the dialog open on the phone field, and a saved one opens beside the list", async ({ page }) => {
  const theme = test.info().project.name === "dark" ? "dark" : "light";
  const save = async (phone: string) => {
    await page.getByRole("button", { name: "Agregar cliente", exact: true }).click();
    await page.getByRole("textbox", { name: "Nombre o razón social" }).fill("Ana Peña");
    await page.getByRole("textbox", { name: /^Teléfono/ }).fill(phone);
    await page.getByRole("button", { name: "Guardar cliente", exact: true }).click();
  };
  await openCustomers(page, { theme, refuse: { phone: "phone_length" } });
  await save("809 555");
  await expect(page.getByText("Escribe los 10 dígitos del número, incluido el código de área.").filter({ visible: true })).toBeVisible();
  await expect(page.getByRole("textbox", { name: /^Teléfono/ })).toHaveAttribute("aria-invalid", "true");
  await page.unrouteAll({ behavior: "ignoreErrors" });
  await openCustomers(page, { theme });
  await save("809 555 0142");
  await expect(page.getByRole("dialog", { name: "Agregar cliente" })).toBeHidden();
  await expect(page.getByRole("button", { name: "Editar", exact: true })).toBeVisible();
});

test("archiving asks above the open customer, and each notice can be pressed where the person is", async ({ page }) => {
  await openCustomers(page, { theme: test.info().project.name === "dark" ? "dark" : "light" });
  const row = page.getByTestId("customers-view").getByRole("button", { name: /Colmado Aurora/ }).filter({ visible: true });
  const question = page.getByRole("alertdialog", { name: "¿Archivar a Colmado Aurora?" }), notice = page.getByTestId("toast");
  const archive = async () => {
    await openCustomer(page);
    await page.getByTestId("customer-more").getByRole("button", { name: "Más", exact: true }).click();
    await page.getByRole("menuitem", { name: "Archivar cliente" }).click();
    await expectTopLayer(question);
    await expect(question.getByRole("button", { name: "Cancelar" })).toBeFocused();
    await question.getByRole("button", { name: "Archivar cliente" }).click();
    await expect(notice).toHaveText(/^Cliente archivado\./);
    await expectTopLayer(notice);
    await expect(row).toBeHidden();
  };
  await archive();
  await notice.getByRole("button", { name: "Deshacer" }).click();
  await expect(row).toBeVisible();
  await archive();
  await page.getByRole("tab", { name: "Archivados" }).click();
  await openCustomer(page);
  await page.getByRole("button", { name: "Restaurar", exact: true }).click();
  await expect(page.getByRole("button", { name: "Editar", exact: true })).toBeFocused();
  await expect(notice.first()).toHaveText("Cliente restaurado.");
  await expectTopLayer(notice.first());
});

test("customer fields keep one gap, in the dialog and in the tray, and the tray's edit pair is two pills", async ({ page }) => {
  await openCustomers(page, { theme: test.info().project.name === "dark" ? "dark" : "light" });
  const field = (label: RegExp) => page.getByRole("textbox", { name: label }).filter({ visible: true });
  const gaps = async () => {
    const boxes = await Promise.all([/^Nombre o razón social/, /^RNC o cédula/, /^Teléfono/, /^Correo electrónico/, /^Dirección/].map(async label => (await field(label).boundingBox())!));
    return boxes.slice(1).map((box, index) => Math.round(box.y - boxes[index].y - boxes[index].height));
  };
  await page.getByRole("button", { name: "Agregar cliente", exact: true }).click();
  await expect(field(/^Nombre o razón social/)).toBeFocused();
  // The dialog arrives at a slightly smaller scale, so wait for it to rest.
  await page.getByRole("dialog", { name: "Agregar cliente" }).evaluate(node => Promise.all(node.getAnimations().map(animation => animation.finished)));
  const dialog = await gaps();
  expect(new Set(dialog).size).toBe(1);
  await page.keyboard.press("Escape");
  await openCustomer(page);
  await page.getByRole("button", { name: "Editar", exact: true }).click();
  await expect(field(/^Nombre o razón social/)).toBeFocused();
  expect(await gaps()).toEqual(dialog);
  const pill = (name: string) => page.getByRole("button", { name, exact: true }).evaluate(node => { const style = getComputedStyle(node); return { shape: [style.borderRadius, style.height], border: style.borderTopWidth }; });
  const [cancel, save] = [await pill("Cancelar"), await pill("Guardar cliente")];
  expect(cancel.shape).toEqual(save.shape);
  expect(save.shape[1]).toBe(page.viewportSize()!.width < 720 ? "48px" : "44px");
  expect(cancel.border).not.toBe("0px");
});

test("a long customer name is whole while the list has room", async ({ page }) => {
  await openCustomers(page);
  const name = page.getByTestId("customers-view").getByText(/^Distribuidora de Productos/).filter({ visible: true });
  const cut = await name.evaluate(node => node.scrollWidth - node.clientWidth);
  if (page.viewportSize()!.width >= 1280) expect(cut).toBe(0);
});

test("the question over a typed customer takes the pointer, from the dialog and from the tray", async ({ page }) => {
  await openCustomers(page, { theme: test.info().project.name === "dark" ? "dark" : "light" });
  const question = page.getByRole("alertdialog", { name: "¿Descartar los cambios?" });
  await page.getByRole("button", { name: "Agregar cliente", exact: true }).click();
  const name = page.getByRole("textbox", { name: "Nombre o razón social" });
  await expect(name).toBeFocused();
  await name.fill("Cliente sin guardar");
  await page.keyboard.press("Escape");
  await expectTopLayer(question);
  await question.getByRole("button", { name: "Seguir editando" }).click();
  await expect(name).toHaveValue("Cliente sin guardar");
  await page.keyboard.press("Escape");
  await question.getByRole("button", { name: "Descartar cambios" }).click();
  await expect(name).toBeHidden();

  await openCustomer(page);
  await page.getByRole("button", { name: "Editar", exact: true }).click();
  await page.getByRole("textbox", { name: /^Dirección/ }).fill("Calle 4");
  await page.getByRole("button", { name: "Cerrar", exact: true }).filter({ visible: true }).last().click();
  await expectTopLayer(question);
});

test("system back over typed work asks every time, and closes a sheet opened again after its X", async ({ page }) => {
  await openCustomers(page);
  const question = page.getByRole("alertdialog", { name: "¿Descartar los cambios?" });
  const name = page.getByRole("textbox", { name: "Nombre o razón social" });
  const add = page.getByRole("button", { name: "Agregar cliente", exact: true });
  const x = page.getByRole("dialog", { name: "Agregar cliente" }).getByRole("button", { name: "Cerrar", exact: true });
  await add.click();
  await name.fill("Cliente sin guardar");
  for (let press = 1; press <= 3; press++) {
    await page.evaluate(() => history.back());
    await expectTopLayer(question);
    await question.getByRole("button", { name: "Seguir editando" }).click();
    await expect(question).toBeHidden();
    await expect(name).toHaveValue("Cliente sin guardar");
  }
  await page.evaluate(() => history.back());
  await question.getByRole("button", { name: "Descartar cambios" }).click();
  await expect(name).toBeHidden();

  for (const rest of [0, 500]) {
    await add.click();
    await expect(name).toBeVisible();
    await x.click();
    await expect(name).toBeHidden();
    await page.waitForTimeout(rest);
    await add.click();
    await expect(name).toBeVisible();
    await page.evaluate(() => history.back());
    await expect(name).toBeHidden();
  }
  await expect(page).toHaveURL(/view=invoicing/);
});

test("a phone shows three even tabs, and a fourth for Facturación only when the server offers it", async ({ page }) => {
  test.skip(test.info().project.name !== "phone", "the tabs belong to a phone");
  const tabs = page.getByTestId("business-bottom-tabs").getByRole("button");
  const measure = () => tabs.evaluateAll((nodes) => nodes.map((node) => { const box = node.getBoundingClientRect(); return { width: Math.round(box.width), height: Math.round(box.height), lines: Math.round(node.lastElementChild!.getBoundingClientRect().height / 16) }; }));
  await installReceiptBusiness(page);
  await page.goto("/biz");
  await expect(tabs).toHaveText([/Inicio$/, /Bandeja$/, /Registros$/]);
  expect(await measure()).toEqual(Array(3).fill({ width: 125, height: 64, lines: 1 }));
  await page.unrouteAll({ behavior: "ignoreErrors" });
  await openCustomers(page);
  await expect(tabs).toHaveText([/Inicio$/, /Bandeja$/, /Registros$/, /Facturación$/]);
  await expect(tabs.nth(3)).toHaveAttribute("aria-current", "page");
  expect(await measure()).toEqual(Array(4).fill({ width: 94, height: 64, lines: 1 }));
});

test("a wrong type opens Más on its Venta row", async ({ page }) => {
  await open(page, dossierFixtureIds.ready, { override: whose(dossierFixtureIds.ready, "looks_like_sale", { field: "document_type" }) });
  await page.getByTestId("dossier-reason").press("Enter");
  await expectTopLayer(page.getByRole("menu", { name: "Más" }));
  await expect(page.getByTestId("receipt-mark-sale")).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("receipt-more").getByRole("button", { name: "Más", exact: true })).toBeFocused();
});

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

const moreTrigger = (page: Page) => page.getByTestId("receipt-more").getByRole("button", { name: "Más", exact: true });
const morePopup = (page: Page) => page.getByRole("menu", { name: "Más" });
const actionProblems = [
  { path: "review", toggle: "receipt-mark-sale", error: "No pudimos guardar el cambio.", conflict: false },
  { path: "review", toggle: "receipt-mark-sale", error: "No pudimos guardar el cambio.", conflict: true },
  { path: "personal", toggle: "receipt-mark-personal", error: "No pudimos guardar el cambio.", conflict: false },
  { path: "fiscal-inclusion", toggle: "receipt-606", error: "No pudimos guardar la respuesta.", conflict: false },
] as const;
for (const item of actionProblems) {
  test(`Más recovery: ${item.path} ${item.conflict ? "conflict" : "lost response"}`, async ({ page }) => {
    test.skip(!["drawer", "phone"].includes(test.info().project.name), "Use the two widths with least room for the menu.");
    const draft = dossierFixtureIds.fiscalDeclared;
    let attempts = 0;
    let answer!: () => void;
    const answered = new Promise<void>(resolve => { answer = resolve; });
    await open(page, draft, { override: (parts, route, source) => {
      if (parts.join("/") === `drafts/${draft}/dossier` && item.path === "fiscal-inclusion") {
        return source.dossier(draft).then(dossier => ({ ...dossier, personal: true, fiscal_question_applies: true, fiscal_inclusion_available: true }));
      }
      if (parts.join("/") !== `drafts/${draft}/${item.path}`) return;
      return (async () => {
        attempts++;
        const { version, document_type, personal, include } = route.request().postDataJSON();
        if (attempts === 1) {
          await answered;
          if (item.conflict) await route.fulfill({ status: 409, json: { code: "stale_version" } });
          else await route.abort("failed");
          return null;
        }
        if (item.path === "review") return source.setDocumentType(draft, version, document_type);
        if (item.path === "personal") return source.markPersonal(draft, version, personal, "test-mark");
        return { ...await source.dossier(draft), include_606: include };
      })();
    } });
    await moreTrigger(page).click();
    await page.getByTestId(item.toggle).click();
    if (item.path === "review") await page.getByRole("alertdialog").getByRole("button", { name: "Guardar" }).click();
    try {
      await expect.poll(() => attempts).toBe(1);
      if (await morePopup(page).isVisible()) await page.keyboard.press("Escape");
      await expect(morePopup(page)).toBeHidden();
    } finally { answer(); }
    const error = page.getByTestId("dossier-notices").getByRole("alert").filter({ hasText: item.error });
    await expect(error).toBeVisible();
    const retry = error.getByRole("button", { name: "Reintentar", exact: true });
    await expectTopLayer(retry);
    if (!item.conflict && item.path === "review" && process.env.UI_INTERACTION_ROUND_3 === "1") {
      await page.screenshot({ path: `../temp/calendar-fix/round-3/venta-failed-${test.info().project.name}.png` });
    }
    await retry.click();
    if (item.path === "review") await page.getByRole("alertdialog").getByRole("button", { name: "Guardar" }).click();
    await expect.poll(() => attempts).toBe(2);
    await expect(error).toBeHidden();
    await expect(morePopup(page)).toBeHidden();
  });
}

for (const handEdits of [false, true]) {
  test(`Más recovery: Separar ${handEdits ? "confirmed" : "direct"}`, async ({ page }) => {
    test.skip(!["drawer", "phone"].includes(test.info().project.name), "Use the two widths with least room for the menu.");
    const draft = dossierFixtureIds.fiscal;
    const grants: (string | undefined)[] = [];
    const keys: (string | undefined)[] = [];
    let directoryRequests = 0;
    let releaseDirectory!: () => void;
    const directoryReady = new Promise<void>(resolve => { releaseDirectory = resolve; });
    await open(page, draft, { override: (parts, route, source) => {
      // The app first discovers the workspace. Its next request selects the command's grant.
      if (parts.join("/") === "spaces" && ++directoryRequests > 1) return directoryReady.then(async () => ({ spaces: await source.spaces() }));
      if (parts.join("/") === `drafts/${draft}/dossier`) return source.dossier(draft).then(dossier => ({ ...dossier, separate_available: true, hand_edits: handEdits }));
      if (parts.join("/") !== `drafts/${draft}/separate`) return;
      grants.push(route.request().headers()["x-business-grant"]);
      keys.push(route.request().headers()["idempotency-key"]);
      return keys.length === 1 ? route.abort("failed").then(() => null) : Promise.resolve({});
    } });
    const separate = page.getByTestId("receipt-separate");
    try {
      await moreTrigger(page).click();
      await expect(separate).toBeDisabled();
      expect(keys.length).toBe(0);
    } finally { releaseDirectory(); }
    await separate.click();
    if (handEdits) await page.getByRole("alertdialog").getByRole("button", { name: "Separar", exact: true }).click();
    await expect(morePopup(page)).toBeHidden();
    const error = page.getByTestId("dossier-notices").getByRole("alert");
    await expect(error).toBeVisible();
    const retry = error.getByRole("button", { name: "Reintentar", exact: true });
    await expectTopLayer(retry);
    await (test.info().project.name === "phone" ? retry.tap() : retry.click());
    await expect.poll(() => keys.length).toBe(2);
    await expect(error).toBeHidden();
    expect(keys.length).toBe(2);
    expect(grants[0]).toBeTruthy();
    expect(grants[1]).toBe(grants[0]);
    expect(keys[0]).toBeTruthy();
    expect(keys[1]).toBe(keys[0]);
  });
}

test("Más recovery: the note editor retains its error and same-request retry", async ({ page }) => {
  test.skip(!["drawer", "phone"].includes(test.info().project.name), "Use the two widths with least room for the menu.");
  const draft = dossierFixtureIds.fiscal;
  const keys: string[] = [];
  await open(page, draft, { override: (parts, route, source) => {
    if (parts.join("/") !== "captures" || route.request().method() !== "POST") return;
    const key = route.request().headers()["idempotency-key"];
    keys.push(key);
    return keys.length === 1 ? route.abort("failed").then(() => null) : source.captureNote(route.request().postDataJSON(), key);
  } });
  await moreTrigger(page).click();
  await morePopup(page).getByRole("menuitem", { name: "Agregar nota", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "Agregar una nota a este registro" });
  await expect(morePopup(page)).toBeHidden();
  const text = "Comprobar el monto de esta compra.";
  const note = dialog.getByRole("textbox", { name: "Nota original" });
  await note.fill(text);
  await dialog.getByRole("button", { name: "Guardar nota", exact: true }).click();
  await expect(dialog.getByRole("alert")).toContainText("No pudimos confirmar");
  await expect(note).toHaveValue(text);
  const retry = dialog.getByRole("button", { name: "Reintentar la misma nota" });
  await retry.scrollIntoViewIfNeeded();
  await expectTopLayer(retry);
  await retry.click();
  await expect(dialog).toBeHidden();
  expect(keys).toEqual([keys[0], keys[0]]);
});

test("Más recovery: deletion keeps the failure and confirmation available", async ({ page }) => {
  test.skip(!["drawer", "phone"].includes(test.info().project.name), "Use the two widths with least room for the menu.");
  const draft = dossierFixtureIds.fiscal;
  const keys: (string | undefined)[] = [];
  await open(page, draft, { override: (parts, route, source) => {
    if (parts.join("/") === `drafts/${draft}/dossier`) return source.dossier(draft).then(dossier => ({ ...dossier, delete_available: true }));
    if (parts.join("/") !== `drafts/${draft}/delete`) return;
    keys.push(route.request().headers()["idempotency-key"]);
    return keys.length === 1 ? route.abort("failed").then(() => null) : Promise.resolve({});
  } });
  await moreTrigger(page).click();
  await page.getByTestId("delete-document-menu").click();
  await expect(morePopup(page)).toBeHidden();
  const dialog = page.getByRole("alertdialog");
  const confirm = dialog.getByRole("button", { name: "Eliminar", exact: true });
  await confirm.click();
  await expect(dialog.getByRole("alert")).toContainText("No se pudo eliminar el documento.");
  await expectTopLayer(confirm);
  await confirm.click();
  await expect(dialog).toBeHidden();
  expect(keys).toEqual([keys[0], keys[0]]);
});

test("Más recovery: Agregar otra parte keeps the upload failure and retry", async ({ page }) => {
  test.skip(!["drawer", "phone"].includes(test.info().project.name), "Use the two widths with least room for the menu.");
  const draft = dossierFixtureIds.fiscal;
  const keys: (string | undefined)[] = [];
  await open(page, draft, { override: (parts, route, source) => {
    if (parts.join("/") === `drafts/${draft}/dossier`) return source.dossier(draft).then(dossier => ({ ...dossier, add_part_available: true }));
    if (parts.join("/") !== `drafts/${draft}/parts`) return;
    keys.push(route.request().headers()["idempotency-key"]);
    return keys.length === 1 ? route.fulfill({ status: 500, json: { code: "synthetic_error" } }).then(() => null)
      : Promise.resolve({ draft_id: draft, version: 3, receipt_id: "synthetic-added-part" });
  } });
  await moreTrigger(page).click();
  await page.getByTestId("receipt-add-part").click();
  await expect(morePopup(page)).toBeHidden();
  const dialog = page.getByRole("dialog", { name: "Agregar otra parte" });
  await dialog.locator('input[type="file"]:not([capture])').setInputFiles({
    name: "parte-sintetica.pdf", mimeType: "application/pdf", buffer: Buffer.from("%PDF-synthetic"),
  });
  const failure = dialog.getByRole("alert").filter({ hasText: "No pudimos cargar todo el contenido." });
  await expect(failure).toBeVisible();
  const retry = failure.getByRole("button", { name: "Reintentar", exact: true });
  await retry.scrollIntoViewIfNeeded();
  await expectTopLayer(retry);
  await retry.click();
  await expect.poll(() => keys.length).toBe(2);
  expect(keys[0]).toBeTruthy();
  expect(keys[1]).toBe(keys[0]);
});

for (const mark of ["personal", "sale"] as const) {
  test(`Más Undo: starting an unsaved date edit retires ${mark}`, async ({ page }) => {
    test.skip(!["drawer", "phone"].includes(test.info().project.name), "Use the two widths with least room for the menu.");
    const draft = dossierFixtureIds.fiscalDeclared;
    let writes = 0;
    await open(page, draft, { override: (parts, route, source) => {
      const request = route.request();
      const action = mark === "sale" ? "review" : "personal";
      if (parts.join("/") !== `drafts/${draft}/${action}` || request.method() === "GET") return;
      writes++;
      const { version, document_type, personal } = request.postDataJSON();
      return mark === "sale" ? source.setDocumentType(draft, version, document_type) : source.markPersonal(draft, version, personal, "test-mark");
    } });
    await moreTrigger(page).click();
    await page.getByTestId(`receipt-mark-${mark}`).click();
    if (mark === "sale") await page.getByRole("alertdialog").getByRole("button", { name: "Guardar" }).click();
    if (await morePopup(page).isVisible()) await page.keyboard.press("Escape");
    const undo = page.getByTestId("toast-viewport").getByRole("button", { name: "Deshacer" });
    await expect(undo).toBeVisible();
    const dateRow = facts(page, "occurred_on");
    await dateRow.locator("[data-row-value]").click();
    await dateRow.locator("input").fill("04/01/2021");
    await expect(dateRow.locator("input")).toHaveValue("04/01/2021");
    await expect(undo).toHaveCount(0);
    await dateRow.locator("input").blur();
    await page.keyboard.press("Control+z");
    expect(writes).toBe(1);
  });
}

for (const mark of ["personal", "sale"] as const) {
  test(`Más Undo: a failed ${mark} undo retries the same change outside the menu`, async ({ page }, testInfo) => {
    const draft = dossierFixtureIds.fiscalDeclared;
    const keys: string[] = [];
    await open(page, draft, { override: (parts, route, source) => {
      const request = route.request();
      if (parts.join("/") !== `drafts/${draft}/${mark === "sale" ? "review" : "personal"}` || request.method() === "GET") return;
      keys.push(request.headers()["idempotency-key"]);
      if (keys.length === 2) return route.fulfill({ status: 503, json: { code: "service_unavailable" } }).then(() => null);
      const { version, document_type, personal } = request.postDataJSON();
      return mark === "sale" ? source.setDocumentType(draft, version, document_type) : source.markPersonal(draft, version, personal, "test-mark");
    } });
    await moreTrigger(page).click();
    await page.getByTestId(`receipt-mark-${mark}`).click();
    if (mark === "sale") await page.getByRole("alertdialog").getByRole("button", { name: "Guardar" }).click();
    if (await morePopup(page).isVisible()) await page.keyboard.press("Escape");
    const deck = page.getByTestId("toast-viewport");
    await deck.getByRole("button", { name: "Deshacer", exact: true }).click();
    const failure = deck.getByRole("alert").filter({ hasText: "No pudimos deshacerlo." });
    await expect(failure).toHaveCount(1);
    await expect(morePopup(page)).toBeHidden();
    if (process.env.TOAST_EVIDENCE_DIR) await page.screenshot({
      path: `${process.env.TOAST_EVIDENCE_DIR}/${mark}-undo-error-${testInfo.project.name}.png`, animations: "disabled",
    });
    await failure.getByRole("button", { name: "Reintentar", exact: true }).click();
    await expect.poll(() => keys.length).toBe(3);
    expect(keys[2]).toBe(keys[1]);
    await expect(failure).toHaveCount(0);
  });
}

test("the dossier footer stays clickable while an Undo error toast is visible", async ({ page }, testInfo) => {
  test.skip(!["drawer", "phone"].includes(testInfo.project.name), "Exercise the minimum desktop drawer and the phone.");
  if (testInfo.project.name === "phone") await page.setViewportSize({ width: 390, height: 812 });
  const draft = dossierFixtureIds.fiscalDeclared;
  let writes = 0;
  await open(page, draft, { override: (parts, route, source) => {
    if (parts.join("/") !== `drafts/${draft}/review` || route.request().method() === "GET") return;
    if (++writes === 2) return route.fulfill({ status: 503, json: { code: "service_unavailable" } }).then(() => null);
    const { version, document_type } = route.request().postDataJSON();
    return source.setDocumentType(draft, version, document_type);
  } });
  await moreTrigger(page).click();
  await page.getByTestId("receipt-mark-sale").click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Guardar" }).click();
  if (await morePopup(page).isVisible()) await page.keyboard.press("Escape");
  const deck = page.getByTestId("toast-viewport");
  await deck.getByRole("button", { name: "Deshacer", exact: true }).click();
  const failure = deck.getByRole("alert").filter({ hasText: "No pudimos deshacerlo." });
  await expect(failure).toBeVisible();

  const accept = page.getByTestId("receipt-review-footer").getByRole("button", { name: /^Aceptar(?: |$)/ });
  await expectTopLayer(moreTrigger(page));
  await expectTopLayer(accept);
  if (process.env.TOAST_EVIDENCE_DIR) await page.screenshot({
    path: `${process.env.TOAST_EVIDENCE_DIR}/toast-above-footer-${page.viewportSize()?.width}.png`, animations: "disabled",
  });

  await moreTrigger(page).click();
  await expect(morePopup(page)).toBeVisible();
  await page.keyboard.press("Escape");
  await accept.click({ trial: true });
  await expect(failure).toBeVisible();
});

const personalInvitationLayer = { name: "Personal invitation window uses one request per opener and returns focus", owner: "web/components/sidebar/CuadraoInvitation.tsx", markers: 2 };
const invitationContent = (page: Page) => page.getByTestId("cuadrao-invitation-content");
const invitationWindow = (page: Page) => page.getByRole("dialog").filter({ has: invitationContent(page) });
const invitationPath = "**/api/v1/personal-invitations";
const invitationMenuItem = (page: Page) => page.getByRole("button", { name: "Invitar a Cuadrao", exact: true }).filter({ hasText: /^Invitar a Cuadrao$/ });

test(personalInvitationLayer.name, async ({ page }) => {
  await installReceiptBusiness(page, undefined, test.info().project.name === "dark" ? "dark" : "light", { personalInvitationsEnabled: true });
  let reads = 0;
  await page.route(invitationPath, route => {
    reads++;
    return route.fulfill({ json: { link: "https://app.example.test/i/fixture", sent: 0, joined: 0, history: [], next_cursor: null } });
  });
  await page.goto("/biz");
  const profile = page.getByTestId("header-profile-trigger");
  await expect(profile).toBeVisible();
  expect(reads).toBe(0);
  const heart = page.getByTestId("personal-invitation-shortcut");
  if (test.info().project.name !== "phone") {
    await expect(heart).toBeVisible();
    await heart.click();
    await expect(invitationContent(page).getByTestId("referral-sent-count")).toHaveText("0");
    await expectTopLayer(invitationWindow(page));
    expect(reads).toBe(1);
    await page.keyboard.press("Escape");
    await expect(invitationWindow(page)).toBeHidden();
    await expect(heart).toBeFocused();
  } else await expect(heart).toHaveCount(0);
  const beforeProfile = reads;
  await profile.click();
  await invitationMenuItem(page).click();
  await expect(invitationContent(page).getByTestId("referral-sent-count")).toHaveText("0");
  await expectTopLayer(invitationWindow(page));
  expect(reads).toBe(beforeProfile + 1);
  await invitationContent(page).getByRole("button", { name: "Historial de invitaciones" }).click();
  await expect(invitationContent(page).getByText("Tus invitaciones empiezan aquí")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(invitationWindow(page)).toBeHidden();
  await expect(profile).toBeFocused();
});

for (const publicSignup of [false, true]) test(`Personal invitation capability absent with public signup ${publicSignup}`, async ({ page }) => {
  await installReceiptBusiness(page, undefined, "light", { personalInvitationsEnabled: false, publicSignup });
  let requests = 0;
  await page.route(invitationPath, route => {
    requests++;
    return route.fulfill({ status: 404, json: {} });
  });
  await page.goto("/biz");
  await expect(page.getByTestId("header-profile-trigger")).toBeVisible();
  await expect(page.getByTestId("personal-invitation-shortcut")).toHaveCount(0);
  await page.getByTestId("header-profile-trigger").click();
  await expect(invitationMenuItem(page)).toHaveCount(0);
  expect(requests).toBe(0);
});

test("Personal invitation evidence matrix", async ({ browser, baseURL }) => {
  const folder = process.env.INVITATION_EVIDENCE_DIR;
  test.skip(!folder || test.info().project.name !== "desktop", "Local founder evidence only");
  test.setTimeout(180_000);
  const { FREEZE_CSS } = await import("./support/breakpoint-fixture");
  for (const width of [1280, 390]) for (const theme of ["light", "dark"] as const) {
    const context = await browser.newContext({ baseURL, viewport: { width, height: width === 390 ? 844 : 900 }, colorScheme: theme });
    const page = await context.newPage();
    try {
      await installReceiptBusiness(page, undefined, theme, { personalInvitationsEnabled: true });
      const item = { id: "row-1", email: "new-person@example.test", created_at: "2026-12-23T16:00:00Z", status: "pending" };
      const joined = { id: "row-2", email: "negocio@example.test", created_at: "2026-12-22T16:00:00Z", status: "joined" };
      const answer = { link: "https://app.example.test/i/0123456789abcdef", sent: 0, joined: 0, history: [] as typeof item[], next_cursor: null };
      let failRead = false;
      let readGate: Promise<void> | null = null;
      let releaseRead: () => void = () => { throw new Error("read not started"); };
      let sendError: { code: string; status: number } | null = null;
      let sendGate: Promise<void> | null = null;
      let releaseSend: () => void = () => { throw new Error("send not started"); };
      await page.route(invitationPath, async route => {
        if (route.request().method() === "GET") {
          if (readGate) await readGate;
          if (failRead) return route.fulfill({ status: 503, json: { code: "offline" } });
        } else {
          if (sendGate) await sendGate;
          if (sendError) return route.fulfill({ status: sendError.status, json: { code: sendError.code } });
          answer.sent = 2; answer.joined = 1; answer.history = [item, joined];
        }
        return route.fulfill({ json: answer });
      });
      const capture = async (state: string) => {
        await expectTopLayer(invitationWindow(page));
        await page.screenshot({ path: `${folder}/window-${state}-${width}-${theme}.png`, style: FREEZE_CSS, animations: "disabled" });
      };
      await page.goto("/biz"); await expect(page.getByTestId("header-profile-trigger")).toBeVisible();
      const openInvitation = async () => {
        const heart = page.getByTestId("personal-invitation-shortcut");
        if (await heart.isVisible()) await heart.click(); else {
          await page.getByTestId("header-profile-trigger").click();
          await invitationMenuItem(page).click();
        }
        await expect(invitationContent(page)).toBeVisible();
      };
      readGate = new Promise(resolve => { releaseRead = resolve; });
      await openInvitation();
      await expect(invitationContent(page).getByRole("button", { name: "Enviar", exact: true })).toBeDisabled();
      await capture("loading");
      failRead = true;
      releaseRead(); readGate = null;
      await expect(invitationContent(page).getByText("No pudimos cargar tus invitaciones. Inténtalo de nuevo.")).toBeVisible();
      await capture("load-failed");
      failRead = false;
      await invitationContent(page).getByRole("button", { name: "Reintentar" }).click();
      await expect(invitationContent(page).getByTestId("referral-sent-count")).toHaveText("0");
      await capture("ready");
      await invitationContent(page).getByRole("button", { name: "Historial de invitaciones" }).click();
      await capture("history-empty");
      await invitationContent(page).getByRole("button", { name: "Volver a la invitación" }).click();
      const email = invitationContent(page).getByRole("textbox", { name: "Invitar por correo" });
      const send = () => invitationContent(page).getByRole("button", { name: "Enviar", exact: true }).click();
      await email.fill("wrong"); await send();
      await expect(email).toHaveAttribute("aria-invalid", "true");
      await capture("invalid");
      await email.fill("persona@example.test");
      for (const [label, code, status] of [
        ["duplicate", "personal_invite_email_duplicate", 409],
        ["sender-limit", "personal_invite_sender_limit", 429],
        ["send-failed", "personal_invite_send_failed", 502],
        ["unknown", "personal_invite_send_failed", 503],
      ] as const) {
        sendError = { code, status }; await send();
        await expect(invitationContent(page).getByRole("button", { name: "Enviar", exact: true })).toBeEnabled();
        await capture(label);
      }
      sendError = null;
      await email.fill("new-person@example.test");
      sendGate = new Promise(resolve => { releaseSend = resolve; });
      await send();
      await expect(invitationContent(page).getByRole("button", { name: "Enviando…" })).toBeDisabled();
      await capture("sending");
      releaseSend(); sendGate = null;
      await expect(invitationContent(page).getByTestId("referral-sent-count")).toHaveText("2");
      const confirmation = invitationContent(page).getByTestId("personal-invitation-confirmation");
      await expect(confirmation).toHaveText("Invitación enviada a new-person@example.test.");
      await expect(confirmation).toBeInViewport({ ratio: 1 });
      await expect(page.getByText("Invitación enviada a new-person@example.test.", { exact: true })).toHaveCount(1);
      await capture("sent");
      await invitationContent(page).getByRole("button", { name: "Historial de invitaciones" }).click();
      await expect(invitationContent(page).getByText("negocio@example.test")).toBeVisible();
      await capture("history-rows");
      await page.keyboard.press("Escape");
      await expect(invitationWindow(page)).toBeHidden();
    } finally { await context.close(); }
  }
});

test("Personal invitation landing evidence and code-blind requests", async ({ page, context, browser, baseURL }) => {
  const folder = process.env.INVITATION_EVIDENCE_DIR;
  const api = process.env.INVITATION_EVIDENCE_API_URL;
  test.skip(!folder || !api || test.info().project.name !== "desktop", "Local loopback landing proof only");
  test.setTimeout(120_000);
  const { FREEZE_CSS } = await import("./support/breakpoint-fixture");
  if (!api || !["127.0.0.1", "localhost"].includes(new URL(api).hostname)) throw new Error("Local fixture required");
  const setAvailable = (enabled: boolean) => fetch(`${api}/fixture-mode`, { method: "POST", body: JSON.stringify({ enabled }) });
  const inspectFixture = () => fetch(`${api}/fixture-log`).then(answer => answer.json()) as Promise<{ reads: number; posts: unknown[] }>;
  await setAvailable(false);
  const beforeOff = await inspectFixture();
  const off = await page.goto("/i/opaque-known");
  expect(off?.status()).toBe(404);
  await expect(page.getByRole("heading", { name: /No encontramos esta página|We could not find this page/ })).toBeVisible();
  const otherOff = await page.goto("/i/opaque.unknown");
  expect(otherOff?.status()).toBe(404);
  await expect(page.getByRole("heading", { name: /No encontramos esta página|We could not find this page/ })).toBeVisible();
  const afterOff = await inspectFixture();
  expect(afterOff.reads - beforeOff.reads).toBe(2);
  expect(afterOff.posts).toEqual(beforeOff.posts);
  await setAvailable(true);
  for (const width of [1280, 390]) for (const theme of ["light", "dark"] as const) {
    const landingContext = await browser.newContext({ baseURL, viewport: { width, height: width === 390 ? 844 : 900 }, colorScheme: theme });
    const landingPage = await landingContext.newPage();
    try {
      await landingPage.addInitScript((storedTheme) => {
        localStorage.setItem("i18nextLng", "es-419");
        localStorage.setItem("argus-theme", storedTheme);
      }, theme);
      const code = width === 1280 ? "opaque-known" : "opaque.unknown";
      const before = await inspectFixture();
      const answer = await landingPage.goto(`/i/${code}`);
      expect(answer?.status()).toBe(200);
      await expect(landingPage.getByRole("heading", { name: "Solicita acceso a Cuadrao" })).toBeVisible();
      await landingPage.screenshot({ path: `${folder}/landing-request-${width}-${theme}.png`, style: FREEZE_CSS, animations: "disabled" });
      await landingPage.getByRole("textbox", { name: "Correo electrónico" }).fill("persona@example.test");
      await landingPage.getByRole("button", { name: "Solicitar acceso" }).click();
      await expect(landingPage.getByRole("heading", { name: "Solicitud recibida" })).toBeVisible();
      await landingPage.screenshot({ path: `${folder}/landing-accepted-${width}-${theme}.png`, style: FREEZE_CSS, animations: "disabled" });
      const after = await inspectFixture();
      expect(after.reads - before.reads).toBe(1);
      expect(after.posts.slice(before.posts.length)).toEqual([{ email: "persona@example.test", language: "es-419", invitation_code: code }]);
    } finally { await landingContext.close(); }
  }
  const member = { id: "11111111-1111-4111-8111-111111111111", aud: "authenticated", role: "authenticated", email: "member@example.test", app_metadata: {}, user_metadata: {}, created_at: "2026-12-23T00:00:00Z" };
  const expires = Math.floor(Date.now() / 1000) + 3600;
  const encode = (object: object) => Buffer.from(JSON.stringify(object)).toString("base64url");
  const token = `${encode({ alg: "HS256" })}.${encode({ sub: member.id, exp: expires })}.test-signature`;
  await context.addCookies([{ name: "sb-127-auth-token", value: `base64-${encode({ access_token: token, refresh_token: "fixture", expires_at: expires, token_type: "bearer", user: member })}`, url: "http://127.0.0.1:3195" }]);
  await installReceiptBusiness(page);
  await page.goto("/i/opaque-known");
  await expect(page).toHaveURL(/\/biz(?:[?#]|$)/);
});
