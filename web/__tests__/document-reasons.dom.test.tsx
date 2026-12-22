import assert from "node:assert/strict";
import { describe, test } from "bun:test";
import type { ListoGap } from "@/lib/business-dossier";
import { kindAsked, registerReceiptReviewPage, setup, type Dossier } from "./fixtures/receipt-review-page";

registerReceiptReviewPage();

const PARTY = { name: "Panadería El Trigal, SRL", tax_id: "130000018" };
const wrongBusiness = { made_out_to_other: { field: null, words: "", party: PARTY } };
const wrongType = { looks_like_sale: { field: "document_type", words: "" } };

/** The server's answer for an open record whose reasons are these, until its type changes. */
function says(reasons: NonNullable<Dossier["reasons"]>, more: (dossier: Dossier) => void = () => undefined) {
  return (dossier: Dossier) => {
    const gaps = dossier.document_type === "venta" ? [] : Object.keys(reasons) as ListoGap[];
    Object.assign(dossier, {
      listo_gaps: gaps, confirmable: gaps, reasons: gaps.length ? reasons : {},
      bandeja_group: gaps.length ? { group: "attention", reason: gaps[0], label: "needs_attention" } : { group: "listo", reason: null, label: "ready" },
    });
    more(dossier);
  };
}

async function open(change: (dossier: Dossier) => void) {
  const page = await setup("fiscalDeclared", change);
  const reason = () => page.host.querySelector<HTMLButtonElement>('[data-testid="dossier-reason"]');
  return {
    ...page,
    reason,
    tap: () => page.act(async () => { reason()!.focus(); reason()!.click(); }),
    list: () => page.host.querySelector<HTMLElement>('[data-testid="dossier-problem-list"]'),
    rows: () => [...page.host.querySelectorAll<HTMLButtonElement>('[data-testid="dossier-problem-list"] [role="option"]')],
    menu: () => page.host.querySelector<HTMLButtonElement>('[data-testid="receipt-more"] button[aria-haspopup="menu"]'),
    escape: () => page.act(async () => { (document.activeElement ?? document.body).dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true })); }),
  };
}
const focused = (testId: string) => document.activeElement?.getAttribute("data-testid") === testId;

describe("a document that names another Business", () => {
  test("the header's reason opens the list, which says whose it is; Escape gives the focus back", async () => {
    const page = await open(says(wrongBusiness));
    try {
      assert.equal(page.reason()?.textContent, "No está a nombre de este negocio");
      assert.deepEqual([page.reason()?.getAttribute("aria-haspopup"), page.reason()?.getAttribute("aria-expanded")], ["listbox", "false"]);
      await page.tap();
      assert.equal(page.reason()?.getAttribute("aria-expanded"), "true");
      assert.deepEqual(page.rows().map((row) => row.textContent), ["No está a nombre de este negocioEstá a nombre de Panadería El Trigal, SRL\n1-30-00001-8"]);
      assert.ok(!page.list()?.textContent?.includes("Aceptar de todos modos"), "reading why offers no accept");
      await page.act(async () => page.rows()[0].click());
      assert.ok(page.list() !== null, "no row fixes it, so the list stays");
      await page.escape();
      assert.ok(page.list() === null);
      assert.ok(focused("dossier-reason"));
      assert.ok(!page.host.querySelector("[data-flash]") && page.menu()?.getAttribute("aria-expanded") === "false", "nothing else opened");
    } finally { await page.close(); }
  });

  test("beside another reason both are in the list, each with its own second line", async () => {
    const page = await open(says({ ...wrongBusiness, invalid_ncf: { field: "ncf", words: "" } }));
    try {
      assert.ok(page.reason() === null);
      await page.act(async () => page.host.querySelector<HTMLButtonElement>('[data-testid="dossier-problems"]')!.click());
      assert.deepEqual(page.rows().map((row) => row.textContent), [
        "No está a nombre de este negocioEstá a nombre de Panadería El Trigal, SRL\n1-30-00001-8",
        "Revisa el NCFComprobante · NCF",
      ]);
      await page.act(async () => page.rows()[1].click());
      assert.ok(page.list() === null);
      assert.ok(page.row("fiscal_number").getAttribute("data-flash"));
    } finally { await page.close(); }
  });
});

describe("a document of the other type", () => {
  test("the header's reason opens Más on Venta, and the change settles it", async () => {
    const page = await open(says(wrongType));
    try {
      assert.equal(page.reason()?.textContent, "Parece una venta");
      assert.equal(page.reason()?.getAttribute("aria-haspopup"), null);
      await page.tap();
      assert.equal(page.menu()?.getAttribute("aria-expanded"), "true");
      assert.ok(focused("receipt-mark-sale"));
      await page.escape();
      assert.equal(page.menu()?.getAttribute("aria-expanded"), "false");
      assert.ok(document.activeElement === page.menu(), "Escape leaves the focus on Más");

      await page.act(async () => page.menu()!.click());
      assert.ok(focused("receipt-mark-personal"), "Más opened by hand starts on its first row");
      await page.escape();

      await page.tap();
      await page.act(async () => page.host.querySelector<HTMLButtonElement>('[data-testid="receipt-mark-sale"]')!.click());
      const dialog = document.querySelector('[role="alertdialog"]');
      if (dialog) await page.act(async () => [...dialog.querySelectorAll("button")].find((item) => item.textContent === "Guardar")!.click());
      await page.wait(() => page.reason() === null);
    } finally { await page.close(); }
  });

  test("a form that draws the Tipo row washes it instead", async () => {
    const page = await open(says(wrongType, kindAsked));
    try {
      await page.tap();
      const row = page.host.querySelector('[data-testid="receipt-document-type"]');
      assert.ok(row?.getAttribute("data-flash"));
      assert.ok(row?.contains(document.activeElement));
      assert.equal(page.menu()?.getAttribute("aria-expanded"), "false");
    } finally { await page.close(); }
  });

  test("a person who cannot change the type reads why in the list", async () => {
    const page = await open(says(wrongType, (dossier) => { dossier.document_type_editable = false; }));
    try {
      await page.tap();
      assert.deepEqual(page.rows().map((row) => row.textContent), ["Parece una ventaLo emitió este negocio"]);
      assert.equal(page.menu()?.getAttribute("aria-expanded"), "false");
    } finally { await page.close(); }
  });
});

describe("Más opened on a row that cannot be used yet", () => {
  /** Más with three rows; the last one waits, as Venta does while the record loads. */
  async function menu(waits: { first?: boolean; second?: boolean; last?: boolean } = { last: true }) {
    const { act, createRef } = await import("react");
    const { createRoot } = await import("react-dom/client");
    const { I18nextProvider } = await import("react-i18next");
    const i18next = (await import("i18next")).default;
    const { MenuItem, ReceiptMoreMenu } = await import("@/components/business-app/ReceiptReviewFooter");
    const { StickyNote } = await import("lucide-react");
    const i18n = i18next.createInstance();
    await i18n.init({ lng: "es-419", resources: {} });
    const more = createRef<{ open: (row: string) => void }>();
    const host = document.body.appendChild(document.createElement("div"));
    const root = createRoot(host);
    const show = (disabled: typeof waits) => act(async () => root.render(<I18nextProvider i18n={i18n}>
      <button data-testid="from">From</button>
      <ReceiptMoreMenu ref={more} groups={["first", "second", "last"].map((row) => <MenuItem key={row} testId={row} icon={StickyNote} label={row} disabled={disabled[row as keyof typeof waits]} onSelect={() => undefined} />)} />
    </I18nextProvider>));
    const press = (key: string) => act(async () => { document.activeElement!.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true })); });
    await show(waits);
    await act(async () => { host.querySelector<HTMLElement>('[data-testid="from"]')!.focus(); more.current!.open("last"); });
    return { show, press, trigger: () => host.querySelector<HTMLButtonElement>('[data-testid="receipt-more"] button')!, act, close: async () => { await act(async () => root.unmount()); host.remove(); } };
  }

  test("the focus goes to it when it can be used, once", async () => {
    const page = await menu();
    try {
      assert.ok(focused("first"));
      await page.show({ last: true });
      assert.ok(focused("first"), "a render that changes nothing keeps it waiting");
      await page.show({});
      assert.ok(focused("last"));
      await page.press("Home");
      await page.show({});
      assert.ok(focused("first"), "it was asked for once");
    } finally { await page.close(); }
  });

  test("a person who moves first keeps the focus", async () => {
    const page = await menu();
    try {
      await page.press("ArrowDown");
      assert.ok(focused("second"));
      await page.show({});
      assert.ok(focused("second"));
    } finally { await page.close(); }
  });

  test("a person who moves and comes back keeps the focus too", async () => {
    const page = await menu();
    try {
      await page.press("ArrowDown");
      await page.press("ArrowUp");
      assert.ok(focused("first"));
      await page.show({});
      assert.ok(focused("first"));
    } finally { await page.close(); }
  });

  test("closing Más forgets it", async () => {
    const page = await menu();
    try {
      await page.press("Escape");
      await page.show({});
      assert.ok(document.activeElement === page.trigger());
      await page.act(async () => page.trigger().click());
      assert.ok(focused("first"));
    } finally { await page.close(); }
  });

  test("with no row to use yet, the focus stays on what opened Más", async () => {
    const page = await menu({ first: true, second: true, last: true });
    try {
      assert.equal(page.trigger().getAttribute("aria-expanded"), "true");
      assert.ok(focused("from"));
      await page.show({ last: true });
      assert.ok(focused("from"));
      await page.show({});
      assert.ok(focused("last"));
    } finally { await page.close(); }
  });
});
