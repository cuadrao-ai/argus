// Find where the web turns each given API problem code into words.
// Reads a JSON array of codes on stdin and writes {code: places} for every code that has a place.
// A place is a source file that reads the code as a literal, or a locale key family read by a template key.
import { readFileSync, readdirSync } from "node:fs";
import { basename, join } from "node:path";
import ts from "typescript";

const web = join(import.meta.dir, "../..");
const codes = new Set<string>(await Bun.stdin.json());

// Tests and sample data build problems; they never word them for a person.
const skipped = (path: string) => /(^|\/)(__tests__|e2e|test-fixtures)(\/|$)|\.test\.tsx?$/.test(path) || /fixture|sample/.test(basename(path));
const sources = ["app", "components", "lib"].flatMap(root =>
  readdirSync(join(web, root), { recursive: true, encoding: "utf8" })
    .map(path => join(root, path))
    .filter(path => /\.tsx?$/.test(path) && !skipped(path)));

const keys = new Set<string>();
const collect = (value: unknown, prefix: string) => {
  if (value && typeof value === "object") for (const [key, child] of Object.entries(value)) collect(child, prefix ? `${prefix}.${key}` : key);
  else keys.add(prefix);
};
collect(JSON.parse(readFileSync(join(web, "public/locales/es-419/common.json"), "utf8")), "");

const comparisons = new Set([ts.SyntaxKind.EqualsEqualsEqualsToken, ts.SyntaxKind.ExclamationEqualsEqualsToken, ts.SyntaxKind.EqualsEqualsToken, ts.SyntaxKind.ExclamationEqualsToken]);
// A literal reads a code as a map key, a case, a comparison, a call argument, a list member or a named constant.
// A type, a property value or a constructed error only carries it.
function readsCode(literal: ts.StringLiteralLike): boolean {
  const parent = literal.parent;
  return ts.isCaseClause(parent)
    || (ts.isBinaryExpression(parent) && comparisons.has(parent.operatorToken.kind))
    || (ts.isCallExpression(parent) && parent.arguments.some(argument => argument === literal))
    || ts.isArrayLiteralExpression(parent)
    || ts.isVariableDeclaration(parent);
}

const places = new Map<string, Set<string>>();
const place = (code: string, where: string) => {
  if (codes.has(code)) places.set(code, (places.get(code) ?? new Set()).add(where));
};
const keyPrefix = /^[a-z0-9_]+(\.[a-z0-9_]+)*\.$/;
const keySuffix = /^(\.[a-z0-9_]+)*$/;

for (const path of sources) {
  const text = readFileSync(join(web, path), "utf8");
  const source = ts.createSourceFile(path, text, ts.ScriptTarget.Latest, true, path.endsWith(".tsx") ? ts.ScriptKind.TSX : ts.ScriptKind.TS);
  const visit = (node: ts.Node) => {
    if (ts.isPropertyAssignment(node) && (ts.isIdentifier(node.name) || ts.isStringLiteral(node.name))) place(node.name.text, path);
    else if (ts.isStringLiteralLike(node) && readsCode(node)) place(node.text, path);
    else if (ts.isTemplateExpression(node) && node.templateSpans.length === 1 && keyPrefix.test(node.head.text)) {
      const suffix = node.templateSpans[0].literal.text;
      if (keySuffix.test(suffix)) for (const code of codes) if (keys.has(`${node.head.text}${code}${suffix}`)) place(code, `locale ${node.head.text}{code}${suffix}`);
    }
    ts.forEachChild(node, visit);
  };
  visit(source);
}

const found = Object.fromEntries([...places].sort(([a], [b]) => a.localeCompare(b)).map(([code, where]) => [code, [...where].sort()]));
process.stdout.write(JSON.stringify(found));
