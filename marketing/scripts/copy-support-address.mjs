import { copyFileSync, mkdirSync } from "node:fs";
import { dirname } from "node:path";
import { fileURLToPath } from "node:url";

const shared = "../../shared/cuadrao_shared";
const pairs = [
  ["support_contact.json", "../lib/email/support-contact.local.json"],
  ["brand.json", "../lib/brand.local.json"],
];
for (const [name, target] of pairs) {
  const destination = fileURLToPath(new URL(target, import.meta.url));
  mkdirSync(dirname(destination), { recursive: true });
  copyFileSync(
    fileURLToPath(new URL(`${shared}/${name}`, import.meta.url)),
    destination,
  );
}
