import assert from "node:assert/strict";
import { afterAll, afterEach, beforeAll, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import { act, useState } from "react";
import { I18nextProvider } from "react-i18next";
import i18next from "i18next";
import FiscalDeclarationEditor from "@/components/business-app/FiscalDeclarationEditor";
import { PREVIEW_DELAY_MS } from "@/components/business-app/useAmountsPreview";
import type { previewBusinessAmounts } from "@/lib/business-api";
import type { BusinessDossier } from "@/lib/business-dossier";
import { reviewDgii, type DgiiFields, type DgiiReview } from "@/lib/business-dgii";
import { flaggedReceipt } from "./fixtures/review-flags";
import es from "@/public/locales/es-419/common.json";
import en from "@/public/locales/en/common.json";

beforeAll(() => { GlobalRegistrator.register({ url: "http://localhost" }); Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true }); });
let cleanup = async () => {};
afterEach(async () => { await cleanup(); document.body.innerHTML = ""; });
afterAll(() => GlobalRegistrator.unregister());

type Links = NonNullable<BusinessDossier["inheritance"]>;
type Link = Links[string];
const noop = () => {};
const fields: DgiiFields = { "606": [{ name: "services_amount", label: "", kind: "money", options: [] }, { name: "goods_amount", label: "", kind: "money", options: [] }], "607": [] };
const side = (field: Link["field"], value: string | null, pair: string, inherited = true): Link => ({ field, value, inherited, paired_with: [pair] });

/** A 900 purchase as the server shows it: its Servicios and Bienes, and what each follows. */
async function purchase(amounts: { services_amount: string | null; goods_amount: string | null }, inheritance: Links): Promise<BusinessDossier> {
  const base = await flaggedReceipt([], [{ id: "cash", nickname: "Caja", currency: "DOP", type: "cash" }]);
  return { ...base, net_amount: { amount: "900.00", source: "read" }, dgii: { ...base.dgii!, ...amounts }, inheritance };
}

async function mount(dossier: BusinessDossier, language = "es-419", preview?: typeof previewBusinessAmounts, review?: typeof reviewDgii) {
  const { createRoot } = await import("react-dom/client");
  const i18n = i18next.createInstance();
  await i18n.init({ lng: language, resources: { "es-419": { translation: es }, en: { translation: en } }, interpolation: { escapeValue: false } });
  const writes: DgiiReview[] = [];
  function Editor() {
    const [current, setCurrent] = useState(dossier);
    return <FiscalDeclarationEditor key={current.version} dossier={current} fields={fields} disabled={false} previewLinks={preview} reviewFiscal={review ?? (async (_, __, input) => { writes.push(input); return { ...current, version: current.version + 1 }; })} onChanged={setCurrent} onBusy={noop} onDirty={noop} />;
  }
  const host = document.createElement("div"); document.body.append(host); const root = createRoot(host);
  await act(async () => root.render(<I18nextProvider i18n={i18n}><Editor /></I18nextProvider>));
  cleanup = async () => act(async () => root.unmount());
  const row = (name: string) => host.querySelector(`[data-fact="${name}"]`)!;
  return {
    writes,
    /** The link a row shows in its status slot, or null when it follows nothing. */
    link: (name: string) => host.querySelector(`[data-inherited="${name}"] [data-testid="row-status-${name}"]`)?.getAttribute("aria-label") ?? null,
    icon: (name: string) => host.querySelector(`[data-testid="row-status-${name}"]`)?.getAttribute("data-status") ?? null,
    read: (name: string) => row(name).querySelector("[data-row-value]")?.textContent,
    restore: (name: string) => row(name).querySelector<HTMLButtonElement>(`[data-restore-inherited="${name}"]`),
    open: (name: string) => act(async () => row(name).querySelector<HTMLButtonElement>("button[data-row-value]")!.click()),
    enter: (name: string, text: string) => act(async () => {
      const input = row(name).querySelector<HTMLInputElement>(`input[data-testid="fiscal-declaration-${name}"]`)!;
      input.setSelectionRange(0, input.value.length);
      input.dispatchEvent(new InputEvent("beforeinput", { inputType: "insertText", data: text, bubbles: true, cancelable: true }));
    }),
    save: (name: string) => act(async () => row(name).querySelector<HTMLButtonElement>('button[aria-busy]')!.click()),
    refusal: (name: string) => row(name).querySelector('[data-testid="row-save-failed"]')?.textContent,
    cancel: (name: string) => row(name).querySelector<HTMLButtonElement>('button[aria-label^="Cancelar · "], button[aria-label^="Cancel · "]')!,
    settle: () => act(async () => { await new Promise((resolve) => setTimeout(resolve, PREVIEW_DELAY_MS + 30)); }),
  };
}

const fromLines = { services_amount: side("receipt_lines", "300.00", "goods_amount"), goods_amount: side("receipt_lines", "600.00", "services_amount") };

for (const [language, words] of [["es-419", "Servicios + Bienes supera el subtotal"], ["en", "Services + Goods is more than the subtotal"]]) {
  test(`${language}: Guardar shows the split refusal on the edited row`, async () => {
    const view = await mount(await purchase({ services_amount: "300.00", goods_amount: "600.00" }, fromLines), language, undefined, reviewDgii);
    const original = globalThis.fetch;
    const auth = process.env.NEXT_PUBLIC_MOCK_AUTH;
    const sent: string[] = [];
    process.env.NEXT_PUBLIC_MOCK_AUTH = "true";
    globalThis.fetch = async (url, init) => {
      sent.push(`${init?.method} ${url}`);
      return Response.json({ code: "fiscal_split_over_net", request_id: "split-test" }, { status: 422 });
    };
    try {
      await view.open("services_amount");
      await view.enter("services_amount", "901");
      await view.save("services_amount");
      assert.equal(sent.length, 1);
      assert.match(sent[0], /^PATCH .*\/business\/drafts\/[^/]+\/review$/);
      assert.equal(view.refusal("services_amount"), words);
      assert.equal(view.refusal("goods_amount"), undefined);
      assert.equal(view.cancel("services_amount").disabled, false);
      await act(async () => view.cancel("services_amount").click());
      assert.equal(view.refusal("services_amount"), undefined);
      assert.equal(view.read("services_amount"), "300.00");
    } finally {
      globalThis.fetch = original;
      if (auth === undefined) delete process.env.NEXT_PUBLIC_MOCK_AUTH;
      else process.env.NEXT_PUBLIC_MOCK_AUTH = auth;
    }
  });
}

for (const [language, words] of [["es-419", "Sale de Montos"], ["en", "Comes from Amounts"]] as const) test(`${language}: sides split from the receipt's lines show the link icon and say they come from Montos`, async () => {
  const view = await mount(await purchase({ services_amount: "300.00", goods_amount: "600.00" }, fromLines), language);
  assert.deepEqual([view.read("services_amount"), view.read("goods_amount")], ["300.00", "600.00"]);
  assert.deepEqual([view.link("services_amount"), view.link("goods_amount")], [words, words]);
  assert.deepEqual([view.icon("services_amount"), view.icon("goods_amount")], ["link", "link"]);
  assert.ok(view.restore("goods_amount") === null, "nothing is held apart");
});

for (const [language, words, restore] of [["es-419", "Sale de Montos", /^Restaurar: RD\$\s?300\.00$/], ["en", "Comes from Amounts", /^Restore: RD\$\s?300\.00$/]] as const) test(`${language}: the side left linked beside a typed one says it comes from Montos, and the typed one offers the way back`, async () => {
  const held = { services_amount: side("receipt_lines", "300.00", "goods_amount", false), goods_amount: side("net_amount_remainder", "700.00", "services_amount") };
  const view = await mount(await purchase({ services_amount: "200.00", goods_amount: "700.00" }, held), language);
  assert.deepEqual([view.read("services_amount"), view.read("goods_amount")], ["200.00", "700.00"]);
  assert.equal(view.link("goods_amount"), words);
  assert.equal(view.icon("goods_amount"), "link");
  assert.equal(view.link("services_amount"), null);
  assert.match(view.restore("services_amount")?.getAttribute("aria-label") ?? "", restore, "restoring goes back to the lines' amount");
  assert.ok(view.restore("goods_amount") === null, "the linked side offers no restore");
});

test.each([["200", "700.00"], ["900", "0.00"]] as const)("typing %s in Servicios leaves Bienes linked at the server preview of %s", async (services, remainder) => {
  const drafts: Parameters<typeof previewBusinessAmounts>[2][] = [];
  const preview: typeof previewBusinessAmounts = async (_, __, draft) => {
    drafts.push(draft);
    return { net_amount: { amount: "900.00", source: "read" }, mismatch: null, dgii_calculated: { billed_amount: "900.00", itbis_advance: null }, inheritance: { services_amount: side("net_amount", null, "goods_amount", false), goods_amount: side("net_amount_remainder", remainder, "services_amount") } };
  };
  const linked = { services_amount: side("net_amount", null, "goods_amount"), goods_amount: side("net_amount", "900.00", "services_amount") };
  const view = await mount(await purchase({ services_amount: null, goods_amount: "900.00" }, linked), "es-419", preview);
  assert.equal(view.link("goods_amount"), "Sale del subtotal");
  await view.open("services_amount");
  await view.enter("services_amount", services);
  await view.settle();
  assert.deepEqual(drafts.at(-1)?.override_inherited, ["services_amount"], "only the typed side is held apart");
  assert.equal(view.read("goods_amount"), remainder);
  assert.equal(view.link("goods_amount"), "Sale de Montos");
  await view.save("services_amount");
  assert.deepEqual(view.writes[0].montos, { override_inherited: ["services_amount"] });
  assert.deepEqual([view.writes[0].declaration.services_amount, view.writes[0].declaration.goods_amount], [services, "900.00"], "the linked side goes as the dossier gave it");
});

test("a saved zero stays visible and linked when the typed side changes again", async () => {
  const held = { services_amount: side("net_amount", null, "goods_amount", false), goods_amount: side("net_amount_remainder", "0.00", "services_amount") };
  const view = await mount(await purchase({ services_amount: "900.00", goods_amount: "0.00" }, held));
  assert.equal(view.read("goods_amount"), "0.00");
  assert.equal(view.link("goods_amount"), "Sale de Montos");
  await view.open("services_amount");
  await view.enter("services_amount", "899");
  await view.save("services_amount");
  assert.equal(view.writes[0].declaration.goods_amount, "0.00");
  assert.deepEqual(view.writes[0].montos?.override_inherited, ["services_amount"]);
});

test("restoring the typed side restores the side paired with it in one save", async () => {
  const held = { services_amount: side("net_amount", null, "goods_amount", false), goods_amount: side("net_amount_remainder", "700.00", "services_amount") };
  const view = await mount(await purchase({ services_amount: "200.00", goods_amount: "700.00" }, held));
  await act(async () => view.restore("services_amount")!.click());
  assert.equal(view.writes.length, 1);
  assert.deepEqual(view.writes[0].montos?.restore_inherited?.toSorted(), ["goods_amount", "services_amount"]);
});
