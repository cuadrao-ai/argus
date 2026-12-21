import assert from "node:assert/strict";
import { afterAll, afterEach, beforeAll, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import type { ReceiptSummary } from "@/lib/business-api";
import type { BusinessEmailDelivery } from "@/lib/business-email";
import type { SentBy } from "@/lib/sent-by";
import type { PersonName } from "@/lib/person-name";

let cleanup = async () => {};
beforeAll(() => { GlobalRegistrator.register({ url: "http://localhost/biz", width: 1440, height: 1000 }); (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true; });
afterEach(async () => { await cleanup(); cleanup = async () => {}; document.body.innerHTML = ""; });
afterAll(async () => { await GlobalRegistrator.unregister(); });

const LANGUAGES = ["es-419", "en"] as const;
const SENDER = "proveedor@ejemplo.test";

/** The Enviado por cell of one Bandeja row, drawn in `lng` with every column shown. */
async function senderCell(lng: typeof LANGUAGES[number] | "cimode", receipt: Partial<ReceiptSummary>, emails: BusinessEmailDelivery[] = []) {
  const { act } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const { I18nextProvider } = await import("react-i18next");
  const Row = (await import("@/components/business-app/recepcion/ReceptionArrivalRow")).default;
  const { receptionRows } = await import("@/components/business-app/recepcion/reception-model");
  const source = (await import("@/components/business-app/fixture-data")).createFixtureBusinessDataSource();
  const i18n = (await import("i18next")).default.createInstance();
  const resources = lng === "cimode" ? {} : { [lng]: { translation: (await import(`@/public/locales/${lng}/common.json`)).default } };
  await i18n.init({ lng, resources, interpolation: { escapeValue: false } });
  const seed = (await source.receipts("all"))[0];
  const [row] = receptionRows([{ ...seed, id: "uploaded", email_delivery_ids: [], ...receipt }], [], emails);
  const host = document.createElement("div"); document.body.append(host); const root = createRoot(host);
  await act(async () => {
    root.render(<I18nextProvider i18n={i18n}><ul><Row row={row} rowKey="uploaded" arrived={false} selectable={false} checkable={false} checked={false} unseen={false} onCheck={() => {}} panel={{ kind: "inbox" }} openPanel={() => {}} preferences={{ order: ["file", "source", "sender", "amount", "currency", "status", "arrival"], hidden: [], density: "amplio" }} /></ul></I18nextProvider>);
  });
  cleanup = async () => { await act(async () => root.unmount()); host.remove(); };
  const cell = host.querySelector<HTMLElement>('[data-testid="reception-sender"]')!;
  return { text: cell.textContent, known: cell.getAttribute("data-known"), label: cell.getAttribute("aria-label") ?? cell.getAttribute("title") };
}

const person = (shown_as: PersonName["shown_as"], value?: string): PersonName =>
  ({ display_name: shown_as === "name" ? value! : null, email: shown_as === "email" ? value : null, shown_as });
const member = (who: PersonName): SentBy => ({ id: "member:someone", kind: "member", person: who });

const WORDS = {
  "es-419": { member: "Miembro", former: "Exmiembro", unknown: "Sin dato", allowlist: ["Remitentes", "Remitente no disponible"] },
  en: { member: "Member", former: "Former member", unknown: "No value", allowlist: ["Senders", "Sender unavailable"] },
};

for (const lng of LANGUAGES) {
  test(`${lng}: a web upload's Enviado por names who uploaded it as the server says`, async () => {
    for (const [uploader, shown] of [
      [person("name", "Marisol Peña"), "Marisol Peña"],
      [person("email", "socia@ejemplo.test"), "socia@ejemplo.test"],
      [person("member"), WORDS[lng].member],
      [person("former"), WORDS[lng].former],
    ] as const) {
      assert.deepEqual(await senderCell(lng, { channel: "web", sent_by: member(uploader) }), { text: shown, known: "true", label: null }, uploader.shown_as);
      await cleanup();
    }
  });

  test(`${lng}: an email row shows its address and a WhatsApp row names the sender or shows only the last four`, async () => {
    assert.equal((await senderCell(lng, { channel: "email", sent_by: { id: `email:${SENDER}`, kind: "email", address: SENDER } })).text, SENDER);
    await cleanup();
    assert.equal((await senderCell(lng, { channel: "whatsapp", sent_by: { id: "whatsapp:link", kind: "whatsapp", phone_last4: "1234" } })).text, "···1234");
    await cleanup();
    assert.equal((await senderCell(lng, { channel: "whatsapp", sent_by: member(person("name", "Marisol Peña")) })).text, "Marisol Peña");
  });

  test(`${lng}: with no sender from the server the cell is empty in its own words, and the web matches no email itself`, async () => {
    const delivery = { id: "delivery", sender: SENDER } as BusinessEmailDelivery;
    for (const receipt of [{ channel: "whatsapp" }, { channel: "web" }, { channel: "email", email_delivery_ids: ["delivery"] }] as const) {
      const cell = await senderCell(lng, { ...receipt, sent_by: null }, [delivery]);
      assert.deepEqual([cell.known, cell.text, cell.label], ["false", WORDS[lng].unknown, null], `${receipt.channel}: the value is the word, with no native tooltip`);
      await cleanup();
    }
  });

  test(`${lng}: the email allowlist keeps its own word for who may send email`, async () => {
    const { business } = (await import(`@/public/locales/${lng}/common.json`)).default;
    assert.deepEqual([business.reception.senders.list_title, business.email.no_sender], WORDS[lng].allowlist);
  });
}

test("Bandeja renders a nameless web upload with the shared channel, empty value and document keys", async () => {
  await senderCell("cimode", { channel: "web", title: null, merchant: null, filename: null, sent_by: null });
  const row = document.querySelector('[data-testid="reception-row"]')!;
  assert.equal(row.querySelector('[data-testid="reception-channel"]')?.textContent, "business.dossier.web");
  assert.equal(row.querySelector('[data-testid="reception-sender"]')?.textContent, "business.dossier.row.no_data");
  assert.ok(row.textContent?.includes("business.document_delete.unnamed"));
});

test("Bandeja keeps the tail and extension only when the server marks the title as a filename", async () => {
  const name = "a7c3e91b0d4f6e28b5c1907d3a8e6f42c9b0d17e5a3f8c26d4b91e07f6a2c835.pdf";
  const title = () => document.querySelector('[data-testid="reception-row"] button')?.textContent;
  const width = Object.getOwnPropertyDescriptor(HTMLElement.prototype, "clientWidth");
  const scroll = Object.getOwnPropertyDescriptor(HTMLElement.prototype, "scrollWidth");
  const computed = globalThis.getComputedStyle;
  const context = HTMLCanvasElement.prototype.getContext;
  let available = 21;
  let measures = 0;
  Object.defineProperty(HTMLElement.prototype, "clientWidth", { configurable: true, get: () => available });
  Object.defineProperty(HTMLElement.prototype, "scrollWidth", { configurable: true, get: () => name.length });
  globalThis.getComputedStyle = () => ({ whiteSpace: "nowrap" }) as CSSStyleDeclaration;
  HTMLCanvasElement.prototype.getContext = (() => ({ measureText: (value: string) => { measures++; return { width: value.length }; } })) as typeof context;
  try {
    await senderCell("en", { title: name, filename: name, title_is_file_name: true, amount: null });
    assert.ok(title() === "a7c3e91b…f6a2c835.pdf", "the visible filename keeps the tail and extension");
    await cleanup();

    measures = 0;
    await senderCell("en", { title: name, filename: name, title_is_file_name: false, amount: null });
    assert.ok(title() === name, "a non-file title stays raw for the existing CSS end clamp");
    assert.ok(measures === 0, "a non-file title does not measure glyphs");
    await cleanup();

    available = 100;
    await senderCell("en", { title: name, filename: name, title_is_file_name: true, amount: null });
    assert.ok(title() === name, "a filename that fits stays whole");
  } finally {
    if (width) Object.defineProperty(HTMLElement.prototype, "clientWidth", width);
    else Reflect.deleteProperty(HTMLElement.prototype, "clientWidth");
    if (scroll) Object.defineProperty(HTMLElement.prototype, "scrollWidth", scroll);
    else Reflect.deleteProperty(HTMLElement.prototype, "scrollWidth");
    globalThis.getComputedStyle = computed;
    HTMLCanvasElement.prototype.getContext = context;
  }
});
