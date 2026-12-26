import assert from "node:assert/strict";
import { afterAll, afterEach, beforeAll, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import type { BusinessContextValue, PanelGuard } from "@/components/business-app/BusinessWorkspace";
import { translate } from "./support/i18n-instance";

// A form whose work can be kept as a draft asks one question with two answers. Every other way out goes back to the form.

let cleanup = async () => {};
beforeAll(() => { GlobalRegistrator.register({ url: "http://localhost/biz" }); (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true; });
afterEach(async () => { await cleanup(); cleanup = async () => {}; (await import("@/components/layout/overlayStack")).resetOverlayStack(); document.body.innerHTML = ""; });
afterAll(async () => { await GlobalRegistrator.unregister(); });

const DRAFT = { title: "Cambios sin guardar", description: "Guarda el borrador para continuar después.", label: "Guardar borrador" };

async function mount({ draft }: { draft: boolean }) {
  const { act, useEffect } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const { I18nextProvider } = await import("react-i18next");
  const { BusinessContext } = await import("@/components/business-app/BusinessWorkspace");
  const { useLeaveQuestion } = await import("@/components/business-app/useLeaveQuestion");
  const i18n = await translate("es-419");
  const done: string[] = [];
  let guard: PanelGuard | null = null;
  const context = { panel: { kind: "invoicing" }, guardPanel: (next: PanelGuard) => { guard = next; return () => { guard = null; }; } } as unknown as BusinessContextValue;
  function Form() {
    const { setDirty, leave, question } = useLeaveQuestion(() => done.push("discarded"), draft ? { ...DRAFT, onSave: proceed => { done.push("saved"); proceed?.(); } } : undefined);
    useEffect(() => setDirty(true), [setDirty]);
    return <><button type="button" onClick={() => { if (leave()) done.push("left"); }}>Salir</button>{question}</>;
  }
  const host = document.createElement("div"); document.body.append(host);
  const root = createRoot(host);
  await act(async () => { root.render(<I18nextProvider i18n={i18n}><BusinessContext.Provider value={context}><Form /></BusinessContext.Provider></I18nextProvider>); });
  cleanup = async () => { await act(async () => root.unmount()); host.remove(); };
  const dialog = () => document.querySelector<HTMLElement>('[role="alertdialog"]');
  const buttons = () => [...dialog()?.querySelectorAll<HTMLButtonElement>("button") ?? []];
  const press = async (name: string) => { const button = [...document.querySelectorAll<HTMLButtonElement>("button")].find(node => (node.getAttribute("aria-label") ?? node.textContent?.trim()) === name); assert.ok(button, `missing «${name}»`); await act(async () => button.click()); };
  return {
    done, press,
    open: async () => { await press("Salir"); assert.ok(dialog(), "it asks"); },
    names: () => buttons().map(node => node.getAttribute("aria-label") ?? node.textContent?.trim()),
    words: () => dialog()?.innerText?.replace(/\s+/g, " ").trim() ?? null,
    focused: () => document.activeElement?.getAttribute("aria-label") ?? document.activeElement?.textContent?.trim() ?? null,
    asks: () => dialog() !== null,
    escape: () => act(async () => { (document.activeElement ?? document.body).dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true })); }),
    outside: () => act(async () => { dialog()!.parentElement!.querySelector<HTMLButtonElement>(':scope > button[tabindex="-1"]')!.click(); }),
    systemBack: () => act(async () => { window.history.back(); await new Promise(resolve => setTimeout(resolve, 20)); }),
    goElsewhere: () => act(async () => { assert.ok(guard, "the workspace asks before another screen opens"); guard({ kind: "home" } as never, () => done.push("elsewhere")); }),
  };
}
type Page = Awaited<ReturnType<typeof mount>>;

for (const [way, go] of [["the X", (page: Page) => page.press("Seguir editando")], ["Escape", (page: Page) => page.escape()], ["a tap outside", (page: Page) => page.outside()], ["system back", (page: Page) => page.systemBack()]] as const) {
  test(`with a draft to keep, ${way} goes back to the form and drops nothing`, async () => {
    const page = await mount({ draft: true });
    await page.open();
    await go(page);
    assert.deepEqual([page.asks(), page.done], [false, []]);
    await page.open();
  });
}

test("only «Descartar cambios» discards, and the focus starts on the way back", async () => {
  const page = await mount({ draft: true });
  await page.open();
  assert.deepEqual([page.names(), page.focused()], [["Seguir editando", "Descartar cambios", "Guardar borrador"], "Seguir editando"]);
  assert.ok(page.words()?.includes("Cambios sin guardar") && page.words()?.includes("Guarda el borrador para continuar después."), page.words() ?? "");
  await page.press("Descartar cambios");
  assert.deepEqual([page.asks(), page.done], [false, ["discarded"]]);
});

test("«Guardar borrador» saves, discards nothing, and then goes where the person was going", async () => {
  const page = await mount({ draft: true });
  await page.goElsewhere();
  assert.ok(page.asks());
  await page.press("Guardar borrador");
  assert.deepEqual([page.asks(), page.done], [false, ["saved", "elsewhere"]]);
});

test("a form without a draft keeps its question: Escape keeps editing, and there is no X", async () => {
  const page = await mount({ draft: false });
  await page.open();
  assert.deepEqual([page.names(), page.focused()], [["Seguir editando", "Descartar cambios"], "Seguir editando"]);
  assert.ok(page.words()?.includes("¿Descartar los cambios?"), page.words() ?? "");
  await page.escape();
  assert.deepEqual([page.asks(), page.done], [false, []]);
  await page.open(); await page.press("Descartar cambios");
  assert.deepEqual([page.asks(), page.done], [false, ["discarded"]]);
});
