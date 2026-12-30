import { expect, test } from "bun:test";
import table from "@cuadrao/shared/invoice-ready-cases.json";
import { invoiceForEditor } from "@/components/business-app/invoicing/invoice-editor-adapter";
import { invoiceDraftErrors } from "@/components/business-app/invoicing/invoice-preview-model";
import { printedUnit } from "@/components/business-app/invoicing/invoice-units";
import { invoiceDraftSchema } from "@/lib/business-invoices-api";

type Part = Record<string, unknown>;
type Case = { case: string; with?: Part; customer?: Part; line?: Part; letters?: Record<string, number>; errors: Record<string, string>; prints_unit?: number | null };
const CASES = table.cases as Case[];

/** The ready draft of the table, with what the case changes, as the screen holds it. */
function drafted(changes: Case) {
  const data: Part = { ...structuredClone(table.draft), ...changes.with };
  const customer: Part = { ...data.customer_input as Part, ...changes.customer }, items = (data.items as Part[]).map(line => ({ ...line, ...changes.line }));
  for (const [path, size] of Object.entries(changes.letters ?? {})) {
    const names = path.split("."), field = names.pop()!;
    const part = names[0] === "items" ? items.find(line => line.id === names[1])! : names.length ? customer : data;
    part[field] = "x".repeat(size);
  }
  return invoiceForEditor(invoiceDraftSchema.parse({ ...data, customer_input: customer, items }), "one");
}

test.each(CASES.map(found => [found.case, found] as const))("the form answers as the review does: %s", (_, found) => {
  expect(invoiceDraftErrors(drafted(found))).toEqual(found.errors);
});

test.each(CASES.filter(found => "prints_unit" in found).map(found => [found.case, found] as const))("a line prints the unit of the table: %s", (_, found) => {
  expect(drafted(found).items.map(printedUnit)).toEqual([found.prints_unit ?? null]);
});
