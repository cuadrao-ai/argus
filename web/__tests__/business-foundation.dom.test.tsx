import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { afterAll, beforeAll, describe, jest, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import { useState } from "react";
import { CANVAS, CONFIRM_ACTION, LOADING_TRACK, MUTED_TEXT, contrastRatio } from "@/components/business-app/foundation/presentation";

beforeAll(() => {
  GlobalRegistrator.register({ url: "http://localhost/biz" });
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
});
afterAll(async () => {
  await GlobalRegistrator.unregister();
});

async function render(node: import("react").ReactNode) {
  const { act } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const i18next = (await import("i18next")).default;
  const { I18nextProvider } = await import("react-i18next");
  const spanish = (await import("@/public/locales/es-419/common.json")).default;
  const i18n = i18next.createInstance();
  await i18n.init({ lng: "es-419", resources: { "es-419": { translation: spanish } }, interpolation: { escapeValue: false } });
  const host = document.createElement("div");
  document.body.appendChild(host);
  const root = createRoot(host);
  const update = (next: import("react").ReactNode) => act(async () => {
    root.render(<I18nextProvider i18n={i18n}>{next}</I18nextProvider>);
  });
  await update(node);
  return {
    host,
    act,
    update,
    close: () => act(async () => { root.unmount(); host.remove(); }),
  };
}

describe("foundation colors", () => {
  test("muted text, the confirm action and the loading track clear their contrast floors", () => {
    assert.ok(contrastRatio(LOADING_TRACK, "#ffffff") >= 3);
    assert.ok(contrastRatio(LOADING_TRACK, CANVAS) >= 3);
    assert.ok(contrastRatio("#ffffff", CONFIRM_ACTION) >= 4.5);
    assert.ok(contrastRatio(MUTED_TEXT, "#ffffff") >= 4.5);
    assert.ok(contrastRatio(MUTED_TEXT, CANVAS) >= 4.5);
    const css = readFileSync(new URL("../app/globals.css", import.meta.url), "utf8");
    assert.match(css, /--cuadrao-cream:\s*#F7F5EE/);
    assert.match(css, /border-color:\s*#7d8a84/);
  });
});

describe("toasts", () => {
  test("warning does not compile; every kind leaves in four seconds, or eight with an action", async () => {
    const { toastDuration } = await import("@/components/business-app/foundation/toasts");
    const action = { label: "Deshacer", run() {} };
    for (const kind of ["info", "success", "error"] as const) {
      assert.ok(toastDuration({ kind, text: "x" }) === 4000, kind);
      assert.ok(toastDuration({ kind, text: "x", action }) === 8000, kind);
    }
    // @ts-expect-error a condition of the whole app docks in its banner
    const warning = () => toastDuration({ kind: "warning", text: "x" });
    assert.ok(typeof warning === "function", "the compiler rejects warning, not error");
  });

  test("the fourth card pushes the oldest and its action out", async () => {
    const { clearToasts, runToastAction, showToast } = await import("@/components/business-app/foundation/toasts");
    const { ToastViewport } = await import("@/components/business-app/foundation/ToastViewport");
    const page = await render(<ToastViewport />);
    let ran = 0;
    try {
      await page.act(async () => {
        const first = showToast({ kind: "info", text: "Primero", scope: "test", action: { label: "Deshacer", run: () => { ran++; } } });
        showToast({ kind: "success", text: "Primero" });
        showToast({ kind: "error", text: "Tercero" });
        showToast({ kind: "info", text: "Cuarto" });
        runToastAction(first);
      });
      const names = [...page.host.querySelectorAll('[data-testid="toast"] [data-toast-message]')].map(node => node.textContent).join("|");
      assert.ok(names === "Cuarto|Tercero|Primero", names);
      const old = page.host.querySelector('[data-toast-exit="overflow"]');
      const oldText = old?.querySelector("[data-toast-message]")?.textContent;
      const oldAction = old?.textContent?.includes("Deshacer");
      assert.ok(oldText === "Primero" && oldAction === false && ran === 0, "overflow keeps motion, not the action");
    } finally { await page.act(async () => clearToasts()); await page.close(); }
  });

  test("matching actions stay independent and only matching actionless clocks restart", async () => {
    const { clearToasts, runToastAction, showToast, toastTimeLeft } = await import("@/components/business-app/foundation/toasts");
    const { ToastViewport } = await import("@/components/business-app/foundation/ToastViewport");
    const page = await render(<ToastViewport />);
    const ran: string[] = [];
    const now = Date.now;
    let at = 1000;
    Date.now = () => at;
    try {
      await page.act(async () => {
        const first = showToast({ kind: "success", text: "Quitamos esa sugerencia.", scope: "test", action: { label: "Deshacer", run: () => { ran.push("first"); } } });
        const second = showToast({ kind: "success", text: "Quitamos esa sugerencia.", scope: "test", action: { label: "Deshacer", run: () => { ran.push("second"); } } });
        const result = showToast({ kind: "success", text: "Quitamos esa sugerencia." });
        assert.ok(new Set([first, second, result]).size === 3, "identical words do not identify a write");
        at += 3900;
        const repeat = showToast({ kind: "success", text: "Quitamos esa sugerencia." });
        assert.ok(repeat === result && toastTimeLeft(result) === 4000, "a repeated result gets a fresh clock");
        assert.ok(toastTimeLeft(first) === 4100 && toastTimeLeft(second) === 4100, "other clocks stay untouched");
        runToastAction(second);
        runToastAction(first);
        assert.ok(ran.join() === "second,first", ran.join());
      });
    } finally { Date.now = now; await page.act(async () => clearToasts()); await page.close(); }
  });

  test("repeating an actionless result at 3.9 seconds restarts its clock", async () => {
    const { clearToasts, showToast, toastTimeLeft } = await import("@/components/business-app/foundation/toasts");
    const { ToastViewport } = await import("@/components/business-app/foundation/ToastViewport");
    const page = await render(<ToastViewport />);
    const now = Date.now;
    let at = 1000;
    Date.now = () => at;
    try {
      await page.act(async () => {
        const first = showToast({ kind: "info", text: "Copiado." });
        at += 3900;
        const second = showToast({ kind: "info", text: "Copiado." });
        assert.ok(second === first && toastTimeLeft(first) === 4000, String(toastTimeLeft(first)));
      });
    } finally { Date.now = now; await page.act(async () => clearToasts()); await page.close(); }
  });

  test("an explicit replacement moves to the front with its same id, resets the clock and ring, and updates the action", async () => {
    const { clearToasts, dismissToast, runToastAction, showToast, toastTimeLeft } = await import("@/components/business-app/foundation/toasts");
    const { ToastViewport } = await import("@/components/business-app/foundation/ToastViewport");
    const now = Date.now;
    let at = 1000;
    Date.now = () => at;
    const page = await render(<ToastViewport />);
    let first = 0;
    const ran: string[] = [];
    try {
      await page.act(async () => {
        first = showToast({ kind: "success", text: "Igualada.", scope: "test", action: { label: "Deshacer", run: () => { ran.push("old"); } } });
        showToast({ kind: "info", text: "Copiado." });
      });
      at += 2500;
      assert.ok(toastTimeLeft(first) === 5500, "the original clock has elapsed");
      let replacement = 0;
      await page.act(async () => {
        replacement = showToast({ kind: "success", text: "2 igualadas", scope: "test", action: { label: "Deshacer", run: () => { ran.push("new"); } }, replaces: first });
      });
      const order = [...page.host.querySelectorAll('[data-testid="toast"] [data-toast-message]')].map(node => node.textContent).join("|");
      const ring = page.host.querySelector<SVGCircleElement>(`[data-toast-ring="${first}"]`)?.style.strokeDashoffset;
      assert.ok(replacement === first && order === "2 igualadas|Copiado.", order);
      assert.ok(toastTimeLeft(first) === 8000 && ring === "0", "the replaced card restarts its clock and ring");
      await page.act(async () => runToastAction(first));
      assert.ok(ran.join() === "new", ran.join());
      await page.act(async () => {
        dismissToast(first);
        const fresh = showToast({ kind: "success", text: "Otra.", replaces: first });
        assert.ok(fresh !== first, "an old id cannot resurrect a retired card");
      });
    } finally {
      await page.act(async () => clearToasts());
      Date.now = now;
      await page.close();
    }
  });

  test("phone toasts leave 16px above the tab bar and safe area", async () => {
    const { clearToasts, showToast } = await import("@/components/business-app/foundation/toasts");
    const { ToastViewport } = await import("@/components/business-app/foundation/ToastViewport");
    const media = window.matchMedia;
    window.matchMedia = query => Object.defineProperty(media.call(window, query), "matches", { value: true });
    const page = await render(<ToastViewport />);
    try {
      await page.act(async () => { showToast({ kind: "info", text: "Copiado." }); });
      const view = page.host.querySelector<HTMLElement>('[data-testid="toast-viewport"]')!;
      const bottom = view.style.getPropertyValue("--toast-phone-bottom");
      assert.ok(view.classList.contains("bottom-[var(--toast-phone-bottom)]") && bottom === "calc(64px + env(safe-area-inset-bottom) + 16px)", bottom);
    } finally { await page.act(async () => clearToasts()); await page.close(); window.matchMedia = media; }
  });

  test("on a phone the sheet that covers the page holds the deck, 16px above its buttons", async () => {
    const { clearToasts, showToast } = await import("@/components/business-app/foundation/toasts");
    const { ToastViewport } = await import("@/components/business-app/foundation/ToastViewport");
    const workspace = document.createElement("section"), sheet = document.createElement("section");
    sheet.innerHTML = '<div><div data-footer-slot="">Editar</div></div>';
    Object.defineProperty(sheet.firstElementChild!, "offsetHeight", { value: 73 });
    document.body.append(workspace, sheet);
    const media = window.matchMedia, originalWidth = window.innerWidth;
    window.matchMedia = query => Object.defineProperty(media.call(window, query), "matches", { value: true });
    (window as unknown as { happyDOM: { setInnerWidth: (value: number) => void } }).happyDOM.setInnerWidth(390);
    Object.defineProperty(sheet, "offsetWidth", { value: 390 });
    const page = await render(<ToastViewport drawer={sheet} workspace={workspace} />);
    try {
      await page.act(async () => { showToast({ kind: "success", text: "Cliente restaurado." }); });
      const view = sheet.querySelector<HTMLElement>('[data-testid="toast-viewport"]');
      assert.ok(view !== null && workspace.querySelector('[data-testid="toast"]') === null, "the deck is in the sheet, not under it");
      const at = [view.classList.contains("absolute"), view.style.bottom].join("/");
      assert.ok(at === "true/89px", at);
      await page.update(<ToastViewport drawer={null} workspace={workspace} />);
      const back = workspace.querySelector<HTMLElement>('[data-testid="toast-viewport"]')?.style.getPropertyValue("--toast-phone-bottom");
      assert.ok(back === "calc(64px + env(safe-area-inset-bottom) + 16px)", String(back));
    } finally {
      await page.act(async () => clearToasts());
      await page.close();
      window.matchMedia = media;
      (window as unknown as { happyDOM: { setInnerWidth: (value: number) => void } }).happyDOM.setInnerWidth(originalWidth);
      workspace.remove(); sheet.remove();
    }
  });

  test("desktop centers a 360px deck above the real drawer footer when its side strip won't fit", async () => {
    const { clearToasts, showToast } = await import("@/components/business-app/foundation/toasts");
    const { ToastViewport } = await import("@/components/business-app/foundation/ToastViewport");
    const drawer = document.createElement("section");
    drawer.innerHTML = '<div><div data-footer-slot="">Aceptar</div></div>';
    const footer = drawer.firstElementChild!;
    Object.defineProperty(footer, "offsetHeight", { value: 71 });
    let width = 640;
    Object.defineProperty(drawer, "offsetWidth", { get: () => width });
    const originalWidth = window.innerWidth;
    const resize = (width: number) => (window as unknown as { happyDOM: { setInnerWidth: (value: number) => void } }).happyDOM.setInnerWidth(width);
    resize(1448);
    const page = await render(<ToastViewport drawer={drawer} />);
    try {
      await page.act(async () => { showToast({ kind: "info", text: "Copiado." }); });
      const view = page.host.querySelector<HTMLElement>('[data-testid="toast-viewport"]')!;
      const beside = view.style.right;
      assert.ok(beside === "640px", view.style.cssText);
      width = 1040;
      await page.act(async () => window.dispatchEvent(new Event("resize")));
      const atThreshold = view.style.right;
      assert.ok(atThreshold === "1040px", "a 408px side strip fits");
      resize(1440);
      await page.act(async () => window.dispatchEvent(new Event("resize")));
      const geometry = [view.style.left, view.style.right, view.style.bottom].join("/");
      assert.ok(geometry === "400px/0px/87px", geometry);
      resize(1024);
      width = 819;
      await page.act(async () => window.dispatchEvent(new Event("resize")));
      const fallback = [view.style.left, view.style.right, view.style.bottom, page.host.querySelector<HTMLElement>("[data-toast-deck]")?.style.width].join("/");
      assert.ok(fallback === "205px/0px/87px/360px", fallback);
    } finally { await page.act(async () => clearToasts()); await page.close(); resize(originalWidth); }
  });

  test("a wide drawer-side toast uses the list but never the sidebar", async () => {
    const { clearToasts, showToast } = await import("@/components/business-app/foundation/toasts");
    const { ToastViewport } = await import("@/components/business-app/foundation/ToastViewport");
    const drawer = document.createElement("section");
    Object.defineProperty(drawer, "offsetWidth", { value: 640 });
    const sidebar = document.createElement("aside");
    sidebar.innerHTML = '<nav data-testid="business-sidebar-nav"></nav>';
    let rail = 240;
    sidebar.getBoundingClientRect = () => new DOMRect(0, 0, rail, 800);
    document.body.append(sidebar);
    const originalWidth = window.innerWidth;
    const resize = (width: number) => (window as unknown as { happyDOM: { setInnerWidth: (value: number) => void } }).happyDOM.setInnerWidth(width);
    resize(1440);
    const page = await render(<ToastViewport drawer={drawer} />);
    try {
      await page.act(async () => { showToast({ kind: "info", text: "Copiado." }); });
      const geometry = () => {
        const style = page.host.querySelector<HTMLElement>('[data-testid="toast-viewport"]')!.style;
        return [style.left, style.right].join("/");
      };
      assert.ok(geometry() === "240px/640px", geometry());
      rail = 64;
      await page.act(async () => window.dispatchEvent(new Event("resize")));
      assert.ok(geometry() === "64px/640px", geometry());
      resize(1024);
      await page.act(async () => window.dispatchEvent(new Event("resize")));
      assert.ok(geometry() === "384px/0px", geometry());
    } finally { await page.act(async () => clearToasts()); await page.close(); resize(originalWidth); sidebar.remove(); }
  });

  test("moving under the drawer’s menus keeps the same toast card and clock", async () => {
    const { clearToasts, showToast, toastTimeLeft } = await import("@/components/business-app/foundation/toasts");
    const { ToastViewport } = await import("@/components/business-app/foundation/ToastViewport");
    const workspace = document.createElement("section");
    const drawer = document.createElement("section");
    let drawerWidth = 640;
    Object.defineProperty(drawer, "offsetWidth", { get: () => drawerWidth });
    document.body.append(workspace, drawer);
    const originalWidth = window.innerWidth;
    const resize = (width: number) => (window as unknown as { happyDOM: { setInnerWidth: (value: number) => void } }).happyDOM.setInnerWidth(width);
    resize(1440);
    const page = await render(<ToastViewport drawer={drawer} workspace={workspace} />);
    const now = Date.now;
    let at = 1000;
    Date.now = () => at;
    try {
      let id = 0;
      await page.act(async () => { id = showToast({ kind: "success", text: "Guardado." }); });
      const original = workspace.querySelector<HTMLElement>('[data-testid="toast"]');
      assert.ok(Boolean(original), "The toast starts in the workspace layer.");
      original!.dataset.probe = "same";
      at += 2000;
      drawerWidth = 1040;
      await page.act(async () => window.dispatchEvent(new Event("resize")));
      const moved = drawer.querySelector<HTMLElement>('[data-testid="toast"]');
      const result = [moved?.dataset.probe, drawer.querySelectorAll('[data-testid="toast-viewport"]').length, toastTimeLeft(id)].join("/");
      assert.ok(result === "same/1/2000", result);
    } finally {
      Date.now = now;
      await page.act(async () => clearToasts());
      await page.close();
      resize(originalWidth);
      workspace.remove();
      drawer.remove();
    }
  });

  test("a scoped action leaves with its subject; the scoped result retains its timer", async () => {
    const { clearToastScope, clearToasts, showToast, toastTimeLeft } = await import("@/components/business-app/foundation/toasts");
    clearToasts();
    try {
      const owned = showToast({ scope: "a", kind: "success", text: "Guardado.", action: { label: "Ver", run() {} } });
      const result = showToast({ scope: "a", kind: "info", text: "Copiado." });
      const other = showToast({ scope: "b", kind: "error", text: "Otro.", action: { label: "Reintentar", run() {} } });
      const remaining = toastTimeLeft(result);
      clearToastScope("a");
      assert.ok(toastTimeLeft(owned) === 0, "the scoped action leaves");
      assert.ok(toastTimeLeft(result) > 0 && toastTimeLeft(result) <= remaining, "the result keeps its original clock");
      assert.ok(toastTimeLeft(other) > 0, "a different scope is untouched");
    } finally { clearToasts(); }
  });

  test("success and info are polite, error is an alert, and the card has no stripe", async () => {
    const { clearToasts, showToast } = await import("@/components/business-app/foundation/toasts");
    const { ToastViewport } = await import("@/components/business-app/foundation/ToastViewport");
    const page = await render(<ToastViewport />);
    try {
      for (const kind of ["info", "success", "error"] as const) {
        await page.act(async () => { clearToasts(); showToast({ kind, text: "Resultado." }); });
        const toast = page.host.querySelector<HTMLElement>('[data-testid="toast"]');
        const role = toast?.getAttribute("role");
        const arialive = toast?.getAttribute("aria-live");
        const hasIcon = Boolean(toast?.querySelector("[data-toast-icon]"));
        const border = toast?.className ?? "";
        assert.ok(role === (kind === "error" ? "alert" : "status") && arialive === (kind === "error" ? "assertive" : "polite"), kind);
        assert.ok(hasIcon && !border.includes("border-l-"), "an icon but no stripe");
        const close = toast?.querySelector<HTMLButtonElement>('button[aria-label="Cerrar"]');
        assert.ok(Boolean(close), "close button exists");
        await page.act(async () => { close?.click(); });
        const count = page.host.querySelectorAll('[data-testid="toast"]').length;
        assert.ok(count === 0, "the exiting card is no longer active");
      }
    } finally { await page.act(async () => clearToasts()); await page.close(); }
  });

  test("hover, focus and a hidden tab pause every timer until the last pause ends", async () => {
    const { clearToasts, showToast, toastTimeLeft } = await import("@/components/business-app/foundation/toasts");
    const { ToastViewport } = await import("@/components/business-app/foundation/ToastViewport");
    const now = Date.now;
    let at = 1000;
    let hidden = false;
    Date.now = () => at;
    Object.defineProperty(document, "hidden", { configurable: true, get: () => hidden });
    const page = await render(<><button data-testid="outside" type="button">Otro</button><ToastViewport /></>);
    try {
      let ids: number[] = [];
      await page.act(async () => {
        ids = [showToast({ kind: "success", text: "Guardado." }), showToast({ kind: "info", text: "Copiado.", scope: "test", action: { label: "Ver", run() {} } })];
      });
      const left = () => ids.map(id => toastTimeLeft(id)).join("/");
      assert.ok(left() === "4000/8000", left());
      at = 2500;
      const toast = page.host.querySelector<HTMLElement>('[data-testid="toast"]')!;
      await page.act(async () => toast.dispatchEvent(new PointerEvent("pointerover", { bubbles: true, pointerType: "mouse", relatedTarget: document.body })));
      const deck = () => page.host.querySelector("[data-toast-deck]")?.getAttribute("data-toast-deck");
      const close = toast.querySelector<HTMLButtonElement>('button[aria-label="Cerrar"]')!;
      await page.act(async () => { close.focus(); });
      await page.act(async () => toast.dispatchEvent(new PointerEvent("pointerout", { bubbles: true, pointerType: "mouse", relatedTarget: document.body })));
      at = 5000;
      assert.ok(deck() === "open" && left() === "2500/6500", left());
      hidden = true;
      document.dispatchEvent(new Event("visibilitychange"));
      await page.act(async () => page.host.querySelector<HTMLButtonElement>('[data-testid="outside"]')!.focus());
      at = 6000;
      assert.ok(deck() === "closed" && left() === "2500/6500", left());
      hidden = false;
      document.dispatchEvent(new Event("visibilitychange"));
      at = 6500;
      assert.ok(left() === "2000/6000", left());
    } finally {
      await page.act(async () => clearToasts());
      Date.now = now;
      Reflect.deleteProperty(document, "hidden");
      await page.close();
    }
  });

  test.each(["move", "rebuild"] as const)("a hover cannot strand the timer after a portal %s", async (transition) => {
    const { clearToasts, showToast, toastTimeLeft } = await import("@/components/business-app/foundation/toasts");
    const { ToastViewport } = await import("@/components/business-app/foundation/ToastViewport");
    const workspace = document.createElement("section");
    const nextWorkspace = document.createElement("section");
    const drawer = document.createElement("section");
    let drawerWidth = 640;
    Object.defineProperty(drawer, "offsetWidth", { get: () => drawerWidth });
    document.body.append(workspace, nextWorkspace, drawer);
    const originalWidth = window.innerWidth;
    const resize = (width: number) => (window as unknown as { happyDOM: { setInnerWidth: (value: number) => void } }).happyDOM.setInnerWidth(width);
    resize(1440);
    const page = await render(<ToastViewport drawer={drawer} workspace={workspace} />);
    jest.useFakeTimers();
    try {
      let id = 0;
      await page.act(async () => {
        id = showToast({ kind: "success", text: "Guardado.", scope: "test", action: { label: "Deshacer", run() {} } });
      });
      const advance = (ms: number) => page.act(async () => { jest.advanceTimersByTime(ms); });
      const deck = (surface: HTMLElement) => surface.querySelector("[data-toast-deck]")?.getAttribute("data-toast-deck");
      const hostIn = (surface: HTMLElement) => surface.querySelector('[data-testid="toast-viewport"]')?.parentElement?.parentElement === surface;
      const hover = (node: Element, event = "pointerover") =>
        page.act(async () => node.dispatchEvent(new PointerEvent(event, { bubbles: true, pointerType: "mouse", relatedTarget: document.body })));
      const toast = workspace.querySelector('[data-testid="toast"]')!;
      assert.ok(hostIn(workspace), "the host starts beside the drawer");
      await hover(toast);
      await advance(1000);
      assert.ok(deck(workspace) === "open" && toastTimeLeft(id) === 8000, "hover pauses the action timer");

      const destination = transition === "move" ? drawer : nextWorkspace;
      if (transition === "move") {
        drawerWidth = 1040;
        await page.act(async () => window.dispatchEvent(new Event("resize")));
      } else {
        await page.update(<ToastViewport drawer={drawer} workspace={nextWorkspace} />);
      }
      assert.ok(hostIn(destination), "the portal host is in its new surface");

      // A reparented deck need not receive pointerout from its old position.
      await advance(8001);
      const remaining = destination.querySelectorAll('[data-testid="toast"]').length;
      assert.ok(remaining === 0 && deck(destination) === "closed", "the deck folds and its action toast expires without pointerout");
      if (transition === "rebuild") {
        assert.ok(nextWorkspace.children.length === 1, "only the current portal host remains");
      }
    } finally {
      await page.act(async () => clearToasts());
      jest.useRealTimers();
      await page.close();
      resize(originalWidth);
      workspace.remove();
      nextWorkspace.remove();
      drawer.remove();
    }
  });

  test("moving the portal cancels a drag that gets no pointerup and accepts the next hover", async () => {
    const { clearToasts, showToast } = await import("@/components/business-app/foundation/toasts");
    const { ToastViewport } = await import("@/components/business-app/foundation/ToastViewport");
    const workspace = document.createElement("section");
    const drawer = document.createElement("section");
    let drawerWidth = 640;
    Object.defineProperty(drawer, "offsetWidth", { get: () => drawerWidth });
    document.body.append(workspace, drawer);
    const originalWidth = window.innerWidth;
    const resize = (width: number) => (window as unknown as { happyDOM: { setInnerWidth: (value: number) => void } }).happyDOM.setInnerWidth(width);
    resize(1440);
    const page = await render(<ToastViewport drawer={drawer} workspace={workspace} />);
    try {
      await page.act(async () => { showToast({ kind: "success", text: "Guardado." }); });
      const toast = workspace.querySelector<HTMLElement>('[data-testid="toast"]')!;
      const point = (type: string, x: number, pointerType: string) =>
        toast.dispatchEvent(new PointerEvent(type, { bubbles: true, isPrimary: true, pointerId: 1, pointerType, clientX: x }));
      await page.act(async () => {
        point("pointerdown", 100, "touch");
        point("pointermove", 130, "touch");
      });
      const dragged = toast.style.transform.startsWith("translate3d(30px,");
      assert.ok(dragged, "the card follows the swipe");
      drawerWidth = 1040;
      await page.act(async () => window.dispatchEvent(new Event("resize")));
      const atRest = toast.style.transform.startsWith("translate3d(0px,");
      assert.ok(atRest, "the drag resets when the host moves");

      await page.act(async () => point("pointermove", 140, "mouse"));
      const opened = drawer.querySelector("[data-toast-deck]")?.getAttribute("data-toast-deck");
      const staysAtRest = toast.style.transform.startsWith("translate3d(0px,");
      assert.ok(opened === "open" && staysAtRest, "new hover evidence opens the deck without resuming the old swipe");
    } finally {
      await page.act(async () => clearToasts());
      await page.close();
      resize(originalWidth);
      workspace.remove();
      drawer.remove();
    }
  });

  test("the action ring keeps drawing on the current portal after a rebuild", async () => {
    const { clearToasts, showToast } = await import("@/components/business-app/foundation/toasts");
    const { ToastViewport } = await import("@/components/business-app/foundation/ToastViewport");
    const workspace = document.createElement("section");
    const nextWorkspace = document.createElement("section");
    document.body.append(workspace, nextWorkspace);
    const page = await render(<ToastViewport workspace={workspace} />);
    jest.useFakeTimers();
    try {
      await page.act(async () => { showToast({ kind: "success", text: "Guardado.", scope: "test", action: { label: "Deshacer", run() {} } }); });
      await page.update(<ToastViewport workspace={nextWorkspace} />);
      const ring = nextWorkspace.querySelector<SVGCircleElement>("[data-toast-ring]")!;
      const before = Number(ring.style.strokeDashoffset);
      await page.act(async () => { jest.advanceTimersByTime(2000); });
      const after = Number(ring.style.strokeDashoffset);
      assert.ok(after > before, "the ring draws on the rebuilt portal, not a detached card");
    } finally {
      await page.act(async () => clearToasts());
      jest.useRealTimers();
      await page.close();
      workspace.remove();
      nextWorkspace.remove();
    }
  });

  test("the keyboard runs the front undo, not a retry or the text field's own undo", async () => {
    const { clearToasts, showToast } = await import("@/components/business-app/foundation/toasts");
    const { ToastViewport } = await import("@/components/business-app/foundation/ToastViewport");
    const page = await render(<><input aria-label="Nombre" /><ToastViewport /></>);
    const ran: string[] = [];
    const key = () => new KeyboardEvent("keydown", { key: "z", ctrlKey: true, bubbles: true, cancelable: true });
    try {
      await page.act(async () => {
        showToast({ kind: "success", text: "Anterior.", scope: "test", action: { label: "Deshacer", run: () => { ran.push("previous"); } } });
        showToast({ kind: "success", text: "Nuevo.", scope: "test", action: { label: "Deshacer", run: () => { ran.push("newest"); } } });
        showToast({ kind: "error", text: "Error.", scope: "test", action: { label: "Reintentar", run: () => { ran.push("retry"); } } });
      });
      const typed = key();
      await page.act(async () => page.host.querySelector("input")!.dispatchEvent(typed));
      assert.ok(!typed.defaultPrevented && ran.join() === "", "the input keeps its Ctrl+Z");
      const undo = key();
      await page.act(async () => document.body.dispatchEvent(undo));
      assert.ok(undo.defaultPrevented && ran.join() === "newest", ran.join());
    } finally { await page.act(async () => clearToasts()); await page.close(); }
  });

  test("a downward swipe beyond 45 px closes; an upward swipe springs home", async () => {
    const { clearToasts, showToast } = await import("@/components/business-app/foundation/toasts");
    const { ToastViewport } = await import("@/components/business-app/foundation/ToastViewport");
    const page = await render(<ToastViewport />);
    try {
      await page.act(async () => { showToast({ kind: "success", text: "Guardado." }); });
      const toast = page.host.querySelector<HTMLElement>('[data-testid="toast"]')!;
      const swipe = (dy: number) => page.act(async () => {
        for (const [type, y] of [["pointerdown", 100], ["pointermove", 100 + dy], ["pointerup", 100 + dy]] as const) {
          toast.dispatchEvent(new PointerEvent(type, { bubbles: true, isPrimary: true, pointerId: 1, pointerType: "touch", clientX: 100, clientY: y }));
        }
      });
      const count = () => page.host.querySelectorAll('[data-testid="toast"]').length;
      await swipe(-60);
      assert.ok(count() === 1, "an upward swipe does not dismiss");
      await swipe(46);
      assert.ok(count() === 0, "a 46 px downward swipe dismisses");
    } finally { await page.act(async () => clearToasts()); await page.close(); }
  });

  test("the last viewport releases a running ring and its deck on unmount", async () => {
    const { StrictMode } = await import("react");
    const { clearToasts, showToast, toastTimeLeft } = await import("@/components/business-app/foundation/toasts");
    const { ToastViewport } = await import("@/components/business-app/foundation/ToastViewport");
    clearToasts();

    function watch(target: EventTarget, name: string) {
      const active = new Set<EventListenerOrEventListenerObject>();
      const add = target.addEventListener;
      const remove = target.removeEventListener;
      target.addEventListener = (type, listener, options) => {
        if (type === name && listener) active.add(listener);
        add.call(target, type, listener, options);
      };
      target.removeEventListener = (type, listener, options) => {
        if (type === name && listener) active.delete(listener);
        remove.call(target, type, listener, options);
      };
      return { active, restore() { target.addEventListener = add; target.removeEventListener = remove; } };
    }

    const visibility = watch(document, "visibilitychange");
    const keyboard = watch(window, "keydown");
    const actual = { setTimeout, clearTimeout, requestAnimationFrame, cancelAnimationFrame };
    const timeouts = new Set<ReturnType<typeof setTimeout>>();
    const frames = new Map<number, FrameRequestCallback>();
    let serial = 0;
    globalThis.setTimeout = ((callback: Parameters<typeof setTimeout>[0], ms?: number, ...args: unknown[]) => {
      if (callback.name !== "tick") return actual.setTimeout(callback, ms, ...args);
      const id = --serial as unknown as ReturnType<typeof setTimeout>;
      timeouts.add(id);
      return id;
    }) as typeof setTimeout;
    globalThis.clearTimeout = (id => {
      if (!timeouts.delete(id as ReturnType<typeof setTimeout>)) actual.clearTimeout(id);
    }) as typeof clearTimeout;
    globalThis.requestAnimationFrame = callback => { const id = ++serial; frames.set(id, callback); return id; };
    globalThis.cancelAnimationFrame = id => { frames.delete(id); };

    let page: Awaited<ReturnType<typeof render>> | null = null;
    const action = { label: "Deshacer", run() {} };
    try {
      let id = showToast({ kind: "success", text: "Guardado.", scope: "test", action });
      page = await render(<StrictMode><ToastViewport /></StrictMode>);
      assert.ok(page.host.querySelector("[data-toast-message]")?.textContent === "Guardado.", "pre-mount input survives Strict Mode");
      const flush = () => {
        for (const [key, frame] of [...frames]) { frames.delete(key); frame(16); }
      };
      for (const text of ["Guardado otra vez.", "Guardado de nuevo."]) {
        await page.act(async () => { clearToasts(); id = showToast({ kind: "success", text, scope: "test", action }); });
        await page.act(async () => flush());
        const running = [timeouts.size, frames.size, visibility.active.size, keyboard.active.size].join("/");
        assert.ok(running === "1/1/2/1", running);
        assert.ok(toastTimeLeft(id) > 0, "the ring's clock runs");
      }
      await page.close();
      page = null;
      const stopped = [timeouts.size, frames.size, visibility.active.size, keyboard.active.size, toastTimeLeft(id)].join("/");
      assert.ok(stopped === "0/0/0/0/0", stopped);

      page = await render(<ToastViewport />);
      const count = page.host.querySelectorAll('[data-testid="toast"]').length;
      assert.ok(count === 0, "a remount cannot bring back the retired deck");
    } finally {
      if (page) await page.close();
      clearToasts();
      Object.assign(globalThis, actual);
      visibility.restore();
      keyboard.restore();
    }
  });

  test("the Business root owns the mount for workspace, close and held-file entry", () => {
    const source = (path: string) => readFileSync(new URL("../components/" + path, import.meta.url), "utf8");
    const app = source("business-app/BusinessApp.tsx");
    assert.ok(app.includes("<ToastBoundary><BusinessAppContent"), "one boundary wraps all BusinessApp branches");
    for (const path of ["business-app/BusinessWorkspace.tsx", "business-app/BusinessLifecycleEntry.tsx", "settings/WhatsAppHeldFiles.tsx"]) {
      assert.ok(!source(path).includes("<ToastViewport"), path);
    }
  });

  test("the stack springs with stiffness 180 and damping 20: a small overshoot, then rest at 1", async () => {
    const { springEasing } = await import("@/components/business-app/foundation/toasts");
    const { easing, durationMs } = springEasing(180, 20);
    const values = easing.slice("linear(".length, -1).split(", ").map(Number);
    assert.equal(values[0], 0);
    assert.equal(values.at(-1), 1);
    const peak = Math.max(...values);
    assert.ok(peak > 1 && peak < 1.06, `overshoot ${peak}`);
    assert.ok(durationMs > 400 && durationMs < 1000, `settles in ${durationMs}ms`);
  });
});

describe("the delete confirmation", () => {
  test("the confirm names the record, accepts one press, and returns focus", async () => {
    const { ConfirmDialog } = await import("@/components/ui/ConfirmDialog");
    const presses: number[] = [];
    function Harness() {
      const [open, setOpen] = useState(false);
      return (
        <>
          <button type="button" data-testid="delete-opener" onClick={() => setOpen(true)}>Eliminar Ferretería La Esquina</button>
          <ConfirmDialog
            isOpen={open}
            title="Eliminar Ferretería La Esquina"
            description="Se quita Ferretería La Esquina."
            confirmLabel="Eliminar"
            cancelLabel="Cancelar"
            onCancel={() => setOpen(false)}
            onConfirm={() => { presses.push(1); setOpen(false); }}
          />
        </>
      );
    }
    const page = await render(<Harness />);
    const opener = page.host.querySelector('[data-testid="delete-opener"]') as HTMLButtonElement;
    opener.focus();
    await page.act(async () => opener.click());
    const dialog = document.querySelector('[role="alertdialog"]');
    assert.match(dialog?.textContent ?? "", /Ferretería La Esquina/);
    const confirm = document.querySelector('[data-testid="confirm-dialog-confirm"]') as HTMLButtonElement;
    assert.match(confirm.getAttribute("style") ?? "", /#9e2f39/i);
    await page.act(async () => { confirm.click(); confirm.click(); });
    assert.deepEqual(presses, [1]);
    assert.ok(document.querySelector('[role="alertdialog"]') === null);
    assert.ok(document.activeElement === opener);
    await page.close();
  });
});

describe("phone navigation", () => {
  test("the phone header is the mark and Buscar, with no menu button", async () => {
    const { PhoneSearchButton } = await import("@/components/business-app/foundation/BusinessPhoneHeader");
    const opened: number[] = [];
    const page = await render(
      <>
        <span data-testid="business-mark">M</span>
        <PhoneSearchButton label="Buscar" onSearch={() => opened.push(1)} />
      </>,
    );
    assert.ok(page.host.querySelector('[data-testid="chat-shell-menu-trigger"]') === null);
    assert.equal(page.host.querySelector('[data-testid="business-mark"]')?.textContent, "M");
    const search = page.host.querySelector('[data-testid="business-phone-search"]') as HTMLButtonElement;
    assert.equal(search.getAttribute("aria-label"), "Buscar");
    assert.ok(search.querySelector("svg"));
    await page.act(async () => search.click());
    assert.deepEqual(opened, [1]);
    await page.close();
  });
});

// @ts-expect-error An action always belongs to a scope.
const missingScope: import("@/components/business-app/foundation/toasts").ToastInput = { kind: "info", text: "Info.", action: { label: "Retry", run() {} } };
void missingScope;
