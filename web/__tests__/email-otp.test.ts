import { describe, expect, test } from "bun:test";

import { confirmSignupEmail, EmailOtpRejectedError, EmailOtpError, resendSignupEmail } from "../lib/email-otp";

const email = "person@example.com";

const signup = { email, code: "01234567", password: "synthetic-current" };
const successfulLogin = async () => ({ session: { access_token: "access", refresh_token: "refresh" } });

describe("email confirmation codes", () => {
  test("submits exact digits and password without a second login", async () => {
    const calls: unknown[] = [];
    await confirmSignupEmail({ ...signup, email: `  ${email}  ` }, {}, async input => {
      calls.push(input);
    }, async () => { throw new Error("must not log in"); });
    expect(calls).toEqual([signup]);
  });

  test.each(["12345", "12345678901", "12ab56", "123-456", ""])("rejects malformed code %j without a request", async code => {
    let called = false;
    await expect(confirmSignupEmail({ ...signup, code }, {}, async () => { called = true; }))
      .rejects.toBeInstanceOf(EmailOtpRejectedError);
    expect(called).toBe(false);
  });
});

describe("confirmation service outcomes", () => {
  test.each([
    [{ code: "otp_expired", status: 400 }, "otp_expired", 0],
    [{ code: "over_request_rate_limit", status: 429 }, "too_many_requests", 0],
    [{ status: 503 }, "otp_transient", 1],
    [{ status: 400 }, "otp_rejected", 0],
  ] as const)("maps service error %j to %s", async (error, code, fallback) => {
    let logins = 0;
    await expect(confirmSignupEmail(signup, {}, async () => {
      throw Object.assign(new Error("private details"), error);
    }, async () => { logins++; throw new Error("login error"); })).rejects.toMatchObject({ code, message: code });
    expect(logins).toBe(fallback);
  });

  test("a failed fallback preserves the code-step error", async () => {
    await expect(confirmSignupEmail(signup, {}, async () => {
      throw new TypeError("network");
    }, async () => { throw Object.assign(new Error("login refused"), { status: 401 }); })).rejects.toMatchObject({ code: "otp_transient" });
  });

  test("leaving the code step prevents a late fallback", async () => {
    const controller = new AbortController();
    let logins = 0;
    await expect(confirmSignupEmail(signup, { signal: controller.signal }, async () => {
      controller.abort();
      throw new TypeError("network");
    }, async () => { logins++; return successfulLogin(); })).rejects.toMatchObject({ code: "otp_transient" });
    expect(logins).toBe(0);
  });

  test("resend normalizes email and succeeds only after acceptance", async () => {
    const calls: unknown[] = [];
    await resendSignupEmail({ email: `  ${email}  ` }, async (input) => {
      calls.push(input);
      return { error: null };
    });
    expect(calls).toEqual([{ email, type: "signup" }]);
  });

  test("resend preserves a supplied retry delay and hides raw errors", async () => {
    await expect(resendSignupEmail({ email }, async () => ({
      error: { message: "sensitive", status: 429, retryAfterSeconds: 73 },
    }))).rejects.toMatchObject({ code: "too_many_requests", retryAfterSeconds: 73 });
    await expect(resendSignupEmail({ email }, async () => { throw new TypeError("offline"); }))
      .rejects.toBeInstanceOf(EmailOtpError);
  });
});


test("real resend transport includes fresh browser check, reads Retry-After and never sends credentials", async () => {
  const originalFetch = globalThis.fetch;
  const originalUrl = process.env.NEXT_PUBLIC_SUPABASE_URL;
  const originalKey = process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY;
  process.env.NEXT_PUBLIC_SUPABASE_URL = "http://127.0.0.1:4390";
  process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY = "synthetic";
  let requests = 0;
  globalThis.fetch = Object.assign(async (input: string | URL | Request, init?: RequestInit) => {
    requests++;
    expect(String(input)).toBe("http://127.0.0.1:4390/auth/v1/resend");
    expect(init?.credentials).toBe("omit");
    expect(JSON.parse(String(init?.body))).toEqual({ email, type: "signup", gotrue_meta_security: { captcha_token: "argus-local-browser-qa" } });
    return Response.json({ code: "over_email_send_rate_limit", message: "private" }, { status: 429, headers: { "Retry-After": "321" } });
  }, { preconnect: originalFetch.preconnect });
  try {
    await expect(resendSignupEmail({ email })).rejects.toMatchObject({ code: "too_many_requests", retryAfterSeconds: 321 });
    expect(requests).toBe(1);
  } finally {
    globalThis.fetch = originalFetch;
    if (originalUrl === undefined) delete process.env.NEXT_PUBLIC_SUPABASE_URL; else process.env.NEXT_PUBLIC_SUPABASE_URL = originalUrl;
    if (originalKey === undefined) delete process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY; else process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY = originalKey;
  }
});


test("a lost confirmation answer retries sign-in once with the submitted password", async () => {
  const { confirmSignupEmail } = await import("../lib/email-otp");
  const calls: unknown[] = [];
  const payload = { email, code: "01234567", password: "synthetic-current" };
  await confirmSignupEmail(
    payload,
    {},
    async input => {
      calls.push(input);
      throw new TypeError("synthetic offline");
    },
    async input => {
      calls.push(input);
      return { session: { access_token: "access", refresh_token: "refresh" } };
    },
  );
  expect(calls).toEqual([payload, { email, password: payload.password }]);
});

test("a refused confirmation never signs in as a fallback", async () => {
  const { confirmSignupEmail } = await import("../lib/email-otp");
  let logins = 0;
  await expect(confirmSignupEmail(
    { email, code: "01234567", password: "synthetic-current" },
    {},
    async () => { throw Object.assign(new Error("private"), { code: "otp_expired", status: 400 }); },
    async () => { logins++; return {}; },
  )).rejects.toMatchObject({ code: "otp_expired" });
  expect(logins).toBe(0);
});
