import assert from "node:assert/strict";
import { afterAll, afterEach, beforeAll, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import { createInstance } from "i18next";
import { I18nextProvider } from "react-i18next";
import { ChatWorkspaceProvider, type ChatWorkspace } from "@/components/chat/ChatWorkspace";
import spanish from "@/public/locales/es-419/common.json";

const originalFetch = globalThis.fetch;
const originalMockAuth = process.env.NEXT_PUBLIC_MOCK_AUTH;
const sent: { url: string; body: unknown }[] = [];
let feedbackStatus = 429;

beforeAll(() => {
  GlobalRegistrator.register({ url: "http://localhost" });
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  process.env.NEXT_PUBLIC_MOCK_AUTH = "true";
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (!url.endsWith("/feedback")) return Response.json({});
    sent.push({ url, body: JSON.parse(String(init?.body)) });
    if (feedbackStatus === 200) return Response.json({ success: true });
    return Response.json({ code: feedbackStatus === 429 ? "too_many_requests" : "http_error", status: feedbackStatus }, { status: feedbackStatus });
  }) as typeof fetch;
});
afterEach(() => {
  sent.length = 0;
  document.body.innerHTML = "";
});
afterAll(async () => {
  globalThis.fetch = originalFetch;
  if (originalMockAuth === undefined) delete process.env.NEXT_PUBLIC_MOCK_AUTH;
  else process.env.NEXT_PUBLIC_MOCK_AUTH = originalMockAuth;
  await GlobalRegistrator.unregister();
});

async function sendFeedback(status: number) {
  feedbackStatus = status;
  const { act } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const { default: FeedbackDialog } = await import("@/components/feedback/FeedbackDialog");
  const i18n = createInstance();
  await i18n.init({ lng: "es-419", resources: { "es-419": { translation: spanish } } });
  const host = document.createElement("div");
  document.body.appendChild(host);
  const root = createRoot(host);
  const workspace = { conversationSurface: "business" } as ChatWorkspace;
  await act(async () => root.render(
    <I18nextProvider i18n={i18n}><ChatWorkspaceProvider value={workspace}>
      <FeedbackDialog isOpen onClose={() => {}} type="general" context={{ surface: "sidebar" }} />
    </ChatWorkspaceProvider></I18nextProvider>,
  ));
  const field = document.querySelector("textarea") as HTMLTextAreaElement;
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")!.set!.call(field, "La bandeja tarda en abrir.");
    field.dispatchEvent(new Event("input", { bubbles: true }));
  });
  await act(async () => (document.querySelector("form") as HTMLFormElement).requestSubmit());
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });
  return { unmount: () => act(async () => root.unmount()) };
}

const alertText = () => document.querySelector('[role="alert"] p')?.textContent ?? "";
const retry = () => [...document.querySelectorAll("button")].find((item) => item.textContent?.trim() === spanish.common.retry);

test("a refused send says to wait, in the sign-in words under a feedback key, and offers no Retry", async () => {
  const { unmount } = await sendFeedback(429);

  assert.ok(sent.length === 1, "one send reached the API");
  const said = alertText();
  assert.ok(said === spanish.feedback.error_too_many_requests, `the alert says ${said}`);
  assert.ok(said === spanish.auth.errors.too_many_requests, "the words are the sign-in words");
  assert.ok(retry() === undefined, "Retry would get the same answer");
  await unmount();
});

test("any other failure keeps the generic error and its Retry", async () => {
  const { unmount } = await sendFeedback(503);

  const said = alertText();
  assert.ok(said === spanish.feedback.error, `the alert says ${said}`);
  assert.ok(retry() !== undefined, "Retry is offered");
  await unmount();
});

test("the dialog sends its caller's context as is, for the API to accept or refuse", async () => {
  const { unmount } = await sendFeedback(200);

  const [request] = sent;
  assert.ok(request !== undefined, "one send reached the API");
  assert.deepEqual(request.body, { type: "general", message: "La bandeja tarda en abrir.", context: { surface: "sidebar", tags: [] } });
  await unmount();
});
