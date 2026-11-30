import assert from "node:assert/strict";
import { afterAll, afterEach, beforeAll, describe, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import type { BusinessAccount, BusinessExpenseDetail, ReceiptDetail } from "@/lib/business-api";
import type { BusinessDossier } from "@/lib/business-dossier";
import type { BusinessContextValue, BusinessPanelState } from "@/components/business-app/BusinessWorkspace";
import { createDossierFixtures, dossierFixtureIds } from "@/components/business-app/dossier-fixtures";

// A record's open tab has one owner for as long as the record is open. A tab the person taps while the record
// loads, or while its document is being read, is still the open tab when the loaded record replaces that view.
// The jump card keeps the row the person moved to while the workspace checks its lists behind it.
beforeAll(() => {
  // Below the desktop stop the record is the whole page, so the panel under test is the only screen.
  GlobalRegistrator.register({ url: "http://localhost/biz", width: 800, height: 900 });
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
});
afterAll(async () => {
  await GlobalRegistrator.unregister();
});

const accounts: BusinessAccount[] = [{ id: "acct-ops", nickname: "Caja", currency: "DOP", type: "cash" }];
const TEST_LIMIT_MS = 10_000;
/** Longer than the loading frame's delay, so the frame is on screen. */
const FRAME_SHOWN_MS = 340;

/** One read the test answers by hand. */
function held<T>() {
  let answer: (value: T) => void = () => undefined;
  const read = new Promise<T>((resolve) => { answer = resolve; });
  return { read, answer };
}

async function readyDossier(): Promise<BusinessDossier> {
  const dossier = await createDossierFixtures(accounts).dossier(dossierFixtureIds.fiscal);
  return { ...dossier, review_flags: [], duplicate_candidates: [], blockers: [], bandeja_group: { group: "listo", reason: null, label: "ready" }, listo_gaps: [], confirmable: [] };
}

function receiptOf(dossier: BusinessDossier, over: Partial<ReceiptDetail> = {}): ReceiptDetail {
  return {
    id: "receipt-open", draft_id: dossier.draft_id, version: dossier.version, merchant: dossier.facts.counterparty.value, title: dossier.title,
    channel: "upload", received_at: "2026-11-19T13:41:00Z", filename: "factura.jpg", size_bytes: 1200, media_type: "image/jpeg", preview_media_type: "image/jpeg",
    status: "review_ready", enterable: true, preparable: false, attention: null, activity: { state: "ready", unread: false },
    bandeja: { por_revisar: true, con_problema: false, leyendo: false }, bandeja_group: { ...dossier.bandeja_group, draft_id: dossier.draft_id, version: dossier.version },
    amount: "4720.00", currency: "DOP", occurred_on: "2026-11-18", ...over,
  } as unknown as ReceiptDetail;
}

const reading = (dossier: BusinessDossier) => receiptOf(dossier, { draft_id: null, status: "queued", read_pending: true, bandeja: { por_revisar: false, con_problema: false, leyendo: true } } as Partial<ReceiptDetail>);

type Reads = { receipt?: () => Promise<ReceiptDetail>; dossier?: () => Promise<BusinessDossier>; expense?: () => Promise<BusinessExpenseDetail>; list?: readonly ReceiptDetail[] };
let unmount: () => Promise<void> = async () => undefined;
afterEach(async () => {
  await unmount();
  unmount = async () => undefined;
  document.body.innerHTML = "";
});

/** The real record host over a workspace that holds only the open panel. */
async function open(panel: BusinessPanelState, reads: Reads) {
  const { act, useRef, useState } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const i18next = (await import("i18next")).default;
  const { I18nextProvider } = await import("react-i18next");
  const es = (await import("@/public/locales/es-419/common.json")).default;
  const { BusinessContext } = await import("@/components/business-app/BusinessWorkspace");
  const { default: BusinessPanel } = await import("@/components/business-app/BusinessPanel");
  const i18n = i18next.createInstance();
  await i18n.init({ lng: "es-419", resources: { "es-419": { translation: es } }, interpolation: { escapeValue: false } });
  const never = () => new Promise<never>(() => undefined);
  let reload: () => void = () => undefined;
  let checkLists: () => void = () => undefined;
  function Workspace() {
    const [shown, setShown] = useState(panel);
    const [revision, setRevision] = useState(0);
    const [listChecks, setListChecks] = useState(0);
    reload = () => setRevision((value) => value + 1);
    checkLists = () => setListChecks((value) => value + 1);
    const source = useRef({
      mode: "live",
      receipt: () => (reads.receipt ?? never)(),
      dossier: () => (reads.dossier ?? never)(),
      expense: () => (reads.expense ?? never)(),
      receipts: async () => reads.list ?? [],
      receiptSource: never,
      dgiiFields: async () => ({ "606": [], "607": [] }),
    }).current;
    const value = {
      source, revision, panel: shown, openPanel: setShown,
      reload: () => undefined, guardPanel: () => () => undefined, markAccessSeen: async () => undefined,
      records: { inbox: [], workspace: null, listChecks }, userId: "synthetic-member", directoryStatus: "ready", inboxReady: true, invoicing: null,
      chosen: { space_id: "space-open", role: "owner", permissions: ["read", "download"], capabilities: ["read", "prepare", "approve"] },
      actions: { create: [] },
    } as unknown as BusinessContextValue;
    return <I18nextProvider i18n={i18n}><BusinessContext.Provider value={value}><BusinessPanel /></BusinessContext.Provider></I18nextProvider>;
  }
  const host = document.createElement("div");
  document.body.appendChild(host);
  const root = createRoot(host);
  await act(async () => root.render(<Workspace />));
  unmount = () => act(async () => root.unmount());
  const wait = (milliseconds: number) => act(async () => { await new Promise((resolve) => setTimeout(resolve, milliseconds)); });
  const tab = (key: string) => document.body.querySelector<HTMLButtonElement>(`[role="tab"][data-tab="${key}"]`);
  return {
    wait,
    /** Hands the read its answer and lets the page draw it. */
    answer: async (give: () => void) => { await act(async () => give()); await wait(20); },
    reload: () => act(async () => reload()),
    /** What every list check does: the workspace hands its screens a new answer, changed or not. */
    checkLists: () => act(async () => checkLists()),
    press: (target: Element, key: string) => act(async () => { target.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true })); }),
    tap: async (key: string) => { const button = tab(key); assert.ok(button, `the ${key} tab is on screen`); await act(async () => button.click()); },
    openTab: () => document.body.querySelector('[role="tab"][aria-selected="true"]')?.getAttribute("data-tab") ?? null,
    loading: () => document.body.querySelector('[data-testid="dossier-title-bar"]') !== null,
    loaded: () => document.body.querySelector('[data-testid="dossier-status"]') !== null,
  };
}

describe("a tab tapped before the record is on screen stays open when it arrives", () => {
  test("a record opened by its draft", async () => {
    const dossier = await readyDossier();
    const draft = held<BusinessDossier>();
    const page = await open({ kind: "draft", draftId: dossier.draft_id, list: "inbox" }, { dossier: () => draft.read });
    await page.wait(FRAME_SHOWN_MS);
    assert.ok(page.loading(), "the loading frame is on screen");
    await page.tap("detalles");
    await page.answer(() => draft.answer(dossier));
    assert.ok(page.loaded(), "the record arrived");
    assert.equal(page.openTab(), "detalles");
  }, TEST_LIMIT_MS);

  test("a receipt whose document is still being read", async () => {
    const dossier = await readyDossier();
    const receipt = held<ReceiptDetail>();
    const page = await open({ kind: "receipt", receiptId: "receipt-open", list: "inbox" }, { receipt: () => receipt.read });
    await page.wait(FRAME_SHOWN_MS);
    assert.ok(page.loading(), "the loading frame is on screen");
    await page.tap("detalles");
    await page.answer(() => receipt.answer(reading(dossier)));
    assert.ok(page.loaded(), "the receipt arrived");
    assert.equal(page.openTab(), "detalles");
  }, TEST_LIMIT_MS);

  test("a receipt with a prepared record, through both of its reads", async () => {
    const dossier = await readyDossier();
    const receipt = held<ReceiptDetail>();
    const draft = held<BusinessDossier>();
    const page = await open({ kind: "receipt", receiptId: "receipt-open", list: "inbox" }, { receipt: () => receipt.read, dossier: () => draft.read });
    await page.wait(FRAME_SHOWN_MS);
    await page.tap("historial");
    await page.answer(() => receipt.answer(receiptOf(dossier)));
    await page.wait(FRAME_SHOWN_MS);
    assert.ok(page.loading(), "the prepared record still loads");
    assert.equal(page.openTab(), "historial", "the tab holds while the prepared record loads");
    await page.answer(() => draft.answer(dossier));
    assert.ok(page.loaded(), "the record arrived");
    assert.equal(page.openTab(), "historial");
  }, TEST_LIMIT_MS);

  test("a saved record opened by its own id, through the swap to its receipt", async () => {
    const dossier = await readyDossier();
    const expense = held<BusinessExpenseDetail>();
    const page = await open({ kind: "expense", expenseId: "expense-open" }, { expense: () => expense.read, receipt: async () => receiptOf(dossier), dossier: async () => dossier });
    await page.wait(FRAME_SHOWN_MS);
    assert.ok(page.loading(), "the loading frame is on screen");
    await page.tap("detalles");
    await page.answer(() => expense.answer({ id: "expense-open", receipt_id: "receipt-open", draft_id: dossier.draft_id } as BusinessExpenseDetail));
    assert.ok(page.loaded(), "the record arrived");
    assert.equal(page.openTab(), "detalles");
  }, TEST_LIMIT_MS);
});

describe("a tab tapped on a receipt that is being read", () => {
  test("stays open when the read lands and the prepared record replaces the read view", async () => {
    const dossier = await readyDossier();
    let current = reading(dossier);
    const page = await open({ kind: "receipt", receiptId: "receipt-open", list: "inbox" }, { receipt: async () => current, dossier: async () => dossier });
    await page.wait(20);
    assert.ok(page.loaded(), "the read view is on screen");
    await page.tap("detalles");
    current = receiptOf(dossier);
    await page.reload();
    await page.wait(20);
    assert.ok(document.body.querySelector('[data-tab="fiscal"]'), "the prepared record replaced the read view");
    assert.equal(page.openTab(), "detalles");
  }, TEST_LIMIT_MS);
});

describe("a record nobody tapped a tab on", () => {
  test("opened from a note in Registros shows the loading frame on General and then opens on Detalles", async () => {
    const dossier = await readyDossier();
    const draft = held<BusinessDossier>();
    const page = await open({ kind: "draft", draftId: dossier.draft_id, list: "transactions", detailsCard: "note" }, { dossier: () => draft.read });
    await page.wait(FRAME_SHOWN_MS);
    assert.equal(page.openTab(), "general", "the loading frame shows its bars");
    await page.answer(() => draft.answer(dossier));
    assert.equal(page.openTab(), "detalles");
  }, TEST_LIMIT_MS);

  test("opens on General", async () => {
    const dossier = await readyDossier();
    const page = await open({ kind: "draft", draftId: dossier.draft_id, list: "inbox" }, { dossier: async () => dossier });
    await page.wait(20);
    assert.ok(page.loaded(), "the record arrived");
    assert.equal(page.openTab(), "general");
  }, TEST_LIMIT_MS);
});

describe("the jump card under N de M", () => {
  test("keeps the row the person moved to while the workspace checks its lists", async () => {
    const dossier = await readyDossier();
    const first = receiptOf(dossier);
    const second = receiptOf(dossier, { id: "receipt-second", title: "Ferretería Segunda" });
    const reviewList = { scope: "batch" as const, receiptIds: [first.id, second.id] };
    const page = await open({ kind: "receipt", receiptId: first.id, list: "inbox", reviewList }, { receipt: async () => first, dossier: async () => dossier, list: [first, second] });
    await page.wait(20);
    const jump = document.body.querySelector<HTMLButtonElement>('[data-testid="dossier-jump"]');
    assert.ok(jump, "the place opens the jump card");
    await page.answer(() => jump.click());
    const card = document.body.querySelector('[data-testid="dossier-jump-card"]');
    assert.ok(card, "the card is open");
    const highlighted = () => card.querySelector("[data-active]")?.getAttribute("data-receipt") ?? null;
    assert.equal(highlighted(), first.id, "the card opens on the record in view");
    await page.press(card, "ArrowDown");
    assert.equal(highlighted(), second.id);
    await page.checkLists();
    assert.equal(highlighted(), second.id);
  }, TEST_LIMIT_MS);
});
