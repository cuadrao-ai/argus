import { afterEach, beforeEach, expect, test } from "bun:test";
import editCases from "@cuadrao/shared/invoice-edit-cases.json";
import incomeTypes from "@cuadrao/shared/invoice-income-types.json";
import limits from "@cuadrao/shared/invoice-text-limits.json";
import { getChosenGrant, setChosenGrant } from "@/lib/business-grant";
import { observeBrowserAuth } from "@/lib/browser-auth-generation";
import { checkCustomerPhone, downloadInvoiceArtifact, editableStage, getInvoice, getInvoiceIssuer, getCustomer, issueInvoice, listInvoices, previewAmounts, reconcileInvoice, reviewInvoice, saveCustomer, invoiceDraftSchema, invoiceSchema, saveInvoice, InvoiceProblem, type FiscalOperation, type InvoiceDraft } from "@/lib/business-invoices-api";
import { creditCopy, incompleteInvoice, invoiceId, invoiceScope, readyInvoice, reviewDigest, savedInvoice, savedCustomer, sentInvoice, serverCopy } from "./fixtures/business-invoice-fixture";
const originalFetch = globalThis.fetch, originalGrant = getChosenGrant(), originalMock = process.env.NEXT_PUBLIC_MOCK_AUTH;
beforeEach(() => { process.env.NEXT_PUBLIC_MOCK_AUTH = "true"; setChosenGrant(invoiceScope.grantId); });
afterEach(() => { globalThis.fetch = originalFetch; setChosenGrant(originalGrant); if (originalMock === undefined) delete process.env.NEXT_PUBLIC_MOCK_AUTH; else process.env.NEXT_PUBLIC_MOCK_AUTH = originalMock; });
function operation(submission: FiscalOperation["state"]["submission"] = "prepared"): FiscalOperation {
  return { id: "60000000-0000-4000-8000-000000000006", invoice_id: invoiceId, invoice_revision_id: savedInvoice().revision_id, business_id: invoiceScope.businessId, case_id: "synthetic-invoice", kind: "E32", number: "E320000000001", payload_digest: "a".repeat(64), provider_id: null, state: { submission, processing: "unreported", legal: "unreported", xml: "available", pdf: "unreported", delivery: "not_requested", reconciliation: "not_needed", diagnostics: [], needs_review: false } };
}
test("incomplete save sends the exact submitted fields with one idempotency key and no customer POST", async () => {
  const calls: { path: string; options?: RequestInit }[] = [], data = incompleteInvoice(); data.customer_input.name = "Una entrada parcial";
  globalThis.fetch = async (path, options) => { calls.push({ path: String(path), options }); return Response.json(savedInvoice(data)); };
  const result = await saveInvoice(invoiceScope, null, "frozen-create-key", { data, expected_version: null });
  expect(calls).toHaveLength(1); expect(calls[0].path.endsWith("/business/invoices")).toBe(true);
  expect(new Headers(calls[0].options?.headers).get("Idempotency-Key")).toBe("frozen-create-key");
  expect(new Headers(calls[0].options?.headers).get("X-Business-Grant")).toBe(invoiceScope.grantId);
  expect(JSON.parse(String(calls[0].options?.body))).toEqual({ data, expected_version: null });
  expect(result.data.customer_input.name).toBe(data.customer_input.name); expect(result.data.customer_id).toBeNull(); expect(calls[0].options?.credentials).toBe("omit");
});
test("the app sends a draft with the lengths that only the server measures", () => {
  const draft = readyInvoice(), long = "1".repeat(500);
  const typed = { ...draft, issued_on: long, due_on: long, items: [{ ...draft.items[0], id: long, quantity: long, price: long, tax: long, discount: long }], delivery: { ...draft.delivery, cc: Array.from({ length: 50 }, () => "copia@example.test") } };
  expect(invoiceDraftSchema.safeParse(typed).success).toBe(true);
});
test("a draft takes the types of income of the file that the server reads, and no other", () => {
  const takes = (income_type: number) => invoiceDraftSchema.safeParse({ ...readyInvoice(), income_type }).success;
  expect(incomeTypes.codes.filter(takes)).toEqual(incomeTypes.codes);
  expect([Math.min(...incomeTypes.codes) - 1, Math.max(...incomeTypes.codes) + 1].filter(takes)).toEqual([]);
});
test("server money stays decimal text and payment/delivery remain explicitly unknown and unsent", () => {
  const record = { ...savedInvoice(), amounts: { subtotal: "9007199254740993.01", discount: "0.00", tax: "0.00", total: "9007199254740993.01" } };
  expect(invoiceSchema.parse(record).amounts?.total).toBe("9007199254740993.01");
  expect(invoiceSchema.parse(record).outstanding_amount).toBeNull();
  expect(invoiceSchema.safeParse({ ...record, paid_amount: "0.00" }).success).toBe(false);
  expect(invoiceSchema.safeParse({ ...record, delivery_state: "sent" }).success).toBe(false);
});
test("a switched grant aborts the request and never admits a late invoice response", async () => {
  let signal: AbortSignal | null | undefined;
  globalThis.fetch = async (_, options) => { signal = options?.signal; setChosenGrant(null); setChosenGrant(invoiceScope.grantId); return Response.json(savedInvoice()); };
  await expect(getInvoice(invoiceScope, invoiceId)).rejects.toThrow(); expect(signal?.aborted).toBe(true);
});
test("another Business response or mismatched operation revision is rejected", async () => {
  globalThis.fetch = async () => Response.json({ ...savedInvoice(), business_id: "70000000-0000-4000-8000-000000000007" });
  await expect(getInvoice(invoiceScope, invoiceId)).rejects.toThrow("scope changed");
  globalThis.fetch = async () => Response.json({ ...savedInvoice(), operation: { ...operation(), invoice_revision_id: "70000000-0000-4000-8000-000000000007" } });
  await expect(getInvoice(invoiceScope, invoiceId)).rejects.toThrow("scope changed");
});
test("an authenticated account change during body reading rejects the response", async () => {
  observeBrowserAuth("invoice-old-account");
  globalThis.fetch = async () => { const response = Response.json(savedInvoice()); response.json = async () => { observeBrowserAuth("invoice-next-account"); return savedInvoice(); }; return response; };
  await expect(getInvoice(invoiceScope, invoiceId)).rejects.toThrow("Browser session changed");
});
/** The fetch of one test: it records each request and answers with `answer`. */
function serve(answer: (path: string, options?: RequestInit) => Response) {
  const calls: { method: string; path: string; body: unknown; headers: Headers }[] = [];
  globalThis.fetch = async (path, options) => {
    calls.push({ method: options?.method ?? "GET", path: new URL(String(path)).pathname.replace(/^.*(?=\/business\/)/, ""), body: options?.body ? JSON.parse(String(options.body)) : undefined, headers: new Headers(options?.headers) });
    return answer(String(path), options);
  };
  return calls;
}
const refusal = (run: Promise<unknown>) => run.then(() => { throw new Error("the request was not refused"); }, (error: unknown) => error as InvoiceProblem);

test("a refusal carries its code, its fields and its reference at the top level of the body", async () => {
  // The body is the one the server's `invoice_problem` builds.
  serve(() => Response.json({ type: "https://api.argus.app/problems/invoice-not-ready", title: "invoice_not_ready", status: 422, detail: "invoice_not_ready", code: "invoice_not_ready", request_id: "req-1", context: { field_errors: { "customer_input.name": "required" }, attempted: null, current_version: null } }, { status: 422 }));
  const problem = await refusal(reviewInvoice(invoiceScope, invoiceId, 1));
  expect(problem).toBeInstanceOf(InvoiceProblem);
  expect([problem.status, problem.code, problem.requestId]).toEqual([422, "invoice_not_ready", "req-1"]);
  expect(problem.fieldErrors).toEqual({ "customer_input.name": "required" });
});
test("with Facturación off, the reason of the 404 is read from `detail` under the generic code", async () => {
  // The body is the one the server's `http_error_body` builds.
  serve(() => Response.json({ type: "https://api.argus.app/problems/http-error", title: "Request Failed", status: 404, detail: "business_invoicing_unavailable", code: "http_error", request_id: "req-2" }, { status: 404 }));
  const off = await refusal(listInvoices(invoiceScope, { page: 1, page_size: 25, search: "" }));
  expect([off.status, off.code]).toEqual([404, "business_invoicing_unavailable"]);
  serve(() => Response.json({ type: "https://api.argus.app/problems/http-error", title: "Request Failed", status: 404, detail: "Not Found", code: "http_error", request_id: "req-3" }, { status: 404 }));
  expect((await refusal(getInvoice(invoiceScope, invoiceId))).code).toBe("http_error");
});
test("an invoice carries its stage and its last attempt, a sent one has its lines only in the printed copy, and a list row carries no line amounts", async () => {
  serve(() => Response.json(sentInvoice("accepted_conditional", { authority_reason: { code: "2", message: "" } })));
  const invoice = await getInvoice(invoiceScope, invoiceId);
  expect([invoice.stage, invoice.issuance?.state, invoice.issuance?.artifacts_ready]).toEqual(["issued", "accepted_conditional", true]);
  expect(invoice.issuance?.authority_reason).toEqual({ code: "2", message: "" });
  expect([invoice.line_amounts, invoice.issuance?.representation.lines.map(line => line.net)]).toEqual([[], ["1500.00"]]);
  serve(() => Response.json(sentInvoice("rejected")));
  expect((await getInvoice(invoiceScope, invoiceId)).line_amounts).toEqual([{ id: "line-1", net: "1500.00", total: "1770.00" }]);
  const { issuance, ...row } = sentInvoice("waiting");
  serve(() => Response.json({ items: [{ ...row, line_amounts: undefined, issuance: { state: issuance!.state, number: issuance!.number, diagnostic: null } }], total: 1, page: 1, page_size: 25, stage_counts: { processing: 1 }, summaries: [] }));
  const page = await listInvoices(invoiceScope, { page: 1, page_size: 25, search: "" });
  expect([page.items[0].stage, page.items[0].issuance]).toEqual(["processing", { state: "waiting", number: "E320000000001", diagnostic: null }]);
});
/** What a draft of one taxed line and one exempt line adds up to, as the server says it. */
const draftAmounts = () => ({
  amounts: { subtotal: "2100.00", discount: "0.00", tax: "270.00", total: "2370.00" },
  line_amounts: [{ id: "line-1", net: "1500.00", tax: "270.00", total: "1770.00" }, { id: "line-2", net: "600.00", tax: "0.00", total: "600.00" }],
  taxable: "1500.00", exempt: "600.00",
  tax_buckets: [{ indicator: 1, rate: "18", base: "1500.00", tax: "270.00" }, { indicator: 4, rate: "0", base: "600.00", tax: "0.00" }],
});
test("a saved draft and a draft that is typed carry the tax of each line, the two subtotals and the ITBIS of each rate", async () => {
  serve(() => Response.json({ ...savedInvoice(readyInvoice()), ...draftAmounts() }));
  expect(await getInvoice(invoiceScope, invoiceId)).toMatchObject(draftAmounts());
  serve(() => Response.json(draftAmounts()));
  expect(await previewAmounts(invoiceScope, readyInvoice())).toEqual(draftAmounts());
  serve(() => Response.json({ amounts: null, line_amounts: [], taxable: null, exempt: null, tax_buckets: [] }));
  expect(await previewAmounts(invoiceScope, incompleteInvoice())).toEqual({ amounts: null, line_amounts: [], taxable: null, exempt: null, tax_buckets: [] });
});
test("a line's unit comes back as it was sent, and a line without one goes and comes without it", async () => {
  const [line] = readyInvoice().items, data = { ...readyInvoice(), items: [{ ...line, id: "line-2", classification: "goods" as const, unit: 23 }, line] };
  const calls = serve(() => Response.json(savedInvoice(data)));
  const saved = await saveInvoice(invoiceScope, null, "unit-key", { data, expected_version: null });
  expect(saved.data.items.map(item => item.unit)).toEqual([23, undefined]);
  expect((calls[0].body as { data: InvoiceDraft }).data.items.map(item => "unit" in item)).toEqual([true, false]);
});
test("the printed copy carries all that the paper shows, and its verification once the invoice is accepted", async () => {
  const copy = creditCopy();
  serve(() => Response.json(sentInvoice("accepted", { representation: copy })));
  const printed = (await getInvoice(invoiceScope, invoiceId)).issuance?.representation;
  expect(printed?.seller).toMatchObject({ address: "Calle Uno 1", municipality_name: "Santo Domingo de Guzmán", province_name: "Distrito Nacional" });
  expect(printed?.sequence_expires_on).toBe("2028-12-31");
  expect(printed?.lines.map(line => [line.unit, line.discount, line.tax, line.indicator])).toEqual([[null, "250.00", "405.00", 1], [43, "0.00", "324.00", 1], [6, "0.00", "0.00", 4]]);
  expect([printed?.totals.taxable, printed?.totals.exempt, printed?.tax_buckets?.length]).toEqual(["4050.00", "600.00", 2]);
  expect(printed?.verification).toEqual({ qr_data_url: copy.verification.qr_data_url, security_code: "K7m2Qz", signed_on: "2026-12-22T11:27:53-04:00" });
  serve(() => Response.json(sentInvoice("waiting")));
  expect((await getInvoice(invoiceScope, invoiceId)).issuance?.representation.verification).toBeNull();
});
test("an answer from before the units, the tax lines and the verification still opens", async () => {
  const before = {
    document_type: "E32", currency: "DOP", number: "E320000000001", issued_on: "2026-12-25", due_on: null, payment_type: "cash", income_type: 1,
    seller: { rnc: "131000001", legal_name: "Comercial Sintética SRL", trade_name: "Colmado Sintético" }, buyer: { name: "Taller sintético", tax_id: "", address: "" },
    lines: [{ description: "Servicio mensual", quantity: "1", unit_price: "1500.00", net: "1500.00" }], totals: { subtotal: "1500.00", discount: "0.00", tax: "270.00", total: "1770.00" },
  };
  const sent = sentInvoice("accepted");
  serve(() => Response.json({ ...sent, issuance: { ...sent.issuance, representation: before } }));
  expect((await getInvoice(invoiceScope, invoiceId)).issuance?.representation).toMatchObject(before);
  serve(() => Response.json({ digest: reviewDigest, representation: before }));
  expect((await reviewInvoice(invoiceScope, invoiceId, 1)).representation).toMatchObject(before);
  const saved = { amounts: before.totals, line_amounts: [{ id: "line-1", net: "1500.00", total: "1770.00" }] };
  serve(() => Response.json({ ...savedInvoice(readyInvoice()), ...saved }));
  expect(await getInvoice(invoiceScope, invoiceId)).toMatchObject(saved);
  serve(() => Response.json(saved));
  expect(await previewAmounts(invoiceScope, readyInvoice())).toEqual(saved);
});
test("the Business of an invoice that is not sent yet is read from the setup, as far as it is complete", async () => {
  const profile = { ...serverCopy().seller, legal_name: "", province_name: "", municipality_name: "" };
  const calls = serve(() => Response.json({ profile, certificate: null, ranges: [], provider_ready: true, permissions: { configure: false, issue: false } }));
  expect(await getInvoiceIssuer(invoiceScope)).toMatchObject({ rnc: "131000001", legal_name: "", trade_name: "Colmado Sintético", address: "Calle Uno 1" });
  expect(calls.map(call => [call.method, call.path, call.headers.get("X-Business-Grant")])).toEqual([["GET", "/business/invoices/setup", invoiceScope.grantId]]);
});
test("review sends the version and returns the digest with the server's copy", async () => {
  const calls = serve(() => Response.json({ digest: reviewDigest, representation: serverCopy() }));
  const review = await reviewInvoice(invoiceScope, invoiceId, 3);
  expect(calls.map(call => [call.method, call.path, call.body])).toEqual([["POST", `/business/invoices/${invoiceId}/review`, { expected_version: 3 }]]);
  expect([review.digest, review.representation.totals.total, review.representation.lines[0].net]).toEqual([reviewDigest, "1770.00", "1500.00"]);
});
test("issue sends the reviewed version and digest once, with no key to repeat it, and waits 60 seconds where other calls wait 30", async () => {
  const waits: number[] = [], timeout = AbortSignal.timeout;
  AbortSignal.timeout = ms => { waits.push(ms); return timeout.call(AbortSignal, ms); };
  try {
    const calls = serve(() => Response.json(sentInvoice("not_sent", { diagnostic: "service_unreachable" }), { status: 202, headers: { "X-Request-Id": "synthetic-answer-0001" } }));
    const { invoice, reference } = await issueInvoice(invoiceScope, invoiceId, 3, reviewDigest);
    expect(reference).toBe("synthetic-answer-0001");
    expect(calls.map(call => [call.method, call.path, call.body])).toEqual([["POST", `/business/invoices/${invoiceId}/issue`, { expected_version: 3, digest: reviewDigest }]]);
    expect(calls[0].headers.has("Idempotency-Key")).toBe(false);
    expect([invoice.stage, invoice.issuance?.state, invoice.issuance?.diagnostic]).toEqual(["draft", "not_sent", "service_unreachable"]);
    await getInvoice(invoiceScope, invoiceId);
    expect(waits).toEqual([60_000, 30_000]);
  } finally { AbortSignal.timeout = timeout; }
});
test("a status read posts no body and returns the invoice", async () => {
  const calls = serve(() => Response.json(sentInvoice("accepted")));
  const invoice = await reconcileInvoice(invoiceScope, invoiceId);
  expect(calls.map(call => [call.method, call.path, call.body])).toEqual([["POST", `/business/invoices/${invoiceId}/reconcile`, undefined]]);
  expect(invoice.stage).toBe("issued");
});
test("the amounts of a draft are asked with its lines and its ITBIS rule only, and write nothing", async () => {
  const calls = serve(() => Response.json({ amounts: null, line_amounts: [{ id: "line-1", net: "1500.00", total: "1770.00" }] }));
  const draft = readyInvoice();
  const answer = await previewAmounts(invoiceScope, draft);
  expect(calls.map(call => [call.method, call.path, call.body])).toEqual([["POST", "/business/invoices/amounts", { items: draft.items, tax_inclusion: "excluded" }]]);
  expect(calls[0].headers.has("Idempotency-Key")).toBe(false);
  expect(answer).toEqual({ amounts: null, line_amounts: [{ id: "line-1", net: "1500.00", total: "1770.00" }] });
});
test("an official file comes from the invoice's own path, with the Business grant, and only as the type that was asked", async () => {
  const calls = serve(path => new Response("<synthetic/>", { headers: { "Content-Type": path.endsWith("/xml") ? "application/xml" : "text/html" } }));
  expect(await (await downloadInvoiceArtifact(invoiceScope, invoiceId, "xml")).text()).toBe("<synthetic/>");
  expect([calls[0].path, calls[0].headers.get("X-Business-Grant")]).toEqual([`/business/invoices/${invoiceId}/artifacts/xml`, invoiceScope.grantId]);
  await expect(downloadInvoiceArtifact(invoiceScope, invoiceId, "pdf")).rejects.toThrow("Invalid invoice artifact");
});

test("a customer's phone goes to the server's one phone rule: it gives the saved form or its reason, and a failure is never a reason", async () => {
  const calls: { path: string; grant: string | null; body: unknown }[] = [];
  const answer = (response: () => Response) => { globalThis.fetch = async (path, options) => { calls.push({ path: String(path), grant: new Headers(options?.headers).get("X-Business-Grant"), body: JSON.parse(String(options?.body)) }); return response(); }; };
  answer(() => Response.json({ phone: "+1 809 555 0142" }));
  expect(await checkCustomerPhone("8095550142")).toEqual({ phone: "+1 809 555 0142" });
  expect(calls).toEqual([{ path: expect.stringMatching(/\/business\/profile-details\/check$/), grant: invoiceScope.grantId, body: { phone: "8095550142" } }]);
  answer(() => Response.json({ code: "invalid_business_details", context: { field_errors: { phone: "invalid_business_phone_region" } } }, { status: 422 }));
  expect(await checkCustomerPhone("5550100200")).toEqual({ refused: "phone_region" });
  answer(() => Response.json({ code: "service_unavailable" }, { status: 503 }));
  await expect(checkCustomerPhone("8095550142")).rejects.toThrow();
});
test("each text of an invoice and of its customer takes the longest that the server saves, and not one letter more", () => {
  const base = readyInvoice(), [line] = base.items, texts: Record<string, (length: number) => Partial<typeof base>> = {
    ...Object.fromEntries(Object.keys(limits.customer).map(key => [`customer.${key}`, (length: number) => ({ customer_input: { ...base.customer_input, [key]: "1".repeat(length) } })])),
    "line.description": length => ({ items: [{ ...line, description: "d".repeat(length) }] }),
    "invoice.lines": length => ({ items: Array.from({ length }, (_, index) => ({ ...line, id: `line-${index}` })) }),
    "invoice.message": length => ({ delivery: { ...base.delivery, message: "m".repeat(length) } }),
    ...Object.fromEntries((["terms", "instructions", "notes"] as const).map(key => [`invoice.${key}`, (length: number) => ({ [key]: "n".repeat(length) })])),
  };
  // A name ending in `_sent` is the longest that a send takes. The table of ready cases runs those.
  const longest = Object.entries(limits).flatMap(([group, fields]) => Object.entries(fields).filter(([key]) => !key.endsWith("_sent")).map(([key, length]) => [`${group}.${key}`, length] as const));
  const reads = (text: string, length: number) => invoiceDraftSchema.safeParse({ ...base, ...texts[text](length) }).success;
  expect(longest.map(([text, length]) => [text, reads(text, length), reads(text, length + 1)])).toEqual(longest.map(([text]) => [text, true, false]));
});
test("targeted reads and writes reject a different record in the same Business", async () => {
  const wrong = "70000000-0000-4000-8000-000000000007";
  globalThis.fetch = async () => Response.json({ ...sentInvoice("waiting"), id: wrong });
  await expect(getInvoice(invoiceScope, invoiceId)).rejects.toThrow("scope changed");
  await expect(saveInvoice(invoiceScope, invoiceId, "same-target", { data: incompleteInvoice(), expected_version: 1 })).rejects.toThrow("scope changed");
  await expect(issueInvoice(invoiceScope, invoiceId, 1, reviewDigest)).rejects.toThrow("scope changed");
  await expect(reconcileInvoice(invoiceScope, invoiceId)).rejects.toThrow("scope changed");
  const customer = savedCustomer(); globalThis.fetch = async () => Response.json({ ...customer, id: wrong });
  await expect(getCustomer(invoiceScope, customer.id)).rejects.toThrow("scope changed");
  await expect(saveCustomer(invoiceScope, customer.id, "same-customer", { data: customer.data, archived: false, expected_version: 1 })).rejects.toThrow("scope changed");
});

test("artifact bytes are discarded when the selected authority changes during reading", async () => {
  globalThis.fetch = async () => {
    const response = new Response("<synthetic/>", { headers: { "Content-Type": "application/xml" } });
    response.blob = async () => { setChosenGrant(null); setChosenGrant(invoiceScope.grantId); return new Blob(["<synthetic/>"]); };
    return response;
  };
  await expect(downloadInvoiceArtifact(invoiceScope, invoiceId, "xml")).rejects.toThrow("scope changed");
});

test("an invoice can be edited in the stages where the server takes an edit: both run one table", () => {
  expect(Object.keys(editCases).sort()).toEqual([...invoiceSchema.shape.stage.options].sort());
  expect(Object.fromEntries(invoiceSchema.shape.stage.options.map(stage => [stage, editableStage(stage)]))).toEqual(editCases);
});
