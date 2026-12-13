import assert from "node:assert/strict";
import { afterAll, afterEach, beforeAll, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import { createInstance } from "i18next";
import type { ComponentProps } from "react";
import { I18nextProvider } from "react-i18next";
import { ChatWorkspaceProvider, type ChatWorkspace } from "@/components/chat/ChatWorkspace";
import type FeedbackDialogComponent from "@/components/feedback/FeedbackDialog";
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

test("search feedback requires a topic, posts only the approved context, then shows the shared success view", async () => {
  const { act } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const { default: FeedbackDialog } = await import("@/components/feedback/FeedbackDialog");
  const english = (await import("@/public/locales/en/common.json")).default;
  const i18n = createInstance();
  await i18n.init({ lng: "es-419", resources: { "es-419": { translation: spanish }, en: { translation: english } } });
  const host = document.createElement("div");
  document.body.appendChild(host);
  const root = createRoot(host);
  const context = {
    business_id: "918f4ea0-7387-4800-ad84-0413005e94f1",
    query: "mandarina",
    scope: "inbox",
    records: [{ kind: "documents", id: "c4d00f23-1b67-47f1-92b4-d02440967b83" }],
  };
  const button = () => document.querySelector<HTMLButtonElement>('button[type="submit"]')!;
  const picker = () => document.querySelector<HTMLButtonElement>("[data-feedback-picker]")!;
  let respond: (response: Response) => void = () => undefined;
  const prior = globalThis.fetch;
  globalThis.fetch = ((url, init) => {
    sent.push({ url: String(url), body: JSON.parse(String(init?.body)) });
    return new Promise<Response>((resolve) => { respond = resolve; });
  }) as typeof fetch;
  try {
    await act(async () => root.render(<I18nextProvider i18n={i18n}><FeedbackDialog isOpen onClose={() => undefined} type="general" search={context} /></I18nextProvider>));
    assert.equal(button().disabled, true);
    await act(async () => picker().click());
    for (const [language, copy] of [["en", english], ["es-419", spanish]] as const) {
      await act(async () => { await i18n.changeLanguage(language); });
      assert.ok(document.body.textContent?.includes(copy.feedback.search.label));
      assert.ok(document.body.textContent?.includes(copy.feedback.search.attached));
      assert.equal(button().textContent?.trim(), copy.common.send);
      assert.equal(picker().textContent?.trim(), copy.feedback.search.placeholder);
      const options = [...document.querySelectorAll("[data-feedback-option]")].map((option) => option.textContent);
      assert.deepEqual(options, ["helpful", "missing", "confusing", "wrong_order", "slow", "missing_feature", "not_working", "other"].map((topic) => copy.feedback.search.topics[topic as keyof typeof copy.feedback.search.topics]));
      assert.ok(document.querySelector<HTMLAnchorElement>("a")?.textContent?.includes(copy.landing.privacy));
    }
    await act(async () => document.querySelector<HTMLButtonElement>('[data-feedback-option="missing"]')!.click());
    assert.equal(button().disabled, true);
    const details = document.querySelector("textarea")!;
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")!.set!.call(details, "Falta el gasto.");
      details.dispatchEvent(new Event("input", { bubbles: true }));
    });
    assert.equal(button().disabled, false);
    await act(async () => (document.querySelector("form") as HTMLFormElement).requestSubmit());
    assert.equal(button().getAttribute("aria-busy"), "true");
    assert.deepEqual(sent[0].body, { type: "search", message: "Falta el gasto.", context: { ...context, topic: "missing" } });
    await act(async () => respond(Response.json({ success: true })));
    assert.equal(document.querySelector("[data-feedback-sent]") !== null, true);
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 650)); });
    assert.ok(document.body.textContent?.includes(spanish.feedback.success_title));
    assert.ok(document.body.textContent?.includes(spanish.feedback.success_body));
    assert.equal(document.querySelector("img")?.getAttribute("width"), "168");
  } finally { await act(async () => root.unmount()); globalThis.fetch = prior; }
});


type FeedbackForm = Pick<ComponentProps<typeof FeedbackDialogComponent>, "type" | "rating" | "search">;

async function openFeedbackForm(props: FeedbackForm) {
  const { act } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const { default: FeedbackDialog } = await import("@/components/feedback/FeedbackDialog");
  const i18n = createInstance();
  await i18n.init({ lng: "es-419", resources: { "es-419": { translation: spanish } } });
  const host = document.createElement("div");
  document.body.appendChild(host);
  const root = createRoot(host);
  await act(async () => root.render(<I18nextProvider i18n={i18n}><FeedbackDialog isOpen onClose={() => {}} {...props} /></I18nextProvider>));
  return { act, unmount: () => act(async () => root.unmount()) };
}

for (const entry of ["report", "error"] as const) {
  for (const label of [spanish.feedback.bug.expected_field, spanish.feedback.bug.actual_field]) {
    test(`${entry} feedback counts and caps ${label} at 500`, async () => {
      const { act, unmount } = await openFeedbackForm({ type: entry === "report" ? "general" : "bug" });
      try {
        if (entry === "report") {
          await act(async () => document.querySelector<HTMLButtonElement>("[data-feedback-picker]")!.click());
          await act(async () => document.querySelector<HTMLButtonElement>('[data-feedback-option="bug"]')!.click());
        }
        const field = [...document.querySelectorAll("label")].find((node) => node.textContent === label)?.control;
        assert.ok(field instanceof HTMLTextAreaElement, "the answer has a labelled textarea");
        const counter = () => field.nextElementSibling?.textContent?.trim();
        const setValue = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")!.set!;
        assert.equal(counter(), "0/500");
        await act(async () => {
          setValue.call(field, "café");
          field.dispatchEvent(new Event("input", { bubbles: true }));
        });
        assert.equal(counter(), "4/500");
        await act(async () => {
          setValue.call(field, "a".repeat(501));
          field.dispatchEvent(new Event("input", { bubbles: true }));
        });
        assert.equal(field.value.length, 500);
        assert.equal(counter(), "500/500");
      } finally { await unmount(); }
    });
  }
}

const footerForms: ReadonlyArray<readonly [string, FeedbackForm]> = [
  ["general", { type: "general" }],
  ["bug", { type: "bug" }],
  ["feature", { type: "feature" }],
  ["rating", { type: "rating", rating: "negative" }],
  ["search", { type: "general", search: { business_id: "918f4ea0-7387-4800-ad84-0413005e94f1", query: "mandarina", records: [] } }],
];

for (const [name, props] of footerForms) {
  test(`${name} feedback has no retired footer`, async () => {
    const { unmount } = await openFeedbackForm(props);
    try {
      const text = document.body.textContent ?? "";
      assert.equal(text.includes("No se adjunta la conversación ni información de contacto."), false);
      assert.ok(![...document.querySelectorAll("button")].some((button) => button.textContent?.trim() === spanish.common.learn_more));
      assert.equal(text.includes(spanish.feedback.search.attached), name === "search");
    } finally { await unmount(); }
  });
}
