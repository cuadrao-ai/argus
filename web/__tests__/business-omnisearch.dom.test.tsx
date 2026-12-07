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
import { useVisibleBusinessSettings } from "@/components/business-app/useVisibleBusinessSettings";
import { useBusinessSearch } from "@/components/business-app/useBusinessSearch";
import type { BusinessActions } from "@/components/business-app/business-actions";
import type { BusinessPanelState } from "@/components/business-app/BusinessWorkspace";
import spanish from "@/public/locales/es-419/common.json";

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
    const grant = { space_id: "demo", grant_id: "demo", name: "Demo", role: "owner" as const, capabilities: [], permissions: canManage ? ["manage" as const] : [] };
    const visibleSettings = useVisibleBusinessSettings(grant, { live: false, invitations: false, emailAvailable: true });
    const search = useBusinessSearch({ visibleSettings, source, openPanel: (panel) => opened.push(panel), actions, canAdd: true, scope: "own", canExport, openExport: () => opened.push("export") });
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

test("the desktop window opens at its final size and keeps it across a query", async () => {
  const view = await mount();
  const classes = () => document.querySelector('[data-testid="workspace-search-panel"]')?.className ?? "";
  try {
    await view.openSearch();
    const initial = classes();
    assert.ok(initial.includes("w-[1040px]") && initial.includes("h-[720px]"));
    await type(view.input(), "ferreteria");
    assert.equal(classes(), initial);
  } finally { await view.unmount(); }
});

test("on focus the search is not empty: it names what it reads and offers every screen and action, with a badge each", async () => {
  const view = await mount();
  try {
    await view.openSearch();
    assert.equal(view.input().placeholder, "Busca comercio, monto o nota");
    assert.deepEqual(rows("Ir a"), []);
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
    const receipts = rows(spanish.business.activity_feed.areas.documents);
    assert.ok(receipts.length > 0 && receipts.every((row) => row.includes(spanish.business.document_delete.unnamed)), `receipt rows: ${receipts}`);
    const active = document.querySelector<HTMLButtonElement>('[data-workspace-group="documents"] [aria-pressed="true"]');
    assert.ok(active);
    await act(async () => active.click());
    assert.deepEqual(view.opened, [{ kind: "receipt", receiptId: "rcpt-ferreteria", list: "inbox" }]);

    await view.openSearch();
    await type(view.input(), "corriente");
    assert.deepEqual(rows("Cuentas"), ["Cuenta corrienteCuenta"]);
    assert.ok(group("Cuentas")!.querySelector("button") === null);
  } finally { await view.unmount(); }
});

test("a search that led to a record comes back as a recent search, and one click fills the bar", async () => {
  const view = await mount();
  try {
    await view.openSearch();
    await type(view.input(), "ferreteria");
    await act(async () => group(spanish.business.activity_feed.areas.documents)!.querySelector("button")!.dispatchEvent(new MouseEvent("click", { bubbles: true, detail: 0 })));
    await view.openSearch();
    assert.deepEqual(Array.from(group("Búsquedas recientes")!.querySelectorAll("[data-recent-search]")).map((row) => row.textContent), ["ferreteria"]);
    await act(async () => (group("Búsquedas recientes")!.querySelector("[data-recent-search]") as HTMLButtonElement).click());
    await settle();
    assert.equal(view.input().value, "ferreteria");
    assert.ok(rows(spanish.business.activity_feed.areas.documents).length > 0, "the filled query searches");
  } finally { await view.unmount(); }
});

test("Acceso is offered only to someone who manages the Business", async () => {
  const view = await mount(true, false);
  try {
    await view.openSearch();
    assert.deepEqual(rows("Ir a"), []);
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

test("the search has a dim scrim and no blur or shadow", async () => {
  const view = await mount();
  try {
    await view.openSearch();
    const backdrop = document.querySelector<HTMLButtonElement>('button[tabindex="-1"]')!;
    assert.ok(!/blur|shadow/.test(backdrop.className) && /bg-/.test(backdrop.className), backdrop.className);
  } finally { await view.unmount(); }
});

test("phone fills the viewport without a preview, while tablet keeps the fitting desktop pane", async () => {
  const viewport = (window as unknown as { happyDOM: { setViewport: (size: { width: number; height: number }) => void } }).happyDOM;
  try {
    for (const [width, pane] of [[390, false], [900, true]] as const) {
      viewport.setViewport({ width, height: 844 });
      const view = await mount();
      try {
        await view.openSearch();
        const window_ = document.querySelector<HTMLElement>('[data-testid="workspace-search-panel"]')!;
        assert.equal(document.querySelector("[data-dossier-pane]") !== null, pane);
        assert.equal(window_.className.includes("h-[100dvh]"), !pane);
        if (pane) assert.equal(window_.style.width, "868px");
      } finally { await view.unmount(); }
    }
  } finally { viewport.setViewport({ width: 1024, height: 768 }); }
});

test("dark mode uses palette and pane colours explicitly, without inversion", async () => {
  const view = await mount();
  document.documentElement.classList.add("dark");
  try {
    await view.openSearch();
    const panel = document.querySelector('[data-testid="workspace-search-panel"]');
    const aside = document.querySelector("[data-dossier-pane]");
    assert.ok(panel?.className.includes("dark:bg-"));
    assert.ok(aside?.className.includes("dark:bg-"));
    assert.equal(panel?.className.includes("invert"), false);
  } finally {
    document.documentElement.classList.remove("dark");
    await view.unmount();
  }
});
