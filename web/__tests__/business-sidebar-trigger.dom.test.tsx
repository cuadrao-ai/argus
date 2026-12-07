import assert from "node:assert/strict";
import { afterAll, beforeAll, mock, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import { act } from "react";
import { createRoot } from "react-dom/client";
import { createInstance } from "i18next";
import { I18nextProvider } from "react-i18next";
import { ChatWorkspaceProvider, type ChatWorkspace } from "@/components/chat/ChatWorkspace";
import es from "@/public/locales/es-419/common.json";

const router = { replace() {} };
mock.module("next/navigation", () => ({ useRouter: () => router }));
mock.module("@/lib/argus-api", () => ({
  getMe: async () => ({ user: { id: "member", language: "es" } }),
}));
const originalFetch = globalThis.fetch;
beforeAll(() => {
  GlobalRegistrator.register({ url: "http://localhost/biz", width: 390 });
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
});
afterAll(async () => { await GlobalRegistrator.unregister(); });

test("the phone sidebar button keeps its keyboard focus ring when the member has no Business", async () => {
  const { default: BusinessWorkspaceView } = await import("@/components/business-app/BusinessWorkspaceView");
  const i18n = createInstance();
  await i18n.init({ lng: "es-419", resources: { "es-419": { translation: es } } });
  const empty = () => null;
  const workspace = {
    id: "business", chatAvailable: false, conversationSurface: "business", initialView: "workspace",
    sidebarNav: empty, sidebarFooter: empty, headerLeading: empty, headerActions: empty,
    panel: empty, onShellChange: empty,
  } as ChatWorkspace;
  globalThis.fetch = async input => String(input).endsWith("/me")
    ? Response.json({ user: { id: "member", language: "es" } }) : Response.json({}, {status: 404});
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  try {
    await act(async () => root.render(<I18nextProvider i18n={i18n}><ChatWorkspaceProvider value={workspace}>
      <BusinessWorkspaceView />
    </ChatWorkspaceProvider></I18nextProvider>));
    const button = host.querySelector<HTMLButtonElement>('[data-testid="chat-shell-menu-trigger"]');
    assert.ok(button !== null, "the no-Business phone header offers the sidebar");
    assert.equal(button.getAttribute("aria-haspopup"), "dialog");
    for (const style of ["focus-visible:ring-[0.125rem]", "focus-visible:ring-black/25", "dark:focus-visible:ring-white/30"]) {
      assert.ok(button.classList.contains(style), style);
    }
    await act(async () => button.click());
    assert.ok(document.querySelector('[role="dialog"]') !== null, "the button opens the drawer");
  } finally {
    await act(async () => root.unmount());
    host.remove();
    globalThis.fetch = originalFetch;
  }
});
