import assert from "node:assert/strict";
import { afterAll, afterEach, beforeAll, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import { act, useState } from "react";
import { createRoot } from "react-dom/client";
import i18next from "i18next";
import { I18nextProvider } from "react-i18next";
import { Plus } from "lucide-react";
import { ChatWorkspaceProvider, type ChatWorkspace } from "@/components/chat/ChatWorkspace";
import BusinessSearchPalette from "@/components/sidebar/BusinessSearchPalette";
import { createFixtureBusinessDataSource } from "@/components/business-app/fixture-data";
import { useBusinessSearch } from "@/components/business-app/useBusinessSearch";
import type { BusinessActions } from "@/components/business-app/business-actions";
import type { BusinessPanelState } from "@/components/business-app/BusinessWorkspace";
import spanish from "@/public/locales/es-419/common.json";
import { businessSearchPlacement } from "@/components/sidebar/command-palette/paletteLayout";

beforeAll(() => {
  GlobalRegistrator.register({ url: "http://localhost/business" });
  Object.defineProperty(globalThis, "IS_REACT_ACT_ENVIRONMENT", { configurable: true, writable: true, value: true });
});
afterEach(async () => {
  (await import("@/components/layout/overlayStack")).resetOverlayStack();
  document.body.innerHTML = "";
  localStorage.clear();
});
afterAll(async () => { await GlobalRegistrator.unregister(); });

const added: string[] = [];
const actions: BusinessActions = { create: [{ id: "upload_receipt", label: "Agregar", icon: Plus, run: () => added.push("add") }], composer: [], starterEntries: [] };

async function mount(canExport = true, canManage = true) {
  const source = createFixtureBusinessDataSource();
  const i18n = i18next.createInstance();
  await i18n.init({ lng: "es-419", resources: { "es-419": { translation: spanish } } });
  const opened: (BusinessPanelState | "export")[] = [];
  function Harness() {
    const search = useBusinessSearch({ emailAvailable: true, source, accounts: [], openPanel: (panel) => opened.push(panel), actions, canAdd: true, scope: "own", canExport, canManage, openExport: () => opened.push("export") });
    const [open, setOpen] = useState(false);
    const workspace = { id: "business", conversationSurface: "business", chatAvailable: false, search } as unknown as ChatWorkspace;
    return (
      <ChatWorkspaceProvider value={workspace}>
        <button type="button" data-testid="opener" onClick={() => setOpen(true)}>Buscar</button>
        {open ? <BusinessSearchPalette onClose={() => setOpen(false)} initialQuery="" search={workspace.search!} /> : null}
      </ChatWorkspaceProvider>
    );
  }
  const host = document.createElement("div");
  document.body.appendChild(host);
  const root = createRoot(host);
  await act(async () => root.render(<I18nextProvider i18n={i18n}><Harness /></I18nextProvider>));
  const opener = () => document.querySelector<HTMLButtonElement>('[data-testid="opener"]')!;
  const input = () => document.querySelector<HTMLInputElement>("input")!;
  const openSearch = async () => {
    opener().focus();
    await act(async () => opener().click());
    await settle();
  };
  return { opened, opener, input, openSearch, unmount: () => act(async () => root.unmount()) };
}

async function settle(ms = 450) {
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, ms)); });
}

async function type(input: HTMLInputElement, value: string) {
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, value);
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
  await settle();
}

async function key(target: Element, name: string) {
  await act(async () => { target.dispatchEvent(new KeyboardEvent("keydown", { key: name, bubbles: true, cancelable: true })); });
}

const group = (label: string) => document.querySelector(`[role="group"][aria-label="${label}"]`);
const rows = (label: string) => Array.from(group(label)?.querySelectorAll("button, [data-testid=workspace-hit-static]") ?? []).map((row) => row.textContent ?? "");
const paletteText = () => (document.body.textContent ?? "") + Array.from(document.querySelectorAll("input")).map((field) => field.placeholder).join(" ");

test("Business search keeps its right edge under the field and expands left within the viewport", () => {
  const viewport = { width: 1440, height: 900 };
  const anchor = { right: 1220, bottom: 62 };
  const compact = businessSearchPlacement(viewport, anchor, "collapsed");
  const expanded = businessSearchPlacement(viewport, anchor, "expanded");
  assert.equal(compact.right, 220);
  assert.equal(expanded.right, 220);
  assert.equal(compact.top, 70);
  assert.equal(compact.width, 512);
  assert.equal(expanded.width, 1152);
  assert.ok(viewport.width - expanded.right - expanded.width >= 16);
  const narrow = businessSearchPlacement({ width: 720, height: 400 }, { right: 540, bottom: 62 }, "expanded");
  assert.equal(narrow.width, 524);
  assert.equal(narrow.maxHeight, 314);
});

test("Business search uses the field anchor and the stable header fallback on other screens", async () => {
  for (const selector of ["field", "fallback"]) {
    const anchor = document.createElement("div");
    if (selector === "field") anchor.dataset.testid = "header-search";
    else anchor.dataset.businessSearchAnchor = "";
    anchor.getBoundingClientRect = () => ({ right: 800, bottom: 62 }) as DOMRect;
    document.body.append(anchor);
    const view = await mount();
    try {
      await view.openSearch();
      const panel = document.querySelector<HTMLElement>('[data-testid="workspace-search-panel"]')!;
      assert.equal(panel.style.position, "fixed");
      assert.equal(panel.style.right, `${window.innerWidth - 800}px`);
      assert.equal(panel.style.top, "70px");
    } finally { await view.unmount(); anchor.remove(); }
  }
});

test("on focus the search is not empty: it names what it reads and offers every screen and action, with a badge each", async () => {
  const view = await mount();
  try {
    await view.openSearch();
    assert.equal(view.input().placeholder, "Busca comercio, monto o nota");
    assert.deepEqual(rows("Ir a"), ["InicioPantalla", "BandejaPantalla", "RegistrosPantalla", "NegocioPantalla", "AccesoPantalla", "RecepciónPantalla"]);
    assert.deepEqual(rows("Acciones"), ["AgregarAcción", "Exportar registrosAcción", "Copiar dirección de reenvíoAcción"]);
    assert.ok(!/Argus/.test(paletteText()), "no Argus words on a Business search");
  } finally { await view.unmount(); }
});

test("a member without the export permission is offered no Exportar in the search", async () => {
  const view = await mount(false);
  try {
    await view.openSearch();
    assert.deepEqual(rows("Acciones"), ["AgregarAcción", "Copiar dirección de reenvíoAcción"]);
    for (const query of ["exportar", "606"]) {
      await type(view.input(), query);
      assert.ok(!/Exportar/.test(paletteText()), `"${query}" finds no Exportar`);
    }
  } finally { await view.unmount(); }
});

test("screens and actions match the query without accents or case, and open where they live", async () => {
  const view = await mount();
  try {
    await view.openSearch();
    await type(view.input(), "REGÍSTRO");
    assert.deepEqual(rows("Ir a"), ["RegistrosPantalla"]);
    await type(view.input(), "EXPORTAR");
    assert.deepEqual(rows("Acciones"), ["Exportar registrosAcción"]);
    await type(view.input(), "dirección");
    assert.deepEqual(rows("Acciones"), ["Copiar dirección de reenvíoAcción"]);
    await type(view.input(), "equipo");
    assert.deepEqual(rows("Ir a"), ["AccesoPantalla"]);
    await act(async () => (group("Ir a")!.querySelector("button") as HTMLButtonElement).click());
    assert.deepEqual(view.opened, [{ kind: "business", tab: "equipo" }]);
    assert.ok(document.querySelector("input") === null, "opening a screen closes the search");
    await view.openSearch();
    await type(view.input(), "exportar");
    await act(async () => (group("Acciones")!.querySelector("button") as HTMLButtonElement).click());
    assert.equal(view.opened.at(-1), "export", "Exportar asks Registros for its export dialog");
    await view.openSearch();
    await type(view.input(), "correos");
    await act(async () => (group("Ir a")!.querySelector("button") as HTMLButtonElement).click());
    assert.deepEqual(view.opened.at(-1), { kind: "business", tab: "correo" }, "the email history lives in Correo de recibos");
  } finally { await view.unmount(); }
});

test("a forwarding address the browser will not copy opens Correo de recibos, and a copy that works stays where it is", async () => {
  const view = await mount();
  try {
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText: async () => { throw new Error("refused"); } } });
    document.execCommand = () => false;
    await view.openSearch();
    await type(view.input(), "dirección");
    await act(async () => (group("Acciones")!.querySelector("button") as HTMLButtonElement).click());
    await settle(50);
    assert.deepEqual(view.opened.at(-1), { kind: "business", tab: "correo" });

    const copied: string[] = [];
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText: async (value: string) => { copied.push(value); } } });
    const before = view.opened.length;
    await view.openSearch();
    await type(view.input(), "dirección");
    await act(async () => (group("Acciones")!.querySelector("button") as HTMLButtonElement).click());
    await settle(50);
    assert.equal(copied.length, 1);
    assert.equal(view.opened.length, before, "a copy that works opens nothing");
  } finally { await view.unmount(); }
});

test("record hits carry their kind, a receipt opens beside the Bandeja, and accounts show without a way to open", async () => {
  const view = await mount();
  try {
    await view.openSearch();
    await type(view.input(), "ferreteria");
    const receipts = rows("Recibos");
    assert.ok(receipts.length > 0 && receipts.every((row) => row.includes("Recibo")), `receipt rows: ${receipts}`);
    await key(view.input(), "ArrowDown");
    const focused = document.activeElement as HTMLElement;
    assert.ok(group("Recibos")?.contains(focused), "Down moves from the field to the first record");
    assert.ok(!focused.className.includes("outline-none") && focused.className.includes("focus-visible:outline"), "the active row shows a focus ring");
    await act(async () => focused.dispatchEvent(new MouseEvent("click", { bubbles: true, detail: 0 })));
    assert.deepEqual(view.opened, [{ kind: "receipt", receiptId: "rcpt-ferreteria", list: "inbox" }]);

    await view.openSearch();
    await type(view.input(), "corriente");
    assert.deepEqual(rows("Cuentas"), ["Cuenta corrienteDOPCuenta"]);
    assert.ok(group("Cuentas")!.querySelector("button") === null);
  } finally { await view.unmount(); }
});

test("a search that led to a record comes back as a recent search, and one click fills the bar", async () => {
  const view = await mount();
  try {
    await view.openSearch();
    await type(view.input(), "ferreteria");
    await act(async () => group("Recibos")!.querySelector("button")!.dispatchEvent(new MouseEvent("click", { bubbles: true, detail: 0 })));
    await view.openSearch();
    assert.deepEqual(Array.from(group("Búsquedas recientes")!.querySelectorAll("[data-recent-search]")).map((row) => row.textContent), ["ferreteria"]);
    await act(async () => (group("Búsquedas recientes")!.querySelector("[data-recent-search]") as HTMLButtonElement).click());
    await settle();
    assert.equal(view.input().value, "ferreteria");
    assert.ok(rows("Recibos").length > 0, "the filled query searches");
  } finally { await view.unmount(); }
});

test("Acceso is offered only to someone who manages the Business", async () => {
  const view = await mount(true, false);
  try {
    await view.openSearch();
    assert.deepEqual(rows("Ir a"), ["InicioPantalla", "BandejaPantalla", "RegistrosPantalla", "NegocioPantalla", "RecepciónPantalla"]);
    await type(view.input(), "equipo");
    assert.equal(rows("Ir a").includes("AccesoPantalla"), false, "typing its words does not find it either");
  } finally { await view.unmount(); }
});

test("zero results say so, say what to search by, and still offer the screens and actions", async () => {
  const view = await mount();
  try {
    await view.openSearch();
    await type(view.input(), "zzqx");
    const empty = document.querySelector('[data-testid="workspace-search-no-match"]');
    assert.ok(empty?.textContent?.includes("No encontramos nada con «zzqx»."));
    assert.ok(empty?.textContent?.includes("Busca por comercio, monto, categoría, cuenta o el texto de una nota."));
    assert.equal(rows("Ir a").length, 6);
    assert.ok(rows("Acciones").length >= 3);
    assert.ok(!/Argus|ticker/.test(paletteText()));
    await type(view.input(), "z");
    assert.ok(document.querySelector('[data-testid="workspace-search-no-match"]')?.textContent?.includes("Escribe al menos 3 letras"));
    assert.ok(!/Argus|ticker/.test(paletteText()));
  } finally { await view.unmount(); }
});

test("Escape closes the search and focus returns to the control that opened it", async () => {
  const view = await mount();
  try {
    await view.openSearch();
    assert.ok(document.activeElement === view.input());
    await key(view.input(), "Escape");
    assert.ok(document.querySelector("input") === null);
    assert.ok(document.activeElement === view.opener());
  } finally { await view.unmount(); }
});

test("the search sits as a flat sheet: no blur and no dimming behind it", async () => {
  const view = await mount();
  try {
    await view.openSearch();
    const backdrop = document.querySelector<HTMLButtonElement>('button[tabindex="-1"]')!;
    assert.ok(!/blur|bg-black/.test(backdrop.className), backdrop.className);
  } finally { await view.unmount(); }
});
