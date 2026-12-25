import { expect, test } from "bun:test";
import type { TFunction } from "i18next";
import type { InvoiceStage, SendState } from "@/lib/business-invoices-api";
import { invoiceReference } from "@/components/business-app/invoicing/invoice-reference";

const t = ((key: string, options?: { date?: string }) => options?.date ? `${key}|${options.date}` : key) as unknown as TFunction;
const draft = (created_at: string) => ({ stage: "draft" as const, operation: null, issuance: null, created_at });
const sent = (state: SendState, stage: InvoiceStage) => ({ stage, operation: null, issuance: { state, number: "E320000000007", diagnostic: null }, created_at: "2026-10-28T12:00:00Z" });

test("a draft saved on a calendar day keeps that day in its label", () => {
  expect(invoiceReference(draft("2026-10-27T12:00:00Z"), t, "en")).toBe("business.invoicing.draft_reference|Oct 27, 2026");
  expect(invoiceReference(draft("2026-10-28T12:00:00Z"), t, "en")).toBe("business.invoicing.draft_reference|Oct 28, 2026");
});
test("an invoice of the earlier flow shows the number of its operation, and an unreadable date shows the plain draft label", () => {
  expect(invoiceReference({ stage: "issued", operation: { number: "E320000000001" } as never, issuance: null, created_at: "2026-10-28T01:30:00Z" }, t, "en")).toBe("E320000000001");
  expect(invoiceReference(draft("not a date"), t, "en")).toBe("business.invoicing.draft_reference_undated");
});
test("a sent invoice shows the number of its send, and one that did not go out keeps the draft label", () => {
  expect(([["sending", "processing"], ["waiting", "processing"], ["unknown", "uncertain"], ["accepted", "issued"], ["accepted_conditional", "issued"], ["rejected", "rejected"]] as const).map(([state, stage]) => invoiceReference(sent(state, stage), t, "en"))).toEqual(Array(6).fill("E320000000007"));
  expect(invoiceReference(sent("not_sent", "draft"), t, "en")).toBe("business.invoicing.draft_reference|Oct 28, 2026");
});
