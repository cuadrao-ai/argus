import { beforeAll, expect, test } from "bun:test";
import type { TFunction } from "i18next";
import spanish from "@/public/locales/es-419/common.json";
import english from "@/public/locales/en/common.json";
import { INCOME_TYPES, InvoiceProblem } from "@/lib/business-invoices-api";
import lines from "@cuadrao/shared/invoice-lines.json";
import limits from "@cuadrao/shared/invoice-text-limits.json";
import { LINE_LIMITS, fieldRows, firstWrong, incomeTypeName, issuerNames, notSentWords, refusalOf, type Refusal } from "@/components/business-app/invoicing/invoice-words";
import { translate } from "./support/i18n-instance";

let t: TFunction, en: TFunction;
beforeAll(async () => { [t, en] = await Promise.all((["es-419", "en"] as const).map(async language => (await translate(language)).t)); });
const invoice: Parameters<typeof fieldRows>[2] = { items: [{ id: "a", price: "1.234" }, { id: "b", price: "" }] };
const row = (field: string, reason: string) => { const [found] = fieldRows(t, { [field]: reason }, invoice, "es-419"); return [found.label, found.reason, found.step]; };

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
  ["customer_input.name", "required", "Nombre o razón social", "Completa este dato.", "customer"],
  ["items", "required", "Detalles", "Usa de 1 a 50 conceptos.", "items"],
  ["customer_input.tax_id", "required", "RNC o cédula del cliente", "Completa este dato.", "terms"],
  ["customer_input.tax_id", "tax_id", "RNC o cédula del cliente", "Ingresa un RNC de 9 dígitos o una cédula de 11. Puedes usar guiones.", "terms"],
  ["customer_input.phone", "phone_length", "Teléfono o WhatsApp", "Escribe los 10 dígitos del número, incluido el código de área.", "customer"],
  ["customer_input.email", "email", "Correo electrónico", "Ingresa un correo válido.", "customer"],
  ["issued_on", "date", "Fecha", "Completa este dato.", "terms"],
  ["due_on", "due_date", "Vence en", "Usa la fecha de emisión o una posterior.", "terms"],
  ["due_on", "date", "Vence en", "Elige una opción.", "terms"],
  ["items.a.quantity", "quantity", "Concepto 1 · Cantidad", "Usa de 0.01 a 1,000.", "items"],
  ["items.b.quantity", "decimal", "Concepto 2 · Cantidad", "Usa de 0.01 a 1,000.", "items"],
  ["items.a.price", "decimal", "Concepto 1 · Precio", "Hasta 7 dígitos y 2 decimales.", "items"],
  ["items.a.price", "required", "Concepto 1 · Precio", "Completa este dato.", "items"],
  ["items.a.price", "zero", "Concepto 1 · Precio", "Escribe un monto mayor que 0.", "items"],
  ["items.a.discount", "decimal", "Concepto 1 · Descuento", "Hasta 7 dígitos y 2 decimales.", "items"],
  ["items.b.tax", "decimal", "Concepto 2 · ITBIS", "Usa 0, 16 o 18%.", "items"],
  ["items.a.discount", "amount", "Concepto 1 · Descuento", "El descuento no puede pasar del precio.", "items"],
  ["items", "total", "Detalles", "El total debe ser mayor que cero.", "items"],
  ["customer_input.name", "provider_max_150", "Nombre o razón social", "Usa 150 caracteres o menos.", "customer"],
  ["customer_input.address", "provider_max_100", "Dirección", "Usa 100 caracteres o menos.", "customer"],
  ["items.b.description", "provider_max_80", "Concepto 2 · Descripción", "Usa 80 caracteres o menos.", "items"],
  ["items.b.tax", "unsupported_tax_rate", "Concepto 2 · ITBIS", "Usa 0, 16 o 18%.", "items"],
  ["items.b.tax", "tax", "Concepto 2 · ITBIS", "Usa 0, 16 o 18%.", "items"],
  ["items.a.tax_treatment", "required", "Concepto 1 · ITBIS", "Elige una opción.", "items"],
  ["items.a.tax_treatment", "exempt_requires_zero", "Concepto 1 · ITBIS", "Un concepto exento lleva 0% de impuesto.", "items"],
  ["items.a.classification", "required", "Concepto 1 · ¿Es un producto o un servicio?", "Elige una opción.", "items"],
  ["notes", "provider_combined_max_250", "Nota para el cliente", "La nota, las condiciones y las instrucciones de pago suman más de 250 caracteres. Acórtalas.", "terms"],
  ["terms", "provider_combined_max_250", "Condiciones", "La nota, las condiciones y las instrucciones de pago suman más de 250 caracteres. Acórtalas.", "terms"],
  ["customer_input.tax_id", "required_from_250000", "RNC o cédula del cliente", "Las facturas de consumo de RD$ 250,000.00 o más llevan el RNC o la cédula del cliente.", "terms"],
  ["tax_inclusion", "excluded_required", "Precios e ITBIS", "Puedes guardar esta selección. La emisión con ITBIS incluido aún no está disponible.", "terms"],
  ["payment_type", "unsupported_payment_type", "Pago", "Este dato se guardó, pero no se admite para emitir esta factura.", "terms"],
  ["customer_id", "archived", "Cliente", "Este cliente está archivado. Elige un cliente activo para continuar.", "customer"],
  ["currency", "foreign_currency_pending_rate", "Moneda", "Puedes guardar este borrador. Por ahora, la emisión solo admite DOP.", "items"],
  ["income_type", "a_reason_from_tomorrow", "Tipo de ingreso", "Este dato se guardó, pero no se admite para emitir esta factura.", "terms"],
];
test.each(FIELD_REASONS)("the field %s with the reason %s reads «%s»: «%s»", (field, reason, label, words, step) => {
  expect(row(field, reason)).toEqual([label, words, step]);
});
test("several refused fields open the first step that holds one, on its first field", () => {
  expect(firstWrong({ due_on: "due_date", "items.a.price": "decimal", "customer_input.phone": "phone_length", "customer_input.name": "required" })).toEqual({ step: "customer", field: "customer_input.phone" });
  expect(firstWrong({ due_on: "due_date", "items.b.tax": "tax", "items.a.price": "decimal" })).toEqual({ step: "items", field: "items.b.tax" });
  expect(firstWrong({ due_on: "due_date", "customer_input.tax_id": "tax_id" })).toEqual({ step: "terms", field: "due_on" });
  expect(firstWrong({ "customer_input.tax_id": "tax_id" }, true)).toEqual({ step: "customer", field: "customer_input.tax_id" });
  expect(firstWrong({})).toBeNull();
});

test("every reason comes as its own row, in the order of the steps and then of the server, and the first one is what the button opens", () => {
  const errors = { due_on: "due_date", "items.b.tax": "tax", "items.a.price": "decimal", "customer_input.name": "required" };
  expect(fieldRows(t, errors, invoice, "es-419").map(found => found.field)).toEqual(["customer_input.name", "items.b.tax", "items.a.price", "due_on"]);
  expect(firstWrong(errors)?.field).toBe("customer_input.name");
  expect(fieldRows(en, { "customer_input.tax_id": "required_from_250000" }, invoice, "en")[0].reason).toBe("Consumer invoices of RD$ 250,000.00 or more need the customer's tax ID.");
});
test("the missing Business details are named as Negocio names them", () => {
  expect(issuerNames(t, { legal_name: "provider_max_150", rnc: "required", address: "required", email: "email" })).toEqual(["Razón social", "RNC", "Dirección del negocio", "Correo del negocio"]);
});

// Note section 3.4, "Why it was not sent".
const again = "Inténtalo de nuevo en un momento.", nextNumber = "Otro sistema ya usó ese número. Emítela de nuevo y usaremos el siguiente.";
const NOT_SENT: [diagnostic: string | null | undefined, reason: string | null, ask: string | null, help: string | null][] = [
  ["temporary_authority_error", null, again, null],
  ["service_unreachable", null, again, null],
  ["number_already_used", null, nextNumber, null],
  ["number_in_progress", null, nextNumber, null],
  ...["certificate_invalid", "certificate_required", "certificate_expired", "certificate_password", "certificate_format"].map((code): [string, string, null, string] => [code, "Falta un certificado digital vigente para emitir.", null, "support"]),
  ["a_reason_from_tomorrow", null, null, "mistake"],
  [null, null, null, "mistake"],
  [undefined, null, again, null],
];
test.each(NOT_SENT)("an invoice that did not go out for %s says why, and the line that asks to issue again stands apart", (diagnostic, reason, ask, help) => {
  expect(notSentWords(t, diagnostic)).toEqual({ reason, ask, help });
});

// The lines that #3080 locks: each key with its exact words, as the catalogs hold them.
const LOCKED: [key: string, spanish: string, english: string][] = [
  ["invoicing.review_help", "Dale una última mirada. Al emitirla, la enviamos a la DGII y ya no podrás cambiarla.", "Take one last look. When you issue it, we send it to the DGII and you can no longer change it."],
  ["invoicing.issuing", "Emitiendo…", "Issuing…"],
  ["invoicing.review_changed", "Los datos cambiaron", "The details changed"],
  ["invoicing.review_changed_help", "Revisa la factura otra vez antes de emitirla.", "Check the invoice again before issuing it."],
  ["invoicing.review_fields", "Revisa estos datos", "Check these details"],
  ["invoicing.draft_kept", "Tu borrador se conserva.", "Your draft is saved."],
  ["invoicing.complete", "Completar", "Complete"],
  ["invoicing.support_help", "Escríbenos y te ayudamos.", "Email us and we will help."],
  ["invoicing.support_write", "Escribir a {{supportEmail}}", "Email {{supportEmail}}"],
  ["invoicing.already_sent", "Esta factura ya se envió a la DGII. No se puede cambiar.", "This invoice was already sent to the DGII. It can't be changed."],
  ["invoicing.certificate_missing", "Falta un certificado digital vigente para emitir.", "You need a valid digital certificate to issue."],
  ["invoicing.numbers_missing", "No hay comprobantes disponibles para {{type}}.", "There are no fiscal numbers available for {{type}}."],
  ["invoicing.support", "Escríbenos a {{supportEmail}} y te ayudamos.", "Email us at {{supportEmail}} and we will help."],
  ["invoicing.error_tax_rate", "Usa 0, 16 o 18%.", "Use 0, 16 or 18%."],
  ["invoicing.error_exempt_tax", "Un concepto exento lleva 0% de impuesto.", "An exempt item has 0% tax."],
  ["invoicing.error_texts_length", "La nota, las condiciones y las instrucciones de pago suman más de {{count}} caracteres. Acórtalas.", "The note, terms and payment instructions add up to more than {{count}} characters. Shorten them."],
  ["invoicing.error_buyer_id_limit", "Las facturas de consumo de {{amount}} o más llevan el RNC o la cédula del cliente.", "Consumer invoices of {{amount}} or more need the customer's tax ID."],
  ["invoicing.waiting", "Enviada a la DGII. Esperando su respuesta.", "Sent to the DGII. Waiting for its answer."],
  ["invoicing.dgii_says", "La DGII dice:", "The DGII says:"],
  ["invoicing.dgii_code", "código {{code}}", "code {{code}}"],
  ["invoicing.originals_pending", "Todavía no tenemos el archivo de la factura.", "We don't have the invoice file yet."],
  ["invoicing.share_invoice", "Compartir factura", "Share invoice"],
  ["invoicing.download_invoice", "Descargar factura", "Download invoice"],
  ["invoicing.download_pdf", "Descargar PDF", "Download PDF"],
  ["invoicing.download_xml", "Descargar XML", "Download XML"],
  ["invoicing_preview.activity_invoice_issued", "Factura emitida", "Invoice issued"],
  ["invoicing.rejected", "La DGII rechazó esta factura.", "The DGII rejected this invoice."],
  ["invoicing.rejected_help", "Edítala y emítela de nuevo. Llevará otro número.", "Edit it and issue it again. It will get a new number."],
  ["invoicing.not_issued", "No pudimos emitir esta factura.", "We couldn't issue this invoice."],
  ["invoicing.still_draft", "Sigue como borrador.", "It is still a draft."],
  ["invoicing.try_in_a_moment", "Inténtalo de nuevo en un momento.", "Try again in a moment."],
  ["invoicing.number_used", "Otro sistema ya usó ese número. Emítela de nuevo y usaremos el siguiente.", "Another system already used that number. Issue it again and we will use the next one."],
  ["invoicing.unknown", "Todavía no sabemos si la DGII recibió esta factura.", "We don't know yet whether the DGII received this invoice."],
  ["invoicing.unknown_help", "No hagas otra por la misma venta.", "Don't make another one for the same sale."],
  ["activity_feed.actions.invoice_setup_saved", "guardó los datos de facturación", "saved the invoicing details"],
  ["activity_feed.actions.invoice_certificate_saved", "subió el certificado digital", "uploaded the digital certificate"],
  ["activity_feed.actions.invoice_range_added", "agregó una secuencia de comprobantes", "added a range of fiscal numbers"],
  ["activity_feed.actions.invoice_sent", "envió una factura a la DGII", "sent an invoice to the DGII"],
  ["activity_feed.actions.invoice_accepted", "emitió una factura", "issued an invoice"],
];
const held = (catalog: object, key: string): unknown => key.split(".").reduce<unknown>((node, part) => (node as Record<string, unknown> | undefined)?.[part], catalog);
test.each(LOCKED)("the locked line %s reads «%s» in Spanish and «%s» in English", (key, es, inEnglish) => {
  expect([held(spanish.business, key), held(english.business, key)]).toEqual([es, inEnglish]);
});
test("the locked lines are 39", () => { expect(new Set(LOCKED.map(([key]) => key)).size).toBe(39); });

const WITH_LIMITS: [key: string, es: string, inEnglish: string, read: string, readInEnglish: string][] = [
  ["invoicing_preview.error_items", "Usa de 1 a {{lines}} conceptos.", "Use 1 to {{lines}} items.", "Usa de 1 a 50 conceptos.", "Use 1 to 50 items."],
  ["invoicing_preview.error_price", "Hasta {{digits}} dígitos y {{decimals}} decimales.", "Up to {{digits}} digits and {{decimals}} decimals.", "Hasta 7 dígitos y 2 decimales.", "Up to 7 digits and 2 decimals."],
  ["invoicing_preview.error_quantity", "Usa de {{least}} a {{most}}.", "Use {{least}} to {{most}}.", "Usa de 0.01 a 1,000.", "Use 0.01 to 1,000."],
];
test.each(WITH_LIMITS)("the line %s holds no limit of its own, and a person reads the same sentence", (key, es, inEnglish, read, readInEnglish) => {
  expect([held(spanish.business, key), held(english.business, key)]).toEqual([es, inEnglish]);
  expect([t(`business.${key}`, LINE_LIMITS), en(`business.${key}`, LINE_LIMITS)]).toEqual([read, readInEnglish]);
});
test("the limits in those sentences are the ones of the shared files, and the sentence about the ITBIS names every rate of its file", () => {
  const { whole_digits, decimals, max_quantity } = lines.numbers;
  expect(LINE_LIMITS).toEqual({ lines: limits.invoice.lines, digits: whole_digits, decimals, least: String(1 / 10 ** decimals), most: new Intl.NumberFormat("en-US").format(max_quantity) });
  for (const words of [t, en]) expect(lines.itbis_rates.filter(rate => !new RegExp(`\\b${rate}\\b`).test(words("business.invoicing.error_tax_rate")))).toEqual([]);
});

test.each([
  ["Spanish", () => t, ["Ingresos por operaciones", "Ingresos financieros", "Ingresos extraordinarios", "Ingresos por arrendamientos", "Venta de activo depreciable", "Otros ingresos"]],
  ["English", () => en, ["Operating income", "Financial income", "Extraordinary income", "Lease income", "Sale of depreciable assets", "Other income"]],
] as const)("each type of income has its name in %s, without the DGII's code", (_, words, names) => {
  expect(INCOME_TYPES.map(type => incomeTypeName(words(), type))).toEqual([...names]);
});
