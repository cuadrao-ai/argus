import { beforeAll, expect, test } from "bun:test";
import i18next, { type TFunction } from "i18next";
import spanish from "@/public/locales/es-419/common.json";
import english from "@/public/locales/en/common.json";
import { InvoiceProblem } from "@/lib/business-invoices-api";
import { fieldRows, issuerNames, notSentWords, refusalOf, type Refusal } from "@/components/business-app/invoicing/invoice-words";

let t: TFunction, en: TFunction;
beforeAll(async () => {
  const words = i18next.createInstance();
  await words.init({ lng: "es-419", resources: { "es-419": { translation: spanish }, en: { translation: english } }, interpolation: { escapeValue: false } });
  t = words.getFixedT("es-419"); en = words.getFixedT("en");
});
const invoice: Parameters<typeof fieldRows>[2] = { documentType: "E32", currency: "DOP", items: [{ id: "a" }, { id: "b" }] };
const row = (field: string, reason: string, shape = invoice) => { const [found] = fieldRows(t, { [field]: reason }, shape, "es-419"); return [found.label, found.reason, found.step]; };

// Note section 3.4, "Codes from our API": each code, the status it comes with, and what it means for the screen.
const CODES: [code: string, status: number, refusal: Refusal][] = [
  ["invoice_not_ready", 422, "fields"],
  ["invoice_issuer_incomplete", 422, "issuer"],
  ["invoice_certificate_required", 422, "certificate"],
  ["invoice_range_unavailable", 422, "numbers"],
  ["invoice_review_changed", 409, "changed"],
  ["invoice_already_prepared", 409, "sent"],
  ["invoice_totals_version_changed", 409, "totals"],
  ["invoice_version_conflict", 409, "conflict"],
  ["invoice_artifact_unavailable", 409, "file"],
  ["invoice_observation_conflict", 409, "stale"],
  ["business_record_not_found", 404, "missing"],
  ["business_permission_denied", 403, "access"],
  ["business_invoicing_unavailable", 404, "off"],
];
test.each(CODES)("the code %s (%i) means %s on the screen", (code, status, refusal) => {
  expect(refusalOf(new InvoiceProblem(status, code))).toBe(refusal);
});
test("no answer is never read as a refusal, and a code with no words is a refusal of its own kind", () => {
  expect(refusalOf(new TypeError("Failed to fetch"))).toBe("unanswered");
  expect(refusalOf(new DOMException("The operation timed out.", "TimeoutError"))).toBe("unanswered");
  expect(refusalOf(new InvoiceProblem(503, "http_error"))).toBe("unanswered");
  expect(refusalOf(new InvoiceProblem(409, "invoice_version_invalid"))).toBe("other");
  expect(refusalOf(new InvoiceProblem(403, "http_error"))).toBe("access");
});

// Note section 3.4, "Reasons of a field": the label the field has in the editor, the words of the reason, the step a tap opens.
const FIELD_REASONS: [field: string, reason: string, label: string, words: string, step: string][] = [
  ["customer_input.name", "required", "Nombre del cliente", "Completa este dato.", "customer"],
  ["items", "required", "Detalles", "Usa de 1 a 50 conceptos.", "items"],
  ["customer_input.tax_id", "tax_id", "Identificación fiscal · Opcional", "Ingresa un RNC de 9 dígitos o una cédula de 11. Puedes usar guiones.", "customer"],
  ["customer_input.email", "email", "Correo electrónico", "Ingresa un correo válido.", "customer"],
  ["issued_on", "date", "Fecha de emisión", "Usa una fecha válida: DD/MM/AAAA.", "terms"],
  ["due_on", "due_date", "Vencimiento", "Usa la fecha de emisión o una posterior.", "terms"],
  ["items.a.quantity", "quantity", "Concepto 1 · Cantidad", "Usa de 0.01 a 1,000.", "items"],
  ["items.b.quantity", "decimal", "Concepto 2 · Cantidad", "Usa de 0.01 a 1,000.", "items"],
  ["items.a.price", "decimal", "Concepto 1 · Precio", "Hasta 7 dígitos y 2 decimales.", "items"],
  ["items.a.discount", "decimal", "Concepto 1 · Monto del descuento (DOP)", "Hasta 7 dígitos y 2 decimales.", "items"],
  ["items.b.tax", "decimal", "Concepto 2 · Impuesto %", "Usa 0, 16 o 18%.", "items"],
  ["items.a.discount", "amount", "Concepto 1 · Monto del descuento (DOP)", "Escribe un monto que no supere el precio por la cantidad del concepto.", "items"],
  ["items", "total", "Detalles", "El total debe ser mayor que cero.", "items"],
  ["customer_input.name", "provider_max_150", "Nombre del cliente", "Usa 150 caracteres o menos.", "customer"],
  ["customer_input.address", "provider_max_100", "Dirección · Opcional", "Usa 100 caracteres o menos.", "customer"],
  ["items.b.description", "provider_max_80", "Concepto 2 · Descripción", "Usa 80 caracteres o menos.", "items"],
  ["items.b.tax", "unsupported_tax_rate", "Concepto 2 · Impuesto %", "Usa 0, 16 o 18%.", "items"],
  ["items.b.tax", "tax", "Concepto 2 · Impuesto %", "Usa 0, 16 o 18%.", "items"],
  ["items.a.tax_treatment", "exempt_requires_zero", "Concepto 1 · Tratamiento del ITBIS", "Un concepto exento lleva 0% de impuesto.", "items"],
  ["items.a.classification", "required", "Concepto 1 · Tipo de concepto", "Completa este dato.", "items"],
  ["notes", "provider_combined_max_250", "Nota para el cliente", "La nota, las condiciones y las instrucciones de pago suman más de 250 caracteres. Acórtalas.", "items"],
  ["terms", "provider_combined_max_250", "Condiciones", "La nota, las condiciones y las instrucciones de pago suman más de 250 caracteres. Acórtalas.", "terms"],
  ["customer_input.tax_id", "required_from_250000", "RNC o cédula del cliente", "Las facturas de consumo de RD$ 250,000.00 o más llevan el RNC o la cédula del cliente.", "customer"],
  ["tax_inclusion", "excluded_required", "Precios e ITBIS", "Puedes guardar esta selección. La emisión con ITBIS incluido aún no está disponible.", "terms"],
  ["payment_type", "unsupported_payment_type", "Forma de pago fiscal", "Este dato se guardó, pero no se admite para emitir esta factura.", "terms"],
  ["customer_id", "archived", "Cliente", "Este cliente está archivado. Elige un cliente activo para continuar.", "customer"],
  ["currency", "foreign_currency_pending_rate", "Moneda", "Puedes guardar este borrador. Por ahora, la emisión solo admite DOP.", "items"],
  ["income_type", "a_reason_from_tomorrow", "Tipo de ingreso", "Este dato se guardó, pero no se admite para emitir esta factura.", "terms"],
];
test.each(FIELD_REASONS)("the field %s with the reason %s reads «%s»: «%s»", (field, reason, label, words, step) => {
  expect(row(field, reason)).toEqual([label, words, step]);
});
test("a credit fiscal invoice always names the customer's tax ID as needed, and every reason comes as its own row in the server's order", () => {
  expect(row("customer_input.tax_id", "required", { ...invoice, documentType: "E31" })).toEqual(["RNC o cédula del cliente", "Completa este dato.", "customer"]);
  expect(row("customer_input.tax_id", "tax_id", { ...invoice, documentType: "E31" })[0]).toBe("RNC o cédula del cliente");
  expect(fieldRows(t, { "items.b.tax": "tax", "customer_input.name": "required" }, invoice, "es-419").map(found => found.field)).toEqual(["items.b.tax", "customer_input.name"]);
  expect(fieldRows(en, { "customer_input.tax_id": "required_from_250000" }, invoice, "en")[0].reason).toBe("Consumer invoices of RD$ 250,000.00 or more need the customer's tax ID.");
});
test("the missing Business details are named as Negocio names them", () => {
  expect(issuerNames(t, { legal_name: "provider_max_150", rnc: "required", address: "required", email: "email" })).toEqual(["Razón social", "RNC", "Dirección del negocio", "Correo del negocio"]);
});

// Note section 3.4, "Why it was not sent": always line 16 first.
const first = "No pudimos emitir esta factura. Sigue como borrador.";
const again = "Inténtalo de nuevo en un momento.", nextNumber = "Otro sistema ya usó ese número. Emítela de nuevo y usaremos el siguiente.";
const NOT_SENT: [diagnostic: string | null | undefined, lines: string[], ask: string | null, help: string | null][] = [
  ["temporary_authority_error", [first], again, null],
  ["service_unreachable", [first], again, null],
  ["number_already_used", [first], nextNumber, null],
  ["number_in_progress", [first], nextNumber, null],
  ...["certificate_invalid", "certificate_required", "certificate_expired", "certificate_password", "certificate_format"].map((code): [string, string[], null, string] => [code, [first, "Falta un certificado digital vigente para emitir."], null, "support"]),
  ["a_reason_from_tomorrow", [first], null, "mistake"],
  [null, [first], null, "mistake"],
  [undefined, [first], again, null],
];
test.each(NOT_SENT)("an invoice that did not go out for %s says why, and the line that asks to issue again stands apart", (diagnostic, lines, ask, help) => {
  expect(notSentWords(t, diagnostic)).toEqual({ lines, ask, help });
});
