import assert from "node:assert/strict";
import { afterAll, afterEach, beforeAll, test } from "bun:test";
import type { ReactNode } from "react";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import type { BusinessContextValue, PanelGuard } from "@/components/business-app/BusinessWorkspace";
import type { InvoiceWorkspaceTransport } from "@/components/business-app/invoicing/ConnectedInvoicingWorkspace";
import { InvoiceProblem, type CustomerInput, type CustomerWrite, type ListedCustomer } from "@/lib/business-invoices-api";
import { getChosenGrant, setChosenGrant } from "@/lib/business-grant";
import { removeSessionStored } from "@/lib/browser-storage";
import { invoiceScope, savedCustomer } from "./fixtures/business-invoice-fixture";
import { keepOwnListSearch } from "./fixtures/own-list-search";
import { translate } from "./support/i18n-instance";

// Clientes is one set of components on two screens: the sample and the one connected to the server.

await keepOwnListSearch();
let cleanup = async () => {};
const chosenGrant = getChosenGrant();
beforeAll(() => { GlobalRegistrator.register({ url: "http://localhost/biz?view=invoicing&invoicePreview=seeded" }); (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true; });
afterEach(async () => { await cleanup(); cleanup = async () => {}; (await import("@/components/layout/overlayStack")).resetOverlayStack(); document.body.innerHTML = ""; setChosenGrant(chosenGrant); removeSessionStored("cuadrao:invoice_commands:v1"); });
afterAll(async () => { await GlobalRegistrator.unregister(); });

const customer = (n: number, data: Partial<CustomerInput> = {}, last_invoice: ListedCustomer["last_invoice"] = null): ListedCustomer => ({ ...savedCustomer(), id: `50000000-0000-4000-8000-${String(n).padStart(12, "0")}`, data: { ...savedCustomer().data, name: `Cliente ${n}`, ...data }, last_invoice });

/** The server's part of Clientes: it keeps what it is sent, tax ids as digits. */
function fakeServer(records: ListedCustomer[] = [customer(1), customer(2)]) {
  const writes: { id: string | null; key: string; body: CustomerWrite }[] = [];
  const reads: string[] = [];
  const server = {
    writes, reads, records,
    refuse: null as null | (() => Error),
    transport: {
      listCustomers: async (_scope, query) => { reads.push("customers"); const items = records.filter(record => record.archived === Boolean(query.archived)); return { items: structuredClone(items), total: items.length, page: 1, page_size: 25 }; },
      listInvoices: async () => ({ items: [], total: 0, page: 1, page_size: 25, stage_counts: {}, summaries: [], query_version: "v1", issuance_available: false }),
      getCustomer: async (_scope, id) => { reads.push(id); return structuredClone(records.find(record => record.id === id)!); },
      saveCustomer: async (_scope, id, key, body) => {
        writes.push({ id, key, body: structuredClone(body) });
        const refusal = server.refuse?.(); if (refusal) throw refusal;
        const at = records.findIndex(record => record.id === id);
        const data = { ...body.data, tax_id: body.data.tax_id.replaceAll("-", "") };
        const record = at < 0 ? customer(records.length + 1, data) : { ...records[at], version: records[at].version + 1, data, archived: body.archived };
        if (at < 0) records.push(record); else records[at] = record;
        return structuredClone(record);
      },
    } as Partial<InvoiceWorkspaceTransport> as InvoiceWorkspaceTransport,
  };
  return server;
}
const invalid = (field_errors: Record<string, string>) => () => new InvoiceProblem(422, "customer_invalid", field_errors);

async function mount(screen: "sample" | "connected", { width = 1440, server = fakeServer() } = {}) {
  (window as unknown as { happyDOM: { setWindowSize: (size: { width: number; height: number }) => void } }).happyDOM.setWindowSize({ width, height: 900 });
  const { act } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const { I18nextProvider } = await import("react-i18next");
  const { BusinessContext } = await import("@/components/business-app/BusinessWorkspace");
  const { default: InvoicingPreview } = await import("@/components/business-app/invoicing/InvoicingPreview");
  const { default: Connected } = await import("@/components/business-app/invoicing/ConnectedInvoicingWorkspace");
  const i18n = await translate("es-419");
  setChosenGrant(invoiceScope.grantId);
  let guard: PanelGuard | null = null;
  const context = { chosen: { space_id: crypto.randomUUID(), name: "Negocio de muestra" }, panel: { kind: "invoicing" }, openPanel: () => undefined, guardPanel: (next: PanelGuard) => { guard = next; return () => { guard = null; }; } } as unknown as BusinessContextValue;
  const view: ReactNode = screen === "sample" ? <InvoicingPreview currency="DOP" /> : <Connected scope={invoiceScope} business="Negocio de muestra" capabilities={{ prepare: true, issue: false, download: true }} currency="DOP" transport={server.transport} />;
  const host = document.createElement("div"); document.body.append(host);
  const root = createRoot(host);
  await act(async () => { root.render(<I18nextProvider i18n={i18n}><BusinessContext.Provider value={context}>{view}</BusinessContext.Provider></I18nextProvider>); });
  cleanup = async () => { await act(async () => root.unmount()); host.remove(); };
  const press = (node: HTMLElement | null | undefined, name: string) => { assert.ok(node, `missing ${name}`); return act(async () => node.click()); };
  const button = (text: string) => [...document.querySelectorAll<HTMLButtonElement>("button")].filter(node => !node.closest("[hidden]")).find(node => node.textContent?.trim() === text);
  const click = (text: string) => press(button(text), text);
  const field = (key: string) => document.querySelector<HTMLInputElement>(`#customer-${key}`);
  const type = (key: string, value: string) => { const input = field(key); assert.ok(input, key); return act(async () => { Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, value); input.dispatchEvent(new Event("input", { bubbles: true })); }); };
  const rows = () => [...document.querySelectorAll<HTMLElement>('[data-testid="customers-view"] tbody tr')];
  const page = {
    server, act, button, click, field, type, rows,
    guard: () => guard,
    errorOf: (key: string) => document.querySelector(`#customer-${key}-note`)?.textContent,
    openRow: (index: number) => press(rows()[index]?.querySelector("button"), `row ${index}`),
    closePanel: () => press([...document.querySelectorAll<HTMLButtonElement>('button[aria-label="Cerrar"]')].filter(node => node.querySelector("svg") && !node.closest("[hidden]")).at(-1), "Cerrar"),
    tray: () => document.querySelector<HTMLElement>('[data-testid="side-drawer"]'),
    question: () => document.querySelector('[role="alertdialog"]')?.textContent ?? null,
    headings: () => [...document.querySelectorAll('[data-testid="customers-view"] thead th')].map(node => node.textContent),
  };
  await click("Clientes");
  return page;
}
const SCREENS = ["sample", "connected"] as const;

for (const screen of SCREENS) {
  test(`${screen}: Agregar cliente is a short dialog that starts on the name and holds five fields`, async () => {
    const page = await mount(screen);
    await page.click("Agregar cliente");
    const dialog = document.querySelector('[data-testid="customer-dialog"]'); assert.ok(dialog);
    assert.equal(dialog.querySelector("h2")?.textContent, "Agregar cliente");
    assert.equal(document.activeElement?.id, "customer-name");
    assert.deepEqual([...dialog.querySelectorAll("label")].map(node => node.textContent), ["Nombre del cliente", "Correo electrónico · Opcional", "Teléfono o WhatsApp · Opcional", "Identificación fiscal · Opcional", "Dirección · Opcional"]);
    for (const gone of ["Activos", "Datos del cliente", "Se guarda solo en esta vista local"]) assert.equal(dialog.textContent?.includes(gone), false, gone);
    assert.ok(page.button("Guardar cliente")?.closest("form") === null, "the button sits outside the fields that scroll");
    await page.click("Guardar cliente");
    assert.equal(page.errorOf("name"), "Completa este dato.");
    assert.equal(document.activeElement?.id, "customer-name");
  });

  test(`${screen}: a saved customer opens beside the list`, async () => {
    const page = await mount(screen);
    const before = page.rows().length;
    await page.click("Agregar cliente"); await page.type("name", "Zulma Peña"); await page.type("phone", "809 555 0100"); await page.click("Guardar cliente");
    assert.ok(document.querySelector('[data-testid="customer-dialog"]') === null);
    assert.equal(page.tray()?.querySelector("h2")?.textContent, "Zulma Peña");
    assert.ok(page.tray()?.textContent?.includes("809 555 0100"));
    assert.equal(page.rows().length, before + 1);
  });

  for (const width of [1440, 390]) for (const [start, open] of [["add", (page: Awaited<ReturnType<typeof mount>>) => page.click("Agregar cliente")], ["edit", async (page: Awaited<ReturnType<typeof mount>>) => { await page.openRow(0); await page.click("Editar cliente"); }]] as const) {
    test(`${screen}: closing the ${start} form with typed work asks first at ${width}px`, async () => {
      const page = await mount(screen, { width });
      await open(page); await page.type("name", "Trabajo sin guardar"); await page.closePanel();
      assert.equal(page.question(), "¿Descartar los cambios?Los cambios de esta sección no se han guardado.Seguir editandoDescartar cambios");
      await page.click("Seguir editando");
      assert.equal(page.field("name")?.value, "Trabajo sin guardar");
      await page.closePanel(); await page.click("Descartar cambios");
      assert.ok(page.field("name") === null); assert.equal(page.question(), null);
      assert.equal(page.server.writes.length, 0);
    });
  }

  test(`${screen}: the tray leaves the list usable, and a switch asks only over typed work`, async () => {
    const page = await mount(screen);
    const names = page.rows().map(row => row.querySelector("strong")?.textContent);
    await page.openRow(0);
    assert.equal(page.tray()?.getAttribute("role"), "region"); assert.equal(page.tray()?.dataset.width, "record");
    assert.equal(page.tray()?.querySelector("h2")?.textContent, names[0]);
    for (const filter of ["Activos", "Archivados"]) assert.equal(page.tray()?.textContent?.includes(filter), false, filter);
    await page.openRow(1);
    assert.equal(page.tray()?.querySelector("h2")?.textContent, names[1]); assert.equal(page.question(), null);
    assert.deepEqual(page.rows().map(row => row.dataset.selected).slice(0, 2), ["false", "true"]);
    await page.click("Editar cliente"); assert.equal(document.activeElement?.id, "customer-name");
    await page.type("address", "Calle 4"); await page.openRow(0);
    assert.ok(page.question()); await page.click("Seguir editando");
    assert.equal(page.field("address")?.value, "Calle 4");
    await page.openRow(0); await page.click("Descartar cambios");
    assert.equal(page.tray()?.querySelector("h2")?.textContent, names[0]); assert.ok(page.field("address") === null);
    assert.equal(page.server.writes.length, 0);
  });

  test(`${screen}: closing right after the last key still asks`, async () => {
    const page = await mount(screen);
    await page.click("Agregar cliente");
    const input = page.field("name"); assert.ok(input);
    const close = [...document.querySelectorAll<HTMLButtonElement>('[data-testid="customer-dialog"] button[aria-label="Cerrar"]')][0]; assert.ok(close);
    const env = globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean };
    env.IS_REACT_ACT_ENVIRONMENT = false;
    try {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, "A");
      input.dispatchEvent(new Event("input", { bubbles: true }));
      // The key is drawn; nothing that React left for a later task has run.
      for (let turn = 0; turn < 5; turn++) await Promise.resolve();
      close.click();
      await new Promise(resolve => setTimeout(resolve, 50));
    } finally { env.IS_REACT_ACT_ENVIRONMENT = true; }
    assert.ok(page.question()); assert.equal(page.field("name")?.value, "A");
  });

  test(`${screen}: every other way out of typed work asks too`, async () => {
    const page = await mount(screen);
    assert.equal(page.guard(), null);
    await page.openRow(0); await page.click("Editar cliente"); await page.type("address", "Calle 4");
    for (const way of ["Facturas", "Agregar cliente", "Cancelar"]) { await page.click(way); assert.ok(page.question(), way); await page.click("Seguir editando"); }
    let left = false;
    await page.act(async () => page.guard()!({ kind: "overview" }, () => { left = true; }));
    assert.equal(left, false); await page.click("Descartar cambios");
    assert.equal(left, true); assert.equal(page.guard(), null);
  });

  test(`${screen}: the round settings button ends the toolbar and shows columns without a row height`, async () => {
    const page = await mount(screen);
    const settings = () => document.querySelector<HTMLButtonElement>('[data-testid="transacciones-view-options"]');
    const main = page.button("Agregar cliente"); assert.ok(main);
    assert.equal(settings()?.compareDocumentPosition(main), Node.DOCUMENT_POSITION_PRECEDING);
    assert.ok(page.button("Ajustes") === undefined);
    const before = page.headings();
    await page.act(async () => settings()!.click());
    const menu = document.querySelector('[role="dialog"]'); assert.ok(menu);
    assert.equal(menu.textContent?.includes("Altura"), false);
    const toggle = (key: string) => page.act(async () => menu.querySelector<HTMLInputElement>(`[data-column-setting="${key}"] input`)!.click());
    await toggle("created"); assert.deepEqual(page.headings(), [...before, "Fecha de creación"]);
    await toggle("customer"); assert.deepEqual(page.headings(), [...before.slice(1), "Fecha de creación"]);
    assert.ok(page.rows()[0].querySelector("td:first-child button")?.getAttribute("aria-label"), "the row still opens, by name");
    await page.click("Restaurar valores iniciales"); assert.deepEqual(page.headings(), before);
  });

  test(`${screen}: archiving asks once and the other list restores it`, async () => {
    const page = await mount(screen);
    const before = page.rows().length;
    await page.openRow(0); await page.click("Archivar cliente"); await page.click("Confirmar archivo");
    assert.equal(page.rows().length, before - 1);
    await page.closePanel();
    const archived = [...document.querySelectorAll<HTMLButtonElement>('[data-testid="customers-view"] button')].find(node => node.textContent?.startsWith("Archivados")); assert.ok(archived);
    await page.act(async () => archived.click());
    assert.equal(page.rows().length, 1);
    await page.openRow(0); await page.click("Restaurar cliente");
    assert.equal(page.rows().length, 0);
  });
}

test("one customer is counted in the singular", async () => {
  await mount("connected", { server: fakeServer([customer(1)]) });
  assert.equal(document.querySelector('[data-testid="records-count"]')?.textContent, "1–1 de 1 cliente");
  const en = await translate("en");
  const words = (count: number) => en.t("business.invoicing_preview.customers_count", { from: 1, to: count, count });
  assert.deepEqual([words(1), words(3)], ["1–1 of 1 customer", "1–3 of 3 customers"]);
});

test("the connected list offers only the columns the server fills, read with the page", async () => {
  const page = await mount("connected", { server: fakeServer([customer(1, {}, { number: "E320000000044", issued_on: "2026-12-04" }), customer(2)]) });
  assert.deepEqual(page.headings(), ["Cliente", "Última factura"]);
  assert.ok(page.rows()[0].textContent?.includes("E320000000044")); assert.ok(page.rows()[0].textContent?.includes("2026"));
  assert.equal(page.rows()[1].querySelector("td:last-child")?.textContent, "-");
  assert.deepEqual(page.server.reads, ["customers"]);
  assert.equal(document.querySelector('[data-testid="records-count"]')?.textContent, "1–2 de 2 clientes");
  await page.act(async () => document.querySelector<HTMLButtonElement>('[data-testid="transacciones-view-options"]')!.click());
  assert.deepEqual([...document.querySelectorAll<HTMLElement>("[data-column-setting]")].map(node => node.dataset.columnSetting), ["customer", "last_invoice", "created"]);
});

test("an empty customer list shows one way to add and no count of nothing", async () => {
  const page = await mount("connected", { server: fakeServer([]) });
  assert.equal([...document.querySelectorAll("button")].filter(node => node.textContent?.trim() === "Agregar cliente").length, 1);
  assert.ok(document.querySelector('[data-testid="records-count"]') === null);
  assert.deepEqual(page.server.reads, ["customers"]);
});

test("an RNC typed with dashes saves through the connected screen", async () => {
  const page = await mount("connected");
  await page.openRow(0); await page.click("Editar cliente"); await page.type("taxId", "1-31-79389-1"); await page.click("Guardar cliente");
  assert.equal(page.server.writes[0].body.data.tax_id, "1-31-79389-1"); assert.equal(page.server.writes[0].body.expected_version, 1);
  assert.equal(page.server.records[0].data.tax_id, "131793891");
  assert.ok(page.tray()?.textContent?.includes("1-31-79389-1")); assert.ok(page.field("taxId") === null);
});

for (const [code, words] of [
  ["phone_length", "Escribe los 10 dígitos del número, incluido el código de área."],
  ["phone_empty", "Escribe los 10 dígitos del número, incluido el código de área."],
  ["phone_format", "Revisa el código de área y los demás dígitos del número."],
  ["phone_region", "Usa un número de República Dominicana o Estados Unidos."],
]) test(`the phone field shows the server's reason: ${code}`, async () => {
  const page = await mount("connected");
  page.server.refuse = invalid({ phone: code });
  await page.click("Agregar cliente"); await page.type("name", "Ana"); await page.type("phone", "809 555"); await page.click("Guardar cliente");
  assert.equal(page.errorOf("phone"), words); assert.equal(document.activeElement?.id, "customer-phone");
  assert.equal(document.querySelector('[data-testid="customer-dialog"]')?.textContent?.includes("Revisa los datos señalados"), false, "said once, at the field"); assert.equal(page.field("phone")?.getAttribute("aria-invalid"), "true");
  await page.click("Guardar cliente"); assert.equal(page.server.writes.length, 1, "the same refused value is not sent again");
  page.server.refuse = null;
  await page.type("phone", "809 555 0100"); await page.click("Guardar cliente");
  assert.equal(page.server.writes.length, 2); assert.equal(page.server.writes[1].body.data.phone, "809 555 0100");
});

test("an older value nobody touched goes back exactly as it came", async () => {
  const old = { email: "ventas arroba tienda", phone: " ext. 12 ", tax_id: "12-34", notes: "Nota guardada" };
  const page = await mount("connected", { server: fakeServer([customer(1, old)]) });
  await page.openRow(0); await page.click("Editar cliente"); await page.type("address", " Calle 4 "); await page.click("Guardar cliente");
  assert.deepEqual(page.server.writes.map(write => write.body.data), [{ ...old, name: "Cliente 1", address: "Calle 4" }]);
  await page.click("Editar cliente"); await page.type("email", "otra vez mal"); await page.click("Guardar cliente");
  assert.equal(page.server.writes.length, 1); assert.equal(page.errorOf("email"), "Ingresa un correo válido.");
});

test("an edit whose answer was lost comes back as the same edit, never a new customer", async () => {
  const server = fakeServer([customer(1)]);
  const page = await mount("connected", { server });
  server.refuse = () => new TypeError("synthetic lost answer");
  await page.openRow(0); await page.click("Editar cliente"); await page.type("name", "Nombre nuevo"); await page.click("Guardar cliente");
  await cleanup();
  const again = await mount("connected", { server });
  assert.equal(again.field("name")?.value, "Nombre nuevo");
  server.refuse = () => new InvoiceProblem(409, "customer_version_conflict");
  await again.click("Reintentar la misma solicitud"); await again.click("Recargar datos");
  server.refuse = null;
  await again.click("Guardar cliente");
  assert.deepEqual(server.writes.map(write => write.id), Array.from({ length: 3 }, () => server.records[0].id));
  assert.equal(server.records.length, 1); assert.equal(server.records[0].data.name, "Nombre nuevo");
});

test("one customer's refusal does not follow to the next one", async () => {
  const page = await mount("connected");
  page.server.refuse = () => new InvoiceProblem(409, "customer_version_conflict");
  await page.openRow(0); await page.click("Editar cliente"); await page.type("email", "a@b.do"); await page.click("Guardar cliente");
  assert.ok(page.tray()?.querySelector('[role="alert"]'));
  await page.openRow(1); await page.click("Descartar cambios");
  assert.equal(page.tray()?.querySelector("h2")?.textContent, "Cliente 2"); assert.ok(page.tray()?.querySelector('[role="alert"]') === null);
});
