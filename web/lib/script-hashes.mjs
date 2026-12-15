import { createHash } from "node:crypto";
import { readFile, writeFile } from "node:fs/promises";
import { join } from "node:path";

export function scriptHashFile(directory) {
  return join(directory, "script-hashes.json");
}

// Hash only trusted build output, never HTML from a live request.
export function inlineHashes(html) {
  const hashes = new Set();
  for (const [, attrs, body] of html.matchAll(/<script\b([^>]*)>([\s\S]*?)<\/script>/gi)) {
    if (!body || /\bsrc\s*=/i.test(attrs)) continue;
    const digest = createHash("sha256").update(body.replace(/\r\n?/g, "\n")).digest("base64");
    hashes.add(`'sha256-${digest}'`);
  }
  return [...hashes];
}

// Dynamic pages share the layout bootstrap, but the global error shell replaces it.
export function layoutHashes(pages) {
  const all = Object.keys(pages).filter(path => path !== "/_global-error").map(path => pages[path]);
  if (!all.length) throw new Error("No built pages for script hashes");
  return all[0].filter(hash => all.every(page => page.includes(hash)));
}

/** @type {import("next").NextAdapter} */
const adapter = {
  name: "script-hashes",
  async onBuildComplete({ outputs, distDir }) {
    const pages = {};
    for (const page of outputs.prerenders) {
      if (page.htmlSize === undefined || !page.fallback?.filePath) continue;
      pages[page.pathname] = inlineHashes(await readFile(page.fallback.filePath, "utf8"));
    }
    const missing = outputs.staticFiles.find(file => file.pathname === "/404");
    if (missing) pages["/404"] = inlineHashes(await readFile(missing.filePath, "utf8"));
    const shared = layoutHashes(pages);
    const routes = outputs.appPages.map(page => page.pathname);
    await writeFile(scriptHashFile(distDir), JSON.stringify({ pages, shared, routes }));
  },
};

export default adapter;
