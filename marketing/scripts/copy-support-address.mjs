import { copyFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

const source = fileURLToPath(
  new URL("../../shared/cuadrao_shared/support_contact.json", import.meta.url),
);
const destination = fileURLToPath(
  new URL("../lib/email/support-contact.local.json", import.meta.url),
);
copyFileSync(source, destination);
