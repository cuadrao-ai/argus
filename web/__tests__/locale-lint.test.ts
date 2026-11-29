import { describe, expect, test } from "bun:test";
import { readdirSync, readFileSync } from "node:fs";
import { join, relative } from "node:path";

const WEB = join(import.meta.dir, "..");
const LANGUAGES = ["es-419", "en"] as const;
const SOURCE_FOLDERS = ["app", "components", "lib", "server"];
/** The server reads these paths, whole, through its generated copy of the words. */
const SERVER_WORDS = join(WEB, "../src/argus/domain/business/records_file_words.generated.json");
/** These words leave with the chat code, and the backend reads some of them until then. Only the twin rule holds for them. */
const CHAT_ERA = new Set(["chat", "tools", "command_palette", "conversation_preview", "recents_quick_peek"]);
/** Retired implementations that stay gone. */
const RETIRED_NAMES = [
  "foundation/PrimaryUpload", "readClipboardFile", "documentIcon",
  "receipt-currencies", "factStanding", "recordFactRows", "fiscalFactRows", "totalMismatch", "KIND_FIELDS", "useGrowingNoteBox", "rncStatus",
  "wide-canvas", "useWideCanvas", "OPEN_ROW_CLASS", "calendarPanel", "calendarBody", "calendarInputs", "monthNavigation", "viewsList", "totalAction", "breakdownList", "exclusions summary",
];
/** Named by the design contract, which no screen shows today. Decide the design row, then delete the entry. */
const DESIGN_ONLY = new Set(["business.activity.all_channels"]);
/** Locked words, each with one owner key. The noun "Documento" also names a tab, a region and a matched field. */
const ONE_OWNER = ["business.dossier.web", "business.dossier.row.no_data", "business.document_delete.unnamed"];
const SAME_NOUN = new Set(["business.dossier.document.region", "business.dossier.tab.documento", "business.transactions.tray.matched"]);

type Tree = { [key: string]: unknown };
/** A string or template literal: the text between its `${}` holes, and the holes' code. */
type Literal = { parts: string[]; holes: string[] };

function leaves(tree: Tree, prefix = ""): [string, unknown][] {
  return Object.entries(tree).flatMap(([key, value]) => {
    const path = prefix ? `${prefix}.${key}` : key;
    return value && typeof value === "object" && !Array.isArray(value) ? leaves(value as Tree, path) : [[path, value] as [string, unknown]];
  });
}

const STOP = /\/\/|\/\*|["'`{}]/g;

/** Every string and template literal in a source file, nested ones included, with comments skipped. */
function literals(text: string): Literal[] {
  const found: Literal[] = [];
  let at = 0;
  const past = (token: string) => {
    const end = text.indexOf(token, at + 2);
    return end < 0 ? text.length : end + token.length;
  };
  const code = (inHole: boolean) => {
    let depth = 0;
    for (;;) {
      STOP.lastIndex = at;
      const stop = STOP.exec(text);
      if (!stop) return void (at = text.length);
      at = stop.index;
      const mark = stop[0];
      if (mark === "//") at = past("\n");
      else if (mark === "/*") at = past("*/");
      else if (mark === "`") template();
      else if (mark === '"' || mark === "'") quoted(mark);
      else if (inHole && mark === "}" && depth === 0) return;
      else {
        depth += mark === "{" ? 1 : -1;
        at += 1;
      }
      if (at >= text.length) return;
    }
  };
  const quoted = (quote: string) => {
    let end = at + 1;
    while (end < text.length && text[end] !== quote && text[end] !== "\n") end += text[end] === "\\" ? 2 : 1;
    found.push({ parts: [text.slice(at + 1, end)], holes: [] });
    at = end + 1;
  };
  const template = () => {
    const literal: Literal = { parts: [], holes: [] };
    let start = at + 1;
    let end = start;
    while (end < text.length && text[end] !== "`") {
      if (text[end] === "\\") end += 2;
      else if (text[end] === "$" && text[end + 1] === "{") {
        literal.parts.push(text.slice(start, end));
        at = end + 2;
        code(true);
        literal.holes.push(text.slice(end + 2, at).trim());
        start = end = at + 1;
      } else end += 1;
    }
    literal.parts.push(text.slice(start, end));
    found.push(literal);
    at = end + 1;
  };
  code(false);
  return found;
}

const catalogs = Object.fromEntries(LANGUAGES.map((language) =>
  [language, new Map(leaves(JSON.parse(readFileSync(join(WEB, "public/locales", language, "common.json"), "utf8"))))])) as Record<(typeof LANGUAGES)[number], Map<string, unknown>>;
const keys = new Set(catalogs["es-419"].keys());
const branches = new Set([...keys].flatMap((key) => key.split(".").slice(1).map((_, end) => key.split(".").slice(0, end + 1).join("."))));
const namespaces = new Set([...keys].map((key) => key.split(".")[0]));
const PLURAL = /_(zero|one|two|few|many|other)$/;
const names = (key: string) => [key, key.replace(PLURAL, "")];
const exists = (name: string) => keys.has(name) || branches.has(name) || keys.has(`${name}_one`) || keys.has(`${name}_other`);
const chatEra = (name: string) => CHAT_ERA.has(name.split(".")[0]);
const KEY_NAME = /^[a-z][a-z0-9_]*(?:\.[A-Za-z0-9_-]+)+\.?$/;
const isKeyName = (text: string) => KEY_NAME.test(text) && namespaces.has(text.split(".")[0]);
const escape = (text: string) => text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

const sources = SOURCE_FOLDERS.flatMap((folder) =>
  (readdirSync(join(WEB, folder), { recursive: true }) as string[])
    .filter((name) => !name.includes("__tests__") && !/\.test\./.test(name))
    .map((name) => join(WEB, folder, name)));
const files = sources.filter((path) => /\.(tsx?|jsx?|mjs)$/.test(path))
  .map((path) => ({ path: relative(WEB, path), text: readFileSync(path, "utf8") }));

const CONSTANT = /\bconst\s+(\w+)\s*=\s*"([a-z][\w.]*)"/g;
const ALIAS = /\b([A-Z][A-Z0-9_]*)\s+as\s+([A-Z][A-Z0-9_]*)\b/g;
const CATALOG_IMPORT = /import\s+(\w+)\s+from\s+"[^"]*locales\/(?:es-419|en)\/common\.json"/g;
const shared = new Map(files.flatMap(({ text }) => [...text.matchAll(CONSTANT)].filter(([, name]) => /^[A-Z]/.test(name)).map(([, name, value]) => [name, value] as const)));
for (const { text } of files) for (const [, name, alias] of text.matchAll(ALIAS)) if (shared.has(name)) shared.set(alias, shared.get(name)!);

const named = new Set<string>();
const whole = new Set<string>(Object.keys(JSON.parse(readFileSync(SERVER_WORDS, "utf8")).en));
const families: { file: string; template: string; pattern: RegExp }[] = [];
const missing: string[] = [];

function nameKey(file: string, name: string) {
  if (!isKeyName(name) || chatEra(name)) return;
  if (name.endsWith(".")) {
    if (branches.has(name.slice(0, -1))) whole.add(name.slice(0, -1));
    else missing.push(`${file}: "${name}" starts no key`);
  } else if (exists(name)) named.add(name);
  else missing.push(`${file}: "${name}" is in neither catalog`);
}

/** The longest catalog path a property chain such as `.auth.screen.title.replace` walks. */
function walked(chain: string) {
  const parts = chain.split(".").filter(Boolean);
  while (parts.length && !exists(parts.join("."))) parts.pop();
  return parts.join(".");
}

for (const language of LANGUAGES) {
  for (const value of catalogs[language].values()) {
    for (const [, nested] of String(value).matchAll(/\$t\(([\w.-]+)/g)) nameKey(`public/locales/${language}/common.json`, nested);
  }
}
for (const { path, text } of files) {
  const local = new Map([...text.matchAll(CONSTANT)].map(([, name, value]) => [name, value] as const));
  for (const { parts, holes } of literals(text)) {
    let template = parts[0];
    holes.forEach((hole, index) => (template += (local.get(hole) ?? shared.get(hole) ?? `\${${hole}}`) + parts[index + 1]));
    const fixed = template.split(/\$\{[^}]*\}/);
    if (fixed.length === 1) nameKey(path, template);
    else if (!/[^\w.-]/.test(fixed.join("")) && fixed[0].includes(".") && namespaces.has(fixed[0].split(".")[0]) && !chatEra(fixed[0])) {
      families.push({ file: path, template, pattern: new RegExp(`^${fixed.map(escape).join("[\\w.-]+")}$`) });
    }
  }
  for (const [, binding] of text.matchAll(CATALOG_IMPORT)) {
    for (const [, alias, chain] of text.matchAll(new RegExp(`(?:\\bconst\\s+(\\w+)\\s*=\\s*)?\\b${binding}((?:\\.\\w+)+)`, "g"))) {
      const branch = walked(chain);
      const uses = alias ? [...text.matchAll(new RegExp(`\\b${alias}\\b(\\.\\w+)*`, "g"))].slice(1) : [];
      if (alias && branches.has(branch) && uses.every(([, property]) => property)) uses.forEach(([use]) => whole.add(walked(`${branch}${use.slice(alias.length)}`)));
      else if (branch) whole.add(branch);
    }
  }
}

const read = (key: string) =>
  chatEra(key) ||
  DESIGN_ONLY.has(key) ||
  names(key).some((name) => named.has(name)) ||
  key.split(".").some((_, end, parts) => whole.has(parts.slice(0, end + 1).join("."))) ||
  families.some(({ pattern }) => names(key).some((name) => pattern.test(name)));

describe("locale lint", () => {
  test("es-419 and en hold the same keys", () => {
    const [spanish, english] = LANGUAGES.map((language) => new Set(catalogs[language].keys()));
    const onlyIn = (a: Set<string>, b: Set<string>, language: string) => [...a].filter((key) => !b.has(key)).map((key) => `public/locales/${language}/common.json: ${key} has no twin`);
    expect([...onlyIn(spanish, english, "es-419"), ...onlyIn(english, spanish, "en")]).toEqual([]);
  });

  test("every key a source file names is in both catalogs", () => {
    const empty = families.filter(({ pattern }) => ![...keys].some((key) => names(key).some((name) => pattern.test(name))))
      .map(({ file, template }) => `${file}: \`${template}\` reaches no key`);
    expect([...missing, ...empty]).toEqual([]);
  });

  test("every catalog key has a reader", () => {
    expect([...keys].filter((key) => !read(key)).map((key) => `public/locales/es-419/common.json: ${key} has no reader`)).toEqual([]);
  });

  test("a locked word has one key in each catalog", () => {
    const repeats = LANGUAGES.flatMap((language) => ONE_OWNER.flatMap((owner) => {
      const words = String(catalogs[language].get(owner)).toLowerCase();
      return [...catalogs[language]].filter(([key, value]) => key !== owner && !SAME_NOUN.has(key) && String(value).toLowerCase() === words)
        .map(([key]) => `public/locales/${language}/common.json: ${key} repeats ${owner}`);
    }));
    expect(repeats).toEqual([]);
  });

  test("no source brings back a retired implementation", () => {
    const retired = new RegExp(`(?:^|[^\\w-])(${RETIRED_NAMES.map(escape).join("|")})(?![\\w-])`);
    const hits = sources.filter((path) => /\.(tsx?|css)$/.test(path)).flatMap((path) => {
      const match = retired.exec(readFileSync(path, "utf8"));
      return match ? [`${relative(WEB, path)}: ${match[1]}`] : [];
    });
    expect(hits).toEqual([]);
  });
});
