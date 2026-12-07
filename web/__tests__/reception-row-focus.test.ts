import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { test } from "bun:test";

const businessApp = join(import.meta.dir, "../components/business-app");
const read = (path: string) => readFileSync(join(businessApp, path), "utf-8");
const css = read("recepcion/reception.module.css");
const rule = (selector: string) => css.split("\n").find(line => line.startsWith(`${selector},`) || line.startsWith(`${selector} {`));

test("a row tints and shows its trash on hover or keyboard focus, never on focus a mouse click leaves behind", () => {
  assert.doesNotMatch(css, /\.row:focus-within/, "the panel returns focus to the row after a click, so focus-within keeps it tinted");
  assert.match(rule(".row:hover") ?? "", /^\.row:hover,\.row:has\(:focus-visible\) \{ background:/);
  assert.match(rule(".row:hover .trashAction") ?? "", /^\.row:hover \.trashAction,\.row:has\(:focus-visible\) \.trashAction \{ opacity:1; \}/);
});

test("an Eliminados row shows its purge action on hover or keyboard focus, never after its panel closes from a click", () => {
  assert.match(rule(".deletedRow:hover .trashAction") ?? "", /^\.deletedRow:hover \.trashAction,\.deletedRow:has\(:focus-visible\) \.trashAction \{ opacity:1; \}/);
});

test("no Business app row reveals or tints on focus-within, since a closed panel or dialog returns focus after a click", () => {
  const sheets = readdirSync(businessApp, { recursive: true, encoding: "utf-8" }).filter(name => name.endsWith(".module.css")).sort();
  const shared = { name: "sidebar/pointerAffordances.module.css", text: readFileSync(join(import.meta.dir, "../components/sidebar/pointerAffordances.module.css"), "utf-8") };
  const selectors = [...sheets.map(name => ({ name, text: read(name) })), shared].flatMap(({ name, text }) => (text.match(/[^\n{}]*:focus-within[^{]*/g) ?? []).map(selector => `${name}: ${selector.replace(/\s+/g, " ").trim()}`));
  assert.deepEqual(selectors, ["invoicing/invoicing-preview.module.css: .search:focus-within"], "a text field ring is the only focus-within left: typing focus is always visible");
});

test("no Business app component tints or reveals a row with a focus-within class", () => {
  const components = readdirSync(businessApp, { recursive: true, encoding: "utf-8" }).filter(name => name.endsWith(".tsx")).sort();
  const classes = components.flatMap(name => (read(name).match(/[\w:-]*focus-within:[^\s"'`]+/g) ?? []).map(token => `${name}: ${token}`));
  assert.deepEqual(classes, [
    "transacciones/TransaccionesTable.tsx: group-focus-within:pointer-events-auto",
    "transacciones/TransaccionesTable.tsx: group-focus-within:opacity-100",
  ], "only the bank-matching table keeps focus-within, and it renders only with bank matching on");
});
