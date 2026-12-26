import assert from "node:assert/strict";
import { afterAll, afterEach, beforeAll, describe, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";

/**
 * Every dossier and side panel closes the same way, and AdaptivePanel is the one place that decides it:
 * a click on the page beside it, Escape and its X close it on a desktop; on a phone, where it covers the
 * page, its X and system back do. Every way out goes through the owner's own close, so edits the owner
 * holds are never dropped silently, and focus goes back to what opened the panel.
 */

const standUp = () => {
  GlobalRegistrator.register({ url: "http://localhost/biz", width: 1280, height: 900 });
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
};
const standUpAgain = async () => { await GlobalRegistrator.unregister(); standUp(); };
beforeAll(standUp);
afterAll(async () => {
  await GlobalRegistrator.unregister();
});

const unmounts: (() => Promise<void>)[] = [];
afterEach(async () => {
  while (unmounts.length) await unmounts.pop()!();
  document.body.innerHTML = "";
  const { resetOverlayStack } = await import("@/components/layout/overlayStack");
  resetOverlayStack();
});

async function mount({ modal, width = 1280, title = "Ferretería La Esquina", centered = false, onNavigate, onStepBack }: {
  modal: boolean; width?: number; title?: string; centered?: boolean; onNavigate?: () => void; onStepBack?: () => void;
}) {
  (window as unknown as { happyDOM: { setViewport: (size: { width: number; height: number }) => void } }).happyDOM.setViewport({ width, height: 900 });
  const { act, useRef, useState } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const i18next = (await import("i18next")).default;
  const { I18nextProvider } = await import("react-i18next");
  const spanish = (await import("@/public/locales/es-419/common.json")).default;
  const AdaptivePanel = (await import("@/components/ui/AdaptivePanel")).default;
  const CenteredDialog = (await import("@/components/ui/CenteredDialog")).default;
  const i18n = i18next.createInstance();
  await i18n.init({ lng: "es-419", resources: { "es-419": { translation: spanish } }, interpolation: { escapeValue: false } });

  /** An owner the way the dossiers are written: the panel's close asks first while the owner holds an edit. */
  function Owner() {
    const [open, setOpen] = useState(false);
    const [draft, setDraft] = useState("");
    const [asking, setAsking] = useState(false);
    const opener = useRef<HTMLButtonElement>(null);
    const close = () => (draft ? setAsking(true) : setOpen(false));
    return (
      <main>
        <button ref={opener} type="button" data-testid="opener" onClick={() => setOpen(true)}>Ferretería La Esquina</button>
        <div data-testid="page-blank"><p data-testid="page-text">Bandeja</p></div>
        <button type="button" data-testid="page-control">Filtrar</button>
        {asking ? <p data-testid="asking">¿Descartar los cambios?<button type="button" data-testid="keep" onClick={() => setAsking(false)}>Seguir editando</button></p> : null}
        {open && centered ? <CenteredDialog title={title} closeLabel="Cerrar" onClose={close}><p>Confirmation</p></CenteredDialog> : open ? (
          <AdaptivePanel modal={modal} width="record" title={title} summary={title} headerBack={onStepBack && { label: "Volver", onBack: onStepBack }} headerActions={onNavigate ? <button type="button" data-testid="next-record" onClick={onNavigate}>Next</button> : undefined} closeLabel="Cerrar" onClose={close} returnFocusRef={opener} snaps={["full"]} initialSnap="full">
            <label>Nombre <input data-testid="draft" value={draft} onChange={(event) => setDraft(event.target.value)} /></label>
            <p data-testid="panel-text">RNC 101-00000-1</p>
          </AdaptivePanel>
        ) : null}
      </main>
    );
  }

  const host = document.createElement("div");
  document.body.appendChild(host);
  const root = createRoot(host);
  await act(async () => {
    root.render(<I18nextProvider i18n={i18n}><Owner /></I18nextProvider>);
  });
  unmounts.push(() => act(async () => root.unmount()));

  const panel = () => document.querySelector<HTMLElement>('[data-testid="side-drawer"], [role="dialog"]');
  const get = (testId: string) => document.querySelector<HTMLElement>(`[data-testid="${testId}"]`)!;
  /** A real press: pointerdown where it starts, then the click the browser sends where it ends. */
  const press = async (down: Element, up: Element = down) => {
    await act(async () => {
      down.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true, cancelable: true, button: 0 }));
      up.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true, button: 0 }));
    });
  };
  const key = async (target: Element, claim = false) => {
    const event = new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true });
    if (claim) target.addEventListener("keydown", (pressed) => pressed.preventDefault(), { once: true });
    await act(async () => { target.dispatchEvent(event); });
  };
  const open = async () => {
    const opener = get("opener");
    opener.focus();
    await act(async () => opener.click());
    assert.ok(panel(), "the panel is open");
  };
  const type = async (value: string) => {
    const input = document.querySelector<HTMLInputElement>('[data-testid="draft"]')!;
    await act(async () => {
      input.focus();
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, value);
      input.dispatchEvent(new Event("input", { bubbles: true }));
    });
  };
  const closeButton = () => [...panel()!.querySelectorAll<HTMLButtonElement>('button[aria-label="Cerrar"]')].at(-1)!;
  return { act, panel, get, press, key, open, type, closeButton };
}

describe("a dossier beside its list on a desktop", () => {
  test("a click on the page beside it closes it, and focus goes back to the row that opened it", async () => {
    const page = await mount({ modal: false });
    await page.open();
    await page.press(page.get("page-text"));
    assert.ok(page.panel() === null, "the dossier closed");
    assert.ok(document.activeElement === page.get("opener"), "focus is back on the row");
  });

  test("a click on a control beside it leaves it open: the control does its own job", async () => {
    const page = await mount({ modal: false });
    await page.open();
    await page.press(page.get("page-control"));
    assert.ok(page.panel(), "the dossier stays open");
    await page.press(page.get("opener"));
    assert.ok(page.panel(), "a row beside it swaps the record instead of closing it");
  });

  test("a press that starts inside and ends beside it, such as selecting text, does not close it", async () => {
    const page = await mount({ modal: false });
    await page.open();
    await page.press(page.get("panel-text"), page.get("page-text"));
    assert.ok(page.panel(), "the dossier stays open");
  });

  test("Escape closes it from inside or from the page beside it, and focus goes back to the row", async () => {
    const page = await mount({ modal: false });
    await page.open();
    await page.key(page.get("panel-text"));
    assert.ok(page.panel() === null, "Escape inside closes it");
    assert.ok(document.activeElement === page.get("opener"));
    await page.open();
    await page.key(page.get("page-control"));
    assert.ok(page.panel() === null, "Escape beside it closes it too");
  });

  test("an Escape something nearer claims stays with it, and the dossier stays open", async () => {
    const page = await mount({ modal: false });
    await page.open();
    await page.key(page.get("draft"), true);
    assert.ok(page.panel(), "an editor that took Escape keeps the dossier open");
    await page.key(page.get("page-control"), true);
    assert.ok(page.panel(), "so does a page control that took it");
  });

  test("a layer open above it answers Escape and the click beside it first", async () => {
    const page = await mount({ modal: false });
    await page.open();
    const { registerOverlayLayer, unregisterOverlayLayer } = await import("@/components/layout/overlayStack");
    let escapes = 0;
    registerOverlayLayer({ id: "confirm-above", containerRef: { current: null }, trapFocus: false, onEscape: () => { escapes += 1; } });
    await page.press(page.get("page-text"));
    assert.ok(page.panel(), "a click beside it while a layer is up leaves the dossier");
    await page.key(page.get("page-text"));
    assert.equal(escapes, 1, "the layer took Escape");
    assert.ok(page.panel(), "and the dossier stays open");
    unregisterOverlayLayer("confirm-above");
  });

  test("its X closes it, and focus goes back to the row", async () => {
    const page = await mount({ modal: false });
    await page.open();
    await page.act(async () => page.closeButton().click());
    assert.ok(page.panel() === null);
    assert.ok(document.activeElement === page.get("opener"));
  });

  test("with an unsaved edit, every way out asks the owner, and the dossier and the edit stay", async () => {
    const page = await mount({ modal: false });
    await page.open();
    await page.type("Otro nombre");
    await page.press(page.get("page-text"));
    assert.ok(page.get("asking"), "a click beside it asks");
    assert.ok(page.panel(), "and keeps the dossier");
    await page.key(page.get("panel-text"));
    assert.ok(page.panel(), "Escape asks too");
    await page.act(async () => page.closeButton().click());
    assert.ok(page.panel(), "so does the X");
    assert.equal(document.querySelector<HTMLInputElement>('[data-testid="draft"]')?.value, "Otro nombre", "the typed value stays");
  });
});

describe("two trays open beside the page", () => {
  /** An invoice dossier, then the currency breakdown opened from the page beside it: the breakdown is drawn, the dossier waits beneath. */
  async function mountTwo() {
    (window as unknown as { happyDOM: { setViewport: (size: { width: number; height: number }) => void } }).happyDOM.setViewport({ width: 1280, height: 900 });
    const { act, useState } = await import("react");
    const { createRoot } = await import("react-dom/client");
    const i18next = (await import("i18next")).default;
    const { I18nextProvider } = await import("react-i18next");
    const spanish = (await import("@/public/locales/es-419/common.json")).default;
    const AdaptivePanel = (await import("@/components/ui/AdaptivePanel")).default;
    const i18n = i18next.createInstance();
    await i18n.init({ lng: "es-419", resources: { "es-419": { translation: spanish } }, interpolation: { escapeValue: false } });
    function Page() {
      const [invoice, setInvoice] = useState(false);
      const [breakdown, setBreakdown] = useState(false);
      return (
        <main>
          <button type="button" data-testid="open-invoice" onClick={() => setInvoice(true)}>M-002</button>
          <button type="button" data-testid="open-breakdown" onClick={() => setBreakdown(true)}>Ver 3 monedas</button>
          <p data-testid="page-text">Facturación</p>
          {invoice ? <AdaptivePanel modal={false} width="record" title="Colmado Aurora" closeLabel="Cerrar" onClose={() => setInvoice(false)}><p>M-002</p></AdaptivePanel> : null}
          {breakdown ? <AdaptivePanel modal={false} width="md" title="Por moneda" closeLabel="Cerrar" onClose={() => setBreakdown(false)}><p>DOP, USD, EUR</p></AdaptivePanel> : null}
        </main>
      );
    }
    const host = document.createElement("div");
    document.body.appendChild(host);
    const root = createRoot(host);
    await act(async () => { root.render(<I18nextProvider i18n={i18n}><Page /></I18nextProvider>); });
    unmounts.push(() => act(async () => root.unmount()));
    const get = (testId: string) => document.querySelector<HTMLElement>(`[data-testid="${testId}"]`)!;
    const trays = () => [...document.querySelectorAll<HTMLElement>('[data-testid="side-drawer"]')].map((tray) => ({ title: tray.querySelector("h2")?.textContent, drawn: !tray.hidden }));
    const openBoth = async () => {
      await act(async () => get("open-invoice").click());
      await act(async () => get("open-breakdown").click());
      assert.deepEqual(trays(), [{ title: "Colmado Aurora", drawn: false }, { title: "Por moneda", drawn: true }], "the breakdown is drawn over the waiting dossier");
    };
    return { act, get, trays, openBoth };
  }

  test("Escape closes only the drawn tray, and the one beneath comes back", async () => {
    const page = await mountTwo();
    await page.openBoth();
    await page.act(async () => { page.get("page-text").dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true })); });
    assert.deepEqual(page.trays(), [{ title: "Colmado Aurora", drawn: true }], "the breakdown closed and the dossier is back");
  });

  test("a click on the page closes only the drawn tray", async () => {
    const page = await mountTwo();
    await page.openBoth();
    await page.act(async () => {
      page.get("page-text").dispatchEvent(new PointerEvent("pointerdown", { bubbles: true, cancelable: true, button: 0 }));
      page.get("page-text").dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true, button: 0 }));
    });
    assert.deepEqual(page.trays(), [{ title: "Colmado Aurora", drawn: true }], "the breakdown closed and the dossier is back");
  });
});

describe("a modal side panel on a desktop", () => {
  test("a click beside it and Escape close it, focus goes back to its opener, and an unsaved edit asks", async () => {
    const page = await mount({ modal: true });
    await page.open();
    const beside = page.panel()!.previousElementSibling!;
    await page.press(beside);
    assert.ok(page.panel() === null, "a click beside it closes it");
    assert.ok(document.activeElement === page.get("opener"));
    await page.open();
    await page.key(page.get("panel-text"));
    assert.ok(page.panel() === null, "Escape closes it");
    assert.ok(document.activeElement === page.get("opener"));
    await page.open();
    await page.type("Otro nombre");
    await page.press(page.panel()!.previousElementSibling!);
    assert.ok(page.get("asking"), "with an edit, a click beside it asks");
    assert.ok(page.panel(), "and keeps the panel");
  });
});

describe("a dossier on a phone", () => {
  test("it covers the page: a press on the page does not close it, its X and system back do", async () => {
    const page = await mount({ modal: false, width: 390 });
    await page.open();
    assert.equal(page.panel()?.getAttribute("role"), "dialog", "a phone shows the full sheet");
    await page.press(page.get("page-text"));
    assert.ok(page.panel(), "there is no outside to click");
    await page.act(async () => page.closeButton().click());
    assert.ok(page.panel() === null, "the X closes it");
    await page.open();
    await page.act(async () => { window.dispatchEvent(new PopStateEvent("popstate")); });
    assert.ok(page.panel() === null, "system back closes it");
  });

  test("a back the X asked for is spent before the sheet opens again, on a page stood up a second time", async () => {
    for (const visit of ["first", "second"]) {
      const page = await mount({ modal: false, width: 390 });
      await page.open();
      const spent = new Promise((resolve) => window.addEventListener("popstate", resolve, { once: true }));
      await page.act(async () => page.closeButton().click());
      await page.act(async () => { await spent; });
      await page.open();
      await page.act(async () => { window.dispatchEvent(new PopStateEvent("popstate")); });
      assert.ok(page.panel() === null, `${visit} page: system back closes the sheet opened after the X`);
      if (visit === "first") { while (unmounts.length) await unmounts.pop()!(); await standUpAgain(); }
    }
  });

  for (const way of ["the X", "system back"]) test(`with an unsaved edit, ${way} asks the owner every time`, async () => {
    const page = await mount({ modal: false, width: 390 });
    await page.open();
    await page.type("Otro nombre");
    for (let press = 1; press <= 3; press++) {
      if (way === "the X") await page.act(async () => page.closeButton().click());
      else await page.act(async () => { window.history.back(); await new Promise((resolve) => setTimeout(resolve, 20)); });
      assert.ok(page.get("asking"), `${press}: it asks`);
      assert.ok(page.panel(), `${press}: and keeps the sheet`);
      await page.act(async () => page.get("keep").click());
    }
  });
});

const LONG_NAME = "a".repeat(64);

for (const [shell, width, centered] of [["AdaptivePanel", 1280, false], ["BottomSheet", 320, false], ["CenteredDialog", 1280, true]] as const) {
  test(`${shell} wraps a 64-character name and keeps close and navigation reachable`, async () => {
    let navigated = 0;
    const view = await mount({ modal: !centered, width, title: LONG_NAME, centered, onNavigate: width === 1280 && !centered ? () => { navigated++; } : undefined });
    await view.open();
    const title = view.panel()?.querySelector("h2");
    assert.equal(title?.textContent, LONG_NAME);
    assert.equal(title?.classList.contains("[overflow-wrap:anywhere]"), true);
    if (width === 1280 && !centered) {
      await view.press(view.get("next-record"));
      assert.equal(navigated, 1);
    }
    assert.equal(view.closeButton()?.disabled, false);
    await view.press(view.closeButton());
    assert.equal(view.panel() === null, true);
  });
}

describe("a panel with steps", () => {
  for (const [width, names] of [[390, ["Volver", "Cerrar"]], [1280, ["Cerrar"]]] as const) {
    test(`at ${width} px its header holds ${names.join(" and ")}, and going one step back never closes it`, async () => {
      let steps = 0;
      const page = await mount({ modal: true, width, onStepBack: () => { steps += 1; } });
      await page.open();
      const header = () => page.panel()!.querySelector("h2")!.parentElement!.parentElement!;
      assert.deepEqual([...header().querySelectorAll("button")].map(node => node.getAttribute("aria-label")), names);
      const back = header().querySelector<HTMLButtonElement>('button[aria-label="Volver"]');
      if (back) await page.act(async () => back.click());
      assert.deepEqual([steps, page.panel() !== null], [back ? 1 : 0, true]);
    });
  }
});
