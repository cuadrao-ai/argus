import assert from "node:assert/strict";
import { afterAll, beforeAll, mock, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import type { BusinessContextValue } from "@/components/business-app/BusinessWorkspace";

// The DOM runner has no canvas renderer or worker. Keep the viewer and source
// selection real; provide two differently sized pages at the rendering boundary.
mock.module("@/components/business-app/receipt-pdf-renderer", () => ({
  loadReceiptPdf: async (blob: Blob) => ({
    pageCount: await blob.text() === "single" ? 1 : 2,
    drawPage: async (page: number, canvas: HTMLCanvasElement) => {
      canvas.width = page === 1 ? 600 : 400;
      canvas.height = 800;
      return { width: canvas.width, height: canvas.height };
    },
    destroy: async () => {},
  }),
}));

beforeAll(() => {
  GlobalRegistrator.register({ url: "http://localhost", settings: { disableIframePageLoading: true } });
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  Object.defineProperty(HTMLElement.prototype, "clientWidth", { configurable: true, get: () => 600 });
  Object.defineProperty(HTMLElement.prototype, "clientHeight", { configurable: true, get: () => 500 });
  HTMLCanvasElement.prototype.getContext = (() => ({})) as typeof HTMLCanvasElement.prototype.getContext;
});
afterAll(async () => { await GlobalRegistrator.unregister(); });

async function setup(mediaType: string, permissions = ["read", "download"], load?: (purpose: string) => Promise<Blob>, previewType: string | null = mediaType) {
  const { act } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const { BusinessContext } = await import("@/components/business-app/BusinessWorkspace");
  const { default: Source } = await import("@/components/business-app/ReceiptSourcePreview");
  const { I18nextProvider } = await import("react-i18next");
  const i18n = (await import("i18next")).default.createInstance();
  await i18n.init({ lng: "es-419", resources: { "es-419": { translation: (await import("@/public/locales/es-419/common.json")).default } } });
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  const originalCreate = URL.createObjectURL;
  const originalRevoke = URL.revokeObjectURL;
  const saved: Blob[] = [];
  URL.createObjectURL = blob => { assert.ok(blob instanceof Blob); saved.push(blob); return "blob:original-receipt"; };
  URL.revokeObjectURL = () => {};
  const requests: string[] = [];
  const value = {
    chosen: { grant_id: "test-grant", permissions },
    source: { mode: "live", receiptSource: async (_id: string, options?: { purpose?: string }) => { const purpose = options?.purpose ?? "source"; requests.push(purpose); return load ? load(purpose) : new Blob([purpose], { type: mediaType }); } },
    openPanel() {},
  } as unknown as BusinessContextValue;
  const detail = { id: `source-${mediaType}`, media_type: mediaType, preview_media_type: previewType, filename: "comprobante", received_at: "2026-10-13T17:14:00Z", channel: "web" as const };
  const render = async (grantId: string, permissions: string[]) => {
    const context = { ...value, chosen: { ...value.chosen, grant_id: grantId, permissions } } as BusinessContextValue;
    await act(async () => root.render(<I18nextProvider i18n={i18n}><BusinessContext.Provider value={context}><Source detail={detail} initialExpanded /></BusinessContext.Provider></I18nextProvider>));
  };
  await render("test-grant", permissions);
  const settle = async () => { await act(async () => { await new Promise(resolve => setTimeout(resolve, 30)); }); };
  await settle();
  const button = (name: string) => host.querySelector<HTMLButtonElement>(`button[aria-label="${name}"]`);
  const cleanup = async () => {
    await act(async () => root.unmount());
    host.remove();
    URL.createObjectURL = originalCreate;
    URL.revokeObjectURL = originalRevoke;
  };
  return { host, act, settle, button, cleanup, requests, saved, render };
}

test("a live PDF source uses our controls without a browser iframe", async () => {
  const env = await setup("application/pdf");
  try {
    assert.equal(env.host.querySelectorAll("iframe").length, 0);
    assert.equal(env.host.querySelectorAll('[data-testid="receipt-viewer-toolbar"]').length, 1);
    for (const name of ["Girar a la derecha", "Alejar", "Acercar", "Pantalla completa"]) assert.ok(env.button(name) !== null, name);
    assert.equal(env.button("Girar a la izquierda") === null, true);
    assert.ok(env.button("Abrir original"));
    assert.deepEqual(env.requests, ["preview"]);
    const save = env.host.querySelector<HTMLButtonElement>("[data-receipt-download]");
    assert.ok(save);
    await env.act(async () => save.click());
    assert.deepEqual(env.requests, ["preview", "source"]);
    assert.equal(await env.saved[0].text(), "source");
  } finally { await env.cleanup(); }
});

test("an image source keeps the existing image and viewer controls", async () => {
  const env = await setup("image/png");
  try {
    assert.equal(env.host.querySelectorAll("iframe").length, 0);
    assert.ok(env.host.querySelector('img[alt="Documento original"]'));
    assert.equal(env.host.querySelectorAll('[data-testid="receipt-viewer-toolbar"]').length, 1);
    assert.ok(env.button("Girar a la derecha"));
    assert.ok(env.button("Página siguiente") === null);
  } finally { await env.cleanup(); }
});

for (const [name, mime, pageCount] of [
  ["photo", "image/png", 1], ["one-page PDF", "application/pdf", 1], ["multi-page PDF", "application/pdf", 2],
] as const) test(`toolbar has the exact mouse and touch controls for a ${name}`, async () => {
  const env = await setup(mime, ["read", "download"], async () => new Blob([pageCount === 1 ? "single" : "multi"], { type: mime }));
  try {
    const controls = [...env.host.querySelectorAll<HTMLElement>('[data-testid="receipt-viewer-toolbar"] button')];
    const names = (touch: boolean) => controls
      .filter(control => !touch || !control.closest("[data-receipt-mouse-controls]"))
      .map(control => control.getAttribute("aria-label"));
    const pages = pageCount > 1 ? ["Página anterior", "Página siguiente"] : [];
    assert.deepEqual(names(false), [...pages, "Girar a la derecha", "Alejar", "Ajustar al ancho", "Acercar", "Pantalla completa", "Abrir original"]);
    assert.deepEqual(names(true), [...pages, "Girar a la derecha", "Pantalla completa", "Abrir original"]);
  } finally { await env.cleanup(); }
});

test("a multi-page PDF moves to page two and back using the same toolbar", async () => {
  const env = await setup("application/pdf");
  try {
    const next = env.button("Página siguiente");
    assert.ok(next);
    assert.equal(env.button("Página anterior")?.disabled, true);
    const firstWidth = env.host.querySelector("canvas")?.width;
    assert.ok(firstWidth && firstWidth > 0);
    await env.act(async () => next.click());
    await env.settle();
    assert.equal(env.host.querySelector("canvas")?.getAttribute("aria-label"), "Página 2");
    assert.ok(env.host.querySelector("canvas")!.width < firstWidth);
    assert.equal(env.button("Página siguiente")?.disabled, true);
    assert.equal(env.button("Página anterior")?.disabled, false);
    await env.act(async () => env.button("Página anterior")!.click());
    await env.settle();
    assert.equal(env.host.querySelector("canvas")?.getAttribute("aria-label"), "Página 1");
    assert.equal(env.host.querySelectorAll('[data-testid="receipt-viewer-toolbar"]').length, 1);
  } finally { await env.cleanup(); }
});

for (const mime of ["application/pdf", "image/jpeg", "image/png"]) test(`read-only grant previews ${mime} without file-copy controls`, async () => {
  const env = await setup(mime, ["read"]);
  try {
    assert.deepEqual(env.requests, ["preview"]);
    assert.ok(env.button("Pantalla completa"));
    assert.ok(env.host.querySelector('a[download], a[target=_blank], [data-receipt-download], button[aria-label="Abrir original"]') === null);
  } finally { await env.cleanup(); }
});

for (const mime of ["message/rfc822", "text/html"]) test(`read-only grant never requests or links ${mime} bytes`, async () => {
  const env = await setup(mime, ["read"], undefined, null);
  try {
    assert.deepEqual(env.requests, []);
    assert.ok(env.host.querySelector('a[download], a[target=_blank], iframe, [data-receipt-download], button[aria-label="Abrir original"]') === null);
  } finally { await env.cleanup(); }
});

test("a read grant skips a PDF when the server withholds its preview", async () => {
  const env = await setup("application/pdf", ["read"], undefined, null);
  try { assert.deepEqual(env.requests, []); } finally { await env.cleanup(); }
});

test("a read grant opens the server's JPEG preview regardless of the original type", async () => {
  const env = await setup("application/octet-stream", ["read"], async () => new Blob(["preview"], { type: "image/jpeg" }), "image/jpeg");
  try {
    assert.deepEqual(env.requests, ["preview"]);
    assert.ok(env.host.querySelector("img"));
  } finally { await env.cleanup(); }
});

test("a refused copy never falls back to the PDF already displayed", async () => {
  const env = await setup("application/pdf", ["read", "download"], async purpose => {
    if (purpose === "source") throw new Error("403");
    return new Blob(["preview"], { type: "application/pdf" });
  });
  try {
    await env.act(async () => env.host.querySelector<HTMLButtonElement>("[data-receipt-download]")!.click());
    assert.deepEqual(env.requests, ["preview", "source"]);
    assert.deepEqual(env.saved, []);
  } finally { await env.cleanup(); }
});

test("changing grant clears the current PDF and drops a late copy response", async () => {
  let finish!: (blob: Blob) => void;
  const delayed = new Promise<Blob>(resolve => { finish = resolve; });
  const env = await setup("application/pdf", ["read", "download"], async purpose =>
    purpose === "preview" ? new Blob(["preview"], { type: "application/pdf" }) : delayed);
  try {
    await env.act(async () => env.host.querySelector<HTMLButtonElement>("[data-receipt-download]")!.click());
    await env.render("other-business", []);
    assert.ok(env.host.querySelector("canvas, [data-receipt-download]") === null);
    finish(new Blob(["original"], { type: "application/pdf" }));
    await env.settle();
    assert.deepEqual(env.saved, []);
  } finally { await env.cleanup(); }
});

test("open original gets fresh attachment bytes and opens the new tab", async () => {
  const env = await setup("application/pdf");
  const previous = window.open;
  let opened = 0;
  const visited: string[] = [];
  const tab = { opener: window, location: { replace: (url: string) => visited.push(url) } };
  window.open = (() => { opened++; return tab; }) as unknown as typeof window.open;
  try {
    await env.act(async () => env.button("Abrir original")!.click());
    assert.equal(opened, 1);
    assert.deepEqual(env.requests, ["preview", "source"]);
    assert.deepEqual(visited, ["blob:original-receipt"]);
    assert.ok(tab.opener === null);
    assert.equal(await env.saved[0].text(), "source");
  } finally { window.open = previous; await env.cleanup(); }
});

test("open original closes the tab if the download differs from the server's preview type", async () => {
  const env = await setup("application/pdf", ["read", "download"], async purpose =>
    new Blob(["file"], { type: purpose === "source" ? "text/html" : "application/pdf" }));
  const previous = window.open;
  let closed = false;
  let visited = false;
  window.open = (() => ({ close: () => { closed = true; }, location: { replace: () => { visited = true; } } })) as unknown as typeof window.open;
  try {
    await env.act(async () => env.button("Abrir original")!.click());
    assert.deepEqual(env.requests, ["preview", "source"]);
    assert.ok(closed);
    assert.equal(visited, false);
    assert.deepEqual(env.saved, []);
  } finally { window.open = previous; await env.cleanup(); }
});

test("the sibling name follows the hovered area across quarter- and half-turns", async () => {
  const { act } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const { default: ReceiptSpotlight } = await import("@/components/business-app/dossier/ReceiptSpotlight");
  const name = "Papelería del Este Comercial";
  const origin = {
    parent_draft_id: "bundle", page: 1, index: 1, count: 2,
    area: { left: .1, top: .2, right: .4, bottom: .8 },
    siblings: [{ draft_id: "sibling", name, page: 1, area: { left: .6, top: .2, right: .8, bottom: .6 } }],
  };
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  const render = (turns: number) => act(async () => root.render(<ReceiptSpotlight origin={origin} open={() => {}} turns={turns} size={{ width: 400, height: 600 }} />));
  const labelPosition = () => {
    const label = host.querySelector<HTMLElement>("[data-receipt-sibling-label]");
    return [label?.textContent, Math.round(parseFloat(label?.style.left ?? "")), Math.round(parseFloat(label?.style.top ?? ""))];
  };
  try {
    await render(0);
    await act(async () => host.querySelector(`button[aria-label="${name}"]`)?.dispatchEvent(new Event("focusin", { bubbles: true })));
    assert.deepEqual(labelPosition(), [name, 280, 240]);
    await render(1);
    assert.deepEqual(labelPosition(), [name, 360, 280]);
    await render(2);
    assert.deepEqual(labelPosition(), [name, 120, 360]);
  } finally {
    await act(async () => root.unmount());
    host.remove();
  }
});
