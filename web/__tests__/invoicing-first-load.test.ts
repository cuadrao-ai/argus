import { expect, test } from "bun:test";
import { existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import { basename, dirname, join, relative, resolve } from "node:path";

const WEB_ROOT = join(import.meta.dir, "..");
const SIDE_EFFECT = /^import\s+["']([^"']+)["']/gm;
const FROM = /^(?:import|export)\s+(?!type\b)([\w*\s{},$]+?)\s+from\s*["']([^"']+)["']/gm;
const ONLY_TYPES = /^\s*\{(?:\s*type\s[^,}]*,?)*\s*\}\s*$/;
const ANY_IMPORT = /\b(?:from|import)\s*\(?\s*["']([^"']+)["']/g;

function codeFile(specifier: string, from: string): string | null {
  const base = specifier.startsWith("@/") ? join(WEB_ROOT, specifier.slice(2)) : specifier.startsWith(".") ? resolve(dirname(from), specifier) : null;
  if (!base) return null;
  return ["", ".ts", ".tsx", "/index.ts", "/index.tsx"].map(end => base + end).find(path => /\.tsx?$/.test(path) && existsSync(path) && statSync(path).isFile()) ?? null;
}
/** The code a file loads at once: `import type`, a list of types and `import()` load nothing. */
function loads(file: string): string[] {
  const source = readFileSync(file, "utf8");
  const named = [...source.matchAll(FROM)].filter(([, names]) => !ONLY_TYPES.test(names)).map(([, , specifier]) => specifier);
  return [...[...source.matchAll(SIDE_EFFECT)].map(([, specifier]) => specifier), ...named].flatMap(specifier => codeFile(specifier, file) ?? []);
}
/** Every file that a file names in an import: also for a type alone, and to load later with `import()`. */
const names = (file: string) => [...readFileSync(file, "utf8").matchAll(ANY_IMPORT)].flatMap(([, specifier]) => codeFile(specifier, file) ?? []);
function reached(page: string, follow = loads): string[] {
  const seen = new Set([page]), queue = [page];
  for (let file = queue.pop(); file; file = queue.pop()) for (const next of follow(file)) if (!seen.has(next)) { seen.add(next); queue.push(next); }
  return [...seen].map(file => relative(WEB_ROOT, file));
}
const pages = (folder: string): string[] => readdirSync(folder, { withFileTypes: true }).flatMap(entry => entry.isDirectory() ? pages(join(folder, entry.name)) : /^(page|layout)\.tsx$/.test(entry.name) ? [join(folder, entry.name)] : []);
const ofInvoicing = (file: string) => file.includes("/invoicing/") || basename(file).startsWith("business-invoices");

test("no page loads the code of Facturación before Facturación opens", () => {
  const loaded = new Set(pages(join(WEB_ROOT, "app")).flatMap(page => reached(page).filter(ofInvoicing)));
  expect([...loaded]).toEqual(["components/business-app/invoicing/InvoiceWorkspaceEntry.tsx"]);
});

// A `*-preview-model.ts` file holds what only the full invoicing shell runs. The entry is the one file that loads the shell, and it does so later.
const INVOICING = "components/business-app/invoicing", ENTRY = join(WEB_ROOT, INVOICING, "InvoiceWorkspaceEntry.tsx");
const shellModels = (from: string, follow: (file: string) => string[]) => reached(from, follow).filter(file => ofInvoicing(file) && file.endsWith("-preview-model.ts"));

test("the connected screens take nothing from the models of the full invoicing shell: no type, and nothing to load later", () => {
  expect(shellModels(ENTRY, names)).toContain(`${INVOICING}/invoice-preview-model.ts`);
  expect(shellModels(join(WEB_ROOT, INVOICING, "ConnectedInvoicingWorkspace.tsx"), file => file === ENTRY ? [] : names(file))).toEqual([]);
});
