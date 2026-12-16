import { expect, test } from "bun:test";
import { readdirSync } from "node:fs";
import { join } from "node:path";
import { NextRequest } from "next/server";
import { GET } from "../app/design-workspace/card/route";
import { policyForPage } from "../lib/script-policy";
import { config, proxy } from "../proxy";
import { inlineHashes, layoutHashes } from "../lib/script-hashes.mjs";

const report = "Content-Security-Policy-Report-Only";

test("every app page gets a script-only report, never script enforcement", async () => {
  const routes = readdirSync(join(import.meta.dir, "../app"), { recursive: true })
    .filter((path) => path.endsWith("page.tsx"))
    .map((path) => "/" + path.replace(/\/?page\.tsx$/, ""));
  expect(routes).toContain("/biz");
  for (const route of [...routes, "/design-workspace/card"]) {
    const url = new URL(route, "https://app.example.test");
    if (route === "/") url.search = "auth=login";
    expect(config.matcher.some(pattern => new RegExp("^" + pattern + "$").test(route))).toBe(true);
    const response = await proxy(new NextRequest(url));
    expect(response.headers.get(report)).toMatch(/^script-src 'self' https:\/\/challenges\.cloudflare\.com 'nonce-[\w+/=-]+'$/);
    expect(response.headers.get("Content-Security-Policy")).toBeNull();
  }
});

test("dynamic renders get the same fresh nonce as the response even with client headers", async () => {
  const policies: string[] = [];
  for (let i = 0; i < 2; i++) {
    const response = await proxy(new NextRequest("https://app.example.test/biz", {
      headers: { "Content-Security-Policy": "script-src 'nonce-stale'", [report]: "script-src 'nonce-stale'" },
    }));
    const policy = response.headers.get(report) ?? "";
    expect(policy).toContain("'nonce-");
    expect(policy).not.toContain("stale");
    expect(response.headers.get("x-middleware-request-content-security-policy")).toBeNull();
    expect(response.headers.get("x-middleware-request-" + report)).toBe(policy);
    policies.push(policy);
  }
  expect(policies[0]).not.toBe(policies[1]);
});

test("static build hashes only inline scripts and scopes page-only code to its page", () => {
  const pages = {
    "/": inlineHashes('<script>theme()</script><script>login()</script><script src="/external.js"></script>'),
    "/privacy": inlineHashes("<script>theme()</script><script>privacy()</script>"),
    "/_global-error": inlineHashes("<script>error()</script>"),
  };
  const shared = layoutHashes(pages);
  expect(shared).toEqual([pages["/"][0]]);
  const manifest = { pages, shared, routes: ["/", "/privacy", "/biz"] };
  const login = policyForPage("/", manifest);
  expect(login.policy).toContain(pages["/"][1]);
  expect(login.policy).not.toContain(pages["/privacy"][1]);
  expect(login.policy).not.toContain("nonce-");
  expect(pages["/"]).toHaveLength(2);
  const biz = policyForPage("/biz", manifest);
  expect(biz.policy).toContain(shared[0]);
  expect(biz.policy).toContain(`'nonce-${biz.nonce}'`);
  expect(biz.policy).not.toContain(pages["/"][1]);
});

test("the local design card uses the render nonce on all three inline scripts", async () => {
  const { NODE_ENV, NEXT_PUBLIC_MOCK_AUTH } = process.env;
  try {
    Object.assign(process.env, { NODE_ENV: "development", NEXT_PUBLIC_MOCK_AUTH: "true" });
    const request = new NextRequest("https://app.example.test/design-workspace/card");
    const response = await proxy(request);
    const html = await (await GET(request)).text();
    const scripts = [...html.matchAll(/<script\b([^>]*)>/g)].filter(([, attrs]) => !attrs.includes("src="));
    const nonce = response.headers.get(report)?.match(/'nonce-([^']+)'/)?.[1];
    expect(nonce).toBeTruthy();
    expect(scripts).toHaveLength(3);
    for (const [, attrs] of scripts) expect(attrs).toBe(` nonce="${nonce}"`);
  } finally {
    Object.assign(process.env, { NODE_ENV });
    if (NEXT_PUBLIC_MOCK_AUTH === undefined) delete process.env.NEXT_PUBLIC_MOCK_AUTH;
    else process.env.NEXT_PUBLIC_MOCK_AUTH = NEXT_PUBLIC_MOCK_AUTH;
  }
});
