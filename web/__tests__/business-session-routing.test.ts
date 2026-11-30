import { describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { join } from "node:path";
const root = join(import.meta.dir, "..");
const source = (path: string) => readFileSync(join(root, path), "utf-8");

describe("Business session routing", () => {
  test("the Business shell checks the identity before rendering", () => {
    const bizPage = source("app/biz/page.tsx");
    expect(bizPage).toContain("await classifyBusinessIdentity(");
    expect(bizPage).toMatch(/if \(outcome === "missing"\)\s*\{\s*const authPath = authLoginPathFromSearch[\s\S]*?return <BusinessInviteDoor authPath=\{authPath\} \/>;\s*redirect\(authPath\);\s*\}/);
    expect(bizPage.indexOf('if (outcome === "missing")')).toBeGreaterThan(bizPage.indexOf("await classifyBusinessIdentity("));
    expect(bizPage.indexOf("<BusinessApp")).toBeGreaterThan(bizPage.indexOf("redirect(authPath)"));
    const guard = source("components/chat/ConversationShellGuard.tsx");
    expect(guard).toContain("conversationExitHref(window.location.href, conversationId, target)");
    expect(guard).not.toContain("conversationShellHref(");
    const app = source("components/business-app/BusinessApp.tsx");
    expect(app).toContain("<ConversationUnavailableNotice />");
    expect(app.indexOf("<ConversationShellGuard />")).toBeGreaterThanOrEqual(0);
  });
});
