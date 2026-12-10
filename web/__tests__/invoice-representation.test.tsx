import assert from "node:assert/strict";
import { beforeAll, test } from "bun:test";
import { renderToStaticMarkup } from "react-dom/server";
import { I18nextProvider } from "react-i18next";
import { createInstance } from "i18next";
import es from "@/public/locales/es-419/common.json";
import InvoiceDocument, { printInvoiceDocument } from "@/components/business-app/invoicing/InvoiceDocument";
import { seedInvoicePaper } from "@/components/business-app/invoicing/invoice-paper-sample";
import { invoicePreviewSeed, invoiceReducer, newInvoice } from "@/components/business-app/invoicing/invoice-preview-model";
import { representationSchema, type InvoicePaper, type InvoiceRepresentation } from "@/lib/invoice-representation";

const i18n = createInstance();
beforeAll(() => i18n.init({ lng: "es-419", resources: { "es-419": { translation: es } } }).then(() => undefined));
const reviewed: InvoiceRepresentation = {
  document_type: "E31", currency: "DOP", number: null, issued_on: "2026-12-10", due_on: "2027-01-15", sequence_expires_on: null,
  seller: { rnc: "131000001", trade_name: "Taller del Faro", legal_name: "Faro de Prueba SRL", branch: "Sucursal Sur", address: "Calle del Faro 12", municipality_code: "", province_code: "", municipality_name: "Municipio de prueba", province_name: "Provincia de prueba" },
  buyer: { name: "Cliente de Prueba", tax_id: "130000001", address: "Plaza de Prueba 4" }, payment_type: "credit", income_type: 1,
  lines: [{ description: "Servicio de prueba", quantity: "1.00", unit_measure: 19, unit_price: "9435.12", subtotal: "9435.12", discount: "5.12", net: "9430.00", rate: "18", tax: "1697.40", indicator: 1 }],
  totals: { subtotal: "9435.12", discount: "5.12", taxable: "9430.00", exempt: "0.00", tax: "1697.40", total: "11127.40" },
  tax_buckets: [{ indicator: 1, rate: "18", base: "9430.00", tax: "1697.40" }], verification: null,
};
const signed: InvoiceRepresentation = { ...reviewed, number: "E310000000014", sequence_expires_on: "2027-12-31", verification: {
  qr_url: "https://ecf.dgii.gov.do/testecf/ConsultaTimbre?fixture", qr_data_url: "data:image/png;base64,YWJj", security_code: "A9B+2Q", signed_on: "2026-12-11T00:03:52+00:00",
} };
function page(snapshot: InvoiceRepresentation, format: InvoicePaper) {
  const draft = { ...newInvoice("one", "mutable-reference"), currency: "EUR" as const, customer: { id: "local", name: "mutable-customer", email: "", address: "", taxId: "" } };
  return renderToStaticMarkup(<I18nextProvider i18n={i18n}><InvoiceDocument invoice={draft} business="mutable-seller" representation={snapshot} format={format} /></I18nextProvider>);
}
test.each(["letter", "thermal80", "thermal58"] as const)("%s reads the same frozen seller, E31 buyer and tax values", format => {
  const text = page(signed, format);
  for (const value of ["Taller del Faro", "Faro de Prueba SRL", "Sucursal Sur", "Municipio de prueba, Provincia de prueba", "131000001", "Cliente de Prueba", "130000001", "Servicio de prueba", "E310000000014", "31-12-2027", "15-01-2027", "11,127.40", "1,697.40", "A9B+2Q", "10-12-2026 20:03:52", 'data:image/png;base64,YWJj']) {
    assert.ok(text.includes(value), `missing ${value}`);
  }
  assert.ok(!text.includes("mutable-") && !text.includes("EUR"), "no data from the open editor");
  assert.ok(text.includes(`data-invoice-paper="${format}"`));
});
test("a review has no QR, signature, number, expiry or other apparent proof of issuance", () => {
  const text = page(reviewed, "letter");
  assert.ok(!/data:image|A9B|<time[^>]+20:03:52|E310000000014/.test(text));
  assert.ok(text.includes('data-verification="empty"') && !text.includes('data-print-issued="true"'));
});
test("anonymous E32 does not manufacture a buyer; accepts a real buyer when supplied", () => {
  const anonymous = page({ ...reviewed, document_type: "E32", buyer: { name: "", tax_id: "", address: "" } }, "thermal58");
  assert.ok(!anonymous.includes("data-invoice-buyer") && !anonymous.includes("Cliente de Prueba"));
  assert.ok(page({ ...signed, document_type: "E32" }, "thermal58").includes("data-invoice-buyer"));
});

test("the QR and accessible stamp link use the returned URLs; signing uses the business clock", () => {
  const text = page(signed, "letter");
  assert.ok(text.includes('href="https://ecf.dgii.gov.do/testecf/ConsultaTimbre?fixture"'));
  assert.ok(text.includes('no-referrer') && text.includes("10-12-2026 20:03:52"));
  assert.ok(text.includes('dateTime="2026-12-11T00:03:52+00:00"') || text.includes('datetime="2026-12-11T00:03:52+00:00"'));
});

test("opening an approved representation cannot load the QR from another site", () => {
  assert.ok(representationSchema.safeParse(signed).success);
  assert.ok(!representationSchema.safeParse({ ...signed, verification: { ...signed.verification, qr_data_url: "https://invalid.example/image" } }).success);
});

test("the item prints its supplied ITBIS and puts the exemption mark before only exempt descriptions", () => {
  const item = { ...reviewed.lines[0], description: "Servicio exento", indicator: 4, rate: "0", tax: "0.00" };
  const text = page({ ...signed, lines: [{ ...signed.lines[0], tax: "123.45" }, item] }, "letter");
  assert.ok(text.includes("123.45") && !text.includes("18%Servicio de prueba"), "item tax is a supplied amount, not a calculation");
  assert.ok(/<abbr[^>]*>E<\/abbr>Servicio exento/.test(text));
  assert.ok(!/<abbr[^>]*>E<\/abbr>Servicio de prueba/.test(text));
});

test("printing fails closed when a signed sheet belongs to another invoice or the surface is ambiguous", () => {
  const scope = (ids: string[]) => ({ querySelectorAll: () => ids.map(encf => ({ dataset: { encf } })) }) as unknown as ParentNode;
  assert.ok(!printInvoiceDocument("E310000000014", undefined, null));
  assert.ok(!printInvoiceDocument("E310000000014", undefined, scope(["E310000000013"])));
  assert.ok(!printInvoiceDocument("E310000000014", undefined, scope(["E310000000014", "E310000000014"])));
});

test("design samples use the real paper with plain amounts, no fake fiscal proof, and no stale amounts after an edit", () => {
  const sample = seedInvoicePaper(invoicePreviewSeed("seeded", "")[0], "Taller de prueba", "Diseño de prueba");
  assert.ok(representationSchema.safeParse(sample.samplePaper).success);
  const html = renderToStaticMarkup(<I18nextProvider i18n={i18n}><InvoiceDocument invoice={sample} business="Taller de prueba" /></I18nextProvider>);
  assert.ok(html.includes("Taller de prueba") && html.includes("Diseño de prueba") && html.includes("RD$ 100.00"));
  assert.ok(!html.includes("M-001") && !html.includes("Sin validez fiscal") && html.includes('data-verification="empty"'));
  const [saved] = invoiceReducer([sample], { type: "save", invoice: { ...sample, items: [{ ...sample.items[0], price: "120.00" }] } });
  assert.ok(saved.samplePaper === undefined);
});
