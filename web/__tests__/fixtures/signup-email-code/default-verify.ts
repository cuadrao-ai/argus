import assert from "node:assert/strict";
import { mock } from "bun:test";

const calls: Array<{ path: string; body: unknown }> = [];
const sessions: unknown[] = [];
const requestSignals: Array<AbortSignal | null | undefined> = [];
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
const { confirmSignupWithEmail } = await import("@/lib/argus-api");
const originalFetch = globalThis.fetch;
globalThis.fetch = Object.assign(async (input: string | URL | Request, init?: RequestInit) => {
  calls.push({ path: new URL(String(input)).pathname, body: JSON.parse(String(init?.body)) });
  requestSignals.push(init?.signal);
  return Response.json({
    user: { id: "synthetic-user" },
    session: { access_token: "synthetic-access", refresh_token: "synthetic-refresh" },
  });
}, { preconnect: originalFetch.preconnect });

const payload = { email: "person@example.com", code: "00654321", password: "synthetic-current" };
async function legacySignal(scenario: string) {
  Object.defineProperty(AbortSignal, "any", { value: undefined, configurable: true });
  const caller = new AbortController();
  const options = { signal: caller.signal, requestTimeoutMs: scenario === "timeout" ? 10 : 100 };
  if (scenario === "success") {
    await confirmSignupEmail(payload, options, confirmSignupWithEmail, async () => {
      throw new Error("must not fall back to login");
    });
    assert.deepEqual(calls, [{ path: "/api/v1/auth/signup/confirm", body: payload }]);
    assert.deepEqual(sessions, [{ access_token: "synthetic-access", refresh_token: "synthetic-refresh" }]);
    caller.abort();
    assert.equal(requestSignals[0]?.aborted, false);
    await new Promise(resolve => setTimeout(resolve, 150));
    assert.equal(requestSignals[0]?.aborted, false);
    return;
  }

  let fallbackCalls = 0;
  globalThis.fetch = Object.assign(async (input: string | URL | Request, init?: RequestInit) => {
    calls.push({ path: new URL(String(input)).pathname, body: JSON.parse(String(init?.body)) });
    requestSignals.push(init?.signal);
    return await new Promise<Response>((resolve, reject) => {
      const timer = setTimeout(() => resolve(Response.json({})), 1000);
      init?.signal?.addEventListener("abort", () => {
        clearTimeout(timer);
        reject(init.signal?.reason);
      }, { once: true });
    });
  }, { preconnect: originalFetch.preconnect });
  const result = confirmSignupEmail(payload, options, confirmSignupWithEmail, async () => {
    fallbackCalls++;
    throw new Error("synthetic login refused");
  });
  // Attach the rejection check before cancelling, even if the request failed to start.
  const refused = assert.rejects(result, (error: unknown) => (error as { code?: string }).code === "otp_transient");
  if (scenario === "leave") caller.abort();
  await refused;
  assert.deepEqual(calls, [{ path: "/api/v1/auth/signup/confirm", body: payload }]);
  assert.equal(requestSignals[0]?.aborted, true);
  assert.equal(fallbackCalls, scenario === "leave" ? 0 : 1);
  assert.equal(sessions.length, 0);
}

const scenario = process.argv[2];
if (scenario) {
  await legacySignal(scenario);
  globalThis.fetch = originalFetch;
  process.exit(0);
}

await confirmSignupEmail(payload);
assert.deepEqual(calls, [{ path: "/api/v1/auth/signup/confirm", body: payload }]);
assert.deepEqual(sessions, [{ access_token: "synthetic-access", refresh_token: "synthetic-refresh" }]);
for (const code of ["0065 4321", "00654321 ", "00654321\n"]) {
  await confirmSignupEmail({ ...payload, code });
  assert.deepEqual(calls.at(-1)?.body, payload);
}
for (const code of ["nope", "654 321"]) {
  await assert.rejects(
    () => confirmSignupEmail({ ...payload, code }),
    (error: unknown) => (error as { code?: string }).code === "otp_rejected",
  );
}
assert.equal(calls.length, 4);

globalThis.fetch = Object.assign(async (_input: string | URL | Request, init?: RequestInit) => {
  return await new Promise<Response>((resolve, reject) => {
    const timer = setTimeout(() => resolve(Response.json({})), 1000);
    init?.signal?.addEventListener("abort", () => { clearTimeout(timer); reject(init.signal?.reason); }, { once: true });
  });
}, { preconnect: originalFetch.preconnect });
let fallbackCalls = 0;
await assert.rejects(
  () => confirmSignupEmail(payload, { requestTimeoutMs: 5 }, confirmSignupWithEmail, async () => {
    fallbackCalls++;
    throw new Error("synthetic login refused");
  }),
  (error: unknown) => (error as { code?: string }).code === "otp_transient",
);
assert.equal(fallbackCalls, 1);
assert.equal(sessions.length, 4);
globalThis.fetch = originalFetch;
process.exit(0);
