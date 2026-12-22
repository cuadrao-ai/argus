import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { test } from "bun:test";
import emailAddress from "@cuadrao/shared/email-address.json";
import { customerInputSchema, invoiceDraftSchema } from "../lib/business-invoices-api";
import { RecoveryAttemptLimiter, handleRecoveryRequest } from "../lib/recovery-request";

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

for (const language of ["es-419", "en"]) {
  test(`the ${language} sentence about a long email states the shared length`, () => {
    const file = join(import.meta.dir, `../public/locales/${language}/common.json`);
    const sentence = /"invite_email_long": "([^"]*)"/.exec(readFileSync(file, "utf8"))?.[1] ?? "";
    assert.deepEqual(sentence.match(/\d+/g), [String(emailAddress.max_length)]);
  });
}
