import { expect, test } from "bun:test";
import { existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import { basename, dirname, join, relative, resolve } from "node:path";

const WEB_ROOT = join(import.meta.dir, "..");
const SIDE_EFFECT = /^import\s+["']([^"']+)["']/gm;
const FROM = /^(?:import|export)\s+(type\s+)?([\w*\s{},$]+?)\s+from\s*["']([^"']+)["']/gm;
const ONLY_TYPES = /^\s*\{(?:\s*type\s[^,}]*,?)*\s*\}\s*$/;

function codeFile(specifier: string, from: string): string | null {
  const base = specifier.startsWith("@/") ? join(WEB_ROOT, specifier.slice(2)) : specifier.startsWith(".") ? resolve(dirname(from), specifier) : null;
  if (!base) return null;
  return ["", ".ts", ".tsx", "/index.ts", "/index.tsx"].map(end => base + end).find(path => /\.tsx?$/.test(path) && existsSync(path) && statSync(path).isFile()) ?? null;
}
/** The code a file loads at once: `import type`, a list of types and `import()` load nothing. With `types`, the files it takes only a type from count too. */
function loads(file: string, types = false): string[] {
  const source = readFileSync(file, "utf8");
  const named = [...source.matchAll(FROM)].filter(([, typeOnly, names]) => types || !typeOnly && !ONLY_TYPES.test(names)).map(([, , , specifier]) => specifier);
  return [...[...source.matchAll(SIDE_EFFECT)].map(([, specifier]) => specifier), ...named].flatMap(specifier => codeFile(specifier, file) ?? []);
}
function firstLoad(page: string, types = false): string[] {
  const seen = new Set([page]), queue = [page];
  for (let file = queue.pop(); file; file = queue.pop()) for (const next of loads(file, types)) if (!seen.has(next)) { seen.add(next); queue.push(next); }
  return [...seen].map(file => relative(WEB_ROOT, file));
}
const pages = (folder: string): string[] => readdirSync(folder, { withFileTypes: true }).flatMap(entry => entry.isDirectory() ? pages(join(folder, entry.name)) : /^(page|layout)\.tsx$/.test(entry.name) ? [join(folder, entry.name)] : []);
const ofInvoicing = (file: string) => file.includes("/invoicing/") || basename(file).startsWith("business-invoices");

test("no page loads the code of Facturación before Facturación opens", () => {
  const loaded = new Set(pages(join(WEB_ROOT, "app")).flatMap(page => firstLoad(page).filter(ofInvoicing)));
  expect([...loaded]).toEqual(["components/business-app/invoicing/InvoiceWorkspaceEntry.tsx"]);
});

// A `*-preview-model.ts` file holds what only the full invoicing shell runs: its sums, its states and its made-up data.
test("the connected screens take nothing from the models of the full invoicing shell, not even a type", () => {
  const connected = firstLoad(join(WEB_ROOT, "components/business-app/invoicing/ConnectedInvoicingWorkspace.tsx"), true);
  expect(connected.filter(file => ofInvoicing(file) && file.endsWith("-preview-model.ts"))).toEqual([]);
});
