import { describe, expect, test } from "bun:test";
import { NextRequest } from "next/server";

import {
  decideBusinessOnlyWeb,
  type BusinessOnlyDecision,
} from "../lib/business-only-web";
import { proxy } from "../proxy";

function decision(
  pathname: string,
  search = "",
): BusinessOnlyDecision {
  return decideBusinessOnlyWeb({ pathname, search });
}

describe("decideBusinessOnlyWeb", () => {
  test("sends the root and legacy chat routes to business sign-in", () => {
    for (const pathname of [
      "/",
      "/chat",
      "/chat/",
      "/chat/history",
      "/chat/conversation/abc",
      "/login",
      "/signup",
    ]) {
      expect(decision(pathname)).toEqual({
        action: "redirect",
        location: "/?auth=login",
      });
    }
  });

  test("sends an old conversation link and request-access to business sign-in", () => {
    expect(decision("/chat", "?conversation=archived")).toEqual({
      action: "redirect",
      location: "/?auth=login",
    });
    expect(decision("/", "?auth=request")).toEqual({
      action: "redirect",
      location: "/?auth=login",
    });
    expect(decision("/", "?starter=backtest")).toEqual({
      action: "redirect",
      location: "/?starter=backtest&auth=login",
    });
    expect(decision("/", "?utm_campaign=spring")).toEqual({
      action: "redirect",
      location: "/?utm_campaign=spring&auth=login",
    });
  });

  test("leaves business sign-in, sign-up, and the allowlist in place", () => {
    const stayed = [
      ["/", "?auth=login"],
      ["/", "?auth=signup"],
      ["/privacy", ""],
      ["/terms", ""],
      ["/health", ""],
      ["/auth/recovery", ""],
      ["/auth/forgot-password", ""],
      ["/auth/native-captcha", ""],
      ["/api/auth/recovery", ""],
      ["/api/auth/send-email", ""],
      ["/account/security", ""],
      ["/account/delete", ""],
      ["/biz", ""],
      ["/biz/inbox", ""],
      ["/locales/en/common.json", ""],
      ["/icons/cuadrao-192.png", ""],
      ["/_next/static/chunks/a.js", ""],
      ["/unknown", ""],
    ] as const;

    for (const [pathname, search] of stayed) {
      expect(decision(pathname, search)).toEqual({ action: "next" });
    }
  });

});

describe("proxy", () => {
  test("redirects legacy chat URLs to Business sign-in", async () => {
    const response = await proxy(new NextRequest("http://localhost/chat"));
    expect(response.status).toBe(307);
    expect(response.headers.get("location")).toBe("http://localhost/?auth=login");
  });

  test("keeps the sign-in, signup, recovery and account entry points", async () => {
    for (const path of ["/?auth=login", "/?auth=signup", "/auth/recovery", "/privacy", "/terms", "/account/security"]) {
      const response = await proxy(new NextRequest(`http://localhost${path}`));
      expect(response.headers.get("location")).toBeNull();
    }
  });
});
