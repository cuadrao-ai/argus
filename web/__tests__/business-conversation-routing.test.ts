import { describe, expect, test } from "bun:test";
import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";
const root = join(import.meta.dir, "..");
describe("Business conversation routing", () => {
  test("the investing chat route is gone; the Security link uses the signed-in home", () => {
    expect(existsSync(join(root, "app/chat/page.tsx"))).toBe(false);
    const security = readFileSync(join(root, "app/account/security/page.tsx"), "utf-8");
    const securityView = readFileSync(join(root, "components/auth/AccountSecurity.tsx"), "utf-8");
    expect(security).toContain("<AccountSecurity />");
    expect(securityView).toContain("href={signedInHomePath()}");
    expect(securityView).not.toContain('href="/chat"');
  });
});
