import { copyFileSync, mkdirSync } from "node:fs";
import { dirname } from "node:path";
import { fileURLToPath } from "node:url";

const source = fileURLToPath(
  new URL("../../shared/cuadrao_shared/support_contact.json", import.meta.url),
);
const destinations = [
  fileURLToPath(new URL("../lib/support-contact.local.json", import.meta.url)),
  // The web build typechecks the site layout, which reads its own copy.
  fileURLToPath(
    new URL(`../../${"marketing"}/lib/email/support-contact.local.json`, import.meta.url),
  ),
];
for (const destination of destinations) {
  mkdirSync(dirname(destination), { recursive: true });
  copyFileSync(source, destination);
}
