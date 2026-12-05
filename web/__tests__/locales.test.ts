import { describe, expect, test } from "bun:test";

import en from "../public/locales/en/common.json";
import es419 from "../public/locales/es-419/common.json";

type LocaleTree = Record<string, unknown>;

function translationAt(locale: LocaleTree, dottedKey: string): string | undefined {
  let value: unknown = locale;
  for (const segment of dottedKey.split(".")) {
    if (typeof value !== "object" || value === null || !(segment in value)) {
      return undefined;
    }
    value = (value as LocaleTree)[segment];
  }
  return typeof value === "string" ? value : undefined;
}

describe("business dossier refresh copy", () => {
  test("es-419 supplies the Spanish label and English stays the fallback", () => {
    expect(translationAt(es419, "business.dossier.refresh")).toBe("Consultar registro actual");
    expect(translationAt(en, "business.dossier.refresh")).toBe("Check current record");
  });
});

describe("Business access copy", () => {
  test.each([
    ["workspace_setup_preview.permission_admin_detail", "Configura el negocio, gestiona colaboradores y acepta registros.", "Sets up the business, manages collaborators and accepts records."],
    ["business.dossier.prepare_only", "Puedes revisar y preparar este recibo. Lo acepta el dueño o un administrador.", "Your permission allows preparing this record. A person with acceptance permission must accept it."],
    ["business.switcher.access_line", "Ahora tienes acceso a {{name}} · {{role}}", "You now have access to {{name}} · {{role}}"],
    ["business.lifecycle.transfer.accept_body", "Serás el dueño. Solo tú podrás cerrar o transferir el negocio. {{ownerName}} podrá seguir editando. La lectura automática de documentos se apaga hasta que tú o un administrador la activen. No se puede deshacer.", "You will become the owner. Only you can close or transfer the business. {{ownerName}} can keep editing. Automatic document reading turns off until you or an admin turn it on. This cannot be undone."],
  ])("%s carries the approved words", (key, spanish, english) => {
    expect(translationAt(es419, key)).toBe(spanish);
    expect(translationAt(en, key)).toBe(english);
  });

  test.each([
    ["owner", "Dueño", "Owner"],
    ["admin", "Administrador", "Admin"],
    ["editor", "Editor", "Editor"],
    ["viewer", "Lector", "Viewer"],
  ])("the access line has a role label for %s", (role, spanish, english) => {
    expect(translationAt(es419, `workspace_setup_preview.permission_${role}`)).toBe(spanish);
    expect(translationAt(en, `workspace_setup_preview.permission_${role}`)).toBe(english);
  });
});

test("Spanish period words carry their accent throughout the locale", () => {
  const text = JSON.stringify(es419);
  expect(text.match(/periodo/gi) ?? []).toEqual([]);
});
