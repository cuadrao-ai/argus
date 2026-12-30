import assert from "node:assert/strict";
import { afterAll, afterEach, beforeAll, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import type { BusinessContextValue } from "@/components/business-app/BusinessWorkspace";
import { invoiceForEditor } from "@/components/business-app/invoicing/invoice-editor-adapter";
import { paperFromCopy, paperFromDraft, type Paper } from "@/components/business-app/invoicing/invoice-paper";
import type { InvoicePaperProps } from "@/components/business-app/invoicing/InvoicePaper";
import type { InvoiceDraft } from "@/lib/business-invoices-api";
import { creditCopy, incompleteInvoice, invoiceId, invoiceScope, readyInvoice, serverCopy } from "./fixtures/business-invoice-fixture";
import { translate, type TestLanguage } from "./support/i18n-instance";

let unmount = async () => {};
beforeAll(() => { GlobalRegistrator.register({ url: "http://localhost/biz?view=invoicing" }); Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true }); });
afterEach(async () => { await unmount(); unmount = async () => {}; });
afterAll(async () => { await GlobalRegistrator.unregister(); });

const typed = (data: Partial<InvoiceDraft> = {}) => invoiceForEditor({ ...readyInvoice(), ...data }, invoiceId);
const draft = (data: Partial<InvoiceDraft> = {}, more: Partial<Parameters<typeof paperFromDraft>[1]> = {}) => paperFromDraft(typed(data), { seller: null, amounts: null, ...more });
const sent = (copy: Parameters<typeof paperFromCopy>[0] = creditCopy(), data: Partial<InvoiceDraft> = {}) => paperFromCopy(copy, typed(data));

async function show(paper: Paper, props: Omit<InvoicePaperProps, "paper"> = {}, language: TestLanguage = "es-419") {
  const { act } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const { I18nextProvider } = await import("react-i18next");
  const { BusinessContext } = await import("@/components/business-app/BusinessWorkspace");
  const { default: InvoicePaper } = await import("@/components/business-app/invoicing/InvoicePaper");
  const i18n = await translate(language), host = document.createElement("div"), root = createRoot(host);
  document.body.append(host);
  await act(async () => root.render(<I18nextProvider i18n={i18n}><BusinessContext.Provider value={{ chosen: { space_id: invoiceScope.businessId } } as BusinessContextValue}><InvoicePaper paper={paper} {...props} /></BusinessContext.Provider></I18nextProvider>));
  unmount = async () => { await act(async () => root.unmount()); host.remove(); };
  const sheet = host.querySelector("article")!;
  const texts = (selector: string, within: Element = sheet) => [...within.querySelectorAll(selector)].map(node => node.textContent);
  return {
    act, sheet, texts, has: (text: string) => sheet.textContent!.includes(text),
    /** The cells of each line, below the names of the columns. */
    rows: () => [...sheet.querySelectorAll('[role="row"]')].slice(1).map(row => texts('[role="cell"]', row).map(text => text!.replaceAll("\u00a0", " "))),
    /** Each «Name: value» pair of the sheet, in order. */
    pairs: () => [...sheet.querySelectorAll("dt")].map(name => [name.textContent, name.nextElementSibling?.textContent]),
    pencils: () => [...sheet.querySelectorAll("button")].map(button => button.getAttribute("aria-label")),
  };
}

test("an issued invoice shows everything that the server printed", async () => {
  const page = await show(sent(creditCopy(), { customer_input: { ...readyInvoice().customer_input, email: "compras@example.test" }, instructions: "Transferencia al Banco Sintético", notes: "Gracias por su compra" }));
  for (const text of ["Factura de Crédito Fiscal Electrónica", "e-NCF E310000006000", "Válido hasta 31 Dic 2028", "Colmado Sintético", "Comercial Sintética SRL", "RNC 1-31-00000-1", "Calle Uno 1, Santo Domingo de Guzmán, Distrito Nacional", "Ferretería Luna", "RNC 1-30-22841-8", "compras@example.test", "Av. Duarte 112, Santiago", "Código de seguridad: K7m2Qz", "Fecha de firma: 22-12-2026 11:27:53", "Transferencia al Banco Sintético", "Gracias por su compra", "Con tecnología de Cuadrao"]) assert.ok(page.has(text), `missing «${text}»`);
  assert.deepEqual(page.texts('[role="columnheader"]'), ["Descripción", "Cantidad", "Precio", "ITBIS", "Monto"]);
  assert.deepEqual(page.rows(), [
    ["Revisión generalDescuento 250.00", "1", "2,500.00", " · ITBIS 405.00", "2,250.00"],
    ["Aceite de motor", "4 unidades", "450.00", " · ITBIS 324.00", "1,800.00"],
    ["ELibro de mantenimiento", "1 caja", "600.00", " · ITBIS 0.00", "600.00"],
  ]);
  assert.deepEqual(page.pairs().filter(([name]) => name !== "Pago"), [["Fecha", "22 Dic 2026"], ["Vence", "21 Ene 2027"], ["Subtotal gravado", "4,050.00"], ["Subtotal exento (E)", "600.00"], ["ITBIS 18%", "729.00"], ["Total", "RD$ 5,379.00"]]);
  const code = page.sheet.querySelector("img");
  assert.deepEqual([code?.alt, code?.getAttribute("src")], ["Código QR", creditCopy().verification.qr_data_url]);
  assert.ok(!page.has("Borrador"));
});

test("the same invoice in English", async () => {
  const page = await show(sent(), {}, "en");
  for (const text of ["Electronic tax credit invoice", "Valid until Dec 31, 2028", "Security code: K7m2Qz", "Signature date: 22-12-2026 11:27:53", "4 units × 450.00", "1 box × 600.00", "Discount 250.00", "Powered by Cuadrao"]) assert.ok(page.has(text), `missing «${text}»`);
  assert.deepEqual(page.pairs().map(([name]) => name), ["Date", "Payment", "Due", "Taxable subtotal", "Exempt subtotal (E)", "ITBIS 18%", "Total"]);
});

test("the payment says when it is paid, in the app's own words", async () => {
  const words = (await translate("es-419")).t;
  for (const [payment_type, key] of [["cash", "cash"], ["credit", "credit"], ["free", "free"]] as const) {
    const page = await show(draft({ payment_type }));
    assert.deepEqual(page.pairs().find(([name]) => name === "Pago"), ["Pago", words(`business.invoicing.${key}`)]);
    assert.equal(page.pairs().some(([name]) => name === "Vence"), payment_type === "credit");
    await unmount();
  }
});

test("an invoice that nobody wrote yet says what goes where, and a dash for what is not known", async () => {
  const page = await show(paperFromDraft(invoiceForEditor({ ...incompleteInvoice(), items: [{ ...readyInvoice().items[0], description: "", quantity: "", price: "", classification: "goods" }] }, invoiceId), { seller: null, amounts: null }));
  for (const text of ["Factura de Consumo Electrónica", "Borrador", "Tu cliente"]) assert.ok(page.has(text), `missing «${text}»`);
  assert.deepEqual(page.texts("header strong")[0], "-", "nobody knows the Business yet");
  assert.deepEqual(page.rows(), [["Producto o servicio", "-", "-", " · ITBIS -", "-"]]);
  assert.deepEqual(page.pairs(), [["Fecha", "-"], ["Pago", "-"], ["Total", "-"]]);
  for (const text of ["e-NCF", "Válido hasta", "RNC", "Subtotal", "ITBIS 1", "Descuento", "Código", "Instrucciones", "Condiciones", "Nota"]) assert.ok(!page.has(text), `«${text}» is not on an empty invoice`);
  assert.ok(page.sheet.querySelector("img") === null, "an invoice that is not issued has no code");
});

test("the customer shows only the details that it has, and its number with its own name", async () => {
  const customer = async (input: Partial<InvoiceDraft["customer_input"]>) => {
    const page = await show(draft({ customer_input: { ...readyInvoice().customer_input, name: "Ana Pérez", ...input } })), found = page.texts('[data-part="customer"] p');
    await unmount();
    return found;
  };
  assert.deepEqual(await customer({}), ["Cliente"]);
  assert.deepEqual(await customer({ tax_id: "00112345673", address: "  " }), ["Cliente", "Cédula 001-1234567-3"]);
  assert.deepEqual(await customer({ tax_id: "PA-778" }), ["Cliente", "PA-778"]);
  assert.deepEqual(await customer({ email: "ana@example.test", address: "Calle 2\nMoca" }), ["Cliente", "ana@example.test", "Calle 2\nMoca"]);
});

test("an invoice of the earlier flow keeps its number and a draft from before keeps its terms", async () => {
  const page = await show(draft({ terms: "Pago a 30 días", currency: "USD" }, { number: "E320000000004", amounts: { amounts: { subtotal: "1500.00", discount: "0.00", tax: "0.00", total: "1500.00" }, line_amounts: [{ id: "line-1", net: "1500.00", total: "1500.00" }] } }));
  for (const text of ["e-NCF E320000000004", "Condiciones", "Pago a 30 días"]) assert.ok(page.has(text), `missing «${text}»`);
  assert.deepEqual(page.pairs().at(-1), ["Total", "US$ 1,500.00"]);
});

test("the heading is the trade name, else the legal name once, and never a name of the app", async () => {
  const named = async (names: Partial<typeof seller>) => {
    const page = await show(sent({ ...serverCopy(), seller: { ...seller, ...names } })), [first] = page.texts("header strong"), facts = page.texts("header p").slice(0, -1);
    await unmount();
    return [first, ...facts];
  }, { seller } = serverCopy(), address = "Calle Uno 1, Santo Domingo de Guzmán, Distrito Nacional";
  assert.deepEqual(await named({}), ["Colmado Sintético", "Comercial Sintética SRL", "RNC 1-31-00000-1", address]);
  assert.deepEqual(await named({ trade_name: "" }), ["Comercial Sintética SRL", "RNC 1-31-00000-1", address]);
  assert.deepEqual(await named({ trade_name: "Comercial Sintética SRL" }), ["Comercial Sintética SRL", "RNC 1-31-00000-1", address]);
  assert.deepEqual(await named({ trade_name: "", legal_name: "" }), ["-", "RNC 1-31-00000-1", address]);
  assert.deepEqual(await named({ trade_name: "", legal_name: "Ana Pérez", rnc: "00112345673", address: "", municipality_name: "", province_name: "" }), ["Ana Pérez", "Cédula 001-1234567-3"]);
});

test("a sheet without a number keeps the room of the Business, and a copy that went out keeps none", async () => {
  const room = async (paper: Paper) => {
    const page = await show(paper), kept = page.sheet.querySelector("header [data-keeps-room]") !== null;
    await unmount();
    return kept;
  };
  assert.deepEqual([await room(draft()), await room(draft({}, { seller: serverCopy().seller })), await room(sent(serverCopy())), await room(sent(serverCopy("E320000000001")))], [true, true, true, false]);
});

test("a pencil on each part asks for that part, and an invoice that is only read has none", async () => {
  const asked: string[] = [], page = await show(draft(), { active: "review", onEdit: part => asked.push(part) });
  assert.deepEqual(page.pencils(), ["Editar cliente", "Editar condiciones", "Editar detalles"]);
  for (const pencil of page.sheet.querySelectorAll("button")) await page.act(async () => pencil.click());
  assert.deepEqual(asked, ["customer", "terms", "items"]);
  await unmount();
  assert.deepEqual((await show(draft())).pencils(), []);
});

test("only the part that is typed is marked, and the review marks the whole sheet", async () => {
  const marked = async (active: InvoicePaperProps["active"]) => {
    const page = await show(draft(), { active }), found = [page.sheet, ...page.sheet.querySelectorAll("section")].filter(part => part.hasAttribute("data-active")).map(part => part === page.sheet ? "sheet" : part.getAttribute("data-part"));
    await unmount();
    return found;
  };
  for (const part of ["customer", "items", "terms"] as const) assert.deepEqual(await marked(part), [part]);
  assert.deepEqual(await marked("review"), ["sheet"]);
  assert.deepEqual(await marked(undefined), []);
});

test("columns hold a line up to 9,999,999.99, and a longer amount is written as on a phone", async () => {
  const columns = async (...nets: (string | null)[]) => {
    const [line] = sent().lines, page = await show({ ...sent(), lines: nets.map((net, index) => ({ ...line, key: String(index), net })) }), found = page.sheet.querySelector('[data-part="items"]')!.hasAttribute("data-columns");
    await unmount();
    return found;
  };
  assert.equal(await columns("9999999.99", null), true);
  assert.equal(await columns("600.00", "10000000.00"), false);
});

test("«Ocultar montos» reaches every amount: price, tax, discount, subtotals and total", async () => {
  const page = await show(sent());
  const amounts = page.sheet.textContent!.match(/\d[\d,]*\.\d{2}/g)!;
  assert.equal(amounts.length, 14);
  assert.deepEqual(page.texts(".cuadrao-amount").map(text => text!.replace("RD$ ", "")), amounts);
});

test("the signature is in Dominican time, whichever zone it came in", async () => {
  for (const signed_on of ["2026-12-22T15:27:53+00:00", "2026-12-22T15:27:53Z"]) {
    const page = await show(sent({ ...creditCopy(), verification: { ...creditCopy().verification, signed_on } }));
    assert.ok(page.has("Fecha de firma: 22-12-2026 11:27:53"), signed_on);
    await unmount();
  }
  const midnight = await show(sent({ ...creditCopy(), verification: { ...creditCopy().verification, signed_on: "2026-12-23T04:05:09Z" } }));
  assert.ok(midnight.has("Fecha de firma: 23-12-2026 00:05:09"));
});
