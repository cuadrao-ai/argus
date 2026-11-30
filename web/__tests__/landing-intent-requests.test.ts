import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import { signupWithEmail } from "../lib/argus-api";
import { captureLandingIntent } from "../lib/landing-intent";

const originalFetch = globalThis.fetch;

function installStorage() {
  const local = new Map<string, string>();
  const session = new Map<string, string>();
  (globalThis as { window?: unknown }).window = {
    localStorage: {
      getItem: (key: string) => local.get(key) ?? null,
      setItem: (key: string, value: string) => {
        local.set(key, value);
      },
      removeItem: (key: string) => {
        local.delete(key);
      },
    },
    sessionStorage: {
      getItem: (key: string) => session.get(key) ?? null,
      setItem: (key: string, value: string) => {
        session.set(key, value);
      },
      removeItem: (key: string) => {
        session.delete(key);
      },
    },
    location: { search: "", pathname: "/" },
    dispatchEvent: () => true,
  };
}

afterEach(() => {
  globalThis.fetch = originalFetch;
  delete (globalThis as { window?: unknown }).window;
});

beforeEach(() => {
  installStorage();
});

describe("landing attribution on auth requests", () => {
  test("signup sends the stored attribution", async () => {
    const bodies: Record<string, unknown>[] = [];
    captureLandingIntent("utm_campaign=x&starter=backtest", "/");
    globalThis.fetch = (async (_input, init) => {
      bodies.push(JSON.parse(String(init?.body)) as Record<string, unknown>);
      return new Response(JSON.stringify({ user: { id: "u1" }, session: null }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }) as typeof fetch;

    await signupWithEmail({
      email: "alpha@example.com",
      password: "password123",
      language: "en",
    });
    expect(bodies.at(-1)).toMatchObject({
      email: "alpha@example.com",
      attribution: {
        utm_campaign: "x",
        starter: "backtest",
        landing_path: "/",
      },
    });
  });

  test("a shared-thread landing path survives into signup", async () => {
    const bodies: Record<string, unknown>[] = [];
    captureLandingIntent("utm_campaign=x", "/r/abcdefghijklmnopqrstuvwx");
    globalThis.fetch = (async (_input, init) => {
      bodies.push(JSON.parse(String(init?.body)) as Record<string, unknown>);
      return new Response(JSON.stringify({ user: { id: "u1" }, session: null }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }) as typeof fetch;

    await signupWithEmail({
      email: "shared@example.com",
      password: "password123",
      language: "en",
    });
    expect(bodies.at(-1)).toMatchObject({
      attribution: {
        utm_campaign: "x",
        landing_path: "/r/abcdefghijklmnopqrstuvwx",
      },
    });
  });
});
