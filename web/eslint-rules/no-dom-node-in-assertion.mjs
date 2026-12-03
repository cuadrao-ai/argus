import ts from "typescript";

const ASSERT_MODULE = /^(node:)?assert(\/strict)?$/;
// These fail only on a missing value, so the failure prints null or a length.
const PRINTS_NO_NODE = new Set(["toBeTruthy", "toBeDefined", "toHaveLength", "not.toBeNull", "not.toBeUndefined"]);
const NOT_A_NODE_BUT_REACHES_ONE = new Set(["EventTarget", "Window"]);

function canHoldDomNode(checker, type, depth = 0) {
  if (depth > 3) return false;
  const known = checker.getBaseConstraintOfType(type) ?? type;
  if (known.isUnionOrIntersection()) {
    return known.types.some((part) => canHoldDomNode(checker, part, depth + 1));
  }
  if (known.flags & (ts.TypeFlags.Any | ts.TypeFlags.Unknown)) return false;
  if (known.getProperty("nodeType") || NOT_A_NODE_BUT_REACHES_ONE.has(known.symbol?.name)) return true;
  const item = known.getNumberIndexType();
  return item ? canHoldDomNode(checker, item, depth + 1) : false;
}

/**
 * Needs type information: `parserOptions.projectService` in the config.
 */
const noDomNodeInAssertion = {
  meta: {
    type: "problem",
    schema: [],
    messages: {
      node: '`{{text}}` can be a DOM node, and a failed assertion prints the node, its document and its window without end. Compare first: assert.ok(a === b, "what should be true") or expect(a === b).toBe(true).',
    },
  },
  create(context) {
    const services = context.sourceCode.parserServices;
    const checker = services.program.getTypeChecker();
    const assertObjects = new Set();
    const assertMethods = new Map();

    const firstDomNode = (args) =>
      args.find((arg) => arg.type !== "SpreadElement" && canHoldDomNode(checker, services.getTypeAtLocation(arg)));

    const report = (node, culprit) => {
      if (culprit) context.report({ node, messageId: "node", data: { text: context.sourceCode.getText(culprit) } });
    };

    const assertMethod = (callee) => {
      if (callee.type === "Identifier") {
        return assertObjects.has(callee.name) ? "ok" : assertMethods.get(callee.name);
      }
      const named =
        callee.type === "MemberExpression" &&
        callee.object.type === "Identifier" &&
        assertObjects.has(callee.object.name) &&
        callee.property.type === "Identifier";
      return named ? callee.property.name : undefined;
    };

    /** `expect(subject).not.toBe` gives the expect call and "not.toBe". */
    const expectChain = (callee) => {
      const names = [];
      let at = callee;
      while (at.type === "MemberExpression" && at.property.type === "Identifier") {
        names.unshift(at.property.name);
        at = at.object;
      }
      const isExpect = at.type === "CallExpression" && at.callee.type === "Identifier" && at.callee.name === "expect";
      return isExpect && names.length > 0 ? { subject: at.arguments, matcher: names.join(".") } : undefined;
    };

    return {
      ImportDeclaration(node) {
        if (!ASSERT_MODULE.test(node.source.value)) return;
        for (const spec of node.specifiers) {
          if (spec.type === "ImportSpecifier") assertMethods.set(spec.local.name, spec.imported.name);
          else assertObjects.add(spec.local.name);
        }
      },
      CallExpression(node) {
        const method = assertMethod(node.callee);
        if (method) {
          // assert.ok(node) fails only on a missing node, and prints null.
          if (method !== "ok") report(node, firstDomNode(node.arguments));
          return;
        }
        const chain = expectChain(node.callee);
        if (!chain) return;
        const subject = PRINTS_NO_NODE.has(chain.matcher) ? [] : chain.subject;
        report(node, firstDomNode([...subject, ...node.arguments]));
      },
    };
  },
};

export default noDomNodeInAssertion;
