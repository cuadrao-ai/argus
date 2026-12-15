import { readFileSync } from "node:fs";
import { join } from "node:path";
import { TURNSTILE_SCRIPT_URL } from "./auth-captcha";

export const SCRIPT_REPORT = "Content-Security-Policy-Report-Only";
const sources = `script-src 'self' ${new URL(TURNSTILE_SCRIPT_URL).origin}`;

type ScriptHashes = { pages: Record<string, string[]>; shared: string[]; routes: string[] };
let built: ScriptHashes | undefined;

export function scriptPolicy(pathname: string) {
  if (process.env.NODE_ENV === "production") {
    built ??= JSON.parse(readFileSync(
      join(process.cwd(), process.env.NEXT_DIST_DIR ?? ".next", "script-hashes.json"), "utf8",
    )) as ScriptHashes;
  }
  return policyForPage(pathname, built);
}

export function policyForPage(pathname: string, manifest?: ScriptHashes) {
  const page = manifest?.pages[pathname];
  if (page) return { policy: [sources, ...page].join(" ") };

  const nonce = Buffer.from(crypto.randomUUID()).toString("base64");
  // Unknown paths may be served the built not-found page instead of a dynamic render.
  const hashes = manifest && !manifest.routes.includes(pathname) ? manifest.pages["/404"] : manifest?.shared;
  const policy = [sources, `'nonce-${nonce}'`, ...(hashes ?? [])].join(" ");
  return { nonce, policy };
}
