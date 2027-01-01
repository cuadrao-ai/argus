import assert from "node:assert/strict";
import { afterAll, afterEach, beforeAll, describe, setSystemTime, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import { act } from "react";
import { I18nextProvider } from "react-i18next";
import { mountConnectedReport as mount, unmountConnectedReport as cleanup } from "./support/business-reports-connected";
import { keepOwnListSearch } from "./fixtures/own-list-search";
import { translate } from "./support/i18n-instance";
import { downloadRecordsExport, reportRequestSchema, type ReportRecord } from "@/lib/business-reports-api";
import { setChosenGrant } from "@/lib/business-grant";

await keepOwnListSearch();

const DONE = "Listo. Revisa tus descargas.";
const INVITE = "Invitar a Cuadrao";
const question = (form: string) => `¿Conoces a alguien que todavía hace el ${form} a mano?`;
const SHOWN = "POST /personal-invitations/card/shown";
const CLOSED = "POST /personal-invitations/card/closed";

const originalMock = process.env.NEXT_PUBLIC_MOCK_AUTH;
const originalFetch = globalThis.fetch;
let unmountToasts = async () => {};
beforeAll(() => { process.env.NEXT_PUBLIC_MOCK_AUTH = "true"; GlobalRegistrator.register({ url: "http://localhost/biz", width: 1440, height: 900 }); (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true; });
afterEach(async () => {
  await unmountToasts(); unmountToasts = async () => {};
  await cleanup(); globalThis.fetch = originalFetch;
  (await import("@/components/layout/overlayStack")).resetOverlayStack(); (await import("@/components/business-app/foundation/toasts")).clearToasts(); document.body.innerHTML = ""; (window as unknown as { happyDOM: { setURL: (url: string) => void } }).happyDOM.setURL("http://localhost/biz");
});
afterAll(async () => { await GlobalRegistrator.unregister(); if (originalMock === undefined) delete process.env.NEXT_PUBLIC_MOCK_AUTH; else process.env.NEXT_PUBLIC_MOCK_AUTH = originalMock; });

const downloadButton = () => document.querySelector<HTMLButtonElement>('[data-testid="records-export-download"]');

/** Four purchases complete for the 606, so Formato DGII has lines to save. */
function fiscalBooks(rows: ReportRecord[]) {
  rows.filter((row) => row.family === "purchase").slice(0, 4).forEach((row) => { row.stage = "ready_for_export"; row.fiscal_data = "complete"; row.ready = true; row.missing = []; });
}

async function showToasts() {
  const { createRoot } = await import("react-dom/client");
  const { ToastViewport } = await import("@/components/business-app/foundation/ToastViewport");
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  const i18n = await translate("es-419");
  await act(async () => root.render(<I18nextProvider i18n={i18n}><ToastViewport /></I18nextProvider>));
  unmountToasts = async () => { await act(async () => root.unmount()); };
  return host;
}

/**
 * Registros with the deck beside it, and a server whose export answer carries
 * `offer` in X-Invite-Card. `invitations: false` is the shell with invitations off.
 */
async function registros({ offer, invitations = true, writeStatus = 204 }: { offer: "606" | "607" | null; invitations?: boolean; writeStatus?: number }) {
  const toasts = await showToasts();
  const page = await mount({ edit: fiscalBooks });
  const opened: HTMLElement[] = [];
  Object.assign(page.context, { userId: "synthetic-person", bridge: invitations ? { openPersonalInvitation: (from: HTMLElement) => { opened.push(from); } } : {} });
  await page.rerender();
  const writes: string[] = [];
  const served = globalThis.fetch;
  globalThis.fetch = (async (input, init) => {
    const url = String(input);
    const write = /\/personal-invitations\/card\/\w+$/.exec(url);
    if (write) { writes.push(`${init?.method} ${write[0]}`); return new Response(null, { status: writeStatus }); }
    const response = await served(input, init);
    if (!offer || !url.endsWith("/reports/export")) return response;
    const headers = new Headers(response.headers);
    headers.set("X-Invite-Card", offer);
    return new Response(await response.blob(), { status: response.status, headers });
  }) as typeof fetch;
  const card = () => toasts.querySelector<HTMLElement>('[data-testid="toast"][data-toast-question]');
  const startDgii = async () => {
    await page.click(document.querySelector('[data-testid="records-export"]'));
    await page.settle(() => /^Exportar \d+ registros?$/.test(downloadButton()?.textContent?.trim() ?? ""));
    await page.click(document.querySelector('[data-testid="records-export-mode-dgii"] input'));
    await page.click(downloadButton());
  };
  return {
    page, toasts, opened, writes, card,
    reads: () => [...toasts.querySelectorAll('[data-testid="toast"] [data-toast-message]')].map((node) => node.textContent).join("|"),
    button: (label: string) => [...(card()?.querySelectorAll<HTMLButtonElement>("[data-toast-question-body] button") ?? [])].find((node) => node.textContent === label || node.getAttribute("aria-label") === label),
    /** Asks for the month's DGII file. */
    startDgii,
    /** Exports the month's DGII file and waits for the result notice. */
    exportDgii: async () => {
      await startDgii();
      await page.settle(() => toasts.textContent?.includes(DONE) ?? false);
    },
    /** Moves the clock, and lets the deck read it as a pointer crossing it would. */
    pass: async (ms: number) => {
      setSystemTime(new Date(Date.now() + ms));
      const deck = toasts.querySelector("[data-toast-deck]")!;
      for (const type of ["pointerover", "pointerout"]) await act(async () => { deck.dispatchEvent(new PointerEvent(type, { bubbles: true, pointerType: "mouse", relatedTarget: document.body })); });
      await act(async () => { await new Promise((resolve) => setTimeout(resolve, 20)); });
    },
  };
}

describe("the words of the question after an export", () => {
  test.each([
    ["es-419", "606", "¿Conoces a alguien que todavía hace el 606 a mano?"],
    ["es-419", "607", "¿Conoces a alguien que todavía hace el 607 a mano?"],
    ["en", "606", "Know someone who still does the 606 by hand?"],
    ["en", "607", "Know someone who still does the 607 by hand?"],
  ] as const)("%s after a %s is one sentence with the form in it", async (language, form, sentence) => {
    const said = (await translate(language)).t("cuadrao_invitation.after_export", { form });
    assert.ok(said === sentence, said);
  });

  test.each([
    ["es-419", "Invitar a Cuadrao", "Comparte Cuadrao con alguien que lleve las cuentas de uno o varios negocios."],
    ["en", "Invite to Cuadrao", "Share Cuadrao with someone who keeps the books for one or more businesses."],
  ] as const)("%s keeps the button and the window's line", async (language, button, line) => {
    const { t } = await translate(language);
    assert.ok(t("cuadrao_invitation.title") === button, t("cuadrao_invitation.title"));
    assert.ok(t("cuadrao_invitation.subtitle") === line, t("cuadrao_invitation.subtitle"));
  });
});

describe("the export's answer", () => {
  const scope = { userId: "synthetic-person", businessId: "synthetic-business", grantId: "00000000-0000-4000-8000-000000000001" };
  test.each([["606", "606"], ["607", "607"], [null, undefined], ["608", undefined], ["", undefined]] as const)("X-Invite-Card %s reads as %s", async (header, expected) => {
    setChosenGrant(scope.grantId);
    globalThis.fetch = (async () => new Response("Contraparte", { headers: { "Content-Type": "text/csv; charset=utf-8", "Content-Disposition": 'attachment; filename="Compras 606.csv"', ...(header === null ? {} : { "X-Invite-Card": header }) } })) as unknown as typeof fetch;
    try {
      const file = await downloadRecordsExport(scope, reportRequestSchema.parse({}), { mode: "dgii", format: "csv" });
      assert.ok(file.inviteCard === expected, String(file.inviteCard));
    } finally { setChosenGrant(null); }
  });
});

describe("the question after a clean 606 or 607 export", () => {
  test.each(["606", "607"] as const)("the server's %s answer turns the result notice into the question, and says once that it was drawn", async (form) => {
    const view = await registros({ offer: form });
    await view.exportDgii();
    assert.ok(view.reads() === DONE && view.writes.length === 0, "the notice says the result first, and nothing is written yet");
    await view.pass(8000);
    assert.ok(view.reads() === question(form), view.reads());
    assert.ok(view.button(INVITE) !== undefined && view.button("Cerrar") !== undefined, "one button and the X");
    await view.page.settle(() => view.writes.length > 0);
    assert.ok(view.writes.join() === SHOWN, view.writes.join());
  });

  test("the button opens the invitation window through the shell and is not a close", async () => {
    const view = await registros({ offer: "606" });
    await view.exportDgii();
    await view.pass(8000);
    await view.page.click(view.button(INVITE));
    assert.ok(view.opened.length === 1 && view.opened[0].isConnected, "the shell is asked once, with a place for focus to return to");
    assert.ok(view.card() === null, "the question leaves");
    assert.ok(view.writes.join() === SHOWN, view.writes.join());
  });

  test("the X says closed, once", async () => {
    const view = await registros({ offer: "606" });
    await view.exportDgii();
    await view.pass(8000);
    await view.page.click(view.button("Cerrar"));
    await view.page.settle(() => view.writes.length === 2);
    assert.ok(view.writes.join() === `${SHOWN},${CLOSED}` && view.card() === null && view.opened.length === 0, view.writes.join());
  });

  test.each([
    ["the server's answer carries no card", { offer: null }],
    ["invitations are off in the shell", { offer: "606", invitations: false }],
  ] as const)("no question and no write when %s", async (_why, options) => {
    const view = await registros(options);
    await view.exportDgii();
    await view.pass(8000);
    assert.ok(view.card() === null && view.reads() === "", view.reads());
    await view.pass(12000);
    assert.ok(view.writes.length === 0 && view.opened.length === 0, view.writes.join());
  });

  test("a write the server refuses shows nothing", async () => {
    const view = await registros({ offer: "606", writeStatus: 503 });
    await view.exportDgii();
    await view.pass(8000);
    await view.page.settle(() => view.writes.length === 1);
    await view.page.click(view.button("Cerrar"));
    await view.page.settle(() => view.writes.length === 2);
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 20)); });
    assert.ok(view.toasts.querySelector('[data-testid="toast"]') === null && document.querySelector('[role="alert"]') === null, "no error anywhere");
  });

  test("leaving the screen while the notice waits means no question", async () => {
    const view = await registros({ offer: "606" });
    await view.exportDgii();
    Object.assign(view.page.context, { panel: { kind: "inbox" } });
    await view.page.rerender();
    await view.pass(8000);
    assert.ok(view.card() === null && view.writes.length === 0, view.writes.join());
  });

  test("a file that arrives after the person left Registros brings its notice and no question", async () => {
    const view = await registros({ offer: "606" });
    const served = globalThis.fetch;
    let arrive = () => {};
    const left = new Promise<void>((resolve) => { arrive = resolve; });
    globalThis.fetch = (async (input, init) => { if (String(input).endsWith("/reports/export")) await left; return served(input, init); }) as typeof fetch;
    await view.startDgii();
    await cleanup();
    await act(async () => { arrive(); });
    await view.page.settle(() => view.toasts.textContent?.includes(DONE) ?? false);
    await view.pass(8000);
    assert.ok(view.card() === null && view.reads() === "" && view.writes.length === 0, `${view.reads()} ${view.writes.join()}`);
  });

  test("leaving the screen takes the question away at once", async () => {
    const view = await registros({ offer: "606" });
    await view.exportDgii();
    await view.pass(8000);
    assert.ok(view.card() !== null, "the question is up");
    Object.assign(view.page.context, { panel: { kind: "inbox" } });
    await view.page.rerender();
    assert.ok(view.card() === null, "it left with the screen");
  });

  test("starting a new export takes the question, or the notice's promise of one, away", async () => {
    const view = await registros({ offer: "606" });
    // The file never arrives, so nothing but the start of the export can have acted.
    const start = () => view.page.exportJob.start({
      panel: { scope: { userId: "synthetic-person", businessId: "synthetic-business", grantId: null }, request: reportRequestSchema.parse({}), periodLabel: "", filterCount: 0 },
      choice: { mode: "dgii", format: "csv" }, filename: "Compras 606.csv", onSaved() {},
      exportFile: (_scope, _request, _choice, signal) => new Promise((_, reject) => { signal?.addEventListener("abort", () => reject(new Error("stopped"))); }),
    });
    await view.exportDgii();
    await view.pass(8000);
    assert.ok(view.card() !== null, "the question is up");
    let pending = start();
    await view.page.settle(() => view.page.exportJob.snapshot().state.kind === "preparing");
    assert.ok(view.card() === null, "the question left when the export started");
    await act(async () => { view.page.exportJob.retire(); await pending; });

    await view.exportDgii();
    pending = start();
    await view.page.settle(() => view.page.exportJob.snapshot().state.kind === "preparing");
    await view.pass(8000);
    assert.ok(view.card() === null && view.reads() === "" && view.writes.join() === SHOWN, `the second notice left without asking: ${view.writes.join()}`);
    await act(async () => { view.page.exportJob.retire(); await pending; });
  });
});
