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
    ["business.dossier.prepare_only", "Puedes revisar y preparar este documento. Lo acepta el dueño o un administrador.", "Your permission allows preparing this record. A person with acceptance permission must accept it."],
    ["business.switcher.access_line", "Ahora tienes acceso a {{name}} · {{role}}.", "You now have access to {{name}} · {{role}}."],
    ["business.lifecycle.transfer.accept_body", "Serás el dueño. Solo tú podrás cerrar o traspasar el negocio. {{ownerName}} podrá seguir editando. La lectura automática de documentos se apaga hasta que tú o un administrador la activen. No se puede deshacer.", "You will become the owner. Only you can close or hand over the business. {{ownerName}} can keep editing. Automatic document reading turns off until you or an admin turn it on. This cannot be undone."],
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

describe("Business toast copy", () => {
  test.each([
    ["business.lifecycle.transfer.accepted", "Traspaso completado.", "Handover completed."],
    ["business.lifecycle.transfer.declined_recipient", "Traspaso rechazado.", "Handover declined."],
    ["business.lifecycle.transfer.cancelled", "Traspaso retirado.", "Handover withdrawn."],
    ["identity.business_created", "{{name}} creado.", "{{name}} created."],
    ["business.document_delete.restored_in_records", "Documento restaurado en Registros.", "Document restored to Records."],
    ["business.document_delete.restored", "Documento restaurado en la Bandeja.", "Document restored to the Inbox."],
    ["business.document_delete.purged", "Documento borrado definitivamente.", "Document deleted for good."],
    ["business.transactions.reporting.export.saved", "Guardado.", "Saved."],
    ["business.transactions.reporting.export.done", "Listo. Revisa tus descargas.", "Done. Check your downloads."],
    ["business.transactions.toast.igualadas_one", "{{count}} igualada.", "{{count}} matched."],
    ["business.transactions.toast.igualadas_other", "{{count}} igualadas.", "{{count}} matched."],
    ["business.transactions.toast.igualada", "Igualada: {{name}}, {{amount}}.", "Matched: {{name}}, {{amount}}."],
    ["business.transactions.toast.rechazada", "Quitamos esa sugerencia.", "Suggestion removed."],
    ["business.transactions.toast.sin_comprobante", "Marcada: {{reason}}.", "Marked: {{reason}}."],
    ["business.transactions.toast.desigualada", "Desigualada: {{name}}.", "Unmatched: {{name}}."],
    ["business.transactions.layout.views.deleted", "Se eliminó «{{name}}».", "Deleted “{{name}}”."],
    ["cuadrao_invitation.sent_confirmation", "Invitación enviada a {{email}}.", "Invitation sent to {{email}}."],
    ["business.review.gone", "Ese documento ya no está.", "That document is no longer here."],
    ["business.expenses.gone", "Ese gasto ya no está.", "That expense is no longer here."],
    ["business.search.record_unavailable", "Ese registro ya no está.", "That record is no longer here."],
    ["business.email.not_found", "Ese correo ya no está.", "That email is no longer here."],
  ])("%s carries the approved words and period in both languages", (key, spanish, english) => {
    expect(translationAt(es419, key)).toBe(spanish);
    expect(translationAt(en, key)).toBe(english);
  });
});

test("Spanish period words carry their accent throughout the locale", () => {
  const text = JSON.stringify(es419);
  expect(text.match(/periodo/gi) ?? []).toEqual([]);
});

function stringsUnder(tree: unknown, path: string): [string, string][] {
  if (typeof tree === "string") return [[path, tree]];
  if (typeof tree !== "object" || tree === null) return [];
  return Object.entries(tree).flatMap(([key, value]) => stringsUnder(value, `${path}.${key}`));
}

describe("handing over a Business", () => {
  test.each([
    ["es-419", es419, /transf/i],
    ["en", en, /transfer/i],
  ])("%s never calls it a transfer, the bank word", (_name, locale, bankWord) => {
    const strays = stringsUnder(locale.business.lifecycle, "business.lifecycle").filter(([, value]) => bankWord.test(value));
    expect(strays).toEqual([]);
  });

  test.each([
    ["business.lifecycle.transfer.title", "Traspasar negocio", "Hand over business"],
    ["business.lifecycle.transfer.request", "Solicitar traspaso", "Request handover"],
    ["business.lifecycle.deletion.warning", "Eres el único dueño de {{businessName}}. Traspásalo o ciérralo antes de borrar tu cuenta.", "You are the sole owner of {{businessName}}. Hand it over or close it before deleting your account."],
  ])("%s carries the hand-over words", (key, spanish, english) => {
    expect(translationAt(es419, key)).toBe(spanish);
    expect(translationAt(en, key)).toBe(english);
  });

  test.each([
    ["business.dossier.kind.transfer", "Transferencia", "Transfer"],
    ["business.invoicing_preview.method_transfer", "Transferencia", "Bank transfer"],
  ])("%s keeps the bank word", (key, spanish, english) => {
    expect(translationAt(es419, key)).toBe(spanish);
    expect(translationAt(en, key)).toBe(english);
  });
});

describe("the Negocio page's words", () => {
  const settings = (locale: LocaleTree) => (locale.business as LocaleTree).settings as LocaleTree;

  test.each([["es-419", es419], ["en", en]] as const)("%s keeps no checklist key and no «Completa tu perfil»", (_name, locale) => {
    expect(Object.keys(settings(locale)).filter((key) => key.startsWith("profile_checklist"))).toEqual([]);
    expect(JSON.stringify(settings(locale)).includes("Completa tu perfil")).toBe(false);
  });

  test("the locked words are the ones the page reads", () => {
    expect(translationAt(es419, "business.settings.tab_propiedad")).toBe("Propiedad");
    expect(translationAt(es419, "business.settings.profile_tax_id_help")).toBe("Va en tus reportes fiscales.");
    expect(translationAt(es419, "business.settings.profile_legal_name_help")).toBe("El nombre registrado en la DGII.");
    expect(translationAt(es419, "business.settings.read_only")).toBe("Solo el dueño o un administrador puede cambiar estos datos.");
    expect(translationAt(es419, "business.dgii.tax_id_label")).toBe("RNC o cédula");
    expect(translationAt(es419, "business.search.go_team")).toBeUndefined();
  });
});

describe("«documento», not «recibo» (#2753)", () => {
  const KEPT_RECIBO: Record<string, string> = {
    "business.consent.body": "Legal consent text; it changes only with the founder's sign-off.",
    "settings.whatsapp.intro_body": "Founder lock: lists of what people send keep «facturas y recibos».",
    "business.guide_cards.bandeja_intro.upload.body": "Founder lock: lists of what people send keep «facturas y recibos».",
    "business.home_setup.steps.receipt_reading.body": "Founder lock: lists of what people send keep «facturas y recibos».",
    "business.home_setup.steps.receiving_address.body": "Founder lock: lists of what people send keep «facturas y recibos».",
    "business.inicio.attention.first_day_body": "Founder lock: lists of what people send keep «facturas y recibos».",
  };
  const recibo = /\brecibos?\b/i;
  const spanish = stringsUnder(es419, "").map(([path, value]) => [path.slice(1), value] as const);

  test("es-419 says «recibo» only where a lock keeps it", () => {
    expect(spanish.filter(([key, value]) => recibo.test(value) && !(key in KEPT_RECIBO)).map(([key]) => key)).toEqual([]);
  });

  test("every kept key still says «recibo», so a stale entry leaves the list", () => {
    expect(Object.keys(KEPT_RECIBO).filter((key) => !recibo.test(translationAt(es419, key) ?? ""))).toEqual([]);
  });
});
