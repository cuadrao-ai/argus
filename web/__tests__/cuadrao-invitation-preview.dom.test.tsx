import { assertDialogSheetFit } from "./helpers/assert-dialog-sheet-fit";
import assert from "node:assert/strict";
import { afterAll, beforeAll, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import { act, StrictMode, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import emailCases from "@cuadrao/shared/email-address-cases.json";
import type { PersonalInvitation, PersonalInvitationPage, PersonalInvitationSend, PersonalInvitationSource } from "@/lib/personal-invitations";

beforeAll(() => {
  GlobalRegistrator.register({ url: "http://localhost/biz", width: 1280, height: 900 });
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
});
afterAll(async () => { await GlobalRegistrator.unregister(); });
const click = async (node: Element | null | undefined) => { assert.ok(node); await act(async () => (node as HTMLElement).click()); };
const button = (text: string) => [...document.querySelectorAll("button")].find((node) => node.textContent === text);
const pageAnswer = (overrides: Partial<PersonalInvitationPage> = {}): PersonalInvitationPage => ({
  link: "https://app.example.test/i/real", sent: 0, joined: 0, history: [], next_cursor: null, ...overrides,
});
const refused = (code: string, status: number) => Object.assign(new Error(code), { code, status });
function fakeSource() {
  let rows: PersonalInvitation[] = [];
  const reads: (string | undefined)[] = [];
  const sends: PersonalInvitationSend[] = [];
  let release: (() => void) | null = null;
  let delayed = false;
  const source: PersonalInvitationSource = {
    read: async cursor => { reads.push(cursor); return pageAnswer({ sent: rows.length, history: rows }); },
    send: async input => {
      sends.push(input);
      if (delayed) await new Promise<void>(resolve => { release = resolve; });
      if (rows.some(row => row.email === input.email)) throw refused("personal_invite_email_duplicate", 409);
      rows = [{ id: String(rows.length + 1), email: input.email, status: "pending", created_at: "2026-12-23T16:00:00Z" }, ...rows];
      return pageAnswer({ sent: rows.length, history: rows });
    },
  };
  return { source, reads, sends, records: () => rows, delay: () => { delayed = true; }, finish: async () => { delayed = false; await act(async () => release?.()); } };
}
async function mount(width = 1280, language = "es-419", supplied?: PersonalInvitationSource, strict = false) {
  (window as unknown as { happyDOM: { setViewport: (size: { width: number; height: number }) => void } }).happyDOM.setViewport({ width, height: 900 });
  const { default: Preview } = await import("@/components/sidebar/CuadraoInvitation");
  const { I18nextProvider } = await import("react-i18next");
  const i18n = (await import("i18next")).default.createInstance();
  const es = (await import("@/public/locales/es-419/common.json")).default;
  const en = (await import("@/public/locales/en/common.json")).default;
  await i18n.init({ lng: language, resources: { "es-419": { translation: es }, en: { translation: en } }, interpolation: { escapeValue: false } });
  const host = document.createElement("div"); document.body.append(host);
  const opener = document.createElement("button"); opener.textContent = "Open"; document.body.append(opener); opener.focus();
  const returnFocusRef = { current: opener };
  const transport = fakeSource();
  function Harness() {
    const [open, setOpen] = useState(true);
    return <I18nextProvider i18n={i18n}>{open ? <Preview source={supplied ?? transport.source} onClose={() => setOpen(false)} returnFocusRef={returnFocusRef} /> : null}</I18nextProvider>;
  }
  const root = createRoot(host);
  await act(async () => root.render(strict ? <StrictMode><Harness /></StrictMode> : <Harness />));
  return { opener, ...transport, cleanup: async () => { await act(async () => root.unmount()); host.remove(); opener.remove(); } };
}
async function enter(value: string) {
  const input = document.querySelector<HTMLInputElement>('input[type="email"]'); assert.ok(input);
  await act(async () => { Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, value); input.dispatchEvent(new Event("input", { bubbles: true })); });
  return input;
}


for (const width of [1280, 390]) {
  test(`invitation history starts empty and preserves a draft at ${width}px`, async () => {
    const page = await mount(width);
    try {
      if (width === 390) assertDialogSheetFit();
      assert.equal(document.querySelector('[data-testid="referral-sent-count"]')?.textContent, "0");
      assert.equal(document.querySelector('[data-testid="referral-joined-count"]')?.textContent, "0");
      await enter("draft@example.test"); await click(button("Historial de invitaciones"));
      assert.match(document.body.textContent ?? "", /Tus invitaciones empiezan aquí/);
      assert.ok(document.activeElement === button("Volver a la invitación"));
      await click(button("Volver a la invitación"));
      assert.equal(document.querySelector<HTMLInputElement>('input[type="email"]')?.value, "draft@example.test");
      assert.ok(document.activeElement === button("Historial de invitaciones"));
    } finally { await page.cleanup(); }
  });
}

test("email validation and server sends update one pending row, reset and reject duplicates", async () => {
  const page = await mount();
  try {
    await enter("wrong"); await click(button("Enviar"));
    assert.equal(page.records().length, 0);
    assert.equal(document.querySelector('input[type="email"]')?.getAttribute("aria-invalid"), "true");
    page.delay();
    await enter("ANA@example.test"); await click(button("Enviar"));
    assert.equal(document.querySelector("form")?.getAttribute("aria-busy"), "true");
    assert.equal(document.querySelector<HTMLInputElement>('input[type="email"]')?.readOnly, true);
    await page.finish();
    assert.equal(page.records().length, 1); assert.equal(page.records()[0].status, "pending");
    assert.equal(document.querySelector('[data-testid="referral-sent-count"]')?.textContent, "1");
    assert.equal(document.querySelector('[data-testid="referral-joined-count"]')?.textContent, "0");
    assert.equal(document.querySelector<HTMLInputElement>('input[type="email"]')?.value, "");
    assert.ok(document.activeElement === document.querySelector('input[type="email"]'));
    await enter("ana@example.test"); await click(button("Enviar"));
    assert.match(document.body.textContent ?? "", /Ya invitaste a este correo/);
    assert.equal(page.records().length, 1);
    await click(button("Historial de invitaciones"));
    assert.match(document.body.textContent ?? "", /ana@example.test/);
    assert.match(document.body.textContent ?? "", /Pendiente de aceptación/);
  } finally { await page.cleanup(); }
});

test("English copy and Escape return to the account trigger", async () => {
  const page = await mount(1280, "en");
  try {
    assert.match(document.body.textContent ?? "", /Invite to Cuadrao/);
    assert.match(document.body.textContent ?? "", /This invitation does not give access to your businesses/);
    await act(async () => document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true })));
    assert.ok(document.querySelector('[role="dialog"]') === null);
    assert.ok(document.activeElement === page.opener);
  } finally { await page.cleanup(); }
});

test("clipboard failure leaves the link selected and gives a visible correction", async () => {
  const page = await mount();
  const original = navigator.clipboard.writeText;
  Object.defineProperty(navigator.clipboard, "writeText", { configurable: true, value: async () => { throw new Error("denied"); } });
  try {
    await click(button("Copiar"));
    const link = document.querySelector<HTMLInputElement>('input[readonly]'); assert.ok(link);
    assert.ok(document.activeElement === link);
    assert.equal(link.selectionStart, 0); assert.equal(link.selectionEnd, link.value.length);
    assert.match(document.body.textContent ?? "", /Selecciona el enlace y cópialo manualmente/);
    Object.defineProperty(navigator.clipboard, "writeText", { configurable: true, value: async () => {} });
    await click(button("Copiar"));
    assert.doesNotMatch(document.body.textContent ?? "", /Selecciona el enlace y cópialo manualmente/);
  } finally { Object.defineProperty(navigator.clipboard, "writeText", { configurable: true, value: original }); await page.cleanup(); }
});


test("header and profile entries share history and restore their own focus", async () => {
  const previousFetch = globalThis.fetch;
  globalThis.fetch = (async () => Response.json({ user: { id: "inviter", email: "owner@example.test" }, available: false })) as typeof fetch;
  (window as unknown as { happyDOM: { setViewport: (size: { width: number; height: number }) => void } }).happyDOM.setViewport({ width: 1280, height: 900 });
  const { default: ProfileMenu } = await import("@/components/sidebar/ProfileMenu");
  const { ChatWorkspaceProvider } = await import("@/components/chat/ChatWorkspace");
  const { I18nextProvider } = await import("react-i18next");
  const i18n = (await import("i18next")).default.createInstance();
  const es = (await import("@/public/locales/es-419/common.json")).default;
  await i18n.init({ lng: "es-419", resources: { "es-419": { translation: es } } });
  const host = document.createElement("div"); document.body.append(host);
  const root = createRoot(host);
  const transport = fakeSource();
  function Harness() {
    const anchorRef = useRef<HTMLButtonElement>(null);
    const [menuOpen, setMenuOpen] = useState(false);
    const [request, setRequest] = useState<import("@/components/sidebar/ProfileMenu").InvitationOpenRequest | null>(null);
    return <I18nextProvider i18n={i18n}><ChatWorkspaceProvider value={{ conversationSurface: "business" } as import("@/components/chat/ChatWorkspace").ChatWorkspace}>
      <button onClick={(event) => { const trigger = event.currentTarget; setRequest((previous) => ({ id: (previous?.id ?? 0) + 1, trigger })); }}>Header invite</button>
      <button ref={anchorRef} onClick={() => setMenuOpen(true)}>Profile trigger</button>
      <ProfileMenu isOpen={menuOpen} onClose={() => setMenuOpen(false)} onLogout={() => {}} anchorRef={anchorRef} placement="header" invitationOpenRequest={request} invitationSource={transport.source} />
    </ChatWorkspaceProvider></I18nextProvider>;
  }
  try {
    await act(async () => root.render(<Harness />));
    const header = button("Header invite"); const profile = button("Profile trigger");
    assert.equal(transport.reads.length, 0);
    await click(header);
    assert.equal(transport.reads.length, 1);
    assert.equal(document.querySelectorAll('[data-testid="cuadrao-invitation-dialog"]').length, 1);
    await enter("one@example.test"); await click(button("Enviar"));
    await act(async () => document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true })));
    assert.ok(document.activeElement === header);
    assert.ok(document.querySelector('[data-testid="cuadrao-invitation-dialog"]') === null);
    profile!.focus(); await click(profile); await click(button("Invitar a Cuadrao"));
    assert.equal(transport.reads.length, 2);
    assert.equal(document.querySelector('[data-testid="referral-sent-count"]')?.textContent, "1");
    await click(button("Historial de invitaciones"));
    assert.match(document.body.textContent ?? "", /one@example.test/);
    await act(async () => document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true })));
    assert.ok(document.activeElement === profile);
    await click(header);
    assert.equal(document.querySelector('[data-testid="referral-sent-count"]')?.textContent, "1");
  } finally {
    await act(async () => root.unmount()); host.remove();
    globalThis.fetch = previousFetch;
  }
});


test("opening the invitation window reads the authoritative answer once", async () => {
  let reads = 0;
  const source: PersonalInvitationSource = {
    read: async () => { reads++; return pageAnswer({ sent: 47, joined: 11 }); },
    send: async () => { throw new Error("not expected"); },
  };
  const page = await mount(1280, "es-419", source, true);
  try {
    assert.equal(reads, 1);
    assert.equal(document.querySelector<HTMLInputElement>('input[readonly]')?.value, "https://app.example.test/i/real");
    assert.equal(document.querySelector('[data-testid="referral-sent-count"]')?.textContent, "47");
    assert.equal(document.querySelector('[data-testid="referral-joined-count"]')?.textContent, "11");
  } finally { await page.cleanup(); }
});

test("loading holds both commands and a failed read retries exactly once", async () => {
  let reject!: (error: Error) => void;
  let reads = 0;
  const source: PersonalInvitationSource = {
    read: () => { reads++; return reads === 1 ? new Promise((_, no) => { reject = no; }) : Promise.resolve(pageAnswer()); },
    send: async () => { throw new Error("not expected"); },
  };
  const page = await mount(390, "es-419", source);
  try {
    assert.equal(reads, 1);
    assert.equal(button("Copiar")?.disabled, true);
    assert.equal(button("Enviar")?.disabled, true);
    assert.ok(document.querySelector('[data-testid="business-skeleton-shimmer"]'));
    await act(async () => reject(new Error("offline")));
    assert.match(document.querySelector('[role="alert"]')?.textContent ?? "", /No pudimos cargar tus invitaciones/);
    await click(button("Reintentar"));
    assert.equal(reads, 2);
    assert.equal(button("Copiar")?.disabled, false);
    assert.equal(button("Enviar")?.disabled, false);
    assert.equal(document.querySelector('[data-testid="referral-sent-count"]')?.textContent, "0");
  } finally { await page.cleanup(); }
});

test("the next history page is loaded with one opaque cursor and keeps the draft", async () => {
  const reads: (string | undefined)[] = [];
  const row = (n: number): PersonalInvitation => ({id: String(n), email: `p${n}@example.test`, created_at: "2026-12-23T16:00:00Z", status: n === 21 ? "joined" : "pending"});
  const source: PersonalInvitationSource = { read: async cursor => { reads.push(cursor); return pageAnswer({
    sent: 21, joined: 4, history: cursor ? [row(21)] : Array.from({ length: 20 }, (_, i) => row(i + 1)), next_cursor: cursor ? null : "opaque/+" });
  }, send: async () => { throw new Error("not expected"); } };
  const page = await mount(1280, "es-419", source);
  try {
    await enter("draft@example.test");
    await click(button("Historial de invitaciones"));
    assert.equal(document.querySelectorAll('[data-testid="cuadrao-invitation-content"] li').length, 20);
    assert.deepEqual(reads, [undefined]);
    await click(button("Cargar más"));
    assert.equal(document.querySelectorAll('[data-testid="cuadrao-invitation-content"] li').length, 21);
    assert.deepEqual(reads, [undefined, "opaque/+"]);
    assert.match(document.body.textContent ?? "", /Se unió a Cuadrao/);
    await click(button("Volver a la invitación"));
    assert.equal(document.querySelector<HTMLInputElement>('input[type="email"]')?.value, "draft@example.test");
  } finally { await page.cleanup(); }
});

for (const [code, status, word, retained] of [
  ["personal_invite_sender_limit", 429, "Llegaste al límite de invitaciones de hoy.", false],
  ["personal_invite_send_failed", 429, "No pudimos enviar la invitación.", false],
  ["personal_invite_send_failed", 502, "No pudimos enviar la invitación.", false],
  ["personal_invite_send_failed", 503, "No pudimos enviar la invitación.", true],
  ["network", 0, "No pudimos enviar la invitación.", true],
] as const) {
  test(`failure ${status} ${code} preserves the draft and ${retained ? "reuses" : "replaces"} the command key`, async () => {
    const sent: PersonalInvitationSend[] = [];
    const source: PersonalInvitationSource = {
      read: async () => pageAnswer(),
      send: async (request) => {
        sent.push(request);
        if (sent.length === 1 || retained) throw status ? refused(code, status) : new Error("offline");
        return pageAnswer({ sent: 1 });
      },
    };
    const page = await mount(1280, "es-419", source);
    try {
      await enter("draft@example.test"); await click(button("Enviar"));
      assert.match(document.querySelector('[role="alert"]')?.textContent ?? "", new RegExp(word));
      assert.equal(document.querySelector<HTMLInputElement>('input[type="email"]')?.value, "draft@example.test");
      assert.equal(document.querySelector('[data-testid="referral-sent-count"]')?.textContent, "0");
      await click(button("Enviar"));
      assert.equal(sent.length, 2);
      assert.equal(sent[0].idempotency_key === sent[1].idempotency_key, retained);
      assert.equal(sent[0].language, "es-419");
      assert.equal(document.querySelector('[data-testid="referral-sent-count"]')?.textContent, retained ? "0" : "1");
    } finally { await page.cleanup(); }
  });
}

test("a public invitation request gives the same accepted words and sends its opaque code", async () => {
  const previousFetch = globalThis.fetch;
  const calls: unknown[] = [];
  globalThis.fetch = (async (url, init) => {
    assert.equal(new URL(String(url)).pathname, "/api/v1/auth/access-requests");
    calls.push(JSON.parse(String(init?.body)));
    return Response.json({ accepted: true }, { status: 202 });
  }) as typeof fetch;
  const { default: RequestAccess } = await import("@/components/auth/RequestAccess");
  const { I18nextProvider } = await import("react-i18next");
  const i18n = (await import("i18next")).default.createInstance();
  const es = (await import("@/public/locales/es-419/common.json")).default;
  await i18n.init({ lng: "es-419", resources: { "es-419": { translation: es } } });
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  try {
    await act(async () => root.render(<I18nextProvider i18n={i18n}><RequestAccess embedded invitationCode="opaque-link" onShowLogin={() => {}} onShowSignup={() => {}} /></I18nextProvider>));
    await enter("person@example.test");
    await click(button("Solicitar acceso"));
    assert.deepEqual(calls, [{ email: "person@example.test", language: "es-419", invitation_code: "opaque-link" }]);
    assert.match(document.querySelector('[role="status"]')?.textContent ?? "", /Solicitud recibida/);
  } finally { await act(async () => root.unmount()); host.remove(); globalThis.fetch = previousFetch; }
});

test("personal invitation API source sends no Business grant and one request for each command", async () => {
  const previousFetch = globalThis.fetch;
  const previousMock = process.env.NEXT_PUBLIC_MOCK_AUTH;
  const calls: { path: string; query: string | null; method?: string; body: string | null; grant: string | null }[] = [];
  process.env.NEXT_PUBLIC_MOCK_AUTH = "true";
  const { personalInvitationSource } = await import("@/lib/personal-invitations");
  const { setChosenGrant } = await import("@/lib/business-grant");
  setChosenGrant("some-other-business");
  globalThis.fetch = (async (input, init) => {
    const url = new URL(String(input));
    calls.push({ path: url.pathname, query: url.searchParams.get("cursor"), method: init?.method, body: typeof init?.body === "string" ? init.body : null, grant: new Headers(init?.headers).get("X-Business-Grant") });
    return Response.json(pageAnswer({ sent: 9 }));
  }) as typeof fetch;
  try {
    const source = personalInvitationSource("test-owner");
    assert.equal((await source.read()).sent, 9);
    await source.read("opaque/+");
    const command = { email: "user@example.test", language: "en" as const, idempotency_key: crypto.randomUUID() };
    await source.send(command);
    assert.equal(calls.length, 3);
    assert.ok(calls.every(call => call.path === "/api/v1/personal-invitations" && call.grant === null));
    assert.equal(calls[0].query, null);
    assert.equal(calls[1].query, "opaque/+");
    assert.equal(calls[2].method, "POST");
    assert.deepEqual(JSON.parse(calls[2].body!), command);
  } finally {
    setChosenGrant(null);
    globalThis.fetch = previousFetch;
    if (previousMock === undefined) delete process.env.NEXT_PUBLIC_MOCK_AUTH;
    else process.env.NEXT_PUBLIC_MOCK_AUTH = previousMock;
  }
});

test("a server address refusal stays on the email field and the sample window uses no transport", async () => {
  const source: PersonalInvitationSource = {
    read: async () => pageAnswer(),
    send: async () => { throw refused("personal_invite_email_invalid", 422); },
  };
  const page = await mount(390, "es-419", source);
  try {
    await enter("syntactically@example.test");
    await click(button("Enviar"));
    assert.equal(document.querySelector('input[type="email"]')?.getAttribute("aria-invalid"), "true");
    assert.equal(document.querySelector('[data-testid="referral-sent-count"]')?.textContent, "0");
  } finally { await page.cleanup(); }

  const previousFetch = globalThis.fetch;
  const paths: string[] = [];
  globalThis.fetch = (async (input) => { paths.push(String(input)); throw new Error("sample network call"); }) as typeof fetch;
  const { createSamplePersonalInvitationsSource } = await import("@/lib/personal-invitations-sample");
  const sample = createSamplePersonalInvitationsSource();
  try {
    const opening = await sample.read();
    const attempt = { email: "sample@example.test", language: "en" as const, idempotency_key: "sample-command" };
    assert.equal((await sample.send(attempt)).sent, 1);
    assert.equal((await sample.send(attempt)).sent, 1);
    const reopening = await sample.read();
    assert.equal(opening.link, reopening.link);
    assert.equal(reopening.sent, 1);
    assert.deepEqual(paths, []);
  } finally { globalThis.fetch = previousFetch; }
});

test("invitation submission respects every shared single-address case", async () => {
  const page = await mount();
  try {
    for (const [address, valid] of Object.entries(emailCases)) {
      const before = page.sends.length;
      await enter(address);
      await click(button("Enviar"));
      assert.equal(page.sends.length - before, Number(valid), address);
      assert.equal(document.querySelector('input[type="email"]')?.getAttribute("aria-invalid") === "true", !valid, address);
    }
  } finally { await page.cleanup(); }
});

for (const width of [390, 1280]) {
  test(`the accepted invitation is confirmed inside its open window at ${width}px`, async () => {
    const page = await mount(width);
    try {
      await enter("persona@example.test");
      await click(button("Enviar"));
      const message = document.querySelector('[data-testid="cuadrao-invitation-content"] [data-testid="personal-invitation-confirmation"]');
      assert.equal(message?.textContent, "Invitación enviada a persona@example.test.");
      assert.equal(document.querySelectorAll('[data-testid="personal-invitation-confirmation"]').length, 1);
      await enter("other@example.test");
      assert.equal(document.querySelectorAll('[data-testid="personal-invitation-confirmation"]').length, 0);
    } finally { await page.cleanup(); }
  });
}
