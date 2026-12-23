import assert from "node:assert/strict";
import { mock } from "bun:test";

process.env.NODE_ENV = "test";
Object.defineProperty(AbortSignal, "any", { value: undefined, configurable: true });
const sessions: unknown[] = [];
mock.module("@/lib/supabase-client", () => ({
  getSupabaseClient: () => ({
    auth: {
      setSession: async (session: unknown) => {
        sessions.push(session);
        return { data: { session: { user: { id: "synthetic-user" } } }, error: null };
      },
    },
  }),
}));
const { confirmSignupEmail } = await import("@/lib/email-otp");
const { loginWithEmail } = await import("@/lib/argus-api");
const { postPasswordAuth } = await import("@/lib/password-auth-request");
const payload = { email: "person@example.com", password: "synthetic-current" };
const answer = { user: { id: "synthetic-user" }, session: { access_token: "synthetic-access", refresh_token: "synthetic-refresh" } };
const scenario = process.argv[2];
const caller = new AbortController();
const calls: string[] = [];
let loginSignal: AbortSignal | null | undefined;
let started!: () => void;
const loginStarted = new Promise<void>(resolve => { started = resolve; });
let finish!: (response: Response) => void;
const lateResponse = new Promise<Response>(resolve => { finish = resolve; });
const originalFetch = globalThis.fetch;
globalThis.fetch = Object.assign(async (input: string | URL | Request, init?: RequestInit) => {
  const path = new URL(String(input)).pathname;
  calls.push(path);
  if (path.endsWith("/auth/signup/confirm")) return Response.json({ code: "temporary" }, { status: 503 });
  assert.ok(path.endsWith("/auth/login"));
  loginSignal = init?.signal;
  started();
  if (scenario === "login-success" || scenario === "login-caller-success") return Response.json(answer);
  // Deliberately ignore cancellation so the caller must settle promptly even if the transport is late.
  return lateResponse;
}, { preconnect: originalFetch.preconnect });

if (scenario === "pre-aborted") {
  caller.abort();
  await assert.rejects(postPasswordAuth("/auth/login", payload, 20, caller.signal), { name: "AbortError" });
  assert.equal(calls.length, 0);
} else if (scenario === "login-success" || scenario === "login-caller-success") {
  await loginWithEmail(payload, { requestTimeoutMs: 20, ...(scenario === "login-caller-success" ? { signal: caller.signal } : {}) });
  assert.deepEqual(calls, ["/api/v1/auth/login"]);
  assert.deepEqual(sessions, [answer.session]);
  caller.abort();
  await new Promise(resolve => setTimeout(resolve, 40));
  assert.equal(loginSignal?.aborted, false);
} else if (scenario === "login-timeout") {
  await assert.rejects(loginWithEmail(payload, { requestTimeoutMs: 10 }), { code: "captcha_unavailable" });
  assert.equal(loginSignal?.aborted, true);
  assert.equal(sessions.length, 0);
} else {
  const fallback = scenario === "fallback-leave";
  const task = fallback
    ? confirmSignupEmail({ ...payload, code: "00654321" }, { signal: caller.signal })
    : loginWithEmail(payload, { signal: caller.signal });
  const refused = assert.rejects(task, fallback ? { code: "otp_transient" } : { name: "AbortError" });
  await loginStarted;
  caller.abort();
  assert.equal(loginSignal?.aborted, true);
  let guard: ReturnType<typeof setTimeout> | undefined;
  try {
    await Promise.race([refused, new Promise<never>((_, reject) => {
      guard = setTimeout(() => reject(new Error("caller abort did not settle promptly")), 1000);
    })]);
  } finally {
    clearTimeout(guard);
  }
  assert.deepEqual(calls, fallback ? ["/api/v1/auth/signup/confirm", "/api/v1/auth/login"] : ["/api/v1/auth/login"]);
  finish(Response.json(answer));
  await new Promise(resolve => setTimeout(resolve, 0));
  assert.equal(sessions.length, 0);
}
globalThis.fetch = originalFetch;
process.exit(0);
