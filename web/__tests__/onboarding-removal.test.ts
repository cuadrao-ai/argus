import { expect, test, describe } from "bun:test";
import fs from "fs";
import path from "path";


const webRoot = path.resolve(__dirname, "..");

const read = (relativePath: string) =>
  fs.readFileSync(path.join(webRoot, relativePath), "utf-8");

const flattenKeys = (value: unknown, prefix = ""): string[] => {
  if (typeof value !== "object" || value === null) return [prefix];
  return Object.entries(value as Record<string, unknown>).flatMap(([key, child]) =>
    flattenKeys(child, prefix ? `${prefix}.${key}` : key),
  );
};

describe("onboarding strip-out: first use is ordinary chat", () => {
  test("no onboarding gate component exists", () => {
    expect(fs.existsSync(path.join(webRoot, "components/onboarding"))).toBe(false);
  });

  test("home and chat pages do not import or render an onboarding gate", () => {
    const landing = read("app/page.tsx");
    expect(landing).not.toContain("OnboardingGate");
    expect(landing.toLowerCase()).not.toContain("onboarding");
    expect(fs.existsSync(path.join(webRoot, "app/chat/page.tsx"))).toBe(false);
  });

  test("no private-alpha onboarding feature flag remains", () => {
    const flags = read("lib/private-alpha-flags.ts");
    expect(flags).not.toContain("ONBOARDING");
    const envExample = read(".env.local.example");
    expect(envExample).not.toContain("ONBOARDING");
    const playwrightConfig = read("playwright.config.ts");
    expect(playwrightConfig).not.toContain("ONBOARDING");
  });

  test("profile api surface cannot write onboarding state", () => {
    const api = read("lib/argus-api.ts");
    expect(api.toLowerCase()).not.toContain("onboarding");
  });

  test("dev tooling has no onboarding reset", () => {
    const badge = read("components/ui/DevModeBadge.tsx");
    expect(badge.toLowerCase()).not.toContain("onboarding");
  });

  test("locale catalogs carry no onboarding strings and stay key-equal", () => {
    const en = JSON.parse(read("public/locales/en/common.json"));
    const es = JSON.parse(read("public/locales/es-419/common.json"));
    expect(Object.keys(en)).not.toContain("onboarding");
    expect(Object.keys(es)).not.toContain("onboarding");
    const enKeys = flattenKeys(en).sort();
    const esKeys = flattenKeys(es).sort();
    expect(esKeys).toEqual(enKeys);
    expect(enKeys.some((key) => key.toLowerCase().includes("onboarding"))).toBe(false);
  });

  test("the workspace waits for the authenticated profile language", () => {
    const view = read("components/business-app/BusinessWorkspaceView.tsx");
    const commit = view.indexOf("await commitShellLanguage(");
    expect(commit).toBeGreaterThan(-1);
    expect(view.indexOf("setReady(true)")).toBeGreaterThan(commit);
    expect(view).toContain("router.replace(currentAuthLoginPath())");
    expect(view).toContain("if (!ready || !workspace)");
  });
});
