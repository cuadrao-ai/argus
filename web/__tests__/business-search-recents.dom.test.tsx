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
import type { BusinessDataSource } from "@/components/business-app/business-data";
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

const actions: BusinessActions = { create: [{ id: "upload_receipt", label: "Agregar", icon: Plus, run: () => undefined }], composer: [], starterEntries: [] };

type Overrides = Partial<BusinessDataSource>;

async function mount(overrides: Overrides = {}) {
  const source: BusinessDataSource = { ...createFixtureBusinessDataSource(), ...overrides };
  const i18n = i18next.createInstance();
  await i18n.init({ lng: "es-419", resources: { "es-419": { translation: spanish } } });
  function Harness() {
    const visibleSettings = useVisibleBusinessSettings(null, { live: false, invitations: false, emailAvailable: true });
    const search = useBusinessSearch({ visibleSettings, source, openPanel: () => undefined, actions, canAdd: true, scope: "own", canExport: true, openExport: () => undefined });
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
  const input = () => document.querySelector<HTMLInputElement>("input")!;
  const openSearch = async () => {
    const opener = document.querySelector<HTMLButtonElement>('[data-testid="opener"]')!;
    opener.focus();
    await act(async () => opener.click());
    await settle();
  };
  return { input, openSearch, unmount: () => act(async () => root.unmount()) };
}

async function settle(ms = 500) {
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, ms)); });
}

async function type(input: HTMLInputElement, value: string) {
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, value);
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
  await settle();
}

const group = (label: string) => document.querySelector(`[role="group"][aria-label="${label}"]`);
const click = async (target: Element | null) => { assert.ok(target); await act(async () => (target as HTMLButtonElement).click()); await settle(50); };

test("recents come from the server, one can be removed and all can be cleared", async () => {
  const removed: string[] = [];
  let cleared = 0;
  let rows = ["ferretería", "colmado", "láminas", "repuestos", "motor", "aceite"].map((q, index) => ({ id: `r${index + 1}`, q, searched_at: "2026-10-01T10:00:00Z" }));
  const view = await mount({
    searchRecents: async () => rows,
    removeSearchRecent: async (id) => { removed.push(id); rows = rows.filter((row) => row.id !== id); },
    clearSearchRecents: async () => { cleared++; rows = []; },
  });
  try {
    await view.openSearch();
    const shown = () => Array.from(group("Búsquedas recientes")?.querySelectorAll("[data-recent-search]") ?? []).map((row) => row.textContent);
    assert.deepEqual(shown(), ["ferretería", "colmado", "láminas", "repuestos", "motor"]);
    const nextRecent = group("Búsquedas recientes")?.querySelector('[data-search-key="recent:colmado"]');
    assert.equal(nextRecent?.querySelector("svg.lucide-history") !== null, true);
    await act(async () => nextRecent!.dispatchEvent(new MouseEvent("mouseover", { bubbles: true })));
    assert.equal(document.querySelector("[data-dossier-pane] p")?.textContent, "colmado");
    assert.equal(document.querySelector("[data-dossier-pane] svg.lucide-history") !== null, true);
    assert.equal(group("Búsquedas recientes")?.querySelectorAll("[data-recent-remove]").length, 5);
    await click(group("Búsquedas recientes")!.querySelector('[aria-label="Quitar «ferretería» de las búsquedas recientes"]'));
    assert.deepEqual(removed, ["r1"]);
    assert.deepEqual(shown(), ["colmado", "láminas", "repuestos", "motor", "aceite"]);
    await click(group("Búsquedas recientes")!.querySelector("[data-recent-clear]"));
    assert.equal(cleared, 1);
    assert.ok(group("Búsquedas recientes") === null);
  } finally { await view.unmount(); }
});

test("a backend without recents answers 404 and the browser keeps its own, quietly", async () => {
  const missing = async () => { throw Object.assign(new Error("missing"), { status: 404 }); };
  const view = await mount({ searchRecents: missing, addSearchRecent: missing, removeSearchRecent: missing, clearSearchRecents: missing });
  try {
    await view.openSearch();
    await type(view.input(), "ferreteria");
    await click(group(spanish.business.activity_feed.areas.documents)!.querySelector("[data-workspace-hit]"));
    await view.openSearch();
    const shown = () => Array.from(group("Búsquedas recientes")?.querySelectorAll("[data-recent-search]") ?? []).map((row) => row.textContent);
    assert.deepEqual(shown(), ["ferreteria"]);
    assert.ok(document.querySelector("[role=alert]") === null);
    await click(group("Búsquedas recientes")!.querySelector("[data-recent-remove]"));
    assert.ok(group("Búsquedas recientes") === null);
  } finally { await view.unmount(); }
});
