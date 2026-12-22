import assert from "node:assert/strict";
import { afterEach, beforeEach, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import type { BusinessAccount } from "@/lib/business-api";
import { factsRevision, type BusinessDossier, type ListoGap, type ReviewFlagCode } from "@/lib/business-dossier";
import type { BusinessContextValue, BusinessPanelState } from "@/components/business-app/BusinessWorkspace";
import { dossierFixtureIds } from "@/components/business-app/dossier-fixtures";
import { getChosenGrant } from "@/lib/business-grant";
import en from "@/public/locales/en/common.json";
import es from "@/public/locales/es-419/common.json";
import { flaggedReceipt, READ_VALUES, refusal } from "./fixtures/review-flags";

const accounts: BusinessAccount[] = [{ id: "acct-ops", nickname: "Caja", currency: "DOP", type: "cash" }];
const locales = { "es-419": es, en } as const;
type Language = keyof typeof locales;
const original = { fetch: globalThis.fetch, mock: process.env.NEXT_PUBLIC_MOCK_AUTH };
// The tax fields the server lists for a 606 (src/argus/domain/business/dgii_columns.py), the ones a flag can point at.
const fields = { "606": [
  { name: "rnc", label: "RNC o Cédula", kind: "text", options: [] },
  { name: "ncf", label: "NCF", kind: "text", options: [] },
  { name: "itbis", label: "ITBIS Facturado", kind: "money", options: [] },
  { name: "category", label: "Tipo de gasto", kind: "select", options: ["02"], labels: { "02": "Gastos por trabajos, suministros y servicios" } },
], "607": [] };

beforeEach(() => {
  GlobalRegistrator.register({ url: "http://localhost/biz" });
  process.env.NEXT_PUBLIC_MOCK_AUTH = "true";
  Object.defineProperty(globalThis, "IS_REACT_ACT_ENVIRONMENT", { configurable: true, writable: true, value: true });
});
afterEach(async () => {
  globalThis.fetch = original.fetch;
  if (original.mock === undefined) delete process.env.NEXT_PUBLIC_MOCK_AUTH;
  else process.env.NEXT_PUBLIC_MOCK_AUTH = original.mock;
  await GlobalRegistrator.unregister();
});

/** What the server answers a recorded approval with. Flags are read on every request, so they stay; the record leaves the Bandeja. */
function recorded(dossier: BusinessDossier): BusinessDossier {
  return { ...dossier, version: dossier.version + 1, review_state: "accepted", approval_available: false, bandeja_group: { group: null, reason: null, label: "accepted" }, listo_gaps: [], confirmable: [], approval_result: { status: "recorded", activity_id: "70000000-0000-4000-8000-000000000001", reviewed_version: dossier.version, approved_revision: factsRevision(dossier), approved_at: "2026-10-31T14:40:00Z", actor: dossier.history.at(-1)!.actor } };
}

/** A flagged read with the gaps the server's Bandeja rule gives it. */
async function flagged(codes: readonly ReviewFlagCode[], gaps: readonly ListoGap[], confirmable = gaps): Promise<BusinessDossier> {
  const dossier = await flaggedReceipt(codes, accounts);
  dossier.listo_gaps = gaps;
  const reasons = {
    invalid_rnc: { field: "rnc", words: "business.transactions.layout.workflow.missing.invalid_rnc" },
    invalid_ncf: { field: "ncf", words: "business.transactions.layout.workflow.missing.invalid_ncf" },
    missing_date: { field: "occurred_on", words: "business.transactions.layout.workflow.missing.missing_date" },
    review_flag: { field: null, words: "business.dossier.placeholder.gap.review_flag.title" },
    unverified_sender: { field: null, words: "business.dossier.placeholder.gap.unverified_sender.title" },
  };
  dossier.reasons = Object.fromEntries(Object.entries(reasons).filter(([code]) => gaps.some(gap => gap === code)));
  dossier.confirmable = confirmable;
  dossier.bandeja_group = gaps.length ? { group: "attention", reason: gaps[0], label: "needs_attention" } : { group: "listo", reason: null, label: "ready" };
  return dossier;
}

type Approval = { body: Record<string, unknown>; key: string | null };

/** One receipt's server. Each approval is answered by the next of `answers`, then by a recorded approval. */
function serve(dossier: BusinessDossier, ...answers: Response[]) {
  const approvals: Approval[] = [];
  globalThis.fetch = async (url, init) => {
    const path = new URL(String(url)).pathname;
    if (path.endsWith("/business/fiscal-profile/fields")) return Response.json(fields);
    if (path.endsWith(`/business/drafts/${dossier.draft_id}/dossier`)) return Response.json(dossier);
    if (path.endsWith(`/business/drafts/${dossier.draft_id}/approve`) && init?.method === "POST") {
      approvals.push({ body: JSON.parse(String(init.body)), key: new Headers(init.headers).get("Idempotency-Key") });
      return answers.shift() ?? Response.json(recorded(dossier));
    }
    return Response.json({ code: "not_found" }, { status: 404 });
  };
  return approvals;
}

async function render(dossier: BusinessDossier, language: Language = "es-419") {
  const { act } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const i18next = (await import("i18next")).default;
  const { I18nextProvider } = await import("react-i18next");
  const { BusinessContext } = await import("@/components/business-app/BusinessWorkspace");
  const { liveBusinessDataSource } = await import("@/components/business-app/business-data");
  const { default: Review } = await import("@/components/business-app/ReceiptDossierReview");
  const i18n = i18next.createInstance();
  await i18n.init({ lng: language, resources: { [language]: { translation: locales[language] } }, interpolation: { escapeValue: false } });
  const opened: BusinessPanelState[] = [];
  const context = {
    source: liveBusinessDataSource,
    reload: () => undefined,
    records: { inbox: [], notes: [], notesError: false, notesTruncated: false, error: false, workspace: null },
    guardPanel: () => () => undefined,
    openPanel: (panel: BusinessPanelState) => { opened.push(panel); },
    actions: { create: [] },
    panel: { kind: "draft", draftId: dossier.draft_id },
    chosen: null,
    revision: 0,
  } as unknown as BusinessContextValue;
  const host = document.createElement("div");
  document.body.appendChild(host);
  const root = createRoot(host);
  const show = (value: BusinessContextValue) => act(async () => {
    root.render(<I18nextProvider i18n={i18n}><BusinessContext.Provider value={value}><Review draftId={dossier.draft_id} /></BusinessContext.Provider></I18nextProvider>);
  });
  await show(context);
  const settle = async () => { for (let turn = 0; turn < 5; turn += 1) await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); }); };
  await settle();
  const copy = locales[language].business.dossier;
  const button = (label: string, within: ParentNode = document) => [...within.querySelectorAll("button")].find((item) => item.textContent === label);
  const step = () => document.querySelector<HTMLElement>('[data-testid="dossier-problem-list"]');
  const tap = async (label: string, within?: ParentNode) => {
    const target = button(label, within);
    assert.ok(target, `${label} is offered`);
    await act(async () => target.click());
    await settle();
  };
  return {
    act, host, opened, settle, button, step, tap,
    reloadDossier: async () => { await show({ ...context, source: { ...context.source } }); await settle(); },
    /** The directory answers with the grant this record is read under. */
    chooseBusiness: async () => { await show({ ...context, chosen: { grant_id: getChosenGrant() } as BusinessContextValue["chosen"] }); await settle(); },
    /** The workspace answers after the record: "Agregar nota" joins Más, above the other rows. */
    workspaceAnswers: async () => {
      const records = { ...context.records, workspace: { typed_notes_available: true } } as BusinessContextValue["records"];
      await show({ ...context, chosen: { grant_id: getChosenGrant() } as BusinessContextValue["chosen"], records }); await settle();
    },
    approve: () => tap(copy.approve_action),
    approveAnyway: () => tap(copy.confirm.accept_anyway, step() ?? undefined),
    // A recorded receipt offers no Aceptar and has no Bandeja pill.
    recorded: () => host.querySelector('[data-testid="receipt-review-footer"]') !== null && host.querySelector("[data-review-primary]") === null && host.querySelector('[data-testid="status-pill"]') === null,
    problems: () => [...(step()?.querySelectorAll('[role="option"]') ?? [])].map(item => item.getAttribute("data-reason")),
    pickFirst: async () => {
      const row = step()?.querySelector<HTMLButtonElement>('[role="option"]');
      assert.ok(row);
      await act(async () => row.click());
      await settle();
    },
    status: (row: string) => host.querySelector<HTMLElement>(`[data-testid="row-status-${row}"]`),
    close: async () => { await act(async () => root.unmount()); host.remove(); },
  };
}

const copy = es.business.dossier;
const flagCopy = copy.review_flag;

test("an RNC with a wrong check digit opens a step before approval, with focus on the first row", async () => {
  const dossier = await flagged(["rnc_check_digit"], ["invalid_rnc", "review_flag"]);
  const approvals = serve(dossier);
  const page = await render(dossier);
  try {
    assert.equal(page.status("rnc")?.getAttribute("data-status"), "warn", "the RNC row names the error before any tap");
    assert.ok(page.status("rnc")?.getAttribute("aria-label")?.includes(flagCopy.rnc_check_digit.text));
    await page.approve();
    const step = page.step();
    assert.ok(step, "approval stops at the step");
    assert.ok(step.closest('[data-testid="dossier-status"]'));
    assert.equal(step.querySelector("h2")?.textContent, "2 por resolver");
    assert.deepEqual(page.problems(), ["invalid_rnc", "review_flag"]);
    assert.doesNotMatch(step.textContent ?? "", /606/);
    assert.ok(page.button(copy.confirm.accept_anyway, step));
    assert.ok(document.activeElement === step.querySelector('[role="option"]'));
    assert.equal(approvals.length, 0, "nothing is sent while the step is open");
  } finally {
    await page.close();
  }
});

test("Picking the first row closes the list, approves nothing and points at the RNC row", async () => {
  const dossier = await flagged(["rnc_check_digit"], ["invalid_rnc", "review_flag"]);
  const approvals = serve(dossier);
  const page = await render(dossier);
  try {
    assert.equal(page.host.querySelector('[data-fact="rnc"]')?.getAttribute("data-flash"), null);
    await page.approve();
    await page.pickFirst();
    assert.ok(page.step() === null);
    assert.equal(approvals.length, 0);
    assert.ok(page.host.querySelector('[data-fact="rnc"]')?.getAttribute("data-flash"), "the RNC's own row flashes");
  } finally {
    await page.close();
  }
});

test("an RNC error says it once, with no revisar on the row, and the pencil opens the RNC as read", async () => {
  const dossier = await flagged(["rnc_check_digit", "itbis_high"], ["invalid_rnc", "review_flag"]);
  serve(dossier);
  const page = await render(dossier);
  try {
    const row = (key: string) => page.host.querySelector<HTMLElement>(`[data-fact="${key}"]`)!;
    assert.equal(page.status("rnc")?.getAttribute("aria-label"), flagCopy.rnc_check_digit.text, "the RNC row says its error once, not revisar");
    assert.equal(page.status("itbis")?.getAttribute("aria-label"), flagCopy.itbis_high.text, "the high ITBIS line says it once, not revisar");
    const [pencil, ...others] = row("rnc").querySelectorAll("button[aria-label]");
    assert.equal(pencil?.getAttribute("aria-label"), `${copy.edit} · RNC`);
    assert.equal(others.length, 0, "the pencil is the row's one action");
    await page.act(async () => pencil.click());
    await page.settle();
    const rnc = page.host.querySelector<HTMLInputElement>('[data-testid="edit-rnc"] input');
    assert.ok(document.activeElement === rnc, "the RNC's own row opens");
    assert.equal(rnc?.value, READ_VALUES.rnc.flagged);
  } finally {
    await page.close();
  }
});

test("an e-CF that disputes the RNC read leaves no revisar on the RNC row", async () => {
  const dossier = await flagged([], []);
  dossier.ecf_checks = { encf: null, tipo_ecf: null, checked_at: "2026-10-10T14:25:00Z", checks: [{ name: "read_matches_xml", state: "failed", code: "read_differs", detail: { rnc: `read=${READ_VALUES.rnc.clean} xml=${READ_VALUES.rnc.flagged}` } }] } as unknown as BusinessDossier["ecf_checks"];
  serve(dossier);
  const page = await render(dossier);
  try {
    assert.notEqual(page.status("rnc")?.getAttribute("aria-label"), copy.placeholder.doubtful_read);
  } finally {
    await page.close();
  }
});

test("the date the XML disputes says revisar on its row", async () => {
  const dossier = await flagged([], []);
  dossier.ecf_checks = { encf: "E310000000777", tipo_ecf: "31", checked_at: "2026-10-10T14:25:00Z", checks: [{ name: "read_matches_xml", state: "failed", code: "read_differs", detail: { occurred_on: "read=2026-10-09 xml=2026-10-08" } }] };
  serve(dossier);
  const page = await render(dossier);
  try {
    assert.equal(page.status("occurred_on")?.getAttribute("data-status"), "warn");
    assert.equal(page.status("occurred_on")?.getAttribute("aria-label"), copy.placeholder.doubtful_read);
  } finally {
    await page.close();
  }
});

test("Escape and an outside press close the step without approving", async () => {
  const dossier = await flagged(["rnc_check_digit"], ["invalid_rnc", "review_flag"]);
  const approvals = serve(dossier);
  const page = await render(dossier);
  try {
    await page.approve();
    await page.act(async () => document.activeElement?.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true })));
    await page.settle();
    assert.ok(page.step() === null);
    assert.ok(document.activeElement === page.button(copy.approve_action));
    await page.tap("2 por resolver");
    assert.ok(page.button(copy.confirm.accept_anyway) === undefined);
    await page.tap("2 por resolver");
    await page.approve();
    await page.act(async () => document.body.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true })));
    await page.settle();
    assert.ok(page.step() === null);
    assert.equal(approvals.length, 0);
  } finally {
    await page.close();
  }
});

test("fixing a gap dismisses acceptance even when the server returns the same draft version", async () => {
  const dossier = await flagged(["ncf_malformed"], ["invalid_ncf", "missing_rnc", "missing_itbis"]);
  const approvals = serve(dossier);
  const page = await render(dossier);
  try {
    await page.approve();
    assert.ok(page.button(copy.confirm.accept_anyway));
    Object.assign(dossier, await flagged(["ncf_malformed"], ["invalid_ncf", "missing_itbis"]));
    await page.reloadDossier();
    assert.ok(page.step() === null);
    await page.tap("2 por resolver");
    assert.deepEqual(page.problems(), dossier.listo_gaps);
    assert.ok(page.button(copy.confirm.accept_anyway) === undefined);
    assert.deepEqual(approvals, []);
  } finally {
    await page.close();
  }
});

test("Aceptar de todos modos sends every confirmed gap and the suggestion shown on screen", async () => {
  const dossier = await flagged(["rnc_check_digit"], ["invalid_rnc", "review_flag"]);
  const suggestions = { category: { value: "02", source: "last_choice" } } as const;
  dossier.declaration_suggestions = { ...suggestions, payment_method: null };
  const approvals = serve(dossier);
  const page = await render(dossier);
  try {
    await page.approve();
    await page.approveAnyway();
    assert.ok(page.step() === null);
    assert.deepEqual(approvals.map((item) => item.body), [{ version: dossier.version, action: dossier.approval_action, accept_gaps: dossier.listo_gaps, suggestions }]);
    assert.ok(approvals[0].key, "the request carries a key");
    assert.ok(page.recorded(), "the receipt is recorded");
  } finally {
    await page.close();
  }
});

test("a refusal updates the list and the next approval names the new gaps with a new key", async () => {
  const dossier = await flagged(["ncf_malformed"], ["invalid_ncf"]);
  const updated = ["invalid_ncf", "missing_itbis"] satisfies ListoGap[];
  const approvals = serve(dossier, refusal("not_listo", { gaps: updated, confirmable: updated }));
  const page = await render(dossier);
  try {
    await page.approve();
    await page.approveAnyway();
    const step = page.step();
    assert.ok(step, "the refusal opens a new confirmation");
    assert.deepEqual(page.problems(), updated);
    assert.equal(approvals.length, 1, "the new gaps need their own confirmation");
    await page.approveAnyway();
    assert.deepEqual(approvals.map((item) => item.body), [
      { version: dossier.version, action: dossier.approval_action, accept_gaps: ["invalid_ncf"] },
      { version: dossier.version, action: dossier.approval_action, accept_gaps: updated },
    ]);
    assert.ok(approvals[0].key && approvals[1].key);
    assert.notEqual(approvals[1].key, approvals[0].key);
    assert.ok(page.recorded(), "the receipt is recorded");
  } finally {
    await page.close();
  }
});

test("a refusal that names whose document it is shows the title alone, and an accept over it names it", async () => {
  const dossier = await flagged([], []);
  const gaps = ["made_out_to_other"] satisfies ListoGap[];
  const approvals = serve(dossier, refusal("not_listo", { gaps, confirmable: gaps }));
  const page = await render(dossier);
  try {
    await page.approve();
    assert.deepEqual([...page.step()!.querySelectorAll('[role="option"]')].map((row) => row.textContent), ["No está a nombre de este negocio"]);
    await page.approveAnyway();
    assert.deepEqual(approvals.map((item) => item.body.accept_gaps), [undefined, gaps]);
    assert.ok(page.recorded());
  } finally {
    await page.close();
  }
});

for (const chosen of ["before", "after"] as const) test(`a wrong type named by a refusal leads to Venta in Más, with the Business chosen ${chosen} the tap`, async () => {
  const dossier = await flagged([], []);
  const gaps = ["looks_like_sale"] satisfies ListoGap[];
  serve(dossier, refusal("not_listo", { gaps, confirmable: gaps }));
  const page = await render(dossier);
  try {
    if (chosen === "before") await page.chooseBusiness();
    await page.approve();
    assert.deepEqual([...page.step()!.querySelectorAll('[role="option"]')].map((row) => row.textContent), ["Parece una ventaLo emitió este negocio"]);
    Object.assign(dossier, { ...await flagged([], gaps), version: dossier.version + 1, reasons: { looks_like_sale: { field: "document_type", words: "" } } });
    await page.pickFirst();
    assert.ok(page.step() === null);
    assert.equal(page.host.querySelector('[data-testid="receipt-more"] button')?.getAttribute("aria-expanded"), "true");
    const venta = () => page.host.querySelector<HTMLButtonElement>('[data-testid="receipt-mark-sale"]');
    assert.equal(venta()?.disabled, chosen === "after");
    if (chosen === "after") await page.chooseBusiness();
    assert.equal(venta()?.disabled, false);
    assert.ok(document.activeElement === venta());
    const rows = () => page.host.querySelectorAll('[data-testid="receipt-more"] [role^="menuitem"]').length;
    const [row, before] = [venta(), rows()];
    await page.workspaceAnswers();
    assert.equal(rows(), before + 1);
    assert.ok(venta() === row && document.activeElement === row, "a row that joins the menu leaves the others in place");
  } finally {
    await page.close();
  }
});

test("Selecting the date after a refusal points at its first gap even when the dossier showed Listo", async () => {
  const dossier = await flagged([], []);
  const current = await flagged(["ncf_malformed"], ["missing_date", "invalid_ncf"], ["invalid_ncf"]);
  const approvals = serve(dossier, refusal("not_listo", { gaps: ["missing_date", "invalid_ncf"], confirmable: ["invalid_ncf"] }));
  const page = await render(dossier);
  const label = () => page.host.querySelector('[data-testid="status-pill"]')?.getAttribute("data-label");
  try {
    await page.approve();
    const step = page.step();
    assert.ok(step);
    assert.ok(page.button(copy.confirm.accept_anyway) === undefined);
    assert.equal(label(), "ready");
    assert.equal(step.querySelector("h2")?.textContent, "Corrige 2 datos antes de aceptar");
    Object.assign(dossier, current);
    await page.pickFirst();
    assert.ok(page.step() === null);
    assert.ok(page.host.querySelector('[data-fact="occurred_on"]')?.getAttribute("data-flash"), "the date row flashes");
    assert.ok(document.activeElement === page.host.querySelector('[data-fact="occurred_on"] button[data-row-value]'));
    assert.equal(label(), "needs_attention");
    await page.approve();
    assert.ok(page.step(), "the latest gaps remain after closing the list");
    assert.ok(page.button(copy.confirm.accept_anyway) === undefined);
    assert.equal(approvals.length, 1);
    assert.deepEqual(approvals[0].body, { version: dossier.version, action: dossier.approval_action });
  } finally {
    await page.close();
  }
});

for (const origin of ["dossier", "refusal"] as const) {
  test(`closing a hard gap from the ${origin} rechecks a sender cleared at the same version`, async () => {
    const gaps = ["invalid_ncf", "unverified_sender"] satisfies ListoGap[];
    const dossier = origin === "dossier" ? await flagged(["ncf_malformed"], gaps, ["invalid_ncf"]) : await flagged(["ncf_malformed"], []);
    const current = await flagged(["ncf_malformed"], ["invalid_ncf"]);
    const approvals = serve(dossier, ...(origin === "refusal" ? [refusal("not_listo", { gaps, confirmable: ["invalid_ncf"] })] : []));
    const page = await render(dossier);
    try {
      await page.approve();
      assert.ok(page.step());
      assert.ok(page.button(copy.confirm.accept_anyway, page.step()!) === undefined);
      assert.equal(dossier.version, current.version);
      Object.assign(dossier, current);
      await page.act(async () => document.activeElement?.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true })));
      await page.settle();
      await page.approve();
      assert.equal(page.step()?.querySelector("h2")?.textContent, "1 por resolver");
      assert.deepEqual(page.problems(), ["invalid_ncf"]);
      await page.approveAnyway();
      assert.deepEqual(approvals.at(-1)?.body, { version: dossier.version, action: dossier.approval_action, accept_gaps: ["invalid_ncf"] });
      assert.ok(page.recorded());
    } finally {
      await page.close();
    }
  });
}

test("a read that restarted is listed and offers no acceptance", async () => {
  const dossier = await flagged([], []);
  const approvals = serve(dossier, refusal("not_listo", { gaps: ["reading"], confirmable: [] }));
  const page = await render(dossier);
  try {
    await page.approve();
    const step = page.step();
    assert.ok(step);
    assert.equal(step.querySelector("h2")?.textContent, "Corrige 1 dato antes de aceptar");
    assert.deepEqual(page.problems(), ["reading"]);
    assert.ok(page.button(copy.confirm.accept_anyway) === undefined);
    assert.equal(approvals.length, 1);
    await page.pickFirst();
    await page.approve();
    assert.equal(approvals.length, 2, "the owner can try again after the read finishes");
    assert.deepEqual(approvals[1].body, approvals[0].body);
    assert.notEqual(approvals[1].key, approvals[0].key, "a new request must not replay the saved refusal");
    assert.ok(page.recorded());
  } finally {
    await page.close();
  }
});

test("a repeat marked after the record opened is listed and offers no acceptance", async () => {
  const dossier = await flagged([], []);
  const approvals = serve(dossier, refusal("not_listo", { gaps: ["duplicate"], confirmable: [] }));
  const page = await render(dossier);
  try {
    await page.approve();
    const step = page.step();
    assert.ok(step, "the refusal opens the list to resolve");
    assert.equal(step.querySelector("h2")?.textContent, "Corrige 1 dato antes de aceptar");
    assert.deepEqual(page.problems(), ["duplicate"]);
    assert.ok(page.button(copy.confirm.accept_anyway) === undefined);
    assert.equal(approvals.length, 1);
  } finally {
    await page.close();
  }
});

test("a record being read offers no Aceptar", async () => {
  const dossier = await flagged([], []);
  Object.assign(dossier, { bandeja_group: { group: "reading", reason: "reading", label: "reading" }, approval_available: false, approval_action: null });
  const approvals = serve(dossier);
  const page = await render(dossier);
  try {
    const accept = page.button(copy.approve_action);
    assert.ok(accept, "Aceptar shows");
    assert.ok(accept.disabled === true, "Aceptar is off while the read runs");
    assert.equal(approvals.length, 0);
  } finally {
    await page.close();
  }
});

test("mixed gaps list every issue and offer no acceptance", async () => {
  const dossier = await flagged(["ncf_malformed"], ["invalid_ncf", "unverified_sender"], ["invalid_ncf"]);
  const approvals = serve(dossier);
  const page = await render(dossier);
  try {
    await page.approve();
    const step = page.step();
    assert.ok(step);
    assert.deepEqual(page.problems(), ["invalid_ncf", "unverified_sender"]);
    assert.ok(page.button(copy.confirm.accept_anyway) === undefined);
    assert.deepEqual(approvals, []);
  } finally {
    await page.close();
  }
});

test("an RNC of the wrong length and the flags share one step before anything is sent", async () => {
  // The server checks the digit only on 9 or 11 digits, so eight digits carry no RNC flag; the length alone makes it invalid.
  const dossier = await flagged(["ncf_malformed"], ["invalid_rnc", "invalid_ncf", "review_flag"]);
  dossier.facts.fiscal!.rnc = { state: "known", value: READ_VALUES.rnc.clean.slice(0, 8), origin: "extracted", verified: false, source_ids: [] };
  const approvals = serve(dossier);
  const page = await render(dossier);
  try {
    await page.approve();
    const step = page.step();
    assert.ok(step, "one step");
    assert.equal(document.querySelectorAll('[role="alertdialog"]').length, 0, "approval uses the header list");
    assert.equal(step.querySelector("h2")?.textContent, "3 por resolver");
    assert.deepEqual(page.problems(), ["invalid_rnc", "invalid_ncf", "review_flag"]);
    assert.equal(approvals.length, 0, "nothing is sent while the step is open");
    await page.approveAnyway();
    assert.deepEqual(approvals.map((item) => item.body), [{ version: dossier.version, action: dossier.approval_action, accept_gaps: dossier.listo_gaps }]);
    assert.ok(page.recorded(), "the receipt is recorded");
  } finally {
    await page.close();
  }
});

test("a high ITBIS shows on the ITBIS row, and as the server's reason it asks before approval", async () => {
  const dossier = await flagged(["itbis_high"], ["review_flag"]);
  const approvals = serve(dossier);
  const page = await render(dossier);
  try {
    assert.equal(page.status("itbis")?.getAttribute("aria-label"), flagCopy.itbis_high.text);
    await page.approve();
    assert.equal(page.step()?.querySelector("h2")?.textContent, "1 por resolver");
    assert.deepEqual(page.problems(), ["review_flag"]);
    assert.equal(approvals.length, 0);
    await page.approveAnyway();
    assert.deepEqual(approvals.map((item) => item.body), [{ version: dossier.version, action: dossier.approval_action, accept_gaps: dossier.listo_gaps }]);
    assert.ok(page.recorded(), "the receipt is recorded");
  } finally {
    await page.close();
  }
});

test("a number of another type than its document says Revisa el NCF on its row and in the list, and the accept names it", async () => {
  const dossier = await flagged(["ncf_type_differs"], ["review_flag"]);
  const approvals = serve(dossier);
  const page = await render(dossier);
  try {
    const status = page.status("fiscal_number");
    assert.equal(status?.getAttribute("data-status"), "warn");
    assert.equal(status?.getAttribute("aria-label"), flagCopy.ncf_malformed.title, "the row's warning says the title alone");
    assert.equal(page.host.querySelector('[data-testid="dossier-reason"]')?.textContent, flagCopy.ncf_malformed.title);
    await page.approve();
    assert.deepEqual(page.problems(), ["review_flag"]);
    const listed = page.step()?.querySelector('[role="option"]')?.textContent ?? "";
    assert.ok(listed.includes(flagCopy.ncf_malformed.title), `the list says the title: ${listed}`);
    assert.ok(!listed.includes(flagCopy.ncf_malformed.text), "the list says no format text");
    assert.equal(approvals.length, 0);
    await page.approveAnyway();
    assert.deepEqual(approvals.map((item) => item.body), [{ version: dossier.version, action: dossier.approval_action, accept_gaps: dossier.listo_gaps }]);
  } finally {
    await page.close();
  }
});

test("an accepted e-CF the 606 holds for another type than its QR says Revisa el NCF on its row; one accepted over says nothing", async () => {
  for (const held of [true, false]) {
    const dossier = recorded(await flagged([], []));
    dossier.facts.fiscal = { ...dossier.facts.fiscal!, ncf: { state: "unknown", value: null, origin: null, verified: false, source_ids: [] }, ecf: { state: "known", value: "E320000000005", origin: "extracted", verified: false, source_ids: [] } };
    dossier.fiscal_value = "ecf";
    dossier.review_flags = [{ code: "ncf_type_differs", field: "ncf", confirm: held }];
    dossier.missing = held ? ["invalid_ncf"] : [];
    dossier.reasons = held ? { invalid_ncf: { field: "ncf", words: "business.transactions.layout.workflow.missing.invalid_ncf" } } : {};
    serve(dossier);
    const page = await render(dossier);
    try {
      assert.ok(page.host.querySelector('[data-fact="fiscal_number"]')?.textContent?.startsWith(copy.field.ecf), "the row is the e-CF row");
      const status = page.status("fiscal_number");
      if (held) {
        assert.equal(status?.getAttribute("data-status"), "warn", "the held record's e-CF row warns");
        assert.equal(status?.getAttribute("aria-label"), flagCopy.ncf_malformed.title, "with the open record's words");
      } else {
        assert.ok(status === null, "a warning accepted over leaves the row clean");
      }
    } finally {
      await page.close();
    }
  }
});

test("a duplicate refusal after approving anyway names it and opens the record already approved", async () => {
  const dossier = await flagged(["rnc_check_digit"], ["invalid_rnc", "review_flag"]);
  const existing = dossierFixtureIds.ready;
  const approvals = serve(dossier, refusal("duplicate_comprobante", { existing_record_id: existing }));
  const page = await render(dossier);
  try {
    await page.approve();
    await page.approveAnyway();
    assert.equal(approvals.length, 1);
    const notice = page.host.querySelector('[data-testid="dossier-duplicate"]');
    assert.equal(notice?.querySelector("p")?.textContent, es.business.dossier.duplicate_recorded);
    assert.ok(page.step() === null);
    await page.tap(es.business.dossier.see_recorded, notice!);
    assert.deepEqual(page.opened, [{ kind: "draft", draftId: existing }]);
  } finally {
    await page.close();
  }
});

test("a receipt with no flags approves at once, as before", async () => {
  const dossier = await flagged([], []);
  const approvals = serve(dossier);
  const page = await render(dossier);
  try {
    assert.equal(page.status("rnc")?.getAttribute("data-status") === "warn", false, "no problem on the RNC row");
    assert.equal(page.status("itbis")?.getAttribute("data-status") === "warn", false, "nor on the ITBIS row");
    await page.approve();
    assert.ok(page.step() === null);
    assert.deepEqual(approvals.map((item) => item.body), [{ version: dossier.version, action: dossier.approval_action }]);
    assert.ok(page.recorded(), "the receipt is recorded");
  } finally {
    await page.close();
  }
});

test("in English, one step lists every gap", async () => {
  const dossier = await flagged(["rnc_check_digit", "ncf_malformed", "itbis_high"], ["invalid_rnc", "invalid_ncf", "review_flag"]);
  const approvals = serve(dossier);
  const page = await render(dossier, "en");
  try {
    await page.approve();
    const step = page.step();
    assert.ok(step);
    assert.equal(step.querySelector("h2")?.textContent, "3 to resolve");
    assert.deepEqual(page.problems(), dossier.listo_gaps);
    assert.doesNotMatch(step.textContent ?? "", /606/);
    await page.approveAnyway();
    assert.deepEqual(approvals.map((item) => item.body), [{ version: dossier.version, action: dossier.approval_action, accept_gaps: dossier.listo_gaps }]);
  } finally {
    await page.close();
  }
});

for (const field of ["net_amount", "legal_tip"] as const) {
  test(`${field} uses the Montos write, with its own row save and server version`, async () => {
    const dossier = await flaggedReceipt([], accounts);
    dossier.net_amount = { amount: "1000.00", source: "calculated" };
    dossier.facts.legal_tip = { state: "known", value: "100.00", origin: "extracted", verified: false, source_ids: [] };
    serve(dossier);
    const previous = globalThis.fetch;
    const writes: Record<string, unknown>[] = [];
    globalThis.fetch = async (url, init) => {
      if (new URL(String(url)).pathname.endsWith("/review") && init?.method === "PATCH") {
        writes.push(JSON.parse(String(init.body)));
        return Response.json({ ...dossier, version: dossier.version + 1, net_amount: { amount: "900.00", source: "edited" } });
      }
      return previous(url, init);
    };
    const page = await render(dossier);
    try {
      const open = page.host.querySelector<HTMLButtonElement>(`[data-fact="${field}"] button`)!;
      await page.act(async () => open.click());
      const input = page.host.querySelector<HTMLInputElement>(`input[data-testid="dossier-review-${field}"]`)!;
      assert.ok(input);
      if (field === "net_amount") assert.match(input.value, /1,000\.00/);
      await page.act(async () => {
        input.setSelectionRange(0, input.value.length);
        input.dispatchEvent(new InputEvent("beforeinput", { inputType: "insertText", data: "900.00", bubbles: true, cancelable: true }));
      });
      const save = page.host.querySelector<HTMLButtonElement>(`[data-fact="${field}"] button[aria-label^="Guardar"]`)!;
      await page.act(async () => save.click());
      await page.settle();
      assert.deepEqual(writes, [{ version: dossier.version, montos: { [field]: { state: "known", value: "900.00" } } }]);
      assert.ok(page.host.querySelector(`[data-fact="${field}"] [data-row-open]`) === null);
    } finally { await page.close(); }
  });
}
