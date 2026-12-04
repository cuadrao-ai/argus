import assert from "node:assert/strict";
import { afterAll, afterEach, beforeAll, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import { act, type ReactNode } from "react";
import { I18nextProvider } from "react-i18next";
import i18next from "i18next";
import ReceiptRecordFacts from "@/components/business-app/ReceiptRecordFacts";
import FiscalDeclarationEditor from "@/components/business-app/FiscalDeclarationEditor";
import type { BusinessDossier, BusinessFact } from "@/lib/business-dossier";
import type { DgiiFields } from "@/lib/business-dgii";
import { flaggedReceipt } from "./fixtures/review-flags";
import es from "@/public/locales/es-419/common.json";
import en from "@/public/locales/en/common.json";

beforeAll(() => { GlobalRegistrator.register({ url: "http://localhost" }); Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true }); });
let cleanup = async () => {};
afterEach(async () => { await cleanup(); document.body.innerHTML = ""; });
afterAll(() => GlobalRegistrator.unregister());

const known = (value: string): BusinessFact<string> => ({ state: "known", value, origin: "extracted", verified: false, source_ids: [] });
const unknown: BusinessFact<string> = { state: "unknown", value: null, origin: "extracted", verified: false, source_ids: [] };
const noop = () => {};

async function receipt({ discount, tip, source = "read" }: { discount?: string; tip?: string; source?: "read" | "calculated" }): Promise<BusinessDossier> {
  const base = await flaggedReceipt([], [{ id: "cash", nickname: "Caja", currency: "DOP", type: "cash" }]);
  return {
    ...base,
    net_amount: { amount: "1000.00", source },
    amounts_check: { state: "adds_up" },
    facts: { ...base.facts, amount: known("1062.00"), discount: discount ? known(discount) : unknown, legal_tip: tip ? known(tip) : unknown, fiscal: { ...base.facts.fiscal!, itbis: known("162.00") } },
  };
}

async function mount(content: ReactNode, language = "es-419") {
  const { createRoot } = await import("react-dom/client");
  const i18n = i18next.createInstance();
  await i18n.init({ lng: language, resources: { "es-419": { translation: es }, en: { translation: en } }, interpolation: { escapeValue: false } });
  const host = document.createElement("div"); document.body.append(host); const root = createRoot(host);
  await act(async () => root.render(<I18nextProvider i18n={i18n}>{content}</I18nextProvider>));
  cleanup = async () => act(async () => root.unmount());
  return host;
}

const rows = (host: Element) => [...host.querySelectorAll('[data-testid="receipt-facts-montos"] li[data-fact]')].map((row) => row.getAttribute("data-fact"));
const shown = (host: Element, fact: string) => host.querySelector(`[data-testid="receipt-facts-montos"] [data-fact="${fact}"] [data-row-value]`)?.textContent;
const status = (host: Element, fact: string) => host.querySelector(`[data-testid="row-status-${fact}"]`)?.getAttribute("aria-label");

test("Descuento shows between Subtotal and ITBIS, as a negative amount, only when the receipt has one", async () => {
  let host = await mount(<ReceiptRecordFacts dossier={await receipt({ discount: "100.00" })} accounts={[]} />);
  assert.deepEqual(rows(host), ["net_amount", "discount", "itbis", "amount"]);
  assert.equal(shown(host, "discount"), "-100.00");
  assert.equal(host.querySelector('[data-fact="discount"]')?.firstElementChild?.textContent, "Descuento");
  await cleanup();
  host = await mount(<ReceiptRecordFacts dossier={await receipt({ discount: "100.00", tip: "90.00" })} accounts={[]} />, "en");
  assert.deepEqual(rows(host), ["net_amount", "discount", "itbis", "legal_tip", "amount"]);
  assert.equal(host.querySelector('[data-fact="discount"]')?.firstElementChild?.textContent, "Discount");
  await cleanup();
  const plain = await receipt({});
  for (const record of [plain, { ...plain, facts: { ...plain.facts, discount: undefined } }]) {
    host = await mount(<ReceiptRecordFacts dossier={record} accounts={[]} />);
    assert.deepEqual(rows(host), ["net_amount", "itbis", "amount"], "no empty row and no add button");
    await cleanup();
  }
});

const WORDS = [
  ["es-419", {}, "Subtotal + ITBIS = total", "Calculado: Total − ITBIS"],
  ["es-419", { tip: "100.00" }, "Subtotal + ITBIS + propina = total", "Calculado: Total − ITBIS − propina"],
  ["es-419", { discount: "100.00" }, "Subtotal − Descuento + ITBIS = total", "Calculado: Total − ITBIS + Descuento"],
  ["es-419", { discount: "100.00", tip: "90.00" }, "Subtotal − Descuento + ITBIS + propina = total", "Calculado: Total − ITBIS − propina + Descuento"],
  ["en", {}, "Subtotal + ITBIS = total", "Calculated: Total − ITBIS"],
  ["en", { discount: "100.00" }, "Subtotal − Discount + ITBIS = total", "Calculated: Total − ITBIS + Discount"],
  ["en", { discount: "100.00", tip: "90.00" }, "Subtotal − Discount + ITBIS + tip = total", "Calculated: Total − ITBIS − legal tip + Discount"],
] as const;

for (const [language, amounts, check, calculated] of WORDS) test(`${language} names the rows the receipt has: ${check}`, async () => {
  let host = await mount(<ReceiptRecordFacts dossier={await receipt(amounts)} accounts={[]} />, language);
  assert.equal(status(host, "amount"), check);
  await cleanup();
  host = await mount(<ReceiptRecordFacts dossier={await receipt({ ...amounts, source: "calculated" })} accounts={[]} />, language);
  assert.equal(status(host, "net_amount"), calculated);
});

test("a misread discount keeps today's Diferencia on the Total", async () => {
  const record = { ...await receipt({ discount: "190.00" }), amounts_check: { state: "difference", difference: "90.00" } } as BusinessDossier;
  const host = await mount(<ReceiptRecordFacts dossier={record} accounts={[]} />);
  assert.equal(status(host, "amount"), "Diferencia 90.00");
  assert.equal(host.querySelector('[data-testid="row-status-amount"]')?.getAttribute("data-status"), "warn");
});

test("Servicios or Bienes says it comes from Subtotal − Descuento only when there is a discount", async () => {
  const fields: DgiiFields = { "606": [{ name: "goods_amount", label: "", kind: "money", options: [] }], "607": [] };
  const label = async (record: BusinessDossier, language: string) => {
    const linked: BusinessDossier = { ...record, dgii: { ...record.dgii!, goods_amount: "900.00" }, inheritance: { goods_amount: { field: "net_amount", value: "900.00", inherited: true, paired_with: ["services_amount"] } } };
    const host = await mount(<FiscalDeclarationEditor dossier={linked} fields={fields} disabled={false} reviewFiscal={async () => linked} onChanged={noop} onBusy={noop} onDirty={noop} />, language);
    const text = host.querySelector('[data-inherited="goods_amount"] [data-testid="row-status-goods_amount"]')?.getAttribute("aria-label");
    await cleanup();
    return text;
  };
  assert.equal(await label(await receipt({ discount: "100.00" }), "es-419"), "Sale de Subtotal − Descuento");
  assert.equal(await label(await receipt({ discount: "100.00" }), "en"), "From Subtotal − Discount");
  assert.equal(await label(await receipt({}), "es-419"), "Sale del subtotal");
});
