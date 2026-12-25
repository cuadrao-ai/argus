import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { test } from "bun:test";
import emailAddress from "@cuadrao/shared/email-address.json";
import emailCases from "@cuadrao/shared/email-address-cases.json";
import { emailAddressValid } from "../lib/email-address";
import { customerInputSchema, invoiceDraftSchema } from "../lib/business-invoices-api";
import { invoiceEmailErrors, CC_LINE_LENGTH } from "../components/business-app/invoicing/invoice-preview-model";
import { RecoveryAttemptLimiter, handleRecoveryRequest } from "../lib/recovery-request";
import { parseAuthMail } from "../server/emails/auth-actions";

const ROOT = join(import.meta.dir, "..");
const address = (length: number) => "@example.com".padStart(length, "a");

for (const [extra, sent] of [[0, 1], [1, 0]] as const) {
  test(`recovery sends ${sent} messages to an address ${extra} past the shared length`, async () => {
    const limiter = () => new RecoveryAttemptLimiter({ limit: 5, windowMs: 60_000 });
    let count = 0;
    await handleRecoveryRequest(
      new Request("http://localhost:3000/api/auth/recovery", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ email: address(emailAddress.max_length + extra), captcha_token: "proof" }),
      }),
      {
        configuredAppOrigin: "http://localhost:3000",
        environment: "test",
        limiter: limiter(),
        globalLimiter: limiter(),
        sendRecovery: async () => { count += 1; },
      },
    );
    assert.equal(count, sent);
  });
}

test("invoice forms use the shared email length", () => {
  const { to, cc } = invoiceDraftSchema.shape.delivery.shape;
  for (const field of [customerInputSchema.shape.email, to, cc.element]) {
    assert.equal(field.maxLength, emailAddress.max_length);
  }
});

// The server's test reads the same cases: tests/test_business_customer_rules.py.
test("the web and the server agree on every shared address", () => {
  for (const [value, valid] of Object.entries(emailCases)) assert.equal(emailAddressValid(value), valid, value);
  assert.equal(emailAddressValid(address(emailAddress.max_length)), true);
  assert.equal(emailAddressValid(address(emailAddress.max_length + 1)), false);
});

test("a full copy line holds as many addresses as it accepts", () => {
  const line = Array.from({ length: 5 }, () => address(emailAddress.max_length)).join(",");
  assert.equal(line.length, CC_LINE_LENGTH);
  assert.deepEqual(invoiceEmailErrors({ to: "ana@example.com", cc: line, message: "" }), {});
});

test("account mail takes an address at the shared length and refuses a longer one", () => {
  const origin = "https://app.example.com";
  const mail = (user: object, data: object) => parseAuthMail({
    user: { email: "ana@example.com", ...user },
    email_data: { site_url: origin, redirect_to: "", token_hash: "a".repeat(64), token_hash_new: "b".repeat(64), token: "01234567", token_new: "76543210", ...data },
  }, origin);
  const cases = [
    (value: string) => mail({ email: value }, { email_action_type: "recovery" }),
    (value: string) => mail({ new_email: value }, { email_action_type: "email_change" }),
    (value: string) => mail({}, { email_action_type: "email_changed_notification", old_email: value }),
  ];
  for (const parse of cases) {
    assert.ok(parse(address(emailAddress.max_length)).length > 0);
    assert.throws(() => parse(address(emailAddress.max_length + 1)));
  }
});

for (const language of ["es-419", "en"]) {
  test(`the ${language} sentence about a long email states the shared length`, () => {
    const file = join(ROOT, `public/locales/${language}/common.json`);
    const sentence = /"invite_email_long": "([^"]*)"/.exec(readFileSync(file, "utf8"))?.[1] ?? "";
    assert.deepEqual(sentence.match(/\d+/g), [String(emailAddress.max_length)]);
  });
}

test("no file here types the email length again", () => {
  const typed = new RegExp(`[<>=({[,:?|&+*]\\s*${emailAddress.max_length}\\b(?![.,]?\\d)`);
  const files = execFileSync("git", ["ls-files", "-z"], { cwd: ROOT, encoding: "utf8" }).split("\0")
    .filter((file) => /\.(tsx?|m?js|json)$/.test(file) && !/^(__tests__|e2e)\//.test(file));
  assert.ok(files.length > 20);
  assert.deepEqual(files.filter((file) => existsSync(join(ROOT, file)) && typed.test(readFileSync(join(ROOT, file), "utf8"))), []);
});
