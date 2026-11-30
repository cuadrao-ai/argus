import { describe, expect, test } from "bun:test";
import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { conversationExitHref, surfacePath } from "../lib/conversation-surface-guard";

const root = join(import.meta.dir, "..");
describe("Business conversation routing", () => {
  test("a Personal conversation on a Business build goes nowhere but the notice: the page stays, the conversation is dropped, and no shell can ask for it again", () => {
    // Each surface still has one shell by name.
    expect(surfacePath("personal")).toBe("/chat");
    expect(surfacePath("business")).toBe("/biz");
    const here = "http://localhost/biz?conversation=c1&message=m2";
    const exit = conversationExitHref(here, "c1", "personal");
    expect(exit).toBe("/biz?notice=conversation_unavailable");
    expect(exit).not.toContain("conversation=");
    // Applying the exit again yields the same address: a fixed point, never a loop.
    expect(conversationExitHref(`http://localhost${exit}`, "c1", "personal")).toBe(exit);
    // A Business conversation on a Business build, go to their own shell with the id.
    expect(conversationExitHref("http://localhost/chat?conversation=c1", "c1", "business")).toBe("/biz?conversation=c1");
  });



  test("the investing chat route is gone; the Security link and the reload button use the signed-in home", () => {
    expect(existsSync(join(root, "app/chat/page.tsx"))).toBe(false);
    const security = readFileSync(join(root, "app/account/security/page.tsx"), "utf-8");
    const securityView = readFileSync(join(root, "components/auth/AccountSecurity.tsx"), "utf-8");
    expect(security).toContain("<AccountSecurity />");
    expect(securityView).toContain("href={signedInHomePath()}");
    expect(securityView).not.toContain('href="/chat"');
    const chat = readFileSync(join(root, "components/chat/ChatInterface.tsx"), "utf-8");
    expect(chat).toContain("window.location.assign(signedInHomePath())");
    expect(chat).not.toContain('window.location.assign("/chat")');
  });
});
