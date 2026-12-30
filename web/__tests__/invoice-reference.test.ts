import { expect, test } from "bun:test";
import type { TFunction } from "i18next";
import { draftReference, invoiceNumber } from "@/components/business-app/invoicing/invoice-reference";

const t = ((key: string, options?: { date?: string }) => options?.date ? `${key}|${options.date}` : key) as unknown as TFunction;
type Invoice = Parameters<typeof invoiceNumber>[0];
const sent = (state: string, stage: Invoice["stage"]) => ({ stage, operation: null, issuance: { state, number: "E320000000007", diagnostic: null } }) as Invoice;

test.each([
  ["2026-10-27T12:00:00Z", "business.invoicing.draft_reference|Oct 27, 2026"],
  ["2026-10-28T12:00:00Z", "business.invoicing.draft_reference|Oct 28, 2026"],
  ["2026-10-28T01:30:00Z", "business.invoicing.draft_reference|Oct 27, 2026"],
  ["2026-10-28T04:00:00Z", "business.invoicing.draft_reference|Oct 28, 2026"],
  ["not a date", "business.invoicing.draft_reference_undated"],
])("a draft saved at %s is named «%s»", (created_at, name) => {
  expect(draftReference({ created_at }, t, "en")).toBe(name);
});
test("a sent invoice has the number of its send, and one that did not go out has none", () => {
  expect(([["sending", "processing"], ["waiting", "processing"], ["unknown", "uncertain"], ["accepted", "issued"], ["accepted_conditional", "issued"], ["rejected", "rejected"], ["not_sent", "draft"]] as const).map(([state, stage]) => invoiceNumber(sent(state, stage)))).toEqual([...Array(6).fill("E320000000007"), null]);
});
test("an invoice of the earlier flow has the number of its operation", () => {
  expect(invoiceNumber({ stage: "issued", operation: { number: "E320000000001" }, issuance: null } as Invoice)).toBe("E320000000001");
});
