import { existsSync, lstatSync, mkdirSync, realpathSync, rmSync, symlinkSync, unlinkSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const repo = dirname(dirname(fileURLToPath(import.meta.url)));
const shared = join(repo, "shared");

function linkPackage(link, relativeTarget) {
  mkdirSync(dirname(link), { recursive: true });
  try {
    const stat = lstatSync(link);
    if (stat.isSymbolicLink()) unlinkSync(link);
    else if (realpathSync(link) === realpathSync(shared)) {
      throw new Error(`refusing to replace ${link}`);
    } else rmSync(link, { recursive: true });
  } catch (error) {
    if (error.code !== "ENOENT") throw error;
  }
  symlinkSync(relativeTarget, link);
}

linkPackage(join(repo, "node_modules", "@cuadrao", "shared"), "../../shared");
for (const app of ["web", "marketing"]) {
  const modules = join(repo, app, "node_modules");
  if (!existsSync(modules)) continue;
  linkPackage(join(modules, "@cuadrao", "shared"), "../../../shared");
}
