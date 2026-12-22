import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { test } from "bun:test";
import emailAddress from "@cuadrao/shared/email-address.json";

const ROOT = join(import.meta.dir, "..");

test("no file here types the email length again", () => {
  const typed = new RegExp(`[<>=({[,:?|&+*]\\s*${emailAddress.max_length}\\b(?![.,]?\\d)`);
  const files = execFileSync("git", ["ls-files", "-z"], { cwd: ROOT, encoding: "utf8" }).split("\0")
    .filter((file) => /\.(tsx?|m?js|json)$/.test(file) && !/^(__tests__|e2e)\//.test(file));
  assert.ok(files.length > 20);
  assert.deepEqual(files.filter((file) => existsSync(join(ROOT, file)) && typed.test(readFileSync(join(ROOT, file), "utf8"))), []);
});
