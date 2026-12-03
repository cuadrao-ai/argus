import { afterAll, beforeAll, describe, expect, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import { act, StrictMode, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import i18next from "i18next";
import { I18nextProvider } from "react-i18next";
import FullscreenLoading, { FullscreenLoadingBoundary } from "../components/FullscreenLoading";
import ConversationRetrievalState, { ConversationRetrievalAnnouncement, InitialConversationRetrievalState } from "../components/chat/ConversationRetrievalState";
import { LoadingRows } from "../components/business-app/business-ui";
import en from "../public/locales/en/common.json";
import es from "../public/locales/es-419/common.json";

beforeAll(() => {
  GlobalRegistrator.register({ url: "http://localhost/biz" });
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
});
afterAll(async () => { await GlobalRegistrator.unregister(); });

async function mount(node: ReactNode, language = "es-419") {
  const i18n = i18next.createInstance();
  await i18n.init({ lng: language, resources: { en: { translation: en }, "es-419": { translation: es } } });
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  await act(async () => root.render(<I18nextProvider i18n={i18n}>{node}</I18nextProvider>));
  return {
    host,
    render: async (node: ReactNode) => { await act(async () => root.render(<I18nextProvider i18n={i18n}>{node}</I18nextProvider>)); },
    close: async () => { await act(async () => root.unmount()); host.remove(); },
  };
}

describe("Business loading presentation", () => {
  test("a completed fast load never displays or announces a loading indicator", async () => {
    const view = await mount(<InitialConversationRetrievalState business />);
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 100)); });
    expect(view.host.textContent).toBe("");
    expect(view.host.querySelector('[role="status"]') === null).toBe(true);
    expect(view.host.querySelector("img") === null).toBe(true);
    await view.close();
    await new Promise((resolve) => setTimeout(resolve, 230));
    expect(document.querySelector('[data-testid="fullscreen-loading"]') === null).toBe(true);
  });

  test("a slow full-page load shows the logo and one hidden Spanish announcement", async () => {
    const view = await mount(<InitialConversationRetrievalState business />);
    expect(view.host.textContent).toBe("");
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 320)); });
    expect(view.host.querySelector("p") === null).toBe(true);
    const status = view.host.querySelector('[role="status"]');
    expect(status?.textContent).toBe("Cargando...");
    expect(status?.getAttribute("aria-live")).toBe("polite");
    expect(view.host.querySelectorAll('[role="status"]').length).toBe(1);
    expect(view.host.textContent).not.toContain("Argus");
    expect(view.host.querySelector("img")?.getAttribute("width")).toBe("240");
    expect(status?.className).toBe("sr-only");
    await view.close();
  });

  test("a new loading episode starts with a fresh delay", async () => {
    const first = await mount(<InitialConversationRetrievalState business />);
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 320)); });
    expect(first.host.querySelector("img")).not.toBeNull();
    await first.close();
    const next = await mount(<InitialConversationRetrievalState business />);
    expect(next.host.textContent).toBe("");
    await next.close();
  });

  test("English full-page loading keeps the existing common label", async () => {
    const view = await mount(<InitialConversationRetrievalState />, "en");
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 320)); });
    expect(view.host.querySelector('[role="status"]')?.textContent).toBe(en.common.loading);
    await view.close();
  });

  test("cold conversation loading uses the same Spanish presentation", async () => {
    const view = await mount(<><ConversationRetrievalAnnouncement business /><ConversationRetrievalState business state="loading" /></>);
    expect(view.host.querySelector("p")?.textContent).toBe("Cuadrando…");
    expect(view.host.querySelector('[role="status"]')?.textContent).toBe("Cargando Cuadrao");
    await view.close();
  });

  test("English and personal conversation labels retain their canonical copy", async () => {
    const english = await mount(<><ConversationRetrievalAnnouncement business /><ConversationRetrievalState business state="loading" /></>, "en");
    expect(english.host.querySelector("p")?.textContent).toBe(en.chat.opening_conversation);
    await english.close();
    const personal = await mount(<><ConversationRetrievalAnnouncement /><ConversationRetrievalState state="loading" /></>);
    expect(personal.host.querySelector("p")?.textContent).toBe(es.chat.opening_conversation);
    await personal.close();
  });

  for (const layout of ["rows", "overview"] as const) {
    test(`${layout} skeleton has one localized status and decorative reduced-motion placeholders`, async () => {
      const view = await mount(<LoadingRows rows={4} layout={layout} />);
      expect(view.host.querySelector('[role="status"]')?.getAttribute("aria-label")).toBe(es.common.loading);
      expect(view.host.querySelector('[aria-hidden="true"]')?.className).toContain("motion-reduce:animate-none");
      expect(view.host.querySelectorAll("button, input").length).toBe(0);
      expect(view.host.querySelector('[data-layout]')?.getAttribute("data-layout")).toBe(layout);
      expect(view.host.textContent).toBe("");
      await view.close();
    });
  }
});


describe("shared full-page loading boundary", () => {
  const loader = (host: HTMLElement) => host.querySelector('[data-testid="fullscreen-loading"]');
  const wait = async (milliseconds: number) => {
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, milliseconds)); });
  };
  const episode = (pending: boolean, key = "first") => (
    <StrictMode>
      <FullscreenLoadingBoundary>
        {pending ? <FullscreenLoading key={key} /> : <main>Inicio</main>}
      </FullscreenLoadingBoundary>
    </StrictMode>
  );

  test("Strict Mode preserves a loader across a same-commit handoff and resets after ready", async () => {
    const view = await mount(episode(true));
    try {
      expect(loader(view.host) === null).toBe(true);
      await wait(320);
      const first = loader(view.host);
      expect(first).not.toBeNull();
      await view.render(episode(true, "second"));
      expect(loader(view.host) === first).toBe(true);
      expect(view.host.querySelectorAll('[role="status"]').length).toBe(1);
      await view.render(episode(false));
      expect(loader(view.host) === null).toBe(true);
      expect(view.host.querySelector("main")?.closest("[hidden]") === null).toBe(true);
      await view.render(episode(true, "third"));
      expect(loader(view.host) === null).toBe(true);
      await wait(100);
      expect(loader(view.host) === null).toBe(true);
      await wait(220);
      expect(loader(view.host)).not.toBeNull();
      expect(loader(view.host) !== first).toBe(true);
    } finally { await view.close(); }
  });

  test("multiple clients share one indicator until the last client finishes", async () => {
    const view = await mount(<FullscreenLoadingBoundary><FullscreenLoading key="first" /><FullscreenLoading key="second" /></FullscreenLoadingBoundary>);
    try {
      await wait(320);
      const first = loader(view.host);
      expect(first).not.toBeNull();
      expect(view.host.querySelectorAll('[role="status"]').length).toBe(1);
      await view.render(<FullscreenLoadingBoundary><FullscreenLoading key="second" /></FullscreenLoadingBoundary>);
      expect(loader(view.host) === first).toBe(true);
      await view.render(<FullscreenLoadingBoundary><main>Inicio</main></FullscreenLoadingBoundary>);
      expect(loader(view.host) === null).toBe(true);
    } finally { await view.close(); }
  });

  test("an unmounted pending boundary cannot leave an indicator in a later boundary", async () => {
    const view = await mount(episode(true));
    await wait(100);
    await view.close();
    await wait(220);
    expect(document.querySelector('[data-testid="fullscreen-loading"]') === null).toBe(true);
    const next = await mount(episode(true));
    try {
      expect(loader(next.host) === null).toBe(true);
      await wait(100);
      expect(loader(next.host) === null).toBe(true);
      await wait(220);
      expect(loader(next.host)).not.toBeNull();
    } finally { await next.close(); }
  });
});
