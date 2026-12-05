import { describe, expect, test } from "bun:test";
import { readdirSync, readFileSync } from "node:fs";
import { join, relative } from "node:path";
import ts from "typescript";
import privateFields from "../../src/argus/domain/artifact_prose_fields.json";
import rootProseFields from "../../src/argus/domain/artifact_root_prose_fields.json";

const privateKeys = new Set(privateFields);
const root = join(import.meta.dir, "..");

function privateReads(source: string, fields = privateKeys): Array<{ key: string; expression: string; node: ts.Node }> {
  const file = ts.createSourceFile("surface.tsx", source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  const cssBindings = new Set(file.statements.flatMap((node) => ts.isImportDeclaration(node) && ts.isStringLiteral(node.moduleSpecifier) && node.moduleSpecifier.text.endsWith(".module.css") && node.importClause?.name ? [node.importClause.name.text] : []));
  const shadowed = new Set<string>();
  const findShadows = (node: ts.Node): void => {
    if ((ts.isVariableDeclaration(node) || ts.isParameter(node) || ts.isFunctionDeclaration(node)) && node.name && ts.isIdentifier(node.name)) shadowed.add(node.name.text);
    ts.forEachChild(node, findShadows);
  };
  findShadows(file);
  const cssAttribute = (node: ts.Node): boolean => {
    if (!(ts.isPropertyAccessExpression(node) || ts.isElementAccessExpression(node)) || !ts.isIdentifier(node.expression) || !cssBindings.has(node.expression.text) || shadowed.has(node.expression.text)) return false;
    for (let parent = node.parent; parent; parent = parent.parent) {
      if (ts.isJsxAttribute(parent)) return ["className", "style"].includes(parent.name.getText(file));
      if (ts.isJsxElement(parent) || ts.isJsxSelfClosingElement(parent) || ts.isStatement(parent)) return false;
    }
    return false;
  };
  const aliases = new Map<string, string>();
  const reads: Array<{ key: string; expression: string; node: ts.Node }> = [];
  const literal = (node: ts.Node | undefined): string | undefined => node && ts.isStringLiteralLike(node)
    ? node.text : node && ts.isIdentifier(node) ? aliases.get(node.text) : undefined;
  function visit(node: ts.Node): void {
    if (ts.isVariableDeclaration(node) && ts.isIdentifier(node.name)) {
      const value = literal(node.initializer);
      if (value) aliases.set(node.name.text, value);
    }
    const key = ts.isPropertyAccessExpression(node) ? node.name.text
      : ts.isElementAccessExpression(node) ? literal(node.argumentExpression)
      : ts.isBindingElement(node) ? (node.propertyName?.getText(file).replace(/["']/g, "") ?? node.name.getText(file))
      : undefined;
    if (key && fields.has(key) && !cssAttribute(node)) reads.push({ key, expression: node.getText(file), node });
    ts.forEachChild(node, visit);
  }
  visit(file);
  return reads;
}

function functionOwner(node: ts.Node): string {
  for (let parent = node.parent; parent; parent = parent.parent) {
    if (ts.isFunctionDeclaration(parent) && parent.name) return parent.name.text;
    if ((ts.isArrowFunction(parent) || ts.isFunctionExpression(parent))
      && ts.isVariableDeclaration(parent.parent)) return parent.parent.name.getText();
  }
  return "<module>";
}

function rootReaderInventory(overrides = new Map<string, string>()): Record<string, number> {
  const inventory: Record<string, number> = {};
  for (const path of sourceFiles(root)) {
    const file = relative(root, path);
    // Artifact presentation and its common transcript adapter own this
    // boundary. New result/artifact helpers are covered by construction.
    if (!/(?:^|\/)(?:artifact-|result-|confirmation-|conversation-preview|chat-message-|chat-card-copy-|ChatMessage\.|RunDossierView\.)/.test(file)) continue;
    for (const read of privateReads(overrides.get(file) ?? readFileSync(path, "utf8"), new Set(rootProseFields))) {
      const identity = `${file}:${functionOwner(read.node)}:${read.expression}`;
      inventory[identity] = (inventory[identity] ?? 0) + 1;
    }
  }
  return inventory;
}

function readoutReaderInventory(overrides = new Map<string, string>()): Record<string, number> {
  const inventory: Record<string, number> = {};
  for (const path of sourceFiles(root)) {
    const file = relative(root, path);
    const source = overrides.get(file) ?? readFileSync(path, "utf8");
    const fields = new Set(["result_readout_content", "readoutContent", "resultReadoutContent"]);
    if (file === "lib/result-readout-content.ts") fields.add("text");
    const record = (node: ts.Node, expression: string) => {
      const identity = `${file}:${functionOwner(node)}:${expression}`;
      inventory[identity] = (inventory[identity] ?? 0) + 1;
    };
    for (const read of privateReads(source, fields)) record(read.node, read.expression);
    const parsed = ts.createSourceFile(file, source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
    const visit = (node: ts.Node): void => {
      if (ts.isCallExpression(node) && ["resultReadoutContentFromMetadata", "resultReadoutText"].includes(node.expression.getText())) {
        record(node, node.expression.getText());
      }
      ts.forEachChild(node, visit);
    };
    visit(parsed);
  }
  return inventory;
}

function sourceFiles(directory: string): string[] {
  return readdirSync(directory, { withFileTypes: true }).flatMap((entry) => {
    if (entry.name.startsWith(".") || ["node_modules", "__tests__", "e2e", "public", "test-results", "playwright-report"].includes(entry.name)) return [];
    const path = join(directory, entry.name);
    return entry.isDirectory() ? sourceFiles(path) : /\.tsx?$/.test(path) ? [path] : [];
  });
}

describe("private artifact prose AST boundary", () => {
  test("CSS module classes are distinct from retained artifact prose", () => {
    expect(privateReads('import cells from "./cells.module.css"; const view = <div className={cells.breakdown} style={{ color: cells.quick_take }} />')).toHaveLength(0);
    for (const source of [
      'const styles = artifact; const view = <div className={styles.breakdown} />',
      'import styles from "./data"; const view = <div className={styles.breakdown} />',
      'import styles from "./cells.module.css"; const view = <div>{artifact.breakdown}</div>',
      'import styles from "./cells.module.css"; const view = <div>{styles.breakdown}</div>',
      'import styles from "./cells.module.css"; function view(styles) { return <div className={styles.breakdown} /> }',
    ]) expect(privateReads(source).length).toBeGreaterThan(0);
  });


  test("retained root prose has only exact generic transcript readers", () => {
    expect(rootReaderInventory()).toEqual({});
  });

  test.each([
    "return <p>{card.quick_take}</p>",
    "return card['breakdown'] || fallback",
    "const { result_readout: saved } = response; return saved",
    "const key = 'quick_take'; return card[key]",
    "return <p>{record.audit_context?.text}</p>",
  ])("rejects a new template or compatibility fallback: %s", (source) => {
    expect(privateReads(`function template(card, response, record, fallback) { ${source} }`).length).toBeGreaterThan(0);
  });


  test("the web has no investing result prose reader", () => {
    expect(readoutReaderInventory()).toEqual({});
  });

  test("every web consumer is barred from reading retained source fields", () => {
    const forbidden: string[] = [];
    for (const path of sourceFiles(root)) {
      for (const read of privateReads(readFileSync(path, "utf8"))) {
        forbidden.push(`${relative(root, path)}: ${read.expression}`);
      }
    }
    expect(forbidden).toEqual([]);
  });
});
