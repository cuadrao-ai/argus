import assert from "node:assert/strict";
import { afterAll, afterEach, beforeAll, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import { act, createRef, useState, type ReactNode } from "react";

// A surface that moves the focus on Tab itself must leave a one-line field as the browser's own Tab does:
// its text selected, so what the person types replaces it.

const errors: string[] = [];
beforeAll(() => {
  GlobalRegistrator.register({ url: "http://localhost/biz", width: 1280, height: 900, settings: { enableIframePageLoading: true } });
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  window.addEventListener("error", (event) => { errors.push(event.message); });
});
afterAll(async () => { await GlobalRegistrator.unregister(); });

const unmounts: (() => Promise<void>)[] = [];
afterEach(async () => {
  while (unmounts.length) await unmounts.pop()!();
  document.body.innerHTML = "";
  errors.length = 0;
});

async function mount(scene: ReactNode, width = 1280) {
  (window as unknown as { happyDOM: { setViewport: (size: { width: number; height: number }) => void } }).happyDOM.setViewport({ width, height: 900 });
  const { createRoot } = await import("react-dom/client");
  const { I18nextProvider } = await import("react-i18next");
  const i18next = (await import("i18next")).default;
  const spanish = (await import("@/public/locales/es-419/common.json")).default;
  const i18n = i18next.createInstance();
  await i18n.init({ lng: "es-419", resources: { "es-419": { translation: spanish } }, interpolation: { escapeValue: false } });
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  await act(async () => root.render(<I18nextProvider i18n={i18n}>{scene}</I18nextProvider>));
  unmounts.push(() => act(async () => root.unmount()));
}

const field = (id: string) => document.getElementById(id) as HTMLInputElement;
const focus = (id: string) => act(async () => field(id).focus());
const press = (init: KeyboardEventInit) => act(async () => { document.activeElement!.dispatchEvent(new KeyboardEvent("keydown", { bubbles: true, cancelable: true, ...init })); });
const tab = () => press({ key: "Tab" });
const shiftTab = () => press({ key: "Tab", shiftKey: true });
const nameOf = (element: HTMLElement) => element.dataset.testid ?? (element.id || element.getAttribute("aria-label"));

/** Types like a keyboard: the new text takes the place of the selected text. Answers where it went and what is there now. */
async function type(text: string, from = document) {
  const target = from.activeElement as HTMLInputElement;
  const { value, selectionStart, selectionEnd } = target;
  const caret = selectionStart! + text.length;
  const own = target.tagName === "TEXTAREA" ? HTMLTextAreaElement : HTMLInputElement;
  await act(async () => {
    Object.getOwnPropertyDescriptor(own.prototype, "value")!.set!.call(target, value.slice(0, selectionStart!) + text + value.slice(selectionEnd!));
    target.setSelectionRange(caret, caret);
    target.dispatchEvent(new Event("input", { bubbles: true }));
  });
  return `${nameOf(target)}: ${target.value}`;
}

const ONE_LINE = ["text", "search", "tel", "url", "password"];

for (const [surface, width] of [["side panel", 1280], ["bottom sheet", 390]] as const) {
  test(`in a ${surface}, typing after Tab or Shift+Tab replaces the text of a one-line field`, async () => {
    const { default: AdaptivePanel } = await import("@/components/ui/AdaptivePanel");
    await mount(<AdaptivePanel title="Factura" closeLabel="Cerrar" onClose={() => undefined}>
      <button type="button" id="before">Antes</button>
      {ONE_LINE.map((kind) => <input key={kind} id={kind} type={kind} defaultValue="1" />)}
      <button type="button" id="after">Después</button>
    </AdaptivePanel>, width);

    await focus("before");
    for (const kind of ONE_LINE) { await tab(); assert.equal(await type("1"), `${kind}: 1`); }
    await focus("after");
    for (const kind of ONE_LINE.toReversed()) { await shiftTab(); assert.equal(await type("2"), `${kind}: 2`); }
  });
}

test("a text area keeps its caret, the other controls keep their value, and the focus never leaves the panel", async () => {
  const { default: AdaptivePanel } = await import("@/components/ui/AdaptivePanel");
  await mount(<>
    <input id="page" defaultValue="page" />
    <AdaptivePanel title="Factura" closeLabel="Cerrar" onClose={() => undefined}>
      <textarea id="note" defaultValue="nota" />
      <input id="agree" type="checkbox" defaultChecked />
      <select id="kind" defaultValue="b"><option value="a">A</option><option value="b">B</option></select>
      <input id="day" type="date" defaultValue="2026-10-14" />
      <input id="file" type="file" />
      <input id="count" type="number" defaultValue="12" />
      <input id="mail" type="email" defaultValue="ana@example.test" />
    </AdaptivePanel>
  </>);
  field("note").setSelectionRange(2, 2);
  await act(async () => document.querySelector<HTMLElement>('[role="dialog"] [aria-label="Cerrar"]')!.focus());
  await tab();
  assert.equal(await type("x"), "note: noxta");

  const around = async (move: () => Promise<void>) => {
    const stops: (string | null)[] = [];
    for (let presses = 0; presses < 8; presses += 1) { await move(); stops.push(nameOf(document.activeElement as HTMLElement)); }
    return stops;
  };
  assert.deepEqual(await around(tab), ["agree", "kind", "day", "file", "count", "mail", "Cerrar", "note"]);
  assert.deepEqual(await around(shiftTab), ["Cerrar", "mail", "count", "file", "day", "kind", "agree", "note"]);
  assert.equal(field("agree").checked, true);
  assert.deepEqual(["kind", "day", "count", "mail", "page"].map((id) => field(id).value), ["b", "2026-10-14", "12", "ana@example.test", "page"]);
  assert.deepEqual(errors, []);
});

test("a field that writes its own text still ends with it selected", async () => {
  const { default: AdaptivePanel } = await import("@/components/ui/AdaptivePanel");
  const { FormField } = await import("@/components/ui/FormField");
  const { default: MoneyInput } = await import("@/components/money/MoneyInput");
  const { DatePicker } = await import("@/components/business-app/foundation/DatePicker");
  function Fields() {
    const [quantity, setQuantity] = useState("1");
    const [amount, setAmount] = useState<string | null>("1500.50");
    const [day, setDay] = useState("2026-10-14");
    return <AdaptivePanel title="Factura" closeLabel="Cerrar" onClose={() => undefined}>
      <button type="button" id="before">Antes</button>
      <FormField id="quantity" label="Cantidad" inputMode="decimal" value={quantity} onChange={(event) => setQuantity(event.target.value)} />
      <MoneyInput label="Monto" currency="DOP" value={amount} onValueChange={(change) => setAmount(change.value)} testId="amount" />
      <DatePicker id="day" label="Fecha" value={day} onChange={(iso) => setDay(iso ?? "")} />
    </AdaptivePanel>;
  }
  await mount(<Fields />);

  await focus("before");
  await tab();
  assert.equal(await type("1"), "quantity: 1");
  await tab();
  assert.equal(await type("9"), "amount: 9");
  await tab();
  assert.equal(await type("3"), "day: 3");
});

test("a dossier that wraps onto a field leaves its text selected", async () => {
  const { default: AdaptivePanel } = await import("@/components/ui/AdaptivePanel");
  await mount(<AdaptivePanel title="Factura" closeLabel="Cerrar" onClose={() => undefined} modal={false} width="dossier">
    <input id="last" defaultValue="42" />
  </AdaptivePanel>);

  await shiftTab();
  assert.equal(await type("7"), "last: 7");
});

test("leaving an open role list for the field beside it leaves its text selected", async () => {
  const { default: AccessRolePicker } = await import("@/app/design-workspace/AccessRolePicker");
  await mount(<>
    <input id="beside" defaultValue="42" />
    <AccessRolePicker id="role" compact variant="quiet" label="Acceso" value="editor" onChange={() => undefined} options={[{ value: "editor", label: "Editor", description: "" }]} />
  </>);
  for (const id of ["beside", "role"]) field(id).getClientRects = () => [new DOMRect(0, 0, 100, 44)] as unknown as DOMRectList;

  await act(async () => field("role").click());
  await shiftTab();
  assert.equal(await type("7"), "beside: 7");
});

test("the invitation preview selects the field it reaches in the other document", async () => {
  const { default: InvitationPreviewModal } = await import("@/app/design-workspace/InvitationPreviewModal");
  const frame = createRef<HTMLIFrameElement>();
  await mount(<InvitationPreviewModal frame={frame} onClose={() => undefined}><iframe ref={frame} title="Vista" /></InvitationPreviewModal>);
  const inner = frame.current!.contentDocument!;
  inner.body.innerHTML = '<input id="inner" value="42">';

  await act(async () => document.querySelector<HTMLElement>("[data-invitation-modal] button")!.focus());
  await tab();
  assert.equal(await type("7", inner), "inner: 7");
});

test("the field ends in view even where a selection change cancels the scroll of focus()", async () => {
  const { default: AdaptivePanel } = await import("@/components/ui/AdaptivePanel");
  await mount(<AdaptivePanel title="Factura" closeLabel="Cerrar" onClose={() => undefined}><input id="price" defaultValue="42" /></AdaptivePanel>);
  // WebKit, as measured: focus() brings the field into view, unless the selection changes right after it.
  const price = field("price");
  const { focus: ownFocus, select: ownSelect } = price;
  let inView = false;
  const show = () => { inView = true; };
  Object.assign(price, {
    focus: () => { ownFocus.call(price); show(); },
    select: () => { ownSelect.call(price); inView = false; },
    scrollIntoView: show,
    scrollIntoViewIfNeeded: show,
  });

  await tab();
  assert.equal(await type("7"), "price: 7");
  assert.equal(inView, true);
});
