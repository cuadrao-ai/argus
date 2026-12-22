import assert from "node:assert/strict";
import { mock } from "bun:test";

const calls: Array<{ path: string; body: unknown }> = [];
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
const { confirmSignupWithEmail } = await import("@/lib/argus-api");
const originalFetch = globalThis.fetch;
globalThis.fetch = Object.assign(async (input: string | URL | Request, init?: RequestInit) => {
  calls.push({ path: new URL(String(input)).pathname, body: JSON.parse(String(init?.body)) });
  return Response.json({
    user: { id: "synthetic-user" },
    session: { access_token: "synthetic-access", refresh_token: "synthetic-refresh" },
  });
}, { preconnect: originalFetch.preconnect });

const payload = { email: "person@example.com", code: "00654321", password: "synthetic-current" };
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
