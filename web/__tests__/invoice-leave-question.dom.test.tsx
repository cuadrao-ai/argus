import assert from "node:assert/strict";
import { afterAll, afterEach, beforeAll, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import type { BusinessContextValue, PanelGuard } from "@/components/business-app/BusinessWorkspace";
import { invoicePiecesBack } from "./fixtures/invoice-pieces";
import { keepOwnListSearch } from "./fixtures/own-list-search";
import { translate } from "./support/i18n-instance";

// A typed payment, correction or delivery is never dropped without the one leave question.

await keepOwnListSearch();
invoicePiecesBack("payments", "corrections", "delivery", "schedules");
let cleanup = async () => {};
beforeAll(() => { GlobalRegistrator.register({ url: "http://localhost/biz?view=invoicing&invoicePreview=seeded" }); (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true; });
afterEach(async () => { await cleanup(); cleanup = async () => {}; (await import("@/components/layout/overlayStack")).resetOverlayStack(); document.body.innerHTML = ""; });
afterAll(async () => { await GlobalRegistrator.unregister(); });

const QUESTION = "¿Descartar los cambios?";
const FORMS = [
  { form: "payment", open: "Registrar pago", field: "#invoice-payment-amount", typed: "100.00", save: "Registrar pago" },
  { form: "correction", open: "Corregir factura", field: "#invoice-correction-reason", typed: "Monto equivocado", save: "Preparar corrección" },
  { form: "delivery", open: "Preparar entrega", field: "#invoice-recipient", typed: "otra@example.test", save: "Guardar preparación" },
] as const;

async function mount(width: number) {
  (window as unknown as { happyDOM: { setWindowSize: (size: { width: number; height: number }) => void } }).happyDOM.setWindowSize({ width, height: 900 });
  const { act } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const { I18nextProvider } = await import("react-i18next");
  const { BusinessContext } = await import("@/components/business-app/BusinessWorkspace");
  const { default: InvoicingPreview } = await import("@/components/business-app/invoicing/InvoicingPreview");
  const i18n = await translate("es-419");
  let guard: PanelGuard | null = null;
  const context = { chosen: { space_id: crypto.randomUUID(), name: "Negocio de muestra" }, panel: { kind: "invoicing" }, openPanel: () => undefined, guardPanel: (next: PanelGuard) => { guard = next; return () => { guard = null; }; } } as unknown as BusinessContextValue;
  const host = document.createElement("div"); document.body.append(host);
  const root = createRoot(host);
  await act(async () => { root.render(<I18nextProvider i18n={i18n}><BusinessContext.Provider value={context}><InvoicingPreview currency="DOP" /></BusinessContext.Provider></I18nextProvider>); });
  cleanup = async () => { await act(async () => root.unmount()); host.remove(); };
  const press = (node: HTMLElement | null | undefined, name: string) => { assert.ok(node, `missing ${name}`); return act(async () => node.click()); };
  const click = (text: string) => press([...document.querySelectorAll<HTMLButtonElement>("button")].filter(node => !node.closest("[hidden]")).findLast(node => node.textContent?.trim() === text), text);
  const phone = width < 1024;
  return {
    act, click, phone,
    guard: () => guard,
    type: (selector: string, value: string) => { const input = document.querySelector<HTMLInputElement>(selector); assert.ok(input, selector); return act(async () => { Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, value); input.dispatchEvent(new Event("input", { bubbles: true })); }); },
    value: (selector: string) => document.querySelector<HTMLInputElement>(selector)?.value ?? null,
    openInvoice: (name: string) => press(phone
      ? [...document.querySelectorAll<HTMLButtonElement>('[class*="phoneList"] > button')].find(node => node.textContent?.includes(name))
      : [...document.querySelectorAll("tbody tr")].find(node => node.textContent?.includes(name))?.querySelector<HTMLButtonElement>("button"), name),
    /** The number of the open invoice, or the title of the form over it. */
    title: () => { const title = document.querySelector('[data-testid="side-drawer"] h2, [role="dialog"] h2'); return (title?.querySelector(".sr-only") ?? title)?.textContent?.trim() ?? null; },
    close: () => press([...document.querySelectorAll<HTMLButtonElement>('button[aria-label="Cerrar"]')].filter(node => node.querySelector("svg")).at(-1), "Cerrar"),
    systemBack: () => act(async () => { window.history.back(); await new Promise(resolve => setTimeout(resolve, 20)); }),
    question: () => document.querySelector('[role="alertdialog"] h2')?.textContent ?? null,
  };
}
type Page = Awaited<ReturnType<typeof mount>>;

const WAYS: { way: string; go: (page: Page) => Promise<unknown>; lands: string | null; widths: readonly number[] }[] = [
  { way: "the X", go: page => page.close(), lands: null, widths: [1440, 390] },
  { way: "the back button", go: page => page.click("Volver a la factura"), lands: "M-002", widths: [1440, 390] },
  { way: "system back", go: page => page.systemBack(), lands: null, widths: [390] },
  { way: "another invoice", go: page => page.openInvoice("Estudio Palma"), lands: "M-003", widths: [1440] },
];

for (const { form, open, field, typed } of FORMS) for (const { way, go, lands, widths } of WAYS) for (const width of widths) {
  test(`${form}: ${way} asks over typed work at ${width}px, and not over an untouched form`, async () => {
    const page = await mount(width);
    await page.openInvoice("Colmado Aurora"); await page.click(open);
    assert.ok(page.value(field) !== null, "the form is open");
    await go(page);
    assert.equal(page.question(), null, "nothing was typed"); assert.equal(page.title(), lands);

    if (lands !== "M-002") { if (lands) await page.close(); await page.openInvoice("Colmado Aurora"); }
    await page.click(open); await page.type(field, typed);
    for (let time = 1; time <= 2; time++) {
      await go(page);
      assert.equal(page.question(), QUESTION, `time ${time}`);
      await page.click("Seguir editando");
      assert.equal(page.question(), null); assert.equal(page.value(field), typed, "the typed work is still there");
    }
    await go(page); await page.click("Descartar cambios");
    assert.equal(page.question(), null); assert.equal(page.value(field), null); assert.equal(page.title(), lands);
    assert.equal(page.guard(), null);
  });
}

for (const { form, open, field, typed, save } of FORMS) {
  test(`${form}: a save goes back to the invoice, and closing it does not ask`, async () => {
    const page = await mount(1440);
    await page.openInvoice("Colmado Aurora"); await page.click(open); await page.type(field, typed);
    assert.ok(page.guard(), "another screen asks too");
    await page.click(save);
    assert.equal(page.question(), null); assert.equal(page.title(), "M-002"); assert.equal(page.guard(), null);
    await page.close();
    assert.equal(page.question(), null); assert.equal(page.title(), null);
  });

  test(`${form}: work typed and then erased is not work`, async () => {
    const page = await mount(1440);
    await page.openInvoice("Colmado Aurora"); await page.click(open);
    const before = page.value(field)!;
    await page.type(field, typed); await page.type(field, before); await page.close();
    assert.equal(page.question(), null); assert.equal(page.title(), null);
  });
}

test("every other way out of a typed payment asks too", async () => {
  const page = await mount(1440);
  await page.openInvoice("Colmado Aurora"); await page.click("Registrar pago"); await page.type("#invoice-payment-amount", "100.00");
  for (const way of ["Clientes", "Programadas", "Crear factura"]) { await page.click(way); assert.equal(page.question(), QUESTION, way); await page.click("Seguir editando"); }
  await page.openInvoice("Colmado Aurora");
  assert.equal(page.question(), null, "the invoice already open is not a way out");
  let left = false;
  await page.act(async () => page.guard()!({ kind: "overview" }, () => { left = true; }));
  assert.equal(left, false); await page.click("Descartar cambios");
  assert.equal(left, true); assert.equal(page.title(), "M-002"); assert.equal(page.value("#invoice-payment-amount"), null);
});

test("the Facturas toolbar ends as Clientes does: the named action, then the settings button", async () => {
  const page = await mount(1440);
  const end = () => {
    const settings = document.querySelector('[data-testid="invoicing-preview"] [data-testid$="view-options"]'); assert.ok(settings);
    const buttons = [...document.querySelectorAll('[data-testid="invoicing-preview"] button')], at = buttons.findIndex(button => settings.contains(button));
    return buttons[at - 1].textContent;
  };
  assert.equal(end(), "Crear factura");
  await page.click("Clientes");
  assert.equal(end(), "Agregar cliente");
});
