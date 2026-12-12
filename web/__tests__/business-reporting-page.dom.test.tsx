import { recordedReportAnswer } from "./fixtures/recorded-report-answer";
import { createBusinessReportHttpFixture } from "./fixtures/business-report-http-fixture";
import assert from "node:assert/strict";
import { afterAll, afterEach, beforeAll, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import { act, useState } from "react";
import { createRoot, type Root } from "react-dom/client";
import i18next from "i18next";
import { I18nextProvider } from "react-i18next";
import { BusinessContext, type BusinessContextValue } from "@/components/business-app/BusinessWorkspace";
import RecordsPagePreview from "@/components/business-app/transacciones/RecordsPagePreview";
import { sampleRecordsPreferences } from "@/components/business-app/transacciones/sample-records-preferences";
import { businessReportRow, recordsSortToReport } from "@/lib/business-reporting-wire";
import type { ReportAnswer, ReportRecord, ReportSort } from "@/lib/business-reports-api";
import { DEFAULT_RECORDS_SORT, type RecordsSort } from "@/components/business-app/transacciones/records-pagination";
import spanish from "@/public/locales/es-419/common.json";
import { getChosenGrant, setChosenGrant } from "@/lib/business-grant";
import { useBusinessReport } from "@/components/business-app/transacciones/useBusinessReport";
import type { ReportingTransport } from "@/lib/business-reporting-wire";

let root: Root | undefined;
let previousGrant: string | null | undefined;
beforeAll(() => {
  GlobalRegistrator.register({ url: "http://localhost/biz", width: 1440, height: 900 });
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
});

async function mountSortPage({ connected = true, narrow = false, mixed = false, sortable = true, items = [row("zeta", "2.00"), { ...row("alfa", "1.00"), currency: mixed ? "USD" : "DOP" }] } = {}) {
  const sent: ReportSort[] = [];
  const opened: BusinessContextValue["panel"][] = [];
  const selected: RecordsSort[] = [];
  const i18n = i18next.createInstance();
  await i18n.init({ lng: "es-419", resources: { "es-419": { translation: spanish } }, interpolation: { escapeValue: false } });
  const context = { chosen: { space_id: "fixture-space", role: "owner", capabilities: ["read"] }, panel: { kind: "transactions" }, openPanel: (panel: BusinessContextValue["panel"]) => opened.push(panel), records: { workspace: null } } as unknown as BusinessContextValue;
  function Page() {
    const [sort, setSort] = useState(DEFAULT_RECORDS_SORT);
    const change = (next: RecordsSort) => { selected.push(next); sent.push(recordsSortToReport(next)); setSort(next); };
    return <RecordsPagePreview records={items.map(businessReportRow)} density="normal" preferences={{ ...sampleRecordsPreferences(), hidden: [], sort }} onSortChange={change} rowRef={() => undefined} resetKey="sort"
      connected={connected ? { answer: { ...recordedReportAnswer, items, matching_count: 2, page: 1, page_count: 1, effective_sort: recordsSortToReport(sort) }, onPage: () => undefined, onPageSize: () => undefined, onSort: sortable ? change : undefined } : undefined} />;
  }
  const host = document.createElement("div");
  document.body.appendChild(host); root = createRoot(host);
  await act(async () => root?.render(<I18nextProvider i18n={i18n}><BusinessContext.Provider value={context}><Page /></BusinessContext.Provider></I18nextProvider>));
  if (narrow) {
    host.querySelector<HTMLElement>('[data-testid="records-page-preview"] > div')!.style.setProperty("--records-narrow", "1");
    await act(async () => window.dispatchEvent(new Event("resize")));
  }
  return { host, sent, selected, opened };
}

test.each([
  ["date", "date_asc", "date_desc"],
  ["gross_amount", "amount_desc", "amount_asc"],
  ["counterparty", "name_asc", "name_desc"],
] as const)("the %s header sends %s then %s using its column key", async (column, first, second) => {
  const { host, sent, selected } = await mountSortPage();
  assert.equal(host.querySelector('th[data-col="date"]')?.getAttribute("aria-sort"), "descending");
  assert.deepEqual([...host.querySelectorAll("thead th")].filter((th) => th.querySelector("button")).map((th) => th.getAttribute("data-col")).sort(), ["counterparty", "date", "gross_amount"]);
  const button = host.querySelector<HTMLButtonElement>(`th[data-col="${column}"] button`)!;
  await act(async () => button.click());
  await act(async () => button.click());
  assert.deepEqual(sent, [first, second]);
  assert.deepEqual(selected.map((sort) => sort.key), [column, column]);
  assert.deepEqual([...host.querySelectorAll("tbody tr")].map((tr) => tr.getAttribute("data-record-id")), ["zeta", "alfa"]);
});

test("Adjunto shows a dash for an original alone and links to supporting files when counted", async () => {
  const fixture = createBusinessReportHttpFixture();
  const [original, , typed] = fixture.records;
  const appended = await fixture.request(`/business/drafts/${typed.draft_id}/supporting-files`, {
    method: "POST",
    headers: { "Content-Type": "text/plain", "X-Document-Filename": "respaldo.txt", "X-Draft-Version": String(typed.revision), "Idempotency-Key": "append-support" },
    body: new Blob(["Synthetic supporting file"], { type: "text/plain" }),
  });
  assert.equal(appended.status, 200);
  const response = await fixture.request("/business/reports/query", {
    method: "POST",
    body: JSON.stringify({ filters: { record_families: ["purchase"], period: { kind: "all" } }, page_size: 25 }),
  });
  const { items } = await response.json() as ReportAnswer;
  const selected = [original, typed].map(row => items.find(item => item.row_id === row.row_id)!);
  const { host, opened } = await mountSortPage({ items: selected });
  const [left, right] = [...host.querySelectorAll('tbody td[data-col="attachment"]')];
  assert.equal(left.textContent?.trim(), "-");
  assert.ok(left.querySelector("button") !== null, "an editable empty cell can add a file");
  assert.ok(left.querySelector('[data-testid="record-proof"]') === null, "an original is not a supporting file");
  const supporting = right.querySelector<HTMLButtonElement>('[data-testid="record-proof"]');
  assert.equal(supporting?.textContent?.trim(), "1");
  assert.ok(supporting?.querySelector("svg") != null, "a supporting file shows the existing icon");
  await act(async () => supporting!.click());
  assert.deepEqual(opened, [{ kind: "draft", draftId: typed.draft_id, list: "transactions", detailsCard: "support" }]);
});

test("a mixed-currency preview refuses the amount header and keeps its default sort", async () => {
  const { host, sent } = await mountSortPage({ connected: false, mixed: true });
  const button = host.querySelector<HTMLButtonElement>('th[data-col="gross_amount"] button')!;
  assert.equal(button.getAttribute("aria-disabled"), "true");
  await act(async () => button.click());
  assert.deepEqual(sent, []);
  assert.equal(host.querySelector('th[data-col="date"]')?.getAttribute("aria-sort"), "descending");
  assert.equal(host.querySelector('[role="status"]')?.textContent, spanish.business.transactions.pagination.amount_requires_currency);
});

test("a narrow server page without sort support keeps only newest enabled", async () => {
  const { host, sent } = await mountSortPage({ narrow: true, sortable: false });
  const picker = [...host.querySelectorAll("button")].find((button) => button.textContent?.includes(spanish.business.transactions.pagination.newest));
  assert.ok(picker);
  await act(async () => picker.click());
  const newest = [...document.querySelectorAll<HTMLButtonElement>('[role="dialog"] button')].find((button) => button.textContent === spanish.business.transactions.pagination.newest)!;
  assert.ok(newest);
  const menuOptions = [...newest.parentElement!.querySelectorAll("button")];
  assert.equal(menuOptions.length, 6);
  assert.deepEqual(menuOptions.map((button) => button.disabled), [false, true, true, true, true, true]);
  await act(async () => newest.click());
  assert.deepEqual(sent, []);
});
afterEach(async () => { if (root) await act(async () => root?.unmount()); root = undefined; if (previousGrant !== undefined) setChosenGrant(previousGrant); previousGrant = undefined; document.body.innerHTML = ""; });
afterAll(async () => { await GlobalRegistrator.unregister(); });

const row = (id: string, amount: string | null): ReportRecord => ({
  row_id: `draft:${id}`, draft_id: id, linked_activity_ids: [], revision: 3, report_date: null, date_basis: "document_issue", family: "purchase", stage: null,
  technical_state: "processing", ready: false, missing: ["detail_missing"], reasons: { detail_missing: { field: null, words: "business.transactions.layout.workflow.missing.detail_missing" } }, workflow_blockers: [], currency: amount ? "DOP" : null, gross_amount: amount, recorded_amount: null, recorded_currency: null, proposed_amount: null,
  money_kind: "expense", money_effect: "unknown", adjustment_effect: null, title: id, counterparty: id, counterparty_key: null, category_key: "uncategorized", funding_key: null, funding_label: null,
  funding_kind: null, attachment_count: 0, has_document: false, document_kind: "unknown", fiscal_classification: "unknown", fiscal_number: null, note: "Nota actual", settlement_status: null, dependency_fingerprint: "dependency",
});

test("a same-grant notification keeps the current report while an actual switch immediately clears it", async () => {
  previousGrant = getChosenGrant();
  const grantId = "00000000-0000-4000-8000-000000000001";
  setChosenGrant(grantId);
  const transport: ReportingTransport = {
    query: async (_scope, request) => ({ ...recordedReportAnswer, items: [], matching_count: 0, page: request.page, page_size: request.page_size, page_count: 0, totals: [], fingerprint: "a".repeat(64), captured_at: "2026-10-26", resolved_period: { from_date: null, to_date: null, calendar: "America/Santo_Domingo" }, excluded_unknown_dates: 0, counterparties: [], categories: [], coverage_notes: [] }),
    export: async () => new Blob(), listViews: async () => [], mutateView: async () => null,
  };
  function Probe() {
    const { state } = useBusinessReport({ userId: "person", businessId: "business", grantId }, undefined, transport);
    return <span data-report-state={state.load.kind}>{state.load.kind}</span>;
  }
  const host = document.createElement("div"); document.body.appendChild(host); root = createRoot(host);
  await act(async () => root?.render(<Probe />));
  assert.equal(host.textContent, "ready");
  await act(async () => setChosenGrant(grantId));
  assert.equal(host.textContent, "ready");
  await act(async () => setChosenGrant(null));
  assert.equal(host.textContent, "failed");
});

test("a connected last page uses full server count and original row order, with unknown values and a link to the read-only note", async () => {
  const items = [row("zeta", null), row("alfa", "1234567890123.45")];
  const answer: ReportAnswer = { ...recordedReportAnswer, items, matching_count: 102, page: 5, page_size: 25, page_count: 5, totals: [], fingerprint: "a".repeat(64), captured_at: "2026-10-26", resolved_period: { from_date: null, to_date: null, calendar: "America/Santo_Domingo" }, excluded_unknown_dates: 0, counterparties: [], categories: [], coverage_notes: ["legal_cancellation_coverage_unavailable"] };
  const pages: number[] = [];
  const sizes: number[] = [];
  const opened: BusinessContextValue["panel"][] = [];
  const i18n = i18next.createInstance();
  await i18n.init({ lng: "es-419", resources: { "es-419": { translation: spanish } }, interpolation: { escapeValue: false } });
  const context = { chosen: { space_id: "fixture-space", role: "owner", capabilities: ["read", "prepare"] }, panel: { kind: "transactions" }, openPanel: (panel: BusinessContextValue["panel"]) => opened.push(panel), records: { workspace: null } } as unknown as BusinessContextValue;
  const host = document.createElement("div"); document.body.appendChild(host); root = createRoot(host);
  await act(async () => root?.render(<I18nextProvider i18n={i18n}><BusinessContext.Provider value={context}>
    <RecordsPagePreview records={items.map(businessReportRow)} density="normal" preferences={{ ...sampleRecordsPreferences(), hidden: [] }} onSortChange={() => { throw new Error("Connected rows cannot sort locally"); }} rowRef={() => undefined} resetKey="report" connected={{ answer, onPage: (page) => pages.push(page), onPageSize: (size) => sizes.push(size) }} />
  </BusinessContext.Provider></I18nextProvider>));
  assert.equal(document.querySelector('[data-testid="records-pagination"]')?.getAttribute("data-page"), "5");
  assert.match(document.querySelector('[data-testid="records-count"]')!.textContent!, /101.*102.*102/);
  const rows = [...document.querySelectorAll('tbody tr[data-record-id]')];
  assert.deepEqual(rows.map((item) => item.getAttribute("data-record-id")), ["zeta", "alfa"]);
  assert.match(rows[0].querySelector('[data-col="gross_amount"]')!.textContent!, /-/);
  assert.equal(rows[0].querySelector('[data-col="note"]')!.textContent, "Nota actual");
  const note = rows[0].querySelector<HTMLButtonElement>('[data-col="note"] button');
  assert.ok(note);
  assert.equal(note.getAttribute("aria-label"), spanish.business.transactions.layout.annotations.current_note);
  await act(async () => note.click());
  assert.deepEqual(opened, [{ kind: "draft", draftId: "zeta", list: "transactions", detailsCard: "note" }]);
  assert.deepEqual(rows.map(item => item.querySelector('[data-col="stage"]')?.textContent), ["Falta 1 dato", "Falta 1 dato"]);
  await act(async () => (document.querySelector('th[data-col="date"] button') as HTMLElement).click());
  await act(async () => (document.querySelector('button[aria-label="Primera página"]') as HTMLElement).click());
  assert.deepEqual(pages, [1]);
  const picker = [...document.querySelectorAll("button")].find((button) => button.textContent?.includes("25 por página"));
  assert.ok(picker);
  await act(async () => picker.click());
  const hundred = [...document.querySelectorAll("button")].find((button) => button.textContent?.includes("100 por página"));
  assert.ok(hundred);
  await act(async () => hundred.click());
  assert.deepEqual(sizes, [100]);
});
