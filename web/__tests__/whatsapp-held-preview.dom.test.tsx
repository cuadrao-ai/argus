import assert from "node:assert/strict";
import { test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";

test("held photo thumbnails load on visibility or first open, then restore focus on every dismissal", async () => {
  GlobalRegistrator.register({ url: "http://localhost" });
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  Object.defineProperty(HTMLElement.prototype, "offsetParent", { configurable: true, get() { return this.parentElement; } });

  const { act, StrictMode } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const { WhatsAppHeldFilePreview } = await import("@/components/settings/WhatsAppHeldFilePreview");
  const { I18nextProvider } = await import("react-i18next");
  const i18n = (await import("i18next")).default.createInstance();
  await i18n.init({ lng: "es-419", resources: { "es-419": { translation: (await import("@/public/locales/es-419/common.json")).default } } });
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  const previousFetch = globalThis.fetch;
  const previousAuth = process.env.NEXT_PUBLIC_MOCK_AUTH;
  process.env.NEXT_PUBLIC_MOCK_AUTH = "true";
  const previousObserver = globalThis.IntersectionObserver;
  const visible = new Map<Element, () => void>();
  globalThis.IntersectionObserver = class extends IntersectionObserver {
    constructor(private callback: IntersectionObserverCallback) { super(callback); }
    observe(element: Element) {
      visible.set(element, () => this.callback([{ target: element, isIntersecting: true } as IntersectionObserverEntry], this));
    }
  };
  const requests: string[] = [];
  const previewUrl = "/api/v1/whatsapp/held-files/synthetic/preview";
  globalThis.fetch = (async (input: string | URL | Request) => {
    requests.push(new URL(String(input), location.origin).pathname);
    return new Response(new Blob(["synthetic"], { type: "image/png" }));
  }) as typeof fetch;
  try {
    await act(async () => root.render(<StrictMode><I18nextProvider i18n={i18n}><WhatsAppHeldFilePreview
      id="synthetic" mediaType="image/png" previewUrl={previewUrl}
    ><span>El documento no trae RNC del comprador</span></WhatsAppHeldFilePreview><WhatsAppHeldFilePreview
      id="visible" mediaType="image/jpeg" previewUrl="/api/v1/whatsapp/held-files/visible/preview"
    ><span>Sin leer</span></WhatsAppHeldFilePreview></I18nextProvider></StrictMode>));
    const thumb = host.querySelector<HTMLButtonElement>('button[aria-label="Vista previa"]')!;
    const title = host.querySelector<HTMLButtonElement>('button[tabindex="-1"]')!;
    assert.equal(title.textContent, "El documento no trae RNC del comprador");
    assert.deepEqual(requests, []);
    const visibleThumb = host.querySelectorAll<HTMLButtonElement>('button[aria-label="Vista previa"]')[1];
    await act(async () => visible.get(visibleThumb)!());
    assert.deepEqual(requests, ["/api/v1/whatsapp/held-files/visible/preview"]);
    for (const [trigger, exit] of [[title, "f"], [thumb, "Escape"], [thumb, "button"]] as const) {
      await act(async () => { trigger.focus(); trigger.click(); });
      await act(async () => { await new Promise(resolve => setTimeout(resolve, 30)); });
      const dialog = document.querySelector<HTMLElement>('[role="dialog"][aria-label="Documento original"]')!;
      assert.ok(dialog?.querySelector('[data-fit="fit-page"]'));
      const close = dialog.querySelector<HTMLButtonElement>('button[aria-label="Salir de pantalla completa"]')!;
      assert.ok(document.activeElement === close);
      await act(async () => {
        if (exit === "button") close.click();
        else close.dispatchEvent(new KeyboardEvent("keydown", { key: exit, bubbles: true, cancelable: true }));
      });
      assert.ok(document.querySelector('[role="dialog"]') === null);
      assert.ok(document.activeElement === thumb);
    }
    assert.deepEqual(requests, ["/api/v1/whatsapp/held-files/visible/preview", previewUrl]);
  } finally {
    await act(async () => root.unmount());
    host.remove();
    globalThis.fetch = previousFetch;
    globalThis.IntersectionObserver = previousObserver;
    if (previousAuth === undefined) delete process.env.NEXT_PUBLIC_MOCK_AUTH;
    else process.env.NEXT_PUBLIC_MOCK_AUTH = previousAuth;
    await GlobalRegistrator.unregister();
  }
});

async function mountHeldPreview(mediaType: string, respond: () => Promise<Response>) {
  GlobalRegistrator.register({ url: "http://localhost" });
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  Object.defineProperty(HTMLElement.prototype, "offsetParent", { configurable: true, get() { return this.parentElement; } });
  const { act } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const { WhatsAppHeldFilePreview } = await import("@/components/settings/WhatsAppHeldFilePreview");
  const { SKELETON_DELAY_MS } = await import("@/components/business-app/business-skeletons");
  const { I18nextProvider } = await import("react-i18next");
  const i18n = (await import("i18next")).default.createInstance();
  await i18n.init({ lng: "es-419", resources: { "es-419": { translation: (await import("@/public/locales/es-419/common.json")).default } } });
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  const previousFetch = globalThis.fetch;
  const previousAuth = process.env.NEXT_PUBLIC_MOCK_AUTH;
  process.env.NEXT_PUBLIC_MOCK_AUTH = "true";
  globalThis.fetch = (async () => respond()) as typeof fetch;
  await act(async () => root.render(<I18nextProvider i18n={i18n}><WhatsAppHeldFilePreview
    id="synthetic" mediaType={mediaType} previewUrl="/api/v1/whatsapp/held-files/synthetic/preview"
  ><span>El documento no trae RNC del comprador</span></WhatsAppHeldFilePreview></I18nextProvider>));
  const thumb = host.querySelector<HTMLButtonElement>('button[aria-label="Vista previa"]')!;
  const title = host.querySelector<HTMLButtonElement>('button[tabindex="-1"]')!;
  const row = thumb.parentElement!;
  return {
    act, host, thumb, row,
    keepsItsTwoChildren() {
      const inFlow = Array.from(row.children).filter(child => !child.hasAttribute("hidden") && !child.classList.contains("sr-only"));
      return inFlow.length === 2 && inFlow[0] === thumb && inFlow[1] === title;
    },
    pastSkeletonDelay: () => act(async () => { await new Promise(resolve => setTimeout(resolve, SKELETON_DELAY_MS + 50)); }),
    async unmount() {
      await act(async () => root.unmount());
      host.remove();
      globalThis.fetch = previousFetch;
      if (previousAuth === undefined) delete process.env.NEXT_PUBLIC_MOCK_AUTH;
      else process.env.NEXT_PUBLIC_MOCK_AUTH = previousAuth;
      await GlobalRegistrator.unregister();
    },
  };
}

test("a held file row keeps its two children and pulses its thumbnail while the preview loads", async () => {
  let arrive!: (response: Response) => void;
  const view = await mountHeldPreview("application/pdf", () => new Promise<Response>(resolve => { arrive = resolve; }));
  try {
    assert.ok(view.keepsItsTwoChildren());
    assert.ok(!view.thumb.className.includes("animate-pulse"));
    await view.act(async () => view.thumb.click());
    await view.pastSkeletonDelay();
    assert.ok(view.keepsItsTwoChildren());
    assert.ok(view.thumb.className.includes("motion-safe:animate-pulse"));
    assert.equal(view.host.querySelector('[role="status"]')?.textContent, "Cargando");
    await view.act(async () => {
      arrive(new Response(new Blob(["%PDF-1.4"], { type: "application/pdf" })));
      await new Promise(resolve => setTimeout(resolve, 30));
    });
    assert.ok(view.keepsItsTwoChildren());
    assert.ok(!view.thumb.className.includes("animate-pulse"));
    assert.ok(view.host.querySelector('[role="status"]') === null);
  } finally {
    await view.unmount();
  }
});

test("a failed held file preview puts its error and retry below the row, and the retry opens the file", async () => {
  let requests = 0;
  const view = await mountHeldPreview("image/png", async () => {
    requests += 1;
    if (requests === 1) throw new TypeError("synthetic network failure");
    return new Response(new Blob(["synthetic"], { type: "image/png" }));
  });
  try {
    assert.ok(view.keepsItsTwoChildren());
    await view.act(async () => view.thumb.click());
    await view.pastSkeletonDelay();
    const alert = view.host.querySelector<HTMLElement>('[role="alert"]')!;
    assert.equal(alert.textContent, "No pudimos abrir el documento original con tu acceso actual.");
    const retry = Array.from(view.host.querySelectorAll("button")).find(button => button.textContent === "Intentar abrir de nuevo")!;
    assert.ok(!view.row.contains(alert));
    assert.ok(!view.row.contains(retry));
    assert.ok(view.row.compareDocumentPosition(alert) & Node.DOCUMENT_POSITION_FOLLOWING);
    assert.ok(view.keepsItsTwoChildren());
    assert.ok(alert.className.includes("text-[#9e2f39]"));
    assert.ok(!view.thumb.className.includes("animate-pulse"));
    await view.act(async () => {
      retry.click();
      await new Promise(resolve => setTimeout(resolve, 30));
    });
    assert.equal(requests, 2);
    assert.ok(view.host.querySelector('[role="alert"]') === null);
    assert.ok(document.querySelector('[role="dialog"][aria-label="Documento original"]'));
    assert.ok(view.keepsItsTwoChildren());
  } finally {
    await view.unmount();
  }
});
