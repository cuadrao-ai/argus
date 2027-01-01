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

/** Timers of a second or more wait for the test to move the clock, and so does `Date.now`; shorter ones run as usual. */
function heldClock() {
  const real = { set: globalThis.setTimeout, clear: globalThis.clearTimeout, now: Date.now };
  const later = new Map<number, { at: number; fn: () => void }>();
  const start = real.now();
  let now = 0;
  Date.now = () => start + now;
  let id = 1_000_000;
  globalThis.setTimeout = ((fn: () => void, ms?: number, ...rest: unknown[]) => {
    if ((ms ?? 0) < SLOW_TIMER_MS) return real.set(fn, ms, ...rest);
    later.set(++id, { at: now + (ms ?? 0), fn });
    return id;
  }) as typeof setTimeout;
  globalThis.clearTimeout = ((held?: number) => { if (!later.delete(held as number)) real.clear(held); }) as typeof clearTimeout;
  return {
    advance: (ms: number) => {
      now += ms;
      for (const [key, timer] of [...later].sort(([, a], [, b]) => a.at - b.at)) if (timer.at <= now && later.delete(key)) timer.fn();
    },
    restore: () => { globalThis.setTimeout = real.set; globalThis.clearTimeout = real.clear; Date.now = real.now; },
  };
}

/** A read whose answer the test gives when it chooses. */
function heldRead() {
  let answer: (next: ReceiptDetail) => void = () => {};
  let fail: () => void = () => {};
  const read = new Promise<ReceiptDetail>((resolve, reject) => { answer = resolve; fail = () => reject(new Error("offline")); });
  return { read: () => read, answer, fail };
}

async function mount(answers: (() => Promise<ReceiptDetail>)[]) {
  const time = heldClock();
  let hidden = false;
  const visibility = Object.getOwnPropertyDescriptor(document, "visibilityState");
  Object.defineProperty(document, "visibilityState", { configurable: true, get: () => hidden ? "hidden" : "visible" });
  const restore = () => {
    time.restore();
    if (visibility) Object.defineProperty(document, "visibilityState", visibility);
    else delete (document as unknown as Record<string, unknown>).visibilityState;
  };
  cleanup = async () => restore();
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
  const openedPanels: unknown[] = [];
  const receipt = async () => { const answer = answers[Math.min(asked, answers.length - 1)]; asked += 1; return answer(); };
  let context = {
    source: { mode: "live", receipt, receipts: async () => [], prepareReceipt: async () => undefined, rebindReceipt: async () => bindable },
    reload: () => undefined,
    records: { inbox: [], workspace: null, listChanges: 0, listChecks: 0 },
    openPanel: (target: unknown) => { openedPanels.push(target); },
    guardPanel: () => () => undefined,
    panel: { kind: "receipt", receiptId: "r1", list: "inbox" },
    chosen: { space_id: "s", role: "owner", permissions: ["read", "prepare", "approve", "manage", "assign_owner", "download", "export"], capabilities: ["read", "prepare", "approve"] },
    actions: { create: [] },
    revision: 0,
  } as unknown as BusinessContextValue;
  const host = document.createElement("div");
  document.body.appendChild(host);
  const root = createRoot(host);
  const settle = () => act(async () => { for (let turn = 0; turn < 4; turn += 1) await new Promise((resolve) => setTimeout(resolve, 0)); });
  const render = async (focus = false) => {
    await act(async () => {
      if (focus) window.dispatchEvent(new Event("focus"));
      root.render(<I18nextProvider i18n={i18n}><BusinessConsentTestProvider accepted><BusinessContext.Provider value={context}><Panel target={{ kind: "receipt", id: "r1" }} /></BusinessContext.Provider></BusinessConsentTestProvider></I18nextProvider>);
    });
    await settle();
  };
  const checked = async (changed: boolean, focus = false) => {
    const records = context.records;
    context = { ...context, records: { ...records, listChecks: (records.listChecks ?? 0) + 1, listChanges: (records.listChanges ?? 0) + (changed ? 1 : 0) } };
    await render(focus);
  };
  await render();
  cleanup = async () => { restore(); await act(async () => root.unmount()); host.remove(); };
  const tab = async (shown: boolean) => {
    hidden = !shown;
    await act(async () => { document.dispatchEvent(new Event("visibilitychange")); });
    await settle();
  };
  return {
    asked: () => asked,
    openedPanels: () => openedPanels,
    settle,
    focusAndCheck: () => checked(true, true),
    reading: () => host.querySelector(`[role="status"][aria-label="${es.business.reading.document}"]`) !== null,
    stillReadingNotice: () => host.querySelector('[data-testid="receipt-read-stalled"]')?.textContent ?? null,
    timePasses: async (ms = 5000) => { await act(async () => time.advance(ms)); await settle(); },
    record: () => host.querySelector('[data-testid="business-record-review"]'),
    refetchNotice: () => host.querySelector('[data-testid="receipt-refetch-failed"]'),
    loadFailed: () => host.querySelector('[data-testid="receipt-load-error"]') !== null,
    listChanged: () => checked(true),
    nothingNew: () => checked(false),
    reloaded: async () => { context = { ...context, revision: context.revision + 1 }; await render(); },
    press: async (label: string) => {
      const button = [...host.querySelectorAll("button")].find((candidate) => candidate.textContent === label);
      assert.ok(button, `the record offers ${label}`);
      await act(async () => button.click());
      await settle();
    },
    hideTab: () => tab(false),
    showTab: () => tab(true),
    focus: async () => { await act(async () => { window.dispatchEvent(new Event("focus")); }); await settle(); },
    checkCurrentRecord: async () => {
      const button = host.querySelector<HTMLButtonElement>('[data-testid="receipt-read-stalled"] button');
      assert.ok(button, "the notice offers its button");
      await act(async () => button.click());
      await settle();
    },
  };
}

const reading = { id: "r1", draft_id: null, status: "queued", read_pending: true, attention: null, title: "Recibo", merchant: null, amount: null, currency: null,
  received_at: "2026-11-30T14:00:00Z", activity: { state: "reading", unread: false, completion_cursor: null }, bandeja: { por_revisar: false, con_problema: false, leyendo: true } } as unknown as ReceiptDetail;
const unreadable = { ...reading, status: "needs_attention", read_pending: false, attention: "unreadable", activity: { state: "ready", unread: false, completion_cursor: null },
  bandeja: { por_revisar: false, con_problema: true, leyendo: false }, bandeja_group: { group: "attention", reason: "unreadable", label: "cant_read", draft_id: null, version: null } } as unknown as ReceiptDetail;
const bindable = { ...unreadable, attention: "interrupted", preparable: true, error_code: "business_record_not_found", bandeja_group: null,
  record_context: { space_id: "s", space_name: "Taller", accounts: [], capabilities: ["read", "prepare", "approve"] } } as unknown as ReceiptDetail;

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
  assert.ok(page.refetchNotice() === null, "an ordinary follow failure is silent");
  await page.timePasses();
  assert.equal(page.asked(), 2, "nothing is retried on a timer");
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

test("a change reported while the record's first read is in flight is read once that read shows it reading", async () => {
  let first: (answer: ReceiptDetail) => void = () => {};
  const page = await mount([() => new Promise<ReceiptDetail>((resolve) => { first = resolve; }), () => Promise.resolve(unreadable)]);
  await page.listChanged();
  assert.equal(page.asked(), 1, "nothing is asked while the first read is out");
  first(reading);
  await page.nothingNew();
  assert.equal(page.asked(), 2, "the first read began before the change, so it cannot stand for it");
  assert.equal(page.reading(), false);
});

test("after two minutes of reading the record says the read is still going, asking nothing of its own", async () => {
  const page = await mount([() => Promise.resolve(reading)]);
  await page.timePasses(119_000);
  assert.equal(page.stillReadingNotice(), null);
  await page.timePasses(1_000);
  const notice = page.stillReadingNotice();
  const es = (await import("@/public/locales/es-419/common.json")).default;
  assert.ok(notice, "the notice shows at two minutes");
  assert.ok(notice.includes(es.business.review.poll_stopped) && notice.includes(es.business.dossier.refresh), notice);
  assert.equal(page.asked(), 1, "the notice comes from the clock, not from a request");
});

test("the two minutes count only while the tab is shown", async () => {
  const page = await mount([() => Promise.resolve(reading)]);
  await page.timePasses(60_000);
  await page.hideTab();
  await page.timePasses(120_000);
  await page.showTab();
  assert.equal(page.stillReadingNotice(), null, "time with the tab hidden does not count");
  await page.timePasses(59_000);
  assert.equal(page.stillReadingNotice(), null);
  await page.timePasses(1_000);
  assert.ok(page.stillReadingNotice(), "two minutes shown in all");
  assert.equal(page.asked(), 1);
});

test("once the notice shows the record stops following until its button reads it", async () => {
  const page = await mount([() => Promise.resolve(reading), () => Promise.resolve(unreadable)]);
  await page.timePasses(120_000);
  assert.ok(page.stillReadingNotice());
  await page.listChanged();
  await page.nothingNew();
  assert.equal(page.asked(), 1, "a counted change after the notice reads nothing");
  assert.ok(page.reading() && page.stillReadingNotice(), "the record stays on the notice");
  await page.checkCurrentRecord();
  assert.equal(page.asked(), 2, "the button reads the record once");
  assert.equal(page.reading(), false, "and shows what the server said");
});

test("after the notice, coming back to the window or the tab reads the record once, as the button would", async () => {
  const page = await mount([() => Promise.resolve(reading), () => Promise.resolve(reading), () => Promise.resolve(unreadable)]);
  await page.timePasses(120_000);
  await page.focus();
  assert.equal(page.asked(), 2, "focus reads the record");
  assert.ok(page.stillReadingNotice(), "still reading, so the notice stays");
  await page.nothingNew();
  assert.equal(page.asked(), 2);
  await page.hideTab();
  assert.equal(page.asked(), 2, "hiding the tab reads nothing");
  await page.showTab();
  assert.equal(page.asked(), 3, "showing the tab reads the record");
  assert.equal(page.reading(), false);
});

type Page = Awaited<ReturnType<typeof mount>>;

// Each pair is two reads of the open record, the one named first sent first. The later one shows the finished record before the earlier one answers.
const readPairs: { name: string; send: (page: Page) => Promise<void> }[] = [
  { name: "the focus read, then the button's read", send: async (page) => { await page.timePasses(120_000); await page.focus(); await page.checkCurrentRecord(); } },
  { name: "the button's read, then the focus read", send: async (page) => { await page.timePasses(120_000); await page.checkCurrentRecord(); await page.focus(); } },
  { name: "a reload read, then a followed change's read", send: async (page) => { await page.reloaded(); await page.listChanged(); } },
];

for (const pair of readPairs) {
  for (const older of ["answers that it is reading", "fails"] as const) {
    test(`${pair.name}: the earlier read ${older} after the later one shows the finished record, and the record stays`, async () => {
      const earlier = heldRead();
      const page = await mount([() => Promise.resolve(reading), earlier.read, () => Promise.resolve(unreadable)]);
      await pair.send(page);
      assert.equal(page.asked(), 3, "both reads were sent");
      assert.equal(page.reading(), false, "the later read shows the finished record");
      if (older === "fails") earlier.fail(); else earlier.answer(reading);
      await page.nothingNew();
      assert.equal(page.reading(), false, "the earlier read is older than the screen, so the reading state does not come back");
      assert.equal(page.loadFailed(), false, "and its failure does not replace the record");
      assert.equal(page.asked(), 3, "a check with nothing new asks nothing more");
    });
  }
}

for (const action of ["retry", "rebind"] as const) {
  test(`a read sent before ${action} does not put the record from before it back`, async () => {
    const es = (await import("@/public/locales/es-419/common.json")).default;
    const button = heldRead();
    const focus = heldRead();
    const page = await mount([() => Promise.resolve(reading), button.read, focus.read, () => Promise.resolve(reading)]);
    await page.timePasses(120_000);
    await page.checkCurrentRecord();
    await page.focus();
    assert.equal(page.asked(), 3, "the button's read and the focus read are out");
    button.answer(bindable);
    await page.nothingNew();
    await page.press(es.business.review[action]);
    assert.equal(page.asked(), 4, "the action reads the record");
    assert.equal(page.reading(), true, "the record is being read again");
    focus.answer(bindable);
    await page.nothingNew();
    assert.equal(page.reading(), true, "the focus read was sent before the action, so its answer is older than the screen");
  });
}

type ReviewLabels = { retry: string; rebind: string };

// Each is a read of the open record that brings a newer answer after a failed reload left the earlier record on screen.
// `sent` says whether it went out before the reload read failed or after.
const readsAfterLoadError: { name: string; opens: ReceiptDetail; brings: ReceiptDetail; notice?: true; sent: "before" | "after"; send: (page: Page, labels: ReviewLabels) => Promise<void> }[] = [
  { name: "a reload read", opens: reading, brings: unreadable, sent: "after", send: (page) => page.reloaded() },
  { name: "a followed change's read", opens: reading, brings: unreadable, sent: "after", send: (page) => page.listChanged() },
  { name: "the focus read", opens: reading, brings: unreadable, notice: true, sent: "after", send: (page) => page.focus() },
  { name: "Reintentar", opens: reading, brings: unreadable, sent: "after", send: (page) => page.press("Reintentar") },
  { name: "the button's read", opens: reading, brings: unreadable, notice: true, sent: "before", send: (page) => page.checkCurrentRecord() },
  { name: "the read after retry", opens: bindable, brings: reading, sent: "before", send: (page, labels) => page.press(labels.retry) },
  { name: "the read after rebind", opens: bindable, brings: reading, sent: "before", send: (page, labels) => page.press(labels.rebind) },
];

for (const path of readsAfterLoadError) {
  test(`${path.name} that lands after a reload read failed takes the refetch notice away`, async () => {
    const labels = (await import("@/public/locales/es-419/common.json")).default.business.review;
    const opens = () => Promise.resolve(path.opens);
    const failedReload = () => Promise.reject(new Error("offline"));
    const read = heldRead();
    const page = await mount(path.sent === "before" ? [opens, read.read, failedReload] : [opens, failedReload, read.read]);
    if (path.notice) await page.timePasses(120_000);
    if (path.sent === "before") await path.send(page, labels);
    const record = page.record();
    assert.ok(record, "the open record is on screen");
    await page.reloaded();
    assert.equal(page.loadFailed(), false, "a failed reload does not replace the record");
    assert.ok(page.record() === record, "the same record stays mounted");
    assert.equal(page.reading(), path.opens === reading, "the earlier reading state stays");
    assert.ok([...page.refetchNotice()?.querySelectorAll("button") ?? []].some(button => button.textContent === "Reintentar"), "the failure shows and offers retry");
    if (path.sent === "after") await path.send(page, labels);
    assert.equal(page.asked(), 3, "the read was sent");
    read.answer(path.brings);
    await page.nothingNew();
    assert.equal(page.loadFailed(), false, "the record the read brought is newer than the load error");
    assert.ok(page.refetchNotice() === null, "the newer read clears the notice");
    assert.equal(page.reading(), path.brings === reading, "and it shows");
    assert.equal(page.asked(), 3, "a check with nothing new asks nothing more");
  });
}

for (const initial of [reading, unreadable]) {
  test(`a failed reload of a ${initial === reading ? "reading" : "finished"} record retries once on each answered check`, async () => {
    const retry = heldRead();
    const page = await mount([() => Promise.resolve(initial), () => Promise.reject(new Error("reload failed")), retry.read, () => Promise.resolve(unreadable)]);
    const record = page.record();
    await page.reloaded();
    assert.equal(page.asked(), 2);
    assert.ok(page.record() === record, "the same record stays mounted");
    assert.ok(page.refetchNotice());
    await page.timePasses(5_000);
    assert.equal(page.asked(), 2, "time alone never retries a failed reload");
    await page.listChanged();
    assert.equal(page.asked(), 3, "one answered check sends one read");
    retry.fail();
    await page.settle();
    assert.ok(page.record() === record, "a passing retry failure holds the record");
    assert.ok(page.refetchNotice(), "the notice stays");
    assert.equal(page.asked(), 3);
    await page.timePasses();
    assert.equal(page.asked(), 3, "the failure does not ask again on a timer");
    await page.nothingNew();
    assert.equal(page.asked(), 4, "the next answered check retries, even with no change");
    assert.ok(page.refetchNotice() === null, "the notice is absent");
    await page.nothingNew();
    assert.equal(page.asked(), 4, "no retry is owed after a successful read");
  });
}

test("after the two-minute notice, focus and an answered check together retry a failed reload only once", async () => {
  const retry = heldRead();
  const page = await mount([() => Promise.resolve(reading), () => Promise.reject(new Error("reload failed")), retry.read]);
  await page.timePasses(120_000);
  assert.ok(page.stillReadingNotice());
  await page.reloaded();
  assert.equal(page.asked(), 2);
  assert.ok(page.refetchNotice());
  await page.focusAndCheck();
  assert.equal(page.asked(), 3, "focus and the list check share one automatic read");
  retry.answer(unreadable);
  await page.settle();
  assert.ok(page.refetchNotice() === null, "the notice is absent");
  assert.equal(page.stillReadingNotice(), null);
  await page.nothingNew();
  assert.equal(page.asked(), 3);
});

for (const [name, problem] of [
  ["deleted", { status: 404, code: "receipt_not_found" }],
  ["access lost", { status: 403, code: "business_grant_not_live" }],
] as const) {
  test(`a retry of a failed reload that finds the record ${name} withdraws it`, async () => {
    const page = await mount([() => Promise.resolve(reading), () => Promise.reject(new Error("reload failed")), () => Promise.reject(Object.assign(new Error(name), problem))]);
    await page.reloaded();
    assert.equal(page.asked(), 2);
    assert.ok(page.refetchNotice());
    await page.nothingNew();
    assert.equal(page.asked(), 3, "the retry uses one read");
    if (name === "deleted") {
      assert.deepEqual(page.openedPanels(), [{ kind: "inbox" }], "a missing record closes onto its list");
    } else {
      assert.ok(page.record() === null, "a refusal discards the held record");
      assert.ok(page.refetchNotice() === null, "the notice is absent");
      assert.ok(page.loadFailed());
      await page.nothingNew();
      assert.equal(page.asked(), 3, "an ended access is not retried automatically");
    }
  });
}

test("a read older than the retry that finds lost access cannot put the record back", async () => {
  const earlier = heldRead();
  const page = await mount([() => Promise.resolve(reading), earlier.read, () => Promise.reject(new Error("reload failed")),
    () => Promise.reject(Object.assign(new Error("access lost"), { status: 403, code: "business_grant_not_live" }))]);
  await page.timePasses(120_000);
  await page.checkCurrentRecord();
  await page.reloaded();
  assert.equal(page.asked(), 3, "the earlier read is still out, and the reload failed");
  await page.nothingNew();
  assert.equal(page.asked(), 4);
  assert.ok(page.record() === null, "the retry withdrew the record");
  earlier.answer(reading);
  await page.settle();
  assert.ok(page.record() === null, "an older answer cannot restore access");
  assert.equal(page.asked(), 4);
});

for (const wake of ["focus", "shown tab"] as const) {
  test(`a passing failure on ${wake} stays quiet and the next answered check reads once after the two-minute notice`, async () => {
    const page = await mount([() => Promise.resolve(reading), () => Promise.reject(new Error("offline")), () => Promise.resolve(unreadable)]);
    await page.timePasses(120_000);
    assert.ok(page.stillReadingNotice());
    const record = page.record();
    if (wake === "focus") await page.focus();
    else { await page.hideTab(); await page.showTab(); }
    assert.equal(page.asked(), 2);
    assert.ok(page.record() === record);
    assert.ok(page.refetchNotice() === null, "no new failure notice while reading");
    await page.timePasses();
    assert.equal(page.asked(), 2);
    await page.nothingNew();
    assert.equal(page.asked(), 3, "the next answered check retries once");
    assert.equal(page.reading(), false);
    assert.ok(page.refetchNotice() === null);
    await page.nothingNew();
    assert.equal(page.asked(), 3);
  });
}

test("a landed reload clears the retry owed by a silent follow failure, even if it is still reading", async () => {
  const page = await mount([() => Promise.resolve(reading), () => Promise.reject(new Error("offline")), () => Promise.resolve(reading)]);
  await page.listChanged();
  assert.equal(page.asked(), 2);
  assert.ok(page.refetchNotice() === null);
  await page.reloaded();
  assert.equal(page.asked(), 3);
  assert.ok(page.reading());
  await page.nothingNew();
  assert.equal(page.asked(), 3, "a successful read covers the previous failure");
});

for (const [name, problem] of [
  ["deleted", { status: 404, code: "receipt_not_found" }],
  ["access lost", { status: 403, code: "business_grant_not_live" }],
] as const) {
  test(`ordinary follow also withdraws a record the server says is ${name}`, async () => {
    const page = await mount([() => Promise.resolve(reading), () => Promise.reject(Object.assign(new Error(name), problem))]);
    await page.listChanged();
    assert.equal(page.asked(), 2);
    assert.ok(page.refetchNotice() === null);
    if (name === "deleted") assert.deepEqual(page.openedPanels(), [{ kind: "inbox" }]);
    else assert.ok(page.record() === null, "the refusal withdraws the record");
  });
}
