import { z } from "zod";

const text = z.string();
const unit = z.union([z.literal(19), z.literal(43)]);
const amounts = z.object({
  subtotal: text, discount: text, taxable: text, exempt: text, tax: text, total: text,
});

// Decode the server's fiscal representation. This contract does not allocate a number,
// compute amounts or assemble a verification URL from editable invoice data.
export const representationSchema = z.object({
  document_type: z.enum(["E31", "E32"]), currency: z.literal("DOP"), number: text.nullable(),
  issued_on: text, due_on: text.nullable(), sequence_expires_on: text.nullable(),
  income_type: z.union([z.literal(1), z.literal(2), z.literal(3), z.literal(4), z.literal(5), z.literal(6)]),
  seller: z.object({ rnc: text, legal_name: text, trade_name: text, branch: text, address: text,
    province_code: text, municipality_code: text, province_name: text, municipality_name: text, logo_url: text.nullish() }),
  buyer: z.object({ name: text, tax_id: text, address: text }), payment_type: z.enum(["cash", "credit"]),
  lines: z.array(z.object({ description: text, quantity: text, unit_measure: unit.nullable(), unit_price: text,
    subtotal: text, discount: text, net: text, rate: text, tax: text, indicator: z.number().int() })),
  totals: amounts, tax_buckets: z.array(z.object({ indicator: z.number(), rate: text, base: text, tax: text })).optional(),
  verification: z.object({ qr_url: z.url({ protocol: /^https$/ }), qr_data_url: text.startsWith("data:image/png;base64,"), security_code: text, signed_on: text }).nullable(),
});
export type InvoiceRepresentation = z.infer<typeof representationSchema>;
export type InvoicePaper = "letter" | "thermal80" | "thermal58";
