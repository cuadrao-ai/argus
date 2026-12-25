import assert from "node:assert/strict";
import { afterAll, afterEach, beforeAll, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import { InvoiceProblem, type SavedInvoice, type SendState } from "@/lib/business-invoices-api";
import type { Clock, ReadsSession } from "@/components/business-app/invoicing/use-invoice-reads";
import { invoiceId, sentInvoice } from "./fixtures/business-invoice-fixture";

beforeAll(() => {
  GlobalRegistrator.register({ url: "http://localhost/biz", width: 1280, height: 900 });
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
});
afterAll(async () => { await GlobalRegistrator.unregister(); });
let cleanup = async () => {};
afterEach(async () => { await cleanup(); cleanup = async () => {}; show(true); });
const show = (visible: boolean) => { Object.defineProperty(document, "visibilityState", { value: visible ? "visible" : "hidden", configurable: true }); document.dispatchEvent(new Event("visibilitychange")); };

type Answer = SavedInvoice | Error | Promise<SavedInvoice>;
/** One open invoice under a clock the test moves. `answers` are what each read gets, in order; the last one repeats. */
async function open(origin: ReadsSession["origin"] | null, first: SavedInvoice, answers: Answer[] = [first]) {
  const { act, useState } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const { useInvoiceReads } = await import("@/components/business-app/invoicing/use-invoice-reads");
  let now = 0, ids = 0;
  const timers = new Map<number, { at: number; run: () => void }>();
  const clock: Clock = { now: () => now, setTimeout: (run, ms) => { timers.set(++ids, { at: now + ms, run }); return ids; }, clearTimeout: id => { timers.delete(id as number); } };
  const reads: number[] = [], refused: unknown[] = [];
  let view = { reading: false, ended: false, failed: false, checking: false, checked: 0, check: () => {} }, shown: SavedInvoice | null = first, close = () => {}, reopen = () => {};
  function Probe() {
    const [session, setSession] = useState<ReadsSession | null>(() => origin ? { id: invoiceId, origin } : null);
    const [record, setRecord] = useState<SavedInvoice | null>(first);
    close = () => { setSession(null); setRecord(null); };
    reopen = () => setSession(current => current && { ...current });
    shown = record;
    view = useInvoiceReads({ session, record, clock, onRecord: setRecord, onRefused: error => refused.push(error), read: async () => {
      reads.push(now / 1000);
      const answer = answers[Math.min(reads.length, answers.length) - 1];
      if (answer instanceof Error) throw answer;
      return answer;
    } });
    return null;
  }
  const host = document.createElement("div"); document.body.append(host);
  const root = createRoot(host);
  const settle = async () => { await act(async () => { for (let turn = 0; turn < 5; turn += 1) await Promise.resolve(); }); };
  await act(async () => root.render(<Probe />)); await settle();
  cleanup = async () => { await act(async () => root.unmount()); host.remove(); };
  return {
    reads, refused, settle, view: () => view, shown: () => shown, close: () => act(async () => close()),
    /** The same invoice opens once more, as when another one takes its place. */
    reopen: async () => { await act(async () => reopen()); await settle(); },
    /** The person taps «Consultar estado». */
    ask: async () => { await act(async () => view.check()); await settle(); },
    show: async (visible: boolean) => { await act(async () => show(visible)); await settle(); },
    /** Moves the clock, and runs each timer that comes due on the way. */
    pass: async (seconds: number) => {
      const until = now + seconds * 1000;
      for (;;) {
        const due = [...timers].filter(([, timer]) => timer.at <= until).sort((a, b) => a[1].at - b[1].at)[0];
        if (!due) break;
        timers.delete(due[0]); now = due[1].at;
        await act(async () => due[1].run()); await settle();
      }
      now = until;
    },
  };
}
const state = (value: SendState, more = {}) => sentInvoice(value, more);

test("after Emitir the invoice is read at 5, 10, 15, 25, 45 and 90 seconds, and then only when the person asks", async () => {
  const page = await open("issue", state("waiting"));
  assert.deepEqual(page.reads, []);
  assert.equal(page.view().reading, true);
  await page.pass(600);
  assert.deepEqual(page.reads, [5, 10, 15, 25, 45, 90]);
  assert.deepEqual([page.view().reading, page.view().ended], [false, true]);
  await page.ask();
  assert.deepEqual(page.reads, [5, 10, 15, 25, 45, 90, 600], "one tap is one read");
});
test("opened from the list the invoice is read at once, and then at 5, 10, 20, 40 and 85 seconds", async () => {
  const page = await open("list", state("unknown"));
  assert.deepEqual(page.reads, [0]);
  await page.pass(600);
  assert.deepEqual(page.reads, [0, 5, 10, 20, 40, 85]);
});
test("the reads stop when the answer is final and its files are here", async () => {
  const page = await open("issue", state("waiting"), [state("waiting"), state("accepted", { artifacts_ready: false }), state("accepted")]);
  await page.pass(600);
  assert.deepEqual(page.reads, [5, 10, 15], "an accepted invoice without its files is read again");
  assert.equal(page.shown()?.issuance?.artifacts_ready, true);
  assert.deepEqual([page.view().reading, page.view().ended], [false, false], "nothing is left to ask");
});
test("a rejected invoice, an invoice that did not go out and a draft are never read", async () => {
  for (const record of [state("rejected"), state("not_sent"), sentInvoice(), state("accepted")]) {
    const page = await open("list", record);
    await page.pass(600);
    assert.deepEqual(page.reads, []);
    assert.deepEqual([page.view().reading, page.view().ended], [false, false]);
    await cleanup(); cleanup = async () => {};
  }
});
test("a person who may not issue, or a screen without Facturación, never asks", async () => {
  const page = await open(null, state("waiting"));
  await page.pass(600);
  await page.ask();
  assert.deepEqual(page.reads, []);
  assert.deepEqual([page.view().reading, page.view().ended, page.view().failed], [false, false, false], "nothing was asked, so nothing failed");
});
test("an invoice that opens while a read is still in flight is read on its own schedule", async () => {
  const page = await open("list", state("waiting"), [new Promise<SavedInvoice>(() => {}), state("waiting")]);
  assert.deepEqual(page.reads, [0]);
  await page.reopen();
  assert.deepEqual(page.reads, [0, 0], "the read that was cut short does not hold the new one");
  await page.pass(600);
  assert.deepEqual(page.reads, [0, 0, 5, 10, 20, 40, 85]);
  assert.deepEqual([page.view().reading, page.view().ended], [false, true]);
});
test("a hidden page waits, and reads once when it shows again", async () => {
  const page = await open("issue", state("waiting"));
  await page.pass(5);
  await page.show(false);
  await page.pass(30);
  assert.deepEqual(page.reads, [5], "nothing is read while the page is hidden");
  await page.show(true);
  assert.deepEqual(page.reads, [5, 35], "the reads that came due are one read");
  await page.pass(600);
  assert.deepEqual(page.reads, [5, 35, 45, 90]);
});
test("two reads never run at the same time", async () => {
  let answer: (record: SavedInvoice) => void = () => {};
  const slow = new Promise<SavedInvoice>(resolve => { answer = resolve; });
  const page = await open("issue", state("waiting"), [slow, state("waiting")]);
  await page.pass(20);
  await page.show(false); await page.show(true);
  assert.deepEqual(page.reads, [5], "the reads of 10 and 15 seconds, and the page's return, wait for the one in flight");
  answer(state("waiting")); await page.settle();
  assert.deepEqual(page.reads, [5, 20]);
  await page.pass(600);
  assert.deepEqual(page.reads, [5, 20, 25, 45, 90]);
});
test("a read that fails changes nothing, and the next one still runs", async () => {
  const sent = state("waiting"), page = await open("issue", sent, [new TypeError("Failed to fetch"), new InvoiceProblem(503, "http_error"), state("waiting")]);
  await page.pass(12);
  assert.deepEqual(page.reads, [5, 10]);
  assert.ok(page.shown() === sent, "the screen keeps the record that it had");
  assert.deepEqual([page.view().reading, page.view().failed, page.refused.length], [true, false, 0]);
});
test.each([401, 403, 404])("a %i stops the reads and tells the screen", async status => {
  const refusal = new InvoiceProblem(status, status === 404 ? "business_invoicing_unavailable" : "business_permission_denied");
  const page = await open("issue", state("waiting"), [refusal]);
  await page.pass(600);
  assert.deepEqual(page.reads, [5]);
  assert.ok(page.refused[0] === refusal, "the screen hears the refusal");
  assert.equal(page.shown()?.issuance?.state, "waiting");
});
test("closing the invoice stops its reads", async () => {
  const page = await open("issue", state("waiting"));
  await page.pass(6);
  await page.close();
  await page.pass(600);
  assert.deepEqual(page.reads, [5]);
});
test("when the person asks and the read fails, the state stays and the screen says that it could not update", async () => {
  const page = await open("list", state("unknown"), [state("unknown"), state("unknown"), state("unknown"), state("unknown"), state("unknown"), state("unknown"), new TypeError("Failed to fetch"), state("accepted")]);
  await page.pass(600);
  await page.ask();
  assert.deepEqual([page.view().failed, page.view().ended, page.shown()?.issuance?.state], [true, true, "unknown"]);
  await page.ask();
  assert.deepEqual([page.view().failed, page.view().ended, page.shown()?.issuance?.state], [false, false, "accepted"]);
});
test("a check by the person is busy until its answer comes, and counts as ended also when the answer is the same", async () => {
  let answer: (record: SavedInvoice) => void = () => {};
  const slow = new Promise<SavedInvoice>(resolve => { answer = resolve; });
  const page = await open("list", state("waiting"), [state("waiting"), state("waiting"), state("waiting"), state("waiting"), state("waiting"), state("waiting"), slow, new TypeError("Failed to fetch")]);
  await page.pass(600);
  assert.deepEqual([page.view().checking, page.view().checked], [false, 0], "the screen's own reads are not a check by the person");
  await page.ask();
  assert.deepEqual([page.view().checking, page.view().ended, page.view().checked], [true, true, 0]);
  answer(state("waiting")); await page.settle();
  assert.deepEqual([page.view().checking, page.view().ended, page.view().checked, page.shown()?.issuance?.state], [false, true, 1, "waiting"]);
  await page.ask();
  assert.deepEqual([page.view().checking, page.view().failed, page.view().checked], [false, true, 2]);
});
test("a second tap on «Consultar estado» waits for the first", async () => {
  let answer: (record: SavedInvoice) => void = () => {};
  const slow = new Promise<SavedInvoice>(resolve => { answer = resolve; });
  const page = await open("list", state("waiting"), [state("waiting"), state("waiting"), state("waiting"), state("waiting"), state("waiting"), state("waiting"), slow]);
  await page.pass(600);
  await page.ask(); await page.ask();
  assert.equal(page.reads.length, 7, "six reads by the screen and one by the person");
  answer(state("accepted")); await page.settle();
  assert.equal(page.shown()?.stage, "issued");
});
