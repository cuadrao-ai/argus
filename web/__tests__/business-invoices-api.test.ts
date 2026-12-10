import { afterEach, beforeEach, expect, test } from "bun:test";
import { getChosenGrant, setChosenGrant } from "@/lib/business-grant";
import { observeBrowserAuth } from "@/lib/browser-auth-generation";
import { fetchArchivedInvoice, getInvoice, getCustomer, saveCustomer, invoiceSchema, issueReviewedInvoice, saveInvoice, type FiscalOperation } from "@/lib/business-invoices-api";
import { incompleteInvoice, invoiceId, invoiceScope, savedInvoice, savedCustomer } from "./fixtures/business-invoice-fixture";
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
test("targeted reads and writes reject a different record in the same Business", async () => {
  const wrong = "70000000-0000-4000-8000-000000000007";
  globalThis.fetch = async () => Response.json({ ...savedInvoice(), id: wrong });
  await expect(getInvoice(invoiceScope, invoiceId)).rejects.toThrow("scope changed");
  await expect(saveInvoice(invoiceScope, invoiceId, "same-target", { data: incompleteInvoice(), expected_version: 1 })).rejects.toThrow("scope changed");
  await expect(issueReviewedInvoice(invoiceScope, invoiceId, 1,"a".repeat(64))).rejects.toThrow("scope changed");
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
  await expect(fetchArchivedInvoice(invoiceScope, invoiceId, "xml")).rejects.toThrow("scope changed");
});
