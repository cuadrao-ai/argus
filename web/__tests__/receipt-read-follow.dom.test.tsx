import assert from "node:assert/strict";
import { afterAll, afterEach, beforeAll, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import type { BusinessContextValue } from "@/components/business-app/BusinessWorkspace";
import type { ReceiptDetail } from "@/lib/business-api";

beforeAll(() => {
  GlobalRegistrator.register({ url: "http://localhost/biz" });
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
});
let cleanup = async () => {};
afterEach(async () => { await cleanup(); cleanup = async () => {}; });
afterAll(async () => { await GlobalRegistrator.unregister(); });

const SLOW_TIMER_MS = 1000;

function holdSlowTimers() {
  const real = globalThis.setTimeout;
  const later: (() => void)[] = [];
  globalThis.setTimeout = ((fn: () => void, ms?: number, ...rest: unknown[]) => {
    if ((ms ?? 0) >= SLOW_TIMER_MS) { later.push(fn); return 0; }
    return real(fn, ms, ...rest);
  }) as typeof setTimeout;
  return { pass: () => { for (const fn of later.splice(0)) fn(); }, restore: () => { globalThis.setTimeout = real; } };
}

async function mount(answers: (() => Promise<ReceiptDetail>)[]) {
  const time = holdSlowTimers();
  cleanup = async () => time.restore();
  const { act } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const i18next = (await import("i18next")).default;
  const { I18nextProvider } = await import("react-i18next");
  const es = (await import("@/public/locales/es-419/common.json")).default;
  const { BusinessContext } = await import("@/components/business-app/BusinessWorkspace");
  const { BusinessConsentTestProvider } = await import("@/components/business-app/business-consent-context");
  const { default: Panel } = await import("@/components/business-app/ReceiptReviewPanel");
  const i18n = i18next.createInstance();
  await i18n.init({ lng: "es-419", resources: { "es-419": { translation: es } }, interpolation: { escapeValue: false } });
  let asked = 0;
  const receipt = async () => { const answer = answers[Math.min(asked, answers.length - 1)]; asked += 1; return answer(); };
  let context = {
    source: { mode: "live", receipt, receipts: async () => [] },
    reload: () => undefined,
    records: { inbox: [], workspace: null, listChanges: 0, listChecks: 0 },
    openPanel: () => undefined,
    guardPanel: () => () => undefined,
    panel: { kind: "receipt", receiptId: "r1", list: "inbox" },
    chosen: { space_id: "s", role: "owner", permissions: ["read"], capabilities: ["read", "prepare", "approve"] },
    actions: { create: [] },
    revision: 0,
  } as unknown as BusinessContextValue;
  const host = document.createElement("div");
  document.body.appendChild(host);
  const root = createRoot(host);
  const settle = () => act(async () => { for (let turn = 0; turn < 4; turn += 1) await new Promise((resolve) => setTimeout(resolve, 0)); });
  const render = async () => {
    await act(async () => root.render(<I18nextProvider i18n={i18n}><BusinessConsentTestProvider accepted><BusinessContext.Provider value={context}><Panel target={{ kind: "receipt", id: "r1" }} /></BusinessContext.Provider></BusinessConsentTestProvider></I18nextProvider>));
    await settle();
  };
  const checked = async (changed: boolean) => {
    const records = context.records;
    context = { ...context, records: { ...records, listChecks: (records.listChecks ?? 0) + 1, listChanges: (records.listChanges ?? 0) + (changed ? 1 : 0) } };
    await render();
  };
  await render();
  cleanup = async () => { time.restore(); await act(async () => root.unmount()); host.remove(); };
  return {
    asked: () => asked,
    reading: () => host.querySelector(`[role="status"][aria-label="${es.business.reading.document}"]`) !== null,
    timePasses: async () => { await act(async () => time.pass()); await settle(); },
    listChanged: () => checked(true),
    nothingNew: () => checked(false),
  };
}

const reading = { id: "r1", draft_id: null, status: "queued", read_pending: true, attention: null, title: "Recibo", merchant: null, amount: null, currency: null,
  received_at: "2026-11-30T14:00:00Z", activity: { state: "reading", unread: false, completion_cursor: null }, bandeja: { por_revisar: false, con_problema: false, leyendo: true } } as unknown as ReceiptDetail;
const unreadable = { ...reading, status: "needs_attention", read_pending: false, attention: "unreadable", activity: { state: "ready", unread: false, completion_cursor: null },
  bandeja: { por_revisar: false, con_problema: true, leyendo: false }, bandeja_group: { group: "attention", reason: "unreadable", label: "cant_read", draft_id: null, version: null } } as unknown as ReceiptDetail;

test("an open record that is reading makes no request of its own, however long it waits", async () => {
  const page = await mount([() => Promise.resolve(reading)]);
  assert.equal(page.asked(), 1, "the record loads once");
  assert.ok(page.reading());
  for (let pass = 0; pass < 30; pass += 1) await page.timePasses();
  await page.nothingNew();
  assert.equal(page.asked(), 1, "time passing and a check with nothing new ask nothing");
});

test("a change the list check reports reads the reading record once, and the read result shows", async () => {
  const page = await mount([() => Promise.resolve(reading), () => Promise.resolve(unreadable)]);
  await page.listChanged();
  assert.equal(page.asked(), 2);
  assert.equal(page.reading(), false, "the record shows what the server said");
  await page.listChanged();
  await page.nothingNew();
  assert.equal(page.asked(), 2, "a record no longer reading follows no change");
});

test("a re-read that failed is asked again on the next answered check, also one that found nothing new", async () => {
  const page = await mount([() => Promise.resolve(reading), () => Promise.reject(new Error("offline")), () => Promise.resolve(unreadable)]);
  await page.listChanged();
  assert.equal(page.asked(), 2);
  assert.ok(page.reading(), "a failed re-read leaves what the server last said");
  await page.nothingNew();
  assert.equal(page.asked(), 3);
  assert.equal(page.reading(), false);
});

test("a record still reading after a change keeps following the next one", async () => {
  const page = await mount([() => Promise.resolve(reading), () => Promise.resolve(reading), () => Promise.resolve(unreadable)]);
  await page.listChanged();
  await page.nothingNew();
  assert.equal(page.asked(), 2, "the change was read; nothing is owed");
  assert.ok(page.reading());
  await page.listChanged();
  assert.equal(page.asked(), 3);
  assert.equal(page.reading(), false);
});
