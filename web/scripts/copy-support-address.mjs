import { copyFileSync, mkdirSync } from "node:fs";
import { dirname } from "node:path";
import { fileURLToPath } from "node:url";

const shared = "../../shared/cuadrao_shared";
const source = fileURLToPath(new URL(`${shared}/support_contact.json`, import.meta.url));
const brand = fileURLToPath(new URL(`${shared}/brand.json`, import.meta.url));
const destinations = [
  [source, fileURLToPath(new URL("../lib/support-contact.local.json", import.meta.url))],
  [brand, fileURLToPath(new URL("../lib/brand.local.json", import.meta.url))],
  // The web build typechecks the site layout, which reads its own copies.
  [
    source,
    fileURLToPath(
      new URL(`../../${"marketing"}/lib/email/support-contact.local.json`, import.meta.url),
    ),
  ],
  [
    brand,
    fileURLToPath(new URL(`../../${"marketing"}/lib/brand.local.json`, import.meta.url)),
  ],
];
for (const [from, destination] of destinations) {
  mkdirSync(dirname(destination), { recursive: true });
  copyFileSync(from, destination);
}
