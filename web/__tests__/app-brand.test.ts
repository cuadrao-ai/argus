import { expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import brand from "@cuadrao/shared/brand.json";
import { WEB_APP_NAME } from "@/lib/app-brand";

const owner = readFileSync(join(import.meta.dir, "../lib/app-brand.ts"), "utf-8");

test("the app name comes from the shared brand file", () => {
  expect(WEB_APP_NAME).toBe(brand.name);
  expect(owner).toContain('from "@cuadrao/shared/brand.json"');
});

test("the app assigns no second copy of the brand name", () => {
  const literals = [...owner.matchAll(/(["'`])(.*?)\1/g)].map((match) => match[2]);
  expect(literals).not.toContain(brand.name);
});
