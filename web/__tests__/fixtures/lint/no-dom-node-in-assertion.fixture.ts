// Never run. `bun run lint` checks it: an assertion the rule misses leaves an
// unused disable comment, and an assertion it wrongly reports has none. Both are errors.
import assert from "node:assert/strict";
import { expect } from "bun:test";

// A function, so an earlier assertion does not narrow the type for a later one.
const button = () => document.querySelector("button");
const rows = document.querySelectorAll("tr");

// eslint-disable-next-line cuadrao/no-dom-node-in-assertion
assert.equal(document.activeElement, button());
// eslint-disable-next-line cuadrao/no-dom-node-in-assertion
assert.equal(button(), null, "no button");
// eslint-disable-next-line cuadrao/no-dom-node-in-assertion
assert.notEqual(button(), document.body);
// eslint-disable-next-line cuadrao/no-dom-node-in-assertion
assert.deepEqual([...rows], []);
// eslint-disable-next-line cuadrao/no-dom-node-in-assertion
expect(button()).toBe(document.body);
// eslint-disable-next-line cuadrao/no-dom-node-in-assertion
expect(button()).not.toBe(document.body);
// eslint-disable-next-line cuadrao/no-dom-node-in-assertion
expect(button()).toBeNull();
// eslint-disable-next-line cuadrao/no-dom-node-in-assertion
expect(button()).toBeInstanceOf(HTMLButtonElement);
// eslint-disable-next-line cuadrao/no-dom-node-in-assertion
expect([...rows]).toEqual([]);
// eslint-disable-next-line cuadrao/no-dom-node-in-assertion
expect([button()]).toContain(button());
// eslint-disable-next-line cuadrao/no-dom-node-in-assertion
expect(window).toBe(document.defaultView);

assert.ok(document.activeElement === button(), "focus is on the button");
assert.ok(button());
assert.equal(button()?.textContent, "Guardar");
assert.equal(rows.length, 0);
expect(button() === null).toBe(true);
expect(button()).not.toBeNull();
expect(button()).toBeTruthy();
expect(rows).toHaveLength(0);
