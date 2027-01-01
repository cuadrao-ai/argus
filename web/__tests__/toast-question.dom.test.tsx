import assert from "node:assert/strict";
import { afterAll, afterEach, beforeAll, describe, jest, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import { HandHeart } from "lucide-react";
import { I18nextProvider } from "react-i18next";
import type { ToastQuestion } from "@/components/business-app/foundation/toasts";
import { translate } from "./support/i18n-instance";

const NOTICE = "Listo. Revisa tus descargas.";
const SAVED = "Guardado.";
const QUESTION = "¿Conoces a alguien que todavía hace el 606 a mano?";
const INVITE = "Invitar a Cuadrao";

beforeAll(() => {
  GlobalRegistrator.register({ url: "http://localhost/biz" });
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
});
let close = async () => {};
afterEach(async () => { await close(); close = async () => {}; });
afterAll(async () => { await GlobalRegistrator.unregister(); });

/** The deck on a page with one other control, on a clock the test moves. */
async function deck() {
  const { act } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const store = await import("@/components/business-app/foundation/toasts");
  const { ToastViewport } = await import("@/components/business-app/foundation/ToastViewport");
  const i18n = await translate("es-419");
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  jest.useFakeTimers();
  await act(async () => root.render(<I18nextProvider i18n={i18n}><button type="button" data-testid="page">Exportar</button><ToastViewport /></I18nextProvider>));
  close = async () => {
    await act(async () => store.clearToasts());
    jest.useRealTimers();
    await act(async () => root.unmount());
    host.remove();
  };
  const said: string[] = [];
  const question = (text = QUESTION): ToastQuestion => ({
    icon: HandHeart, text,
    action: { label: INVITE, run: (returnFocus) => { said.push(`opened, focus returns to ${returnFocus.dataset.testid ?? returnFocus.textContent}`); } },
    onShown: () => { said.push("shown"); },
    onClosed: () => { said.push("closed"); },
  });
  const find = <T extends Element = HTMLElement>(selector: string) => host.querySelector<T>(selector);
  const point = (node: Element, type: string, init: PointerEventInit = {}) =>
    act(async () => { node.dispatchEvent(new PointerEvent(type, { bubbles: true, isPrimary: true, pointerId: 1, pointerType: "mouse", ...init })); });
  const body = () => find("[data-toast-question-body]");
  return {
    store, act, said, question, host, find, point,
    page: find<HTMLButtonElement>('[data-testid="page"]')!,
    /** The result of an export, as its panel says it: downloaded with "Descargar de nuevo", or saved. */
    exported: (saved = false, turnsInto: ToastQuestion | undefined = question()) => act(async () => saved
      ? store.showToast({ kind: "success", text: SAVED, turnsInto })
      : store.showToast({ kind: "success", text: NOTICE, scope: "test", action: { label: "Descargar de nuevo", run: () => { said.push("downloaded again"); } }, turnsInto })),
    pass: (ms: number) => act(async () => { jest.advanceTimersByTime(ms); }),
    box: () => find('[data-testid="toast"]'),
    card: () => find('[data-testid="toast"][data-toast-question]'),
    body,
    reads: () => [...host.querySelectorAll('[data-testid="toast"] [data-toast-message]')].map((node) => node.textContent).join("|"),
    button: (label: string) => [...(body()?.querySelectorAll("button") ?? [])].find((node) => node.textContent === label || node.getAttribute("aria-label") === label),
    swipe: (node: Element) => act(async () => {
      for (const [type, y] of [["pointerdown", 100], ["pointermove", 160], ["pointerup", 160]] as const) {
        node.dispatchEvent(new PointerEvent(type, { bubbles: true, isPrimary: true, pointerId: 1, pointerType: "touch", clientX: 100, clientY: y }));
      }
    }),
  };
}

describe("a notice that turns into a question", () => {
  test.each([[NOTICE, 8000, false], [SAVED, 4000, true]] as const)("%s runs its own %i ms, then the same box asks for 12 seconds", async (words, own, saved) => {
    const page = await deck();
    page.page.focus();
    const id = await page.exported(saved);
    const before = page.box();
    await page.pass(own - 1);
    assert.ok(page.card() === null && page.reads() === words && page.said.join() === "", "the notice keeps its words and time");
    await page.pass(1);
    assert.ok(page.card() !== null && page.card() === before, "the box is the same one, in its place");
    assert.ok(page.reads() === QUESTION, page.reads());
    assert.ok(page.store.toastTimeLeft(id) === 12000, String(page.store.toastTimeLeft(id)));
    assert.ok(page.said.join() === "shown", page.said.join());
    assert.ok(page.card()?.getAttribute("role") === "status" && page.card()?.getAttribute("aria-live") === "polite", "the question is announced politely");
    assert.ok(document.activeElement === page.page, "focus stays where the person left it");
    assert.ok(page.card()?.querySelector("[data-toast-ring]") === null, "a question shows no countdown");
    await page.pass(11999);
    assert.ok(page.card() !== null, "the question stays its 12 seconds");
    await page.pass(1);
    assert.ok(page.box() === null && page.find('[data-toast-exit="dismiss"]') !== null, "it leaves with the notice's exit");
    assert.ok(page.said.join() === "shown", "running out is not closing");
  });

  test("the question's button and X are reachable in that order, 44 px tall, with the app's outline button", async () => {
    const { compactSecondaryButtonClass } = await import("@/components/business-app/business-ui");
    const page = await deck();
    await page.exported();
    await page.pass(8000);
    const buttons = [...(page.body()?.querySelectorAll("button") ?? [])];
    assert.ok(buttons.map((node) => node.textContent || node.getAttribute("aria-label")).join("|") === `${INVITE}|Cerrar`, "the button comes before the X");
    assert.ok(buttons.every((node) => node.closest("[inert]") === null && node.tabIndex === 0), "both take the keyboard");
    assert.ok(buttons[0].className.includes(compactSecondaryButtonClass), buttons[0].className);
    assert.ok(buttons[0].className.includes("after:-inset-y-1") && buttons[1].className.includes("size-11"), "both keep a 44 px target");
  });

  test.each(["its X", "a swipe", "its action"] as const)("a notice let go by %s never asks", async (way) => {
    const page = await deck();
    await page.exported();
    await page.pass(1000);
    const box = page.box()!;
    if (way === "its X") await page.act(async () => box.querySelector<HTMLButtonElement>('button[aria-label="Cerrar"]')!.click());
    else if (way === "a swipe") await page.swipe(box);
    else await page.act(async () => [...box.querySelectorAll("button")].find((node) => node.textContent === "Descargar de nuevo")!.click());
    assert.ok(page.box() === null, "the notice left");
    await page.pass(30000);
    assert.ok(page.card() === null && !page.said.includes("shown"), page.said.join());
    assert.ok(page.said.includes("downloaded again") === (way === "its action"), page.said.join());
  });

  test.each(["a press on the page", "a new notice", "the screen changing", "another Business"] as const)("%s while the notice waits means no question, and nothing is counted", async (action) => {
    const page = await deck();
    const id = await page.exported();
    await page.pass(3000);
    if (action === "a press on the page") await page.point(page.page, "pointerdown");
    else if (action === "a new notice") await page.act(async () => { page.store.showToast({ kind: "info", text: "Copiado." }); });
    else if (action === "the screen changing") await page.act(async () => page.store.withdrawToastQuestions());
    else await page.act(async () => page.store.clearToasts());
    const left = page.store.toastTimeLeft(id);
    assert.ok(left === (action === "another Business" ? 0 : 5000), `the notice keeps its own clock: ${left}`);
    await page.pass(30000);
    assert.ok(page.card() === null && page.said.join() === "", page.said.join());
  });

  test("a press on the notice itself keeps the question coming", async () => {
    const page = await deck();
    await page.exported();
    await page.point(page.box()!, "pointerdown");
    await page.point(page.box()!, "pointerup");
    await page.pass(8000);
    assert.ok(page.card() !== null, "the notice still turns");
  });

  test("another notice still on screen when the time runs out means no question", async () => {
    const page = await deck();
    await page.act(async () => { page.store.showToast({ kind: "info", text: "Copiado.", scope: "test", action: { label: "Ver", run() {} } }); });
    await page.exported(true);
    await page.pass(4000);
    assert.ok(page.reads() === "Copiado." && page.said.join() === "", "the export's notice left without asking");
    await page.pass(30000);
    assert.ok(page.card() === null && page.said.join() === "", page.said.join());
  });

  test("a dialog, sheet or menu open when the time runs out means no question", async () => {
    const { registerOverlayLayer, resetOverlayStack } = await import("@/components/layout/overlayStack");
    const page = await deck();
    try {
      await page.exported();
      registerOverlayLayer({ id: "dialog", containerRef: { current: page.page }, trapFocus: false });
      await page.pass(8000);
      assert.ok(page.box() === null && page.card() === null, "the notice left without asking");
      await page.pass(30000);
      assert.ok(page.said.join() === "", page.said.join());
    } finally { resetOverlayStack(); }
  });

  test.each(["a press on the page", "a new notice", "the screen changing", "another Business"] as const)("%s takes the question away at once, uncounted as closed", async (action) => {
    const page = await deck();
    await page.exported();
    await page.pass(8000);
    await page.point(page.card()!, "pointerdown");
    await page.point(page.card()!, "pointerup");
    assert.ok(page.card() !== null, "a press on the question keeps it");
    if (action === "a press on the page") await page.point(page.page, "pointerdown");
    else if (action === "a new notice") await page.act(async () => { page.store.showToast({ kind: "info", text: "Copiado." }); });
    else if (action === "the screen changing") await page.act(async () => page.store.withdrawToastQuestions());
    else await page.act(async () => page.store.clearToasts());
    assert.ok(page.card() === null, "the question left at once");
    assert.ok(page.reads() === (action === "a new notice" ? "Copiado." : ""), page.reads());
    assert.ok(page.said.join() === "shown", page.said.join());
  });

  test("the pointer on the question and the keyboard inside it stop its 12 seconds", async () => {
    const page = await deck();
    const id = await page.exported();
    await page.pass(8000);
    await page.pass(2000);
    await page.point(page.card()!, "pointerover", { relatedTarget: document.body });
    await page.pass(60000);
    assert.ok(page.card() !== null && page.store.toastTimeLeft(id) === 10000, `the pointer stops the clock: ${page.store.toastTimeLeft(id)}`);
    await page.act(async () => page.button(INVITE)!.focus());
    await page.point(page.card()!, "pointerout", { relatedTarget: document.body });
    await page.pass(60000);
    assert.ok(page.card() !== null && page.store.toastTimeLeft(id) === 10000, `focus stops the clock: ${page.store.toastTimeLeft(id)}`);
    await page.act(async () => page.page.focus());
    await page.pass(9999);
    assert.ok(page.card() !== null, "the clock runs again from where it stopped");
    await page.pass(1);
    assert.ok(page.card() === null && page.said.join() === "shown", page.said.join());
  });

  test("the X closes it for good; a swipe only lets it go", async () => {
    const page = await deck();
    await page.exported();
    await page.pass(8000);
    await page.swipe(page.card()!);
    assert.ok(page.card() === null && page.said.join() === "shown", `a swipe is not a close: ${page.said.join()}`);
    await page.pass(1000);
    await page.exported();
    await page.pass(8000);
    await page.act(async () => page.button("Cerrar")!.click());
    assert.ok(page.card() === null && page.said.join() === "shown,shown,closed", page.said.join());
  });

  test.each([
    ["the pointer", "page"],
    ["the keyboard", "page"],
    ["nowhere", INVITE],
  ] as const)("the button opens its window once and hands back where focus was before the question, pressed from %s", async (from, returnsTo) => {
    const page = await deck();
    if (from !== "nowhere") page.page.focus();
    await page.exported();
    await page.pass(8000);
    const button = page.button(INVITE)!;
    if (from === "the keyboard") {
      await page.act(async () => {
        button.focus();
        button.dispatchEvent(new FocusEvent("focusin", { bubbles: true, relatedTarget: page.page }));
      });
    }
    await page.act(async () => button.click());
    assert.ok(page.said.join() === `shown,opened, focus returns to ${returnsTo}`, page.said.join());
    assert.ok(page.card() === null, "the question leaves when its button is used");
    await page.pass(30000);
    assert.ok(!page.said.includes("closed"), "using the button is not closing");
  });

  test("the old action is gone once the notice has turned", async () => {
    const page = await deck();
    const id = await page.exported();
    await page.pass(8000);
    await page.act(async () => page.store.runToastAction(id));
    assert.ok(page.card() !== null && !page.said.includes("downloaded again"), page.said.join());
    const old = page.find("[data-toast-fading]");
    assert.ok(old !== null && old.hasAttribute("inert") && old.getAttribute("aria-hidden") === "true", "the old words cannot be reached");
  });

  test("a repeated result takes the newer export's answer", async () => {
    const page = await deck();
    const first = await page.exported(true, page.question("uno"));
    await page.pass(1000);
    await page.act(async () => page.store.withdrawToastQuestions());
    const second = await page.exported(true, page.question("dos"));
    assert.ok(first === second, "the same notice");
    await page.pass(4000);
    assert.ok(page.reads() === "dos", page.reads());
    await page.pass(12000);
    await page.exported(true);
    await page.exported(true, undefined);
    await page.pass(30000);
    assert.ok(page.said.join() === "shown", `a later result without an answer asks nothing: ${page.said.join()}`);
  });

  test("the box grows upward from the notice's height while the old words fade where they stood", async () => {
    const page = await deck();
    await page.exported();
    const classes = page.box()!.className;
    // Hold the frames, so the shape the growth starts from can be read before it moves.
    const paint = window.requestAnimationFrame;
    const frames: FrameRequestCallback[] = [];
    window.requestAnimationFrame = (frame) => frames.push(frame);
    await page.pass(8000);
    window.requestAnimationFrame = paint;
    const card = page.card()!;
    const surface = page.find("[data-toast-surface]")!;
    const old = page.find("[data-toast-fading]")!;
    const body = page.body()!;
    const shape = () => [surface.style.top, old.style.opacity, body.style.opacity, body.style.transform].join(" / ");
    assert.ok(["absolute", "inset-x-0", "bottom-0"].every((name) => card.className.split(" ").includes(name) && classes.split(" ").includes(name)), "the bottom edge and the width never move");
    assert.ok(old.textContent === `${NOTICE}Descargar de nuevo` && old.className.includes("absolute inset-x-0 bottom-0"), "the old words keep their line and place");
    assert.ok(shape() === "calc(100% + 1px - 60px) / 1 / 0 / translateY(6px)", `it starts as the notice: ${shape()}`);
    const motion = [surface.style.transition, old.style.transition, body.style.transition].join(" / ");
    assert.ok(motion === "top 260ms cubic-bezier(.22,1,.36,1) / opacity 120ms ease-out / opacity 190ms ease-out 70ms, transform 190ms ease-out 70ms", motion);
    await page.act(async () => frames.forEach((frame) => frame(0)));
    assert.ok(shape() === "-1px / 0 / 1 / ", `one frame later all three are on their way: ${shape()}`);
  });

  test("with reduced motion the question only fades in", async () => {
    const page = await deck();
    await page.exported();
    await page.pass(8000);
    const names = (selector: string) => page.find(selector)!.className.split(" ");
    assert.ok(names("[data-toast-surface]").includes("motion-reduce:!transition-none"), "the box does not grow");
    assert.ok(names("[data-toast-fading]").includes("motion-reduce:!transition-none"), "the old words do not fade");
    const body = names("[data-toast-question-body]");
    assert.ok(["motion-reduce:!transform-none", "motion-reduce:!transition-[opacity]", "motion-reduce:!delay-0", "motion-reduce:!duration-[160ms]"].every((name) => body.includes(name)), body.join(" "));
  });
});
