import { join } from "node:path";

export const distDir = process.env.NEXT_DIST_DIR ?? ".next";

export function scriptHashFile(directory = distDir) {
  return join(directory, "script-hashes.json");
}
