import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { test } from "bun:test";
import emailAddress from "@cuadrao/shared/email-address.json";

const ROOT = join(import.meta.dir, "..");

test("no file here types the email length again", () => {
  const typed = new RegExp(`[<>=({[,:?|&+*]\\s*${emailAddress.max_length}\\b(?![.,]?\\d)`);
  const files = ["*", "{app,components,content,lib,scripts}/**/*"].flatMap((folder) =>
    [...new Bun.Glob(`${folder}.{ts,tsx,js,mjs,json}`).scanSync(ROOT)]);
  assert.ok(files.length > 20);
  assert.deepEqual(files.filter((file) => typed.test(readFileSync(join(ROOT, file), "utf8"))), []);
});
