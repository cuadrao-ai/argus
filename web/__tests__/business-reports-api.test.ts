import i18n from "i18next";
import { reportLocation, restoreReportLocation } from "@/lib/business-reporting-wire";
import { recordedReportAnswer } from "./fixtures/recorded-report-answer";
import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import { createBusinessReportHttpFixture } from "./fixtures/business-report-http-fixture";
import { getChosenGrant, setChosenGrant } from "@/lib/business-grant";
import { appendBusinessReportSupportingFile, fetchBusinessReportAttachment, downloadRecordsExport, listBusinessReportViews, mutateBusinessReportView, previewRecordsExport, queryBusinessReport, reportAnswerSchema, reportFiscalTotalSchema, reportRecordSchema, reportRequestSchema, reportTotalSchema, setBusinessReportCurrentNote, setBusinessReportSupportingFileLink, canonicalViewRecipe, viewRecipeSchema, type ReportScope, type ViewRecipe } from "@/lib/business-reports-api";

const scope: ReportScope = { userId: "synthetic-person", businessId: "synthetic-business", grantId: "00000000-0000-4000-8000-000000000001" };
const answer = () => ({ ...recordedReportAnswer, items: [], matching_count: 102, page: 1, page_size: 25, page_count: 5, totals: [{ currency: "DOP", kind: "expense", basis: "recorded_activity_amount", matching_count: 102, known_amount_minor: 123456789, unknown_count: 1, unsupported_count: 0, complete: false, amount_minor: null, known_amount: "1234567.89", amount: null }], fingerprint: "a".repeat(64), captured_at: "2026-10-26T00:00:00Z", resolved_period: { from_date: null, to_date: null, calendar: "America/Santo_Domingo" }, excluded_unknown_dates: 0, counterparties: [], categories: [], coverage_notes: ["legal_cancellation_coverage_unavailable"] });
type Call = { path: string; options: RequestInit };
function respond(body: unknown, status = 200, contentType = "application/json") {
  const calls: Call[] = [];
  globalThis.fetch = (async (path, options) => { calls.push({ path: String(path), options: options ?? {} }); return new Response(status === 204 ? null : contentType === "application/json" ? JSON.stringify(body) : String(body), { status, headers: { "Content-Type": contentType, "X-Request-Id": "synthetic-request" } }); }) as typeof fetch;
  return calls;
}
describe("Business report transport", () => {
  const originalFetch = globalThis.fetch;
  const originalMock = process.env.NEXT_PUBLIC_MOCK_AUTH;
  const originalGrant = getChosenGrant();
  beforeEach(() => { process.env.NEXT_PUBLIC_MOCK_AUTH = "true"; setChosenGrant(scope.grantId); });
  afterEach(() => { globalThis.fetch = originalFetch; setChosenGrant(originalGrant); if (originalMock === undefined) delete process.env.NEXT_PUBLIC_MOCK_AUTH; else process.env.NEXT_PUBLIC_MOCK_AUTH = originalMock; });
  test("sends only the public request, exact grant and no-store while keeping all-match totals", async () => {
    const calls = respond(answer());
    const report = reportRequestSchema.parse({ filters: { amount_min: "1000.01", currencies: ["DOP"], period: { kind: "all" } } });
    const result = await queryBusinessReport(scope, report);
    expect(result.matching_count).toBe(102);
    expect(result.totals[0].amount).toBeNull();
    expect(result.totals[0].known_amount).toBe("1234567.89");
    expect(calls[0].path.endsWith("/business/reports/query")).toBe(true);
    expect(calls[0].options.cache).toBe("no-store");
    expect(calls[0].options.credentials).toBe("omit");
    expect(new Headers(calls[0].options.headers).get("X-Business-Grant")).toBe(scope.grantId);
    expect(JSON.parse(String(calls[0].options.body))).toEqual(report);
    expect(calls[0].options.body).not.toContain("synthetic-business");
  });
  test("a needs_fiscal_data row with its export fields parses instead of breaking Registros", () => {
    const row = { ...createBusinessReportHttpFixture().records[0], stage: "needs_fiscal_data", fiscal_data: "missing", export_missing: "missing_ncf", export_line: false };
    const parsed = reportRecordSchema.parse(row);
    expect(parsed.stage).toBe("needs_fiscal_data");
    expect(parsed.export_missing).toBe("missing_ncf");
    expect(parsed.export_line).toBe(false);
  });
  test("refuses the retired exported stage in a report row", () => {
    const row = { ...createBusinessReportHttpFixture().records[0], stage: "exported" };
    expect(reportRecordSchema.safeParse(row).success).toBe(false);
  });
  test("the report answer does not keep an old exported overview count", () => {
    const overview = { not_ready: 1, needs_review: 1, needs_fiscal_data: 0, ready_for_export: 2 };
    expect(reportAnswerSchema.parse({ ...answer(), overview: { ...overview, exported: 3 } }).overview).toEqual(overview);
  });
  test("large decimal response money stays exact while fractional or infinite minor metadata is rejected", () => {
    const total = { ...answer().totals[0], known_amount_minor: 900719925474099300, known_amount: "9007199254740993.00", amount_minor: -2000, amount: "-20.00" };
    expect(reportTotalSchema.parse(total).known_amount).toBe("9007199254740993.00");
    expect(reportTotalSchema.parse(total).amount).toBe("-20.00");
    expect(reportTotalSchema.safeParse({ ...total, known_amount_minor: 1.5 }).success).toBe(false);
    expect(reportTotalSchema.safeParse({ ...total, amount_minor: Infinity }).success).toBe(false);
  });
  test("keeps server fiscal amounts, partial coverage and currencies without calculating totals", async () => {
    const partial = { currency: "DOP", kind: "expense", basis: "goods", applicable_count: 40, populated_count: 12, known_amount_minor: 1234, unknown_count: 28, unsupported_count: 0, complete: false, amount_minor: null, known_amount: "12.34", amount: null };
    const foreign = { ...partial, currency: "USD", basis: "itbis", known_amount_minor: -567, known_amount: "-5.67" };
    respond({ ...answer(), fiscal_totals: [partial, foreign] });
    const result = await queryBusinessReport(scope, reportRequestSchema.parse({}));
    expect(result.fiscal_totals).toEqual([partial, foreign]);
    expect(reportFiscalTotalSchema.safeParse({ ...partial, populated_count: 1.5 }).success).toBe(false);
    expect(reportFiscalTotalSchema.safeParse({ ...partial, applicable_count: -1 }).success).toBe(false);
    expect(reportFiscalTotalSchema.safeParse({ ...partial, known_amount_minor: 1.5 }).success).toBe(false);
  });
  test("refuses unsupported preference/sort keys before sending", async () => {
    const calls = respond(answer());
    await expect(queryBusinessReport(scope, { ...reportRequestSchema.parse({}), density: "compact" } as never)).rejects.toThrow();
    await expect(queryBusinessReport(scope, { ...reportRequestSchema.parse({}), sort: "amount_desc" } as never)).rejects.toThrow();
    expect(calls).toHaveLength(0);
  });
  test("v2 sends complete presentation and keeps intended sort separate from the server fallback", async () => {
    const calls = respond({ ...answer(), overview: { not_ready: 61, needs_review: 40, needs_fiscal_data: 60, ready_for_export: 2 }, effective_sort: "date_desc", sort_unavailable_reason: "amount_sort_requires_single_known_currency" });
    const report = reportRequestSchema.parse({ schema_version: 2, sort: "amount_asc", page_size: 100, presentation: { ...recordedReportAnswer.presentation, density: 56, hidden: ["attachment", "note"] } });
    const result = await queryBusinessReport(scope, report);
    expect(JSON.parse(String(calls[0].options.body))).toEqual(report);
    expect(result.effective_sort).toBe("date_desc");
    expect(result.overview?.needs_review).toBe(40);
    expect(result.overview?.not_ready).toBe(61);
    expect(report.sort).toBe("amount_asc");
    expect(report.schema_version === 2 && report.presentation?.density).toBe(56);
  });
  test("a changed grant before or during a response never yields records", async () => {
    const calls = respond(answer());
    setChosenGrant(null);
    await expect(queryBusinessReport(scope, reportRequestSchema.parse({}))).rejects.toThrow("scope changed");
    expect(calls).toHaveLength(0);
    setChosenGrant(scope.grantId);
    globalThis.fetch = (async () => { setChosenGrant(null); return Response.json(answer()); }) as typeof fetch;
    await expect(queryBusinessReport(scope, reportRequestSchema.parse({}))).rejects.toThrow("scope changed");
    setChosenGrant(scope.grantId);
    globalThis.fetch = (async () => { setChosenGrant(null); setChosenGrant(scope.grantId); return Response.json(answer()); }) as typeof fetch;
    await expect(queryBusinessReport(scope, reportRequestSchema.parse({}))).rejects.toThrow("scope changed");
    globalThis.fetch = (async () => {
      const response = Response.json(answer());
      response.json = async () => { setChosenGrant(null); setChosenGrant(scope.grantId); return answer(); };
      return response;
    }) as typeof fetch;
    await expect(queryBusinessReport(scope, reportRequestSchema.parse({}))).rejects.toThrow("scope changed");
  });
  test("previews the export from the table's request and saves the file under the server's name", async () => {
    const report = reportRequestSchema.parse({ schema_version: 2, page: 4, filters: { record_families: ["purchase"], currencies: ["DOP"] } });
    const preview = { table: { current: { record_count: 3, currencies: ["DOP"], columns: [{ key: "counterparty", label_key: "business.terms.counterparty_purchase", required: true, shown: true }], filenames: { xlsx: "Compras_noviembre-2026.xlsx", csv: "Compras_noviembre-2026.csv" } }, all: null }, dgii: { form: "606", currency: "DOP", record_count: 1, pending_count: 2, pending_fiscal_count: 2, pending_rate_count: 0, pending_rate_currencies: [], rnc_warning_count: 0, rnc_supplier_count: 0, rnc_suppliers: [], filenames: { xlsx: "606_noviembre-2026.xlsx", csv: "606_noviembre-2026.csv" } }, bandeja_count: 2 };
    const previewCalls = respond(preview);
    const parsedPreview = await previewRecordsExport(scope, report);
    expect(parsedPreview).toEqual(preview);
    expect(parsedPreview).not.toHaveProperty("not_ready");
    expect(previewCalls[0].path).toEndWith("/business/reports/export/preview");
    expect(JSON.parse(String(previewCalls[0].options.body))).toEqual({ report });
    const calls: Call[] = [];
    globalThis.fetch = (async (path, options) => { calls.push({ path: String(path), options: options ?? {} }); return new Response("Contraparte", { headers: { "Content-Type": "text/csv; charset=utf-8", "Content-Disposition": 'attachment; filename="Compras_noviembre-2026.csv"' } }); }) as typeof fetch;
    const file = await downloadRecordsExport(scope, report, { mode: "table", columns: ["counterparty"], currencies: "current", format: "csv" });
    expect(file.filename).toBe("Compras_noviembre-2026.csv");
    expect(await file.blob.text()).toBe("Contraparte");
    expect(JSON.parse(String(calls[0].options.body))).toEqual({ report, mode: "table", columns: ["counterparty"], currencies: "current", format: "csv" });
    respond("not a file", 200, "application/zip");
    await expect(downloadRecordsExport(scope, report, { mode: "dgii", format: "xlsx" })).rejects.toThrow("Invalid Registros export file");
    respond({ detail: { code: "business_report_too_large" } }, 422);
    const error = await downloadRecordsExport(scope, report, { mode: "dgii", format: "xlsx" }).catch((error) => error);
    expect([error.code, error.requestId]).toEqual(["business_report_too_large", "synthetic-request"]);
  });
  test.each(["es-419", "en"])("downloads the UTF-8 server filename and sends %s", async (language) => {
    const calls: Call[] = [];
    const name = "Ferretería Peña - Compras 2026-10 - DGII - 2026-11-11 1015.xlsx";
    globalThis.fetch = (async (path, options) => {
      calls.push({ path: String(path), options: options ?? {} });
      return new Response("xlsx", { headers: { "Content-Type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "Content-Disposition": `attachment; filename="Ferreteria Pena.xlsx"; filename*=UTF-8''${encodeURIComponent(name)}` } });
    }) as typeof fetch;
    const report = reportRequestSchema.parse({});
    const previous = i18n.resolvedLanguage;
    i18n.resolvedLanguage = language;
    try {
      const file = await downloadRecordsExport(scope, report, { mode: "dgii", format: "xlsx" });
      expect(file.filename).toBe(name);
      expect(new Headers(calls[0].options.headers).get("Accept-Language")).toBe(language);
      // The preview names the file in the same language the export will.
      await previewRecordsExport(scope, report).catch(() => undefined);
      expect(new Headers(calls[1].options.headers).get("Accept-Language")).toBe(language);
    } finally { i18n.resolvedLanguage = previous; }
  });
  test("private view CRUD reads and writes no period, and keeps expected version and replay key, including an empty DELETE", async () => {
    const recipe = reportRequestSchema.parse({ filters: { period: { kind: "this_month", from_date: null, to_date: null } } });
    if (recipe.schema_version !== 1) throw new Error("Expected v1 recipe");
    const { page, page_size, ...savedRecipe } = recipe;
    expect([page, page_size]).toEqual([1, 25]);
    const view = { id: "00000000-0000-4000-8000-000000000002", name: "Compras", recipe: savedRecipe, version: 2, created_at: "2026-10-26", updated_at: "2026-10-26" };
    respond([view]);
    expect(Object.hasOwn((await listBusinessReportViews(scope))[0].recipe.filters, "period")).toBe(false);
    const calls = respond(view);
    await mutateBusinessReportView(scope, { kind: "update", id: view.id, key: "same-command", body: { name: view.name, recipe: savedRecipe, expected_version: 1 } });
    expect(new Headers(calls[0].options.headers).get("Idempotency-Key")).toBe("same-command");
    expect(JSON.parse(String(calls[0].options.body)).expected_version).toBe(1);
    expect(Object.hasOwn(JSON.parse(String(calls[0].options.body)).recipe.filters, "period")).toBe(false);
    const deleted = respond(null, 204);
    expect(await mutateBusinessReportView(scope, { kind: "delete", id: view.id, key: "delete-command", body: { expected_version: 2 } })).toBeNull();
    expect(deleted[0].options.method).toBe("DELETE");
  });
  test("current-note commands use code point limits and preserve durable replay version separately from the current dossier", async () => {
    const draftId = "00000000-0000-4000-8000-000000000003";
    const dossier = { draft_id: draftId, version: 5, current_note: "Actual", review_note: "  Remitente sin verificar.  ", note_edit_available: true, supporting_append_available: true, annotation_unavailable_reason: null };
    const note = "🟢".repeat(500);
    const calls = respond({ result: { draft_id: draftId, version: 3, note }, dossier });
    const result = await setBusinessReportCurrentNote(scope, { draftId, expectedVersion: 2, key: "note-command", note });
    expect(result.result.version).toBe(3);
    expect(result.dossier.version).toBe(5);
    expect(result.dossier.review_note).toBe("Remitente sin verificar.");
    expect(calls[0].options.method).toBe("PUT");
    expect(JSON.parse(String(calls[0].options.body))).toEqual({ expected_version: 2, note });
    expect(new Headers(calls[0].options.headers).get("Idempotency-Key")).toBe("note-command");
    await expect(setBusinessReportCurrentNote(scope, { draftId, expectedVersion: 2, key: "note-too-long", note: note + "x" })).rejects.toThrow();
    expect(calls).toHaveLength(1);
  });
  test("supporting uploads send one raw file with exact version, encoded name and same retry key", async () => {
    const draftId = "00000000-0000-4000-8000-000000000003";
    const dossier = { draft_id: draftId, version: 8, current_note: null, note_edit_available: true, supporting_append_available: true, annotation_unavailable_reason: null };
    const calls = respond({ result: { draft_id: draftId, version: 6, outcome: "duplicate", source_id: "00000000-0000-4000-8000-000000000004", receipt_id: "00000000-0000-4000-8000-000000000005", sha256: "b".repeat(64) }, dossier });
    const file = new File(["synthetic PDF"], "Leche 🐄.pdf", { type: "application/pdf" });
    const result = await appendBusinessReportSupportingFile(scope, { draftId, expectedVersion: 5, file, key: "supporting-command" });
    expect(result.result.outcome).toBe("duplicate");
    expect(result.dossier.version).toBe(8);
    expect(calls[0].options.body).toBe(file);
    const headers = new Headers(calls[0].options.headers);
    expect(headers.get("Content-Type")).toBe("application/pdf");
    expect(headers.get("X-Draft-Version")).toBe("5");
    expect(decodeURIComponent(headers.get("X-Document-Filename")!)).toBe(file.name);
    expect(headers.get("Idempotency-Key")).toBe("supporting-command");
  });

  test.each([
    { action: "unlink", method: "DELETE", suffix: "", outcome: "unlinked", state: "unlinked", purgeAt: "2026-11-29T00:00:00Z" },
    { action: "restore", method: "POST", suffix: "/restore", outcome: "restored", state: "linked", purgeAt: null },
  ] as const)("$action sends a bodyless versioned command and returns the current dossier", async ({ action, method, suffix, outcome, state, purgeAt }) => {
    const draftId = "00000000-0000-4000-8000-000000000003";
    const sourceId = "00000000-0000-4000-8000-000000000004";
    const receiptId = "00000000-0000-4000-8000-000000000005";
    const file = {
      source_id: sourceId, receipt_id: receiptId, filename: "Comprobante de pago.pdf", media_type: "application/pdf", size_bytes: 123,
      state, purge_at: purgeAt, unlink_available: state === "linked", restore_available: state === "unlinked",
    };
    const revision = { version: 6, supporting_change: outcome, supporting_filename: file.filename, source_ids: [sourceId] };
    const dossier = {
      draft_id: draftId, version: 8, current_note: "Actual", note_edit_available: true, supporting_append_available: true,
      annotation_unavailable_reason: null, supporting_files: [file], supporting_file_limit: 3, supporting_limit_reached: false, history: [revision],
    };
    const result = { draft_id: draftId, version: 6, outcome, source_id: sourceId, purge_at: purgeAt };
    const calls = respond({ result, dossier });
    const command = { draftId, expectedVersion: 5, sourceId, key: "same-command" };

    const response = await setBusinessReportSupportingFileLink(scope, command, action);

    expect(response.result).toEqual(result);
    expect(response.dossier.version).toBe(8);
    expect(response.dossier.supporting_files).toEqual([file]);
    expect(response.dossier.supporting_file_limit).toBe(3);
    expect(response.dossier.supporting_limit_reached).toBe(false);
    expect(response.dossier.history).toMatchObject([revision]);
    expect(calls).toHaveLength(1);
    expect(calls[0].path).toEndWith(`/business/drafts/${draftId}/supporting-files/${sourceId}${suffix}`);
    expect(calls[0].options.method).toBe(method);
    expect(calls[0].options.body).toBeUndefined();
    expect(calls[0].options.cache).toBe("no-store");
    const headers = new Headers(calls[0].options.headers);
    expect(headers.get("X-Business-Grant")).toBe(scope.grantId);
    expect(headers.get("X-Draft-Version")).toBe("5");
    expect(headers.get("Idempotency-Key")).toBe("same-command");
  });

  test("a refused supporting-file command preserves its problem and reference", async () => {
    const draftId = "00000000-0000-4000-8000-000000000003";
    const sourceId = "00000000-0000-4000-8000-000000000004";
    const calls = respond({ detail: { code: "stale_version" } }, 409);
    const command = { draftId, expectedVersion: 5, sourceId, key: "same-command" };
    await expect(setBusinessReportSupportingFileLink(scope, command, "unlink")).rejects.toMatchObject({
      code: "stale_version", status: 409, requestId: "synthetic-request",
    });
    await expect(setBusinessReportSupportingFileLink(scope, { ...command, expectedVersion: 0 }, "unlink")).rejects.toThrow();
    expect(calls).toHaveLength(1);
  });

  for (const purpose of ["source", "preview"] as const) test(`supporting-file bytes use the scoped ${purpose} route`, async () => {
    const receiptId = "00000000-0000-4000-8000-000000000005";
    const calls = respond("synthetic PDF", 200, "application/pdf");
    const file = await fetchBusinessReportAttachment(scope, receiptId, purpose);
    expect(file.type).toBe("application/pdf");
    expect(await file.text()).toBe("synthetic PDF");
    expect(calls[0].path).toEndWith(`/business/receipts/${receiptId}/${purpose}`);
    expect(new Headers(calls[0].options.headers).get("X-Business-Grant")).toBe(scope.grantId);
    expect(calls[0].options.cache).toBe("no-store");
  });
});

test("a view recipe has one form per table: every filter list and the hidden columns are sets, column order and sort keep theirs", () => {
  const base = viewRecipeSchema.parse({ schema_version: 2, sort: "amount_desc", presentation: recordedReportAnswer.presentation, page_size: 50 });
  const lists = Object.entries(base.filters).filter(([, value]) => Array.isArray(value)).map(([key]) => key);
  expect(lists).toEqual(["record_families", "review_stages", "currencies", "counterparties", "categories", "expense_types"]);
  const withFilter = (key: string, values: string[]) => canonicalViewRecipe({ ...base, filters: { ...base.filters, [key]: values } } as ViewRecipe);
  for (const key of lists) expect(withFilter(key, ["b", "a", "b"])).toEqual(withFilter(key, ["a", "b"]));
  const layout = (order: string[], hidden: string[]) => canonicalViewRecipe({ ...base, presentation: { ...recordedReportAnswer.presentation, order, hidden } } as ViewRecipe);
  const { order, hidden } = recordedReportAnswer.presentation;
  expect(layout(order, [...hidden].reverse())).toEqual(layout(order, hidden));
  const moved = layout([...order].reverse(), hidden);
  expect(moved).not.toEqual(layout(order, hidden));
  expect(moved.schema_version === 2 ? [moved.presentation?.order, moved.sort, moved.page_size] : null).toEqual([[...order].reverse(), "amount_desc", 50]);
});

test("a fresh version-two request leaves presentation to the server", () => {
  const request = reportRequestSchema.parse({ schema_version: 2 });
  expect(Object.hasOwn(JSON.parse(JSON.stringify(request)), "presentation")).toBe(false);
});

for (const legacy of [undefined, [], ["sale", "purchase"], ["purchase", "sale"]]) test(`legacy record families ${JSON.stringify(legacy)} select purchases`, () => {
  expect(reportRequestSchema.parse({ filters: { record_families: legacy } }).filters.record_families).toEqual(["purchase"]);
});
test("a sale remains selected while malformed and unknown family choices fail", () => {
  expect(reportRequestSchema.parse({ filters: { record_families: ["sale"] } }).filters.record_families).toEqual(["sale"]);
  for (const record_families of [["unknown"], ["sale", "unknown"], ["sale", "sale"], null, "sale"]) expect(reportRequestSchema.safeParse({ filters: { record_families } }).success).toBe(false);
});


test("old saved presentations reach the server unchanged and retain current choices", () => {
  const current = recordedReportAnswer.presentation;
  const order = [current.order[0], ...current.order.slice(1).filter((key) => key !== "fiscal_number" && key !== "itbis_amount").reverse()];
  const request = reportRequestSchema.parse({ schema_version: 2, presentation: { order, hidden: ["date"], density: 40 } });
  expect(request.schema_version === 2 && request.presentation).toEqual({ order, hidden: ["date"], density: 40 });
  const restored = restoreReportLocation(new URLSearchParams(reportLocation(request, "synthetic-row")));
  expect(restored).toEqual({ request, anchor: "synthetic-row" });
  const selected = { ...current, hidden: [] };
  const selectedRequest = reportRequestSchema.parse({ schema_version: 2, presentation: selected });
  expect(selectedRequest.schema_version === 2 && selectedRequest.presentation).toEqual(selected);
});

test("old presentations keep their removed keys but drop retired review stages", () => {
  const presentation = { ...recordedReportAnswer.presentation, order: [...recordedReportAnswer.presentation.order, "family", "currency"], hidden: ["family", "currency"] };
  const request = reportRequestSchema.parse({ schema_version: 2, presentation, filters: { review_stages: ["exported", "needs_review"], fiscal_data: null } });
  expect(request.schema_version === 2 && request.presentation).toEqual(presentation);
  expect(request.filters.review_stages).toEqual(["needs_review"]);
});

test("an old link's first-table columns list is dropped on the way in", () => {
  const linked = new URLSearchParams({ report: JSON.stringify({ schema_version: 2, columns: ["date", "family"], sort: "name_asc" }) });
  const restored = restoreReportLocation(linked).request;
  expect(restored).not.toHaveProperty("columns");
  expect(restored.sort).toBe("name_asc");
});

test("sales recipes clear purchase-only expense filters", () => {
  const request = reportRequestSchema.parse({ filters: { record_families: ["sale"], expense_types: ["02", "missing"], fiscal_data: "complete" } });
  expect(request.filters.expense_types).toEqual([]);
  expect(request.filters.fiscal_data).toBe("complete");
});

test("an old report address discards retired filters and keeps its search and anchor", () => {
  const old = { q: "Proveedor", funding_sources: ["cash"], document_kinds: ["unknown"], fiscal_classifications: ["B01"], ready: true };
  const params = new URLSearchParams({ report: JSON.stringify({ filters: old }), report_row: "synthetic-row" });
  const restored = restoreReportLocation(params);
  expect(restored.anchor).toBe("synthetic-row");
  expect(restored.request.filters).toEqual(reportRequestSchema.parse({ filters: { q: old.q } }).filters);
});
