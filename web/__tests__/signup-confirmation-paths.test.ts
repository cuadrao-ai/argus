import { expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { join } from "node:path";

const webRoot = join(import.meta.dir, "..");

function spawn(fixture: string, ...args: string[]) {
  const result = Bun.spawnSync(
    [process.execPath, join(import.meta.dir, "fixtures/signup-email-code", fixture), ...args],
    { cwd: webRoot },
  );
  expect(result.exitCode, `${result.stdout}\n${result.stderr}`).toBe(0);
}

test("the signup confirmation route receives the typed password and installs the session", () => {
  spawn("default-verify.ts");
});

test.each(["success", "timeout", "leave"] as const)("signup confirmation without AbortSignal.any: %s", (scenario) => {
  spawn("default-verify.ts", scenario);
});

test.each(["fallback-leave", "login-leave", "pre-aborted", "login-success", "login-timeout", "login-caller-success"] as const)("password login without AbortSignal.any: %s", (scenario) => {
  spawn("fallback-login.ts", scenario);
});

test("a signup confirmation link installs the session and other email hashes do not", () => {
  spawn("signup-link.ts");
});

test("signup finishes from the code step with the chosen language", () => {
  const page = readFileSync(join(webRoot, "app/page.tsx"), "utf-8");
  const form = readFileSync(join(webRoot, "components/auth/AuthForm.tsx"), "utf-8");

  expect(page).toContain("onEmailConfirmed={finishConfirmedSignup}");
  expect(page).toContain("saveProfileLanguage");
  expect(form).toContain('data-testid="auth-confirmation-code"');
  expect(form).toContain('confirmSignupEmail({ email: email.trim(), code: token, password }, { signal })');

  const finishStart = page.indexOf("const finishConfirmedSignup");
  const finish = page.slice(finishStart, page.indexOf("if (isCheckingSession)", finishStart));
  expect(finish).toContain("continueWithChosenLanguage");
});
