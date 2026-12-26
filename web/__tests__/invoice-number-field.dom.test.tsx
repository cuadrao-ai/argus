import assert from "node:assert/strict";
import { afterAll, afterEach, beforeAll, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import { translate, type TestLanguage } from "./support/i18n-instance";

let teardown = async () => {};
beforeAll(() => { GlobalRegistrator.register({ url: "http://localhost/biz" }); Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true }); });
afterEach(async () => { await teardown(); teardown = async () => {}; document.body.innerHTML = ""; });
afterAll(async () => { await GlobalRegistrator.unregister(); });

const LETTERS = "Usa solo números y un punto decimal.", POINTS = "Un monto lleva un solo punto decimal.", MISSING = "Completa este dato.";
const LIMIT = { amount: "Hasta 7 dígitos y 2 decimales.", quantity: "Usa de 0.01 a 1,000." } as const;
const KINDS = ["amount", "quantity"] as const;

/** One number field with a parent that keeps what it is told. `checks` grows when «Siguiente» finds something. */
async function numberField(kind: typeof KINDS[number], start = "", language: TestLanguage = "es-419", readOnly = false) {
  const { act, useState } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const { I18nextProvider } = await import("react-i18next");
  const { default: InvoiceNumberField } = await import("@/components/business-app/invoicing/InvoiceNumberField");
  const i18n = await translate(language), parent = { value: start, check: () => {}, give: (value: string) => { void value; } };
  function Parent() {
    const [value, setValue] = useState(start), [checks, setChecks] = useState(0);
    Object.assign(parent, { value, check: () => setChecks(count => count + 1), give: setValue });
    return <><InvoiceNumberField kind={kind} id="number" label="Cantidad" currency="DOP" value={value} onChange={setValue} attempt={checks} error={checks && !value ? MISSING : null} readOnly={readOnly} /><button type="button">Otro</button></>;
  }
  const host = document.createElement("div"); document.body.append(host); const root = createRoot(host);
  await act(async () => root.render(<I18nextProvider i18n={i18n}><Parent /></I18nextProvider>));
  teardown = async () => { await act(async () => root.unmount()); };
  const input = host.querySelector("input")!;
  await act(async () => { input.focus(); input.setSelectionRange(input.value.length, input.value.length); });
  const edit = (inputType: string, data: string | null = null) => act(async () => { input.dispatchEvent(new InputEvent("beforeinput", { inputType, data, bubbles: true, cancelable: true })); });
  return {
    input, parent,
    keys: async (text: string) => { for (const key of text) await edit("insertText", key); },
    paste: (text: string) => edit("insertFromPaste", text),
    erase: () => edit("deleteContentBackward"),
    caret: async (at: number) => { await act(async () => input.setSelectionRange(at, at)); },
    leave: () => act(async () => { input.blur(); }),
    enter: () => act(async () => { input.focus(); }),
    /** A tap as WebKit does it: the focus comes first, and the caret goes under the finger when it lifts, unless the page holds that. */
    tap: (at: number) => act(async () => {
      input.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true })); input.focus();
      if (input.dispatchEvent(new MouseEvent("mouseup", { bubbles: true, cancelable: true }))) input.setSelectionRange(at, at);
      input.dispatchEvent(new MouseEvent("click", { bubbles: true, detail: 1 }));
    }),
    selected: () => [input.selectionStart, input.selectionEnd],
    next: () => act(async () => { parent.check(); }),
    give: (value: string) => act(async () => { parent.give(value); }),
    says: () => host.querySelector('[role="alert"]')?.textContent ?? null,
  };
}

for (const kind of KINDS) {
  test(`${kind}: a letter or a sign never lands, the field says why, and the next number takes the message away`, async () => {
    for (const [typed, shown] of [["12a", "12"], ["12 ", "12"], ["-", ""], ["$", ""], ["e", ""]]) {
      const field = await numberField(kind);
      await field.keys(typed);
      assert.deepEqual([field.input.value, field.says(), field.input.getAttribute("aria-invalid")], [shown, LETTERS, "true"], typed);
      await field.keys("3");
      assert.deepEqual([field.input.value, field.says(), field.parent.value], [`${shown}3`, null, `${shown}3`], typed);
      await teardown();
    }
  });

  test(`${kind}: one point, and a point alone starts with a zero`, async () => {
    const field = await numberField(kind);
    await field.keys(".5.");
    assert.deepEqual([field.input.value, field.says()], ["0.5", POINTS]);
  });

  test(`${kind}: what does not fit never lands, and the field says its limit`, async () => {
    const whole = kind === "amount" ? ["1234567", "1,234,567"] : ["1234", "1,234"];
    const field = await numberField(kind);
    await field.keys(`${whole[0]}8`);
    assert.deepEqual([field.input.value, field.says()], [whole[1], LIMIT[kind]]);
    await field.keys(".258");
    assert.deepEqual([field.input.value, field.says()], [`${whole[1]}.25`, LIMIT[kind]]);
  });
}

test("the field shows commas, the cursor stays in its place, and the invoice keeps the plain number", async () => {
  const field = await numberField("amount");
  await field.keys("1250");
  assert.deepEqual([field.input.value, field.parent.value], ["1,250", "1250"]);
  await field.caret(1); await field.keys("9");
  assert.deepEqual([field.input.value, field.input.selectionStart, field.parent.value], ["19,250", 2, "19250"]);
  await field.caret(3); await field.erase();
  assert.deepEqual([field.input.value, field.parent.value], ["1,250", "1250"], "deleting at a comma takes the number before it");
});

test("a field that is emptied leaves no number behind", async () => {
  const field = await numberField("quantity", "4");
  await field.erase();
  assert.deepEqual([field.input.value, field.parent.value], ["", ""]);
});

test("a pasted amount lands clean, and one with a comma for its decimals is never read as thousands", async () => {
  const field = await numberField("amount");
  await field.paste("RD$ 1,250.5");
  assert.deepEqual([field.input.value, field.parent.value], ["1,250.5", "1250.5"]);
  await teardown();
  const other = await numberField("amount");
  await other.paste("1250,50");
  assert.deepEqual([other.input.value, other.parent.value, other.says()], ["", "", "Usa un punto para los decimales, como en 1,250.50."]);
});

test("leaving an amount writes its cents, and a quantity stays as it was typed", async () => {
  const price = await numberField("amount");
  await price.keys("450"); await price.leave();
  assert.deepEqual([price.input.value, price.parent.value], ["450.00", "450.00"]);
  await teardown();
  const quantity = await numberField("quantity");
  await quantity.keys("1.5"); await quantity.leave();
  assert.deepEqual([quantity.input.value, quantity.parent.value], ["1.5", "1.5"]);
});

test("the message of a refused letter leaves with a field that has its number, and stays on an empty one", async () => {
  const full = await numberField("amount", "450.00");
  await full.keys("x"); assert.equal(full.says(), LETTERS);
  await full.leave(); assert.equal(full.says(), null);
  await teardown();
  const empty = await numberField("amount");
  await empty.keys("x"); await empty.leave();
  assert.equal(empty.says(), LETTERS);
});

test("«Siguiente» has the last word: its message takes the place of the refused letter", async () => {
  const field = await numberField("amount");
  await field.keys("x"); await field.next();
  assert.equal(field.says(), MISSING);
  await field.keys("x"); assert.equal(field.says(), LETTERS);
  await field.next(); assert.equal(field.says(), MISSING);
  await field.keys("5"); assert.equal(field.says(), null);
});

test("a zero is a number, so a draft keeps it", async () => {
  const field = await numberField("amount");
  await field.keys("0"); await field.leave();
  assert.deepEqual([field.input.value, field.parent.value, field.says()], ["0.00", "0.00", null]);
});

test("an older draft shows what it holds, and the server's copy of it takes its place", async () => {
  const field = await numberField("amount", "1250.5");
  assert.equal(field.input.value, "1,250.50");
  await field.give("1300.00"); assert.equal(field.input.value, "1,300.00");
  await teardown();
  const words = await numberField("amount", "12 mil");
  assert.deepEqual([words.input.value, words.says()], ["12 mil", null]);
  await words.leave(); assert.equal(words.says(), LETTERS);
  assert.equal(words.parent.value, "12 mil", "nothing changes what the person never touched");
});

test("a field that waits for a save keeps what the save took", async () => {
  const field = await numberField("quantity", "1.50", "es-419", true);
  assert.equal(field.input.readOnly, true);
  await field.leave();
  assert.deepEqual([field.input.value, field.parent.value], ["1.50", "1.50"]);
  await teardown();
  const price = await numberField("amount", "12 mil", "es-419", true);
  await price.leave();
  assert.equal(price.says(), null);
});

test("Cantidad gives its whole number to the next key when the focus comes, by a tap or by the keyboard", async () => {
  for (const arrive of ["tap", "enter"] as const) {
    const field = await numberField("quantity", "12");
    await field.leave(); await field[arrive](1);
    assert.deepEqual(field.selected(), [0, 2], arrive);
    await field.keys("4");
    assert.deepEqual([field.input.value, field.parent.value], ["4", "4"], arrive);
    await teardown();
  }
});

test("a tap inside Cantidad that already has the focus places the caret", async () => {
  const field = await numberField("quantity", "12");
  await field.leave(); await field.tap(1); await field.tap(1);
  assert.deepEqual(field.selected(), [1, 1]);
  await field.keys("5");
  assert.equal(field.input.value, "152");
  await field.leave(); await field.enter(); await field.tap(2);
  assert.deepEqual(field.selected(), [2, 2], "after the keyboard brought the focus");
});

test("Precio keeps the caret where the tap puts it", async () => {
  const field = await numberField("amount", "12");
  await field.leave(); await field.tap(1);
  assert.deepEqual(field.selected(), [1, 1]);
  await field.keys("9");
  assert.equal(field.input.value, "192.00");
});

test("the label names the field, the phone opens its number keys, and the message belongs to the field", async () => {
  const field = await numberField("amount");
  await field.keys("x");
  assert.equal(document.querySelector('label[for="number"]')?.textContent, "Cantidad");
  assert.equal(field.input.inputMode, "decimal");
  assert.deepEqual(field.input.getAttribute("aria-describedby")!.split(" ").map(id => document.getElementById(id)?.textContent), ["RD$", LETTERS]);
});

test("in English the same rules speak English", async () => {
  const field = await numberField("quantity", "", "en");
  await field.keys("x"); assert.equal(field.says(), "Use digits and one decimal point.");
  await field.keys("12345"); assert.equal(field.says(), "Use 0.01 to 1,000.");
});
