import assert from "node:assert/strict";
import { afterAll, beforeAll, mock, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import type { BandejaLabel, ReceiptActivityCounts, ReceiptSummary } from "@/lib/business-api";
import type { BusinessDataSource } from "@/components/business-app/business-data";
import { receptionRows, rowState, rowTitles, receptionTab, tabCount } from "./support/reception";

let search = "";
mock.module("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(search),
  useRouter: () => ({ push() {}, replace() {} }),
  usePathname: () => "/biz",
}));

beforeAll(() => {
  GlobalRegistrator.register({ url: "http://localhost/biz" });
  Object.defineProperty(globalThis, "IS_REACT_ACT_ENVIRONMENT", { configurable: true, writable: true, value: true });
});
afterAll(async () => { await GlobalRegistrator.unregister(); });

const none: ReceiptActivityCounts = { reading_count: 0, unread_count: 0, presentation: "none", pending_review_count: 0, ready_to_review_count: 0 };

// A desktop shell's top bar, which holds the one Agregar on every Business screen but Negocio.
const DESKTOP_SHELL = { currentView: "workspace", conversationId: null, isBelowTablet: false, sidebarCollapsed: false, showWorkspace: () => undefined, newChat: () => undefined, prepareQuestion: () => undefined, openSearch: undefined };

async function mount(overrides: Partial<BusinessDataSource> = {}, grant: string | null = null, { bar = false }: { bar?: boolean } = {}) {
  window.history.replaceState(null, "", "/biz");
  search = bar ? "view=inbox" : "";
  const { act } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const i18next = (await import("i18next")).default;
  const { I18nextProvider } = await import("react-i18next");
  const spanish = (await import("@/public/locales/es-419/common.json")).default;
  const { BusinessWorkspaceProvider, useBusiness } = await import("@/components/business-app/BusinessWorkspace");
  const { BusinessConsentTestProvider } = await import("@/components/business-app/business-consent-context");
  const { createFixtureBusinessDataSource } = await import("@/components/business-app/fixture-data");
  const { setChosenGrant } = await import("@/lib/business-grant");
  const BusinessInboxPanel = (await import("@/components/business-app/BusinessInboxPanel")).default;
  const { useChatWorkspace } = await import("@/components/chat/ChatWorkspace");
  setChosenGrant(grant);
  const i18n = i18next.createInstance();
  await i18n.init({ lng: "es-419", resources: { "es-419": { translation: spanish } }, interpolation: { escapeValue: false } });
  const fixture = createFixtureBusinessDataSource({ chatAvailable: false });
  const source = { ...fixture, captures: async () => ({ items: [] }), emailDeliveries: async () => [], ...overrides };
  let panel = "";
  function Probe() {
    const business = useBusiness();
    panel = business.panel.kind === "receipt" ? business.panel.receiptId : business.panel.kind;
    return <BusinessInboxPanel />;
  }
  function Bar() {
    const workspace = useChatWorkspace();
    return <header data-testid="top-bar">{workspace?.headerSearch?.(DESKTOP_SHELL as never)}</header>;
  }
  const host = document.createElement("div");
  document.body.appendChild(host);
  const root = createRoot(host);
  await act(async () => {
    root.render(
      <I18nextProvider i18n={i18n}>
        <BusinessConsentTestProvider accepted>
          <BusinessWorkspaceProvider source={source as BusinessDataSource}>
            {bar ? <Bar /> : null}
            <Probe />
          </BusinessWorkspaceProvider>
        </BusinessConsentTestProvider>
      </I18nextProvider>,
    );
  });
  const settle = async (done: () => boolean) => {
    for (let i = 0; i < 40; i += 1) {
      await act(async () => { await new Promise((resolve) => setTimeout(resolve, 50)); });
      if (done()) return;
    }
    assert.fail(`the inbox did not settle: ${host.textContent?.slice(0, 240)}`);
  };
  return {
    act,
    host,
    settle,
    panel: () => panel,
    close: async () => { await act(async () => { root.unmount(); }); host.remove(); setChosenGrant(null); search = ""; },
  };
}

test("a Bandeja that has never been used says so and offers Agregar", async () => {
  const page = await mount({
    receiptPage: async () => ({ items: [], activity: none }),
  }, null, { bar: true });
  try {
    await page.settle(() => page.host.querySelector('[data-testid="reception-empty"]') !== null);
    const card = page.host.querySelector('[data-testid="reception-empty"]')!;
    assert.equal(card.getAttribute("data-empty-kind"), "first_run");
    assert.equal(card.querySelector("h3")?.textContent, "Tus archivos y notas llegan aquí");
    // On a wide screen the one Agregar lives in the top bar; the Bandeja toolbar does not repeat it. It shows once the
    // chosen Business, and with it the server's prepare capability, is known.
    await page.settle(() => page.host.querySelector("[data-testid=top-bar] [data-testid=business-primary-upload]") !== null);
    assert.equal(page.host.querySelector("[data-testid=top-bar] [data-testid=add-menu-header] [data-testid=business-primary-upload]")?.textContent, "Agregar", "the empty Bandeja offers Agregar");
    assert.equal(page.host.querySelectorAll("[data-testid=business-primary-upload]").length, 1, "Agregar is offered once");
  } finally { await page.close(); }
});

test("a Bandeja whose receipts were all approved, dismissed, or counted by an older server reads the same plain empty state", async () => {
  for (const activity of [{ ...none, confirmed_count: 3, dismissed_count: 0 }, { ...none, confirmed_count: 2, dismissed_count: 1 }, none]) {
    const page = await mount({ receiptPage: async () => ({ items: [], activity }) });
    try {
      await page.settle(() => page.host.querySelector('[data-testid="reception-empty"]') !== null);
      assert.equal(page.host.querySelector("h3")?.textContent, "Tus archivos y notas llegan aquí");
    } finally { await page.close(); }
  }
});

test("the tabs show the server's pair, never a count of the rows that loaded", async () => {
  const fixture = (await import("@/components/business-app/fixture-data")).createFixtureBusinessDataSource();
  const ready = await fixture.receipt("rcpt-ferreteria");
  const blurry = await fixture.receipt("rcpt-blurry");
  const page = await mount({
    receiptPage: async () => ({ items: [ready, blurry], activity: { ...none, pending_review_count: 12, bandeja_listo_count: 3, bandeja_attention_count: 9 } }),
  });
  try {
    await page.settle(() => /\d/.test(tabCount(page.host, "attention") ?? ""));
    assert.deepEqual([tabCount(page.host, "attention"), tabCount(page.host, "listos")], ["9", "3"]);
    assert.ok(receptionTab(page.host, "all")?.querySelector("span") === null, "Todos has no count");
    assert.equal(page.host.textContent?.includes("necesita tu atención"), false);
    assert.match(page.host.textContent ?? "", /Ferretería/);
    assert.equal((page.host.textContent ?? "").includes("DOP"), false);
  } finally { await page.close(); }
});

test("each tab lists the server's group, and a row says only what the server said", async () => {
  const fixture = (await import("@/components/business-app/fixture-data")).createFixtureBusinessDataSource();
  const ready = await fixture.receipt("rcpt-ferreteria");
  const group = (kind: "listo" | "attention", reason: string | null, label: BandejaLabel) => ({ group: kind, reason, label, draft_id: "draft", version: 1 });
  const listed = (id: string, merchant: string, bandeja_group: ReceiptSummary["bandeja_group"], status: ReceiptSummary["status"] = "review_ready"): ReceiptSummary => ({ ...ready, id, title: merchant, merchant, status, sin_comprobante: false, bandeja_group, activity: { state: "ready", unread: false, completion_cursor: null } });
  const items = [
    listed("r-listo", "Lista", group("listo", null, "ready")),
    listed("r-rnc", "Sin RNC", group("attention", "missing_rnc", "needs_attention")),
    listed("r-sin", "Sin papel", group("attention", "sin_comprobante", "needs_attention")),
    listed("r-new", "Código nuevo", group("attention", "a_reason_this_web_has_no_word_for", "needs_attention")),
    // The tab is the group's and the pill is the label's, each as sent, even when they would not go together.
    listed("r-reading", "Leyéndose", group("attention", "reading", "reading"), "preparing"),
    listed("r-done", "Hecha", { group: null, reason: null, label: "accepted", draft_id: null, version: null }, "confirmed"),
  ];
  const page = await mount({ receiptPage: async () => ({ items, activity: none }) });
  const choose = (key: "all" | "attention" | "listos") => page.act(async () => receptionTab(page.host, key)!.click());
  const row = (name: string) => receptionRows(page.host).find((item) => item.textContent?.includes(name))!;
  const reason = (name: string) => row(name).querySelector('[data-testid="reception-reason"]')?.textContent ?? null;
  try {
    await page.settle(() => receptionRows(page.host).length === 6);
    assert.equal(rowState(row("Lista")), "Listo para aceptar");
    assert.equal(rowState(row("Sin RNC")), "Necesita atención");
    assert.equal(rowState(row("Código nuevo")), "Necesita atención");
    assert.equal(rowState(row("Leyéndose")), "Leyendo…");
    assert.equal(rowState(row("Hecha")), "Aceptado");
    await choose("listos");
    assert.deepEqual(rowTitles(page.host), ["Lista"]);
    await choose("attention");
    assert.deepEqual(rowTitles(page.host).sort(), ["Código nuevo", "Leyéndose", "Sin RNC", "Sin papel"]);
    for (const name of ["Sin RNC", "Sin papel", "Código nuevo"]) {
      assert.equal(rowState(row(name)), "Necesita atención");
      assert.equal(reason(name), null, "the label alone, whatever the reason");
    }
    assert.doesNotMatch(page.host.querySelector("#reception-list")?.textContent ?? "", /Falta el RNC|Sin comprobante/);
    assert.equal(rowState(row("Leyéndose")), "Leyendo…");
  } finally { await page.close(); }
});

test("a read past its deadline and a stopped read both say only that they could not be read", async () => {
  const fixture = (await import("@/components/business-app/fixture-data")).createFixtureBusinessDataSource();
  const blurry = await fixture.receipt("rcpt-blurry");
  const failed = (id: string, filename: string, reason: string): ReceiptSummary => ({ ...blurry, id, title: filename, filename, preparable: true, bandeja_group: { group: "attention", reason, label: "cant_read", draft_id: null, version: null }, activity: { state: "read_failed", unread: false, completion_cursor: null } });
  const items = [failed("r-deadline", "sin-terminar.jpg", "read_deadline_passed"), failed("r-stopped", "detenida.jpg", "interrupted")];
  const page = await mount({ receiptPage: async () => ({ items, activity: none }) });
  const row = (name: string) => receptionRows(page.host).find((item) => item.textContent?.includes(name))!;
  try {
    await page.settle(() => receptionRows(page.host).length === 2);
    await page.act(async () => receptionTab(page.host, "attention")!.click());
    for (const name of ["sin-terminar.jpg", "detenida.jpg"]) {
      assert.equal(rowState(row(name)), "No se pudo leer");
      assert.doesNotMatch(row(name).textContent ?? "", /La lectura/);
    }
  } finally { await page.close(); }
});

test("each tab has its own empty state, with no Ver todo, and the Todos tab leads back to the list", async () => {
  const fixture = (await import("@/components/business-app/fixture-data")).createFixtureBusinessDataSource();
  const done = { ...(await fixture.receipt("rcpt-confirmed")) };
  const page = await mount({ receiptPage: async () => ({ items: [done], activity: none }) });
  const empty = () => page.host.querySelector('[data-testid="reception-empty"]');
  try {
    await page.settle(() => receptionRows(page.host).length === 1);
    await page.act(async () => receptionTab(page.host, "listos")!.click());
    assert.equal(empty()?.getAttribute("data-empty-kind"), "done");
    assert.equal(empty()?.querySelector("h3")?.textContent, "No hay documentos listos");
    await page.act(async () => receptionTab(page.host, "attention")!.click());
    assert.equal(empty()?.querySelector("h3")?.textContent, "Nada por resolver");
    assert.ok(empty()?.querySelector("button") === null);
    await page.act(async () => receptionTab(page.host, "all")!.click());
    assert.equal(receptionTab(page.host, "all")?.getAttribute("aria-selected"), "true");
    assert.ok(empty() === null);
  } finally { await page.close(); }
});

test("a contador gets a quiet Revisar documentos and no upload", async () => {
  const page = await mount({}, "fixture-grant-client");
  try {
    await page.settle(() => page.host.querySelector('[data-testid="business-primary-review"]') !== null);
    const review = page.host.querySelector('[data-testid="business-primary-review"]') as HTMLButtonElement;
    assert.equal(review.textContent, "Revisar documentos");
    assert.equal(review.className.includes("bg-[var(--cuadrao-green)]"), false);
    assert.equal(review.hasAttribute("data-primary"), false);
    assert.ok(page.host.querySelector('[data-testid="business-primary-upload"]') === null);
    assert.equal([...page.host.querySelectorAll("button")].some((button) => button.textContent?.trim() === "Subir documento"), false);
    await page.act(async () => { review.click(); });
    assert.equal(page.panel(), "rcpt-ferreteria");
  } finally { await page.close(); }
});

test("the views stay while the list loads, with no count until one is known", async () => {
  const page = await mount({ receiptPage: () => new Promise(() => {}) });
  try {
    await page.settle(() => page.host.querySelector('[role="tablist"]') !== null);
    const bar = page.host.querySelector('[role="tablist"]')?.textContent ?? "";
    assert.match(bar, /Por resolver/);
    assert.match(bar, /Listos/);
    assert.equal(/\d/.test(bar), false, "an unknown count is never shown as 0");
  } finally { await page.close(); }
});
