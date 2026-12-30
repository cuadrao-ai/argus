import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { test } from "bun:test";
import { InvoiceProblem } from "@/lib/business-invoices-api";
import { SCREENS, customer, fakeServer, mount, registerCustomerPage, type CustomerPage } from "./fixtures/customer-page";
import { translate } from "./support/i18n-instance";

await registerCustomerPage();

const DISCARD = "¿Descartar los cambios?Los cambios de esta sección no se han guardado.Seguir editandoDescartar cambios";
const ARCHIVE_HELP = "Este cliente dejará de aparecer al elegir clientes para nuevas facturas. Sus borradores, facturas y pagos se conservan. Puedes restaurarlo desde Archivados.";
const menu = () => [...document.querySelectorAll<HTMLElement>('[role="menu"]:not([hidden]) [role="menuitem"]')].map(node => node.textContent);
const askToArchive = async (page: CustomerPage) => { await page.openMore(); await page.click("Archivar cliente"); };
const archive = async (page: CustomerPage) => { await askToArchive(page); await page.click("Archivar cliente", page.question()); };
const layerDown = async (page: CustomerPage, key: string) => page.act(async () => { document.activeElement!.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true })); });

for (const screen of SCREENS) {
  test(`${screen}: a saved customer opens beside the list with its notice`, async () => {
    const page = await mount(screen);
    const before = page.rows().length;
    await page.click("Agregar cliente"); await page.type("name", "Zulma Peña"); await page.type("taxId", "131793891"); await page.type("phone", "+1 809 555 0100"); await page.type("email", "zulma@example.test"); await page.click("Guardar cliente");
    assert.ok(document.querySelector('[data-testid="customer-dialog"]') === null);
    assert.equal(page.tray()?.querySelector("h2")?.textContent, "Zulma Peña");
    assert.deepEqual(page.facts(), [["RNC", "1-31-79389-1"], ["Teléfono o WhatsApp", "+1 809 555 0100"], ["Correo electrónico", "zulma@example.test"], ["Dirección", "-"]]);
    assert.deepEqual(page.notices(), ["Cliente guardado en este negocio."]);
    assert.equal(page.rows().length, before + 1);
  });

  test(`${screen}: a customer saved from Archivados or from a search shows in Activos`, async () => {
    const page = await mount(screen);
    await page.tab("Archivados"); await page.type("search", "nadie");
    await page.click("Agregar cliente"); await page.type("name", "Zulma Peña"); await page.click("Guardar cliente");
    assert.deepEqual(page.tabs(), [["Activos", "true"], ["Archivados", "false"]]);
    assert.equal(page.field("search")?.value, ""); assert.ok(page.names().includes("Zulma Peña"));
  });

  test(`${screen}: the open customer has Más at the left and one green button, and nothing to press above them`, async () => {
    const page = await mount(screen, { server: fakeServer([customer(1, { tax_id: "00112345678", phone: "" }), customer(2)]) });
    await page.openRow();
    const tray = page.tray()!;
    assert.equal(tray.querySelector("h3")?.textContent, "Datos del cliente");
    assert.ok(tray.textContent?.includes("Los cambios del cliente se usan al elegirlo de nuevo. Las facturas guardadas conservan sus datos originales."));
    assert.deepEqual(page.footer(), ["Más", "Editar"]);
    if (screen === "connected") {
      assert.deepEqual(page.facts().slice(0, 2), [["Cédula", "001-1234567-8"], ["Teléfono o WhatsApp", "-"]]);
      assert.equal(tray.querySelectorAll('[data-testid="customer-dossier"] button').length, 0);
    }
    await page.openMore();
    assert.deepEqual(menu(), ["Archivar cliente"]);
    await layerDown(page, "Escape");
    assert.deepEqual(menu(), []); assert.ok(page.tray(), "Escape closes the menu, not the customer");
  });

  test(`${screen}: archiving asks in the app's window, and every way to say no changes nothing`, async () => {
    const page = await mount(screen);
    const [name] = page.names();
    await page.openRow(); await askToArchive(page);
    const window = page.question()!;
    assert.equal(window.querySelector("h2")?.textContent, `¿Archivar a ${name}?`); assert.ok(window.textContent?.includes(ARCHIVE_HELP));
    assert.equal(document.activeElement?.textContent, "Cancelar");
    assert.equal(page.button("Archivar cliente", window)?.style.backgroundColor, "", "green: nothing is deleted");
    await page.click("Cancelar", window); assert.ok(page.question() === null);
    await askToArchive(page); await layerDown(page, "Escape"); assert.ok(page.question() === null);
    await askToArchive(page); await page.press(page.question()!.parentElement!.querySelector<HTMLElement>('button[tabindex="-1"]'), "the shade");
    assert.ok(page.question() === null); assert.equal(page.tray()?.querySelector("h2")?.textContent, name);
    assert.ok(page.names().includes(name)); assert.equal(page.server.writes.length, 0);
  });

  test(`${screen}: an archived customer closes, leaves the list and can come back from the notice`, async () => {
    const page = await mount(screen);
    const names = page.names();
    await page.openRow(); await archive(page);
    assert.ok(page.question() === null); assert.ok(page.tray() === null); assert.deepEqual(page.names(), names.slice(1));
    assert.deepEqual(page.notices(), ["Cliente archivado."]);
    await page.noticeAction("Deshacer");
    assert.deepEqual([...page.names()].sort(), [...names].sort()); assert.deepEqual(page.notices(), [], "it comes back without a second notice");
  });

  test(`${screen}: an archived customer only offers Restaurar, and gets its actions back`, async () => {
    const page = await mount(screen);
    const [name] = page.names();
    await page.openRow(); await archive(page); await page.tab("Archivados");
    assert.deepEqual(page.names(), [name]);
    await page.openRow();
    assert.deepEqual(page.footer(), ["Restaurar"]);
    await page.click("Restaurar", page.tray());
    assert.ok(page.notices().includes("Cliente restaurado.")); assert.deepEqual(page.names(), []);
    assert.deepEqual(page.footer(), ["Más", "Editar"]); assert.equal(page.tray()?.querySelector("h2")?.textContent, name);
  });

  for (const width of [1440, 390]) for (const [start, open] of [["add", (page: CustomerPage) => page.click("Agregar cliente")], ["edit", async (page: CustomerPage) => { await (width === 390 ? page.openCard() : page.openRow()); await page.click("Editar"); }]] as const) {
    test(`${screen}: closing the ${start} form with typed work asks first at ${width}px`, async () => {
      const page = await mount(screen, { width });
      await open(page); await page.type("name", "Trabajo sin guardar"); await page.closePanel();
      assert.equal(page.question()?.textContent, DISCARD);
      await page.click("Seguir editando");
      assert.equal(page.field("name")?.value, "Trabajo sin guardar");
      await page.closePanel(); await page.click("Descartar cambios");
      assert.ok(page.field("name") === null); assert.ok(page.question() === null);
      assert.equal(page.tray() !== null, start === "edit", "a saved customer goes back to its details");
      assert.equal(page.server.writes.length, 0);
    });
  }

  test(`${screen}: Cancelar goes back to the details as they were, and Escape with nothing typed closes`, async () => {
    const page = await mount(screen);
    await page.openRow(); const facts = page.facts();
    await page.click("Editar"); await page.type("address", "Calle 4"); await page.click("Cancelar", page.tray());
    assert.ok(page.question() === null); assert.ok(page.field("address") === null); assert.deepEqual(page.facts(), facts);
    assert.equal(document.activeElement?.textContent, "Editar"); assert.equal(page.server.writes.length, 0);
    await page.click("Agregar cliente"); await layerDown(page, "Escape");
    assert.ok(page.field("name") === null); assert.ok(page.question() === null);
  });

  test(`${screen}: the tray leaves the list usable, and a switch asks only over typed work`, async () => {
    const page = await mount(screen);
    const names = page.names();
    await page.openRow(0);
    assert.equal(page.tray()?.getAttribute("role"), "region"); assert.equal(page.tray()?.dataset.width, "record");
    assert.equal(page.tray()?.querySelector("h2")?.textContent, names[0]);
    await page.openRow(1);
    assert.equal(page.tray()?.querySelector("h2")?.textContent, names[1]); assert.ok(page.question() === null);
    assert.deepEqual(page.rows().map(row => row.dataset.selected).slice(0, 2), ["false", "true"]);
    await page.click("Editar"); assert.equal(document.activeElement?.id, "customer-name");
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
    await page.openRow(); await page.click("Editar"); await page.type("address", "Calle 4");
    for (const way of ["Facturas", "Agregar cliente"]) { await page.click(way); assert.ok(page.question(), way); await page.click("Seguir editando"); }
    let left = false;
    await page.act(async () => page.guard()!({ kind: "overview" }, () => { left = true; }));
    assert.equal(left, false); await page.click("Descartar cambios");
    assert.equal(left, true); assert.equal(page.guard(), null);
  });

  test(`${screen}: Activos and Archivados are tabs without a count, and the arrows walk them`, async () => {
    const page = await mount(screen);
    assert.deepEqual(page.tabs(), [["Activos", "true"], ["Archivados", "false"]]);
    const active = document.querySelector<HTMLElement>('[data-testid="customers-view"] [role="tab"]')!;
    active.focus(); await layerDown(page, "ArrowRight"); await page.settle();
    assert.deepEqual(page.tabs(), [["Activos", "false"], ["Archivados", "true"]]);
    const chosen = document.querySelector<HTMLElement>('[data-testid="customers-view"] [aria-selected="true"]')!;
    assert.equal(document.getElementById(chosen.getAttribute("aria-controls")!)?.getAttribute("aria-labelledby"), chosen.id);
    assert.ok(document.body.textContent?.includes("No hay clientes archivados"));
  });

  test(`${screen}: the round settings button ends the toolbar and shows columns without a row height`, async () => {
    const page = await mount(screen);
    const settings = () => document.querySelector<HTMLButtonElement>('[data-testid="transacciones-view-options"]');
    const main = page.button("Agregar cliente"); assert.ok(main);
    assert.equal(settings()?.compareDocumentPosition(main), Node.DOCUMENT_POSITION_PRECEDING);
    assert.ok(page.button("Ajustes") === undefined);
    const before = page.headings();
    await page.act(async () => settings()!.click());
    const list = document.querySelector('[role="dialog"]'); assert.ok(list);
    assert.equal(list.textContent?.includes("Altura"), false);
    const toggle = (key: string) => page.act(async () => list.querySelector<HTMLInputElement>(`[data-column-setting="${key}"] input`)!.click());
    await toggle("created"); assert.deepEqual(page.headings(), [...before, "Fecha de creación"]);
    await toggle("customer"); assert.deepEqual(page.headings(), [...before.slice(1), "Fecha de creación"]);
    assert.ok(page.rows()[0].querySelector("td:first-child button")?.getAttribute("aria-label"), "the row still opens, by name");
    await page.click("Restaurar valores iniciales"); assert.deepEqual(page.headings(), before);
  });

  test(`${screen}: on a phone the notice sits in the open customer, and in the page once it closes`, async () => {
    const page = await mount(screen, { width: 390 });
    await page.openCard(); await archive(page); await page.tab("Archivados"); await page.openCard(); await page.click("Restaurar", page.tray());
    const place = () => document.querySelector('[data-testid="toast"]')?.closest('[role="dialog"]') ?? null;
    assert.ok(page.notices().includes("Cliente restaurado.")); assert.ok(place() !== null, "over the sheet, where a person sees it");
    await page.closePanel();
    assert.ok(page.notices().includes("Cliente restaurado.")); assert.ok(place() === null);
  });
  test(`${screen}: a closed customer gives the keyboard back to its row, else to the row in its place`, async () => {
    const page = await mount(screen), focused = () => page.rows().findIndex(row => row.contains(document.activeElement));
    await page.press(page.rows()[1].querySelector("td:last-child") as HTMLElement, "the last cell of a row"); await page.closePanel();
    assert.equal(focused(), 1, "its own row");
    const next = page.names()[2] ?? page.names()[0];
    await page.openRow(1); await archive(page);
    assert.equal(page.names()[focused()], next, "the row that took its place");
  });
  test(`${screen}: when the last row left with its panel, the keyboard stays in the list`, async () => {
    const page = await mount(screen);
    await page.openRow(); await archive(page); await page.tab("Archivados"); await page.openRow(); await page.click("Restaurar", page.tray());
    assert.equal(page.rows().length, 0);
    await page.closePanel();
    assert.equal(document.activeElement?.getAttribute("role"), "tabpanel");
  });
  test(`${screen}: on a phone the button to add stands beside the title, once`, async () => {
    await mount(screen, { width: 390 });
    const title = [...document.querySelectorAll("h2")].find(node => node.textContent === "Facturación");
    assert.equal(title?.parentElement?.textContent, "FacturaciónAgregar cliente");
    assert.equal([...document.querySelectorAll("button")].filter(node => node.textContent?.trim() === "Agregar cliente").length, 1);
  });
}

test("under 360px wide each fact of the open customer has its value on its own row, under its label", () => {
  const css = readFileSync(resolve(import.meta.dir, "../components/business-app/invoicing/customers.module.css"), "utf8");
  const narrow = /@media \(max-width:359px\) \{((?:[^{}]*\{[^{}]*\})*)\s*\}/.exec(css)?.[1] ?? "";
  const rule = (name: string) => new RegExp(`\\.facts ${name} \\{([^}]*)\\}`).exec(narrow)?.[1] ?? "";
  assert.deepEqual([/flex-direction:column/.test(rule("> div")), /text-align:left/.test(rule("dd"))], [true, true]);
});

test("a row says how to reach the customer: the email, else the phone, else that there is nothing", async () => {
  await mount("connected", { server: fakeServer([customer(1, { email: "ventas@example.test", phone: "+1 809 555 0100", tax_id: "131793891" }), customer(2, { email: "", phone: "+1 849 555 0104", tax_id: "131793891" }), customer(3, { email: "", phone: "", tax_id: "131793891" })]) });
  assert.deepEqual([...document.querySelectorAll("tbody td:first-child small")].map(node => node.textContent), ["ventas@example.test", "+1 849 555 0104", "Sin datos de contacto"]);
});

test("a customer with no tax id names both, and an old one keeps its text", async () => {
  const page = await mount("connected", { server: fakeServer([customer(1, { tax_id: "" }), customer(2, { tax_id: "FR-AB12345" })]) });
  await page.openRow(0); assert.deepEqual(page.facts()[0], ["RNC o cédula", "-"]);
  await page.openRow(1); assert.deepEqual(page.facts()[0], ["RNC o cédula", "FR-AB12345"]);
});

test("a Lector reads a customer and has nothing to press", async () => {
  const page = await mount("connected", { prepare: false });
  assert.ok(page.button("Agregar cliente") === undefined);
  await page.openRow();
  assert.deepEqual(page.footer(), []); assert.ok(document.querySelector('[data-testid="customer-more"]') === null);
  assert.equal(page.facts().length, 4);
});

test("the archive window waits for the server, and one tap is one request", async () => {
  const page = await mount("connected"); let release = () => {};
  page.server.held = new Promise<void>(resolve => { release = resolve; });
  await page.openRow(); await archive(page);
  assert.equal(page.button("Archivar cliente", page.question())?.getAttribute("aria-busy"), "true"); assert.deepEqual(page.notices(), []);
  await page.click("Archivar cliente", page.question());
  release(); await page.settle();
  assert.ok(page.question() === null); assert.deepEqual(page.server.writes.map(write => write.body.archived), [true]);
});

test("an archive that failed says so in the open customer, which stays active", async () => {
  const page = await mount("connected");
  page.server.refuse = () => new TypeError("synthetic lost answer");
  await page.openRow(); await archive(page);
  assert.ok(page.question() === null); assert.deepEqual(page.notices(), []);
  assert.ok(page.tray()?.querySelector('[role="alert"]')); assert.equal(page.names().length, 2);
  page.server.refuse = null; await page.click("Reintentar la misma solicitud");
  assert.ok(page.tray() === null); assert.deepEqual(page.notices(), ["Cliente archivado."]);
  assert.equal(new Set(page.server.writes.map(write => write.key)).size, 1, "the same request, once more");
});

test("Deshacer that fails says so and tries the same request again", async () => {
  const page = await mount("connected");
  await page.openRow(); await archive(page);
  page.server.refuse = () => new TypeError("synthetic lost answer"); await page.noticeAction("Deshacer");
  assert.deepEqual(page.notices(), ["No pudimos deshacerlo."]);
  page.server.refuse = null; await page.noticeAction("Reintentar");
  assert.equal(page.names().length, 2); assert.equal(page.server.writes[1].key, page.server.writes[2].key);
});

test("Deshacer while another customer is being edited leaves that work alone", async () => {
  const page = await mount("connected");
  await page.openRow(0); await archive(page);
  await page.openRow(0); await page.click("Editar"); await page.type("address", "Calle 4"); await page.noticeAction("Deshacer");
  assert.equal(page.field("address")?.value, "Calle 4"); assert.equal(page.names().length, 2); assert.ok(page.question() === null);
});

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

test("a customer added at night shows the Dominican day, not the next one", async () => {
  const page = await mount("connected", { server: fakeServer([{ ...customer(1), created_at: "2026-12-05T01:30:00Z" }]) });
  await page.act(async () => document.querySelector<HTMLButtonElement>('[data-testid="transacciones-view-options"]')!.click());
  await page.act(async () => document.querySelector<HTMLInputElement>('[data-column-setting="created"] input[type="checkbox"]')!.click());
  assert.ok(page.rows()[0].textContent?.includes("4 Dic 2026"), page.rows()[0].textContent ?? "");
});

test("an empty customer list shows one way to add and no count of nothing", async () => {
  const page = await mount("connected", { server: fakeServer([]) });
  assert.equal([...document.querySelectorAll("button")].filter(node => node.textContent?.trim() === "Agregar cliente").length, 1);
  assert.ok(document.querySelector('[data-testid="records-count"]') === null);
  assert.deepEqual(page.server.reads, ["customers"]);
});

test("one customer's refusal does not follow to the next one", async () => {
  const page = await mount("connected");
  page.server.refuse = () => new InvoiceProblem(409, "customer_version_conflict");
  await page.openRow(0); await page.click("Editar"); await page.type("email", "a@b.do"); await page.click("Guardar cliente");
  assert.ok(page.tray()?.querySelector('[role="alert"]'));
  await page.openRow(1); await page.click("Descartar cambios");
  assert.equal(page.tray()?.querySelector("h2")?.textContent, "Cliente 2"); assert.ok(page.tray()?.querySelector('[role="alert"]') === null);
});
