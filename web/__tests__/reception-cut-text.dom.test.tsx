import assert from "node:assert/strict";
import { afterAll, beforeAll, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";

const dimensions = ["clientWidth", "scrollWidth", "clientHeight", "scrollHeight"] as const;
let dimensionsBefore: (PropertyDescriptor | undefined)[];
beforeAll(() => {
  GlobalRegistrator.register({ url: "http://localhost/biz" });
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  dimensionsBefore = dimensions.map(name => Object.getOwnPropertyDescriptor(HTMLElement.prototype, name));
});
afterAll(async () => {
  dimensions.forEach((name, i) => {
    const descriptor = dimensionsBefore[i];
    if (descriptor) Object.defineProperty(HTMLElement.prototype, name, descriptor);
    else Reflect.deleteProperty(HTMLElement.prototype, name);
  });
  await GlobalRegistrator.unregister();
});

const SIDE = { width: 100, height: 20 };
async function line(text: string, inAction = false) {
  const { act } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const Cut = (await import("@/components/ui/CutText")).default;
  Object.defineProperty(HTMLElement.prototype, "clientWidth", { configurable: true, get: () => 100 });
  Object.defineProperty(HTMLElement.prototype, "scrollWidth", { configurable: true, get: () => SIDE.width });
  Object.defineProperty(HTMLElement.prototype, "clientHeight", { configurable: true, get: () => 20 });
  Object.defineProperty(HTMLElement.prototype, "scrollHeight", { configurable: true, get: () => SIDE.height });
  const host = document.createElement("div"); document.body.append(host);
  const root = createRoot(host);
  await act(async () => { root.render(inAction ? <button type="button"><Cut inAction text={text} data-testid="line" /></button> : <Cut text={text} data-testid="line" />); });
  return { act, node: () => host.querySelector<HTMLElement>('[data-testid="line"]')!, close: () => act(async () => { root.unmount(); host.remove(); }) };
}
const tip = () => document.querySelector('[role="tooltip"]');
const wait = (act: Awaited<ReturnType<typeof line>>["act"]) => act(async () => { await new Promise(resolve => setTimeout(resolve, 340)); });

test("text that fits takes no focus and no tooltip", async () => {
  SIDE.width = 100; SIDE.height = 20;
  const page = await line("Falta el RNC");
  assert.equal(page.node().getAttribute("tabindex"), null);
  await page.act(async () => { page.node().dispatchEvent(new MouseEvent("mouseover", { bubbles: true })); });
  await wait(page.act);
  assert.ok(tip() === null);
  await page.close();
});

test("cut-off text takes keyboard focus and shows the full text on it", async () => {
  SIDE.width = 240; SIDE.height = 20;
  const page = await line("Este tipo de archivo no se puede guardar como documento");
  assert.equal(page.node().getAttribute("tabindex"), "0");
  const matches = HTMLElement.prototype.matches;
  HTMLElement.prototype.matches = function (selector: string) { return selector === ":focus-visible" ? true : matches.call(this, selector); };
  await page.act(async () => { page.node().focus(); });
  await wait(page.act);
  HTMLElement.prototype.matches = matches;
  assert.equal(tip()?.textContent, "Este tipo de archivo no se puede guardar como documento");
  await page.act(async () => { page.node().blur(); });
  assert.ok(tip() === null);
  await page.close();
});

test("a line the clamp cut takes keyboard focus, as one cut by width does", async () => {
  SIDE.width = 100; SIDE.height = 40;
  const page = await line("Juan Carlos Adán Dueñas Martínez");
  assert.equal(page.node().getAttribute("tabindex"), "0");
  await page.close();
});

test("Bandeja cuts its tooltip lines with a clamp, so Safari adds no second tooltip", async () => {
  const { readFileSync } = await import("node:fs");
  const css = readFileSync(new URL("../components/business-app/recepcion/reception.module.css", import.meta.url), "utf8");
  const clamp = css.split("\n").find(rule => rule.includes("-webkit-line-clamp:1"));
  for (const name of ["title", "sender", "deletedName", "deletedActorName"]) {
    assert.match(clamp ?? "", new RegExp(`\\.${name}[,\\s]`), name);
    for (const rule of css.split("\n").filter(rule => new RegExp(`\\.${name}\\b[^{]*\\{`).test(rule))) assert.doesNotMatch(rule, /text-overflow:ellipsis/, rule);
  }
});

test("a file that needs a middle cut keeps its start and extension", async () => {
  const { middleCutFileName } = await import("@/components/ui/CutText");
  const name = "a7c3e91b0d4f6e28b5c1907d3a8e6f42c9b0d17e5a3f8c26d4b91e07f6a2c835.pdf";
  assert.equal(middleCutFileName(name, 21, value => value.length), "a7c3e91b…f6a2c835.pdf");
  assert.equal(middleCutFileName("recibo.pdf", 10, value => value.length), "recibo.pdf");
});

test("the middle cut's hidden full name comes from CutText's own stylesheet", async () => {
  const { readFileSync } = await import("node:fs");
  const css = readFileSync(new URL("../components/ui/cut-text.module.css", import.meta.url), "utf8");
  const { act } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const CutText = (await import("@/components/ui/CutText")).default;
  const name = "a7c3e91b0d4f6e28b5c1907d3a8e6f42c9b0d17e5a3f8c26d4b91e07f6a2c835.pdf";
  const width = Object.getOwnPropertyDescriptor(HTMLElement.prototype, "clientWidth")!;
  const scroll = Object.getOwnPropertyDescriptor(HTMLElement.prototype, "scrollWidth")!;
  const context = HTMLCanvasElement.prototype.getContext;
  Object.defineProperty(HTMLElement.prototype, "clientWidth", { configurable: true, get: () => 21 });
  Object.defineProperty(HTMLElement.prototype, "scrollWidth", { configurable: true, get: () => name.length });
  HTMLCanvasElement.prototype.getContext = (() => ({ measureText: (value: string) => ({ width: value.length }) })) as typeof context;
  const host = document.createElement("div"); document.body.append(host);
  const root = createRoot(host);
  try {
    await act(async () => { root.render(<CutText fileName text={name} style={{ whiteSpace: "nowrap" }} />); });
    assert.deepEqual([...host.querySelectorAll("span > span")].map(layer => layer.className), ["full", "shown"]);
    assert.ok(host.querySelector(".full")?.getAttribute("data-cut-text-source") === name, "the hidden layer holds the full name");
    assert.match(css, /^\.full::before \{ content:attr\(data-cut-text-source\); \}$/m);
    assert.match(css, /^\.full,\.shown \{ grid-area:1 \/ 1; min-width:0; \}$/m);
    assert.match(css, /^\.full \{ visibility:hidden; \}$/m);
  } finally {
    await act(async () => { root.unmount(); host.remove(); });
    Object.defineProperty(HTMLElement.prototype, "clientWidth", width);
    Object.defineProperty(HTMLElement.prototype, "scrollWidth", scroll);
    HTMLCanvasElement.prototype.getContext = context;
  }
});

test("cut text inside a row uses the row's keyboard focus without adding a tab stop", async () => {
  const text = "a".repeat(64);
  SIDE.width = 240; SIDE.height = 20;
  const page = await line(text, true);
  const matches = HTMLElement.prototype.matches;
  HTMLElement.prototype.matches = function (selector: string) { return selector === ":focus-visible" ? true : matches.call(this, selector); };
  try {
    assert.equal(page.node().getAttribute("tabindex"), null);
    await page.act(async () => { page.node().closest("button")?.focus(); });
    await wait(page.act);
    assert.equal(tip()?.textContent, text);
    assert.equal(tip()?.classList.contains("[overflow-wrap:anywhere]"), true);
  } finally {
    HTMLElement.prototype.matches = matches;
    await page.close();
  }
});

test("a content-sized file name grows back when its slot widens, then cuts again", async () => {
  const { act } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const CutText = (await import("@/components/ui/CutText")).default;
  const filename = "a7c3e91b0d4f6e28b5c1907d3a8e6f42c9b0d17e5a3f8c26d4b91e07f6a2c835.pdf";
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  let available = 21;
  const observers = new Set<{ node: HTMLElement; width: number; update: () => void }>();
  const fullWidth = (node: HTMLElement) => (node.dataset.cutTextSource ?? node.querySelector<HTMLElement>("[data-cut-text-source]")?.dataset.cutTextSource ?? node.textContent ?? "").length;
  const width = (node: HTMLElement) => Math.min(available, fullWidth(node));
  const widthBefore = Object.getOwnPropertyDescriptor(HTMLElement.prototype, "clientWidth")!;
  const scrollBefore = Object.getOwnPropertyDescriptor(HTMLElement.prototype, "scrollWidth")!;
  const originalObserver = globalThis.ResizeObserver;
  const originalContext = HTMLCanvasElement.prototype.getContext;
  class Observer {
    private observed?: { node: HTMLElement; width: number; update: () => void };
    constructor(private update: () => void) {}
    observe(node: HTMLElement) {
      this.observed = { node, width: width(node), update: this.update };
      observers.add(this.observed);
    }
    disconnect() { if (this.observed) observers.delete(this.observed); }
  }
  Object.defineProperty(HTMLElement.prototype, "clientWidth", { configurable: true, get() { return width(this); } });
  Object.defineProperty(HTMLElement.prototype, "scrollWidth", { configurable: true, get() { return fullWidth(this); } });
  globalThis.ResizeObserver = Observer as unknown as typeof ResizeObserver;
  HTMLCanvasElement.prototype.getContext = (() => ({ measureText: (value: string) => ({ width: value.length }) })) as typeof originalContext;
  const shown = () => host.querySelector('[data-testid="filename"]')?.textContent;
  const resize = (next: number) => act(async () => {
    available = next;
    for (const observation of [...observers]) {
      const current = width(observation.node);
      if (current !== observation.width) {
        observation.width = current;
        observation.update();
      }
    }
  });
  try {
    await act(async () => { root.render(<CutText fileName text={filename} data-testid="filename" style={{ whiteSpace: "nowrap" }} />); });
    assert.equal(shown(), "a7c3e91b…f6a2c835.pdf");
    await resize(100);
    assert.equal(shown(), filename);
    await resize(21);
    assert.equal(shown(), "a7c3e91b…f6a2c835.pdf");
  } finally {
    await act(async () => { root.unmount(); host.remove(); });
    Object.defineProperty(HTMLElement.prototype, "clientWidth", widthBefore);
    Object.defineProperty(HTMLElement.prototype, "scrollWidth", scrollBefore);
    globalThis.ResizeObserver = originalObserver;
    HTMLCanvasElement.prototype.getContext = originalContext;
  }
});
