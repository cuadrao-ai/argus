import assert from "node:assert/strict";
import { afterAll, beforeAll, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import type { ReceiptPart } from "@/lib/business-dossier";

beforeAll(() => {
  GlobalRegistrator.register({ url: "http://localhost/biz" });
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
});
afterAll(async () => { await GlobalRegistrator.unregister(); });

const words = [
  ["reading", "Leyendo…"],
  ["held_day", "Se lee mañana · Hoy se alcanzó el límite de lecturas."],
  ["held_month", "Se lee el próximo mes: se alcanzó el límite de lecturas"],
  ["cant_read", "No pudimos leer la parte nueva · Nada cambió."],
  ["not_read", "Sin leer"],
] as const;

for (const [state, word] of words) test(`the server's part state ${state} uses the locked notice`, async () => {
  const { act } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const { I18nextProvider } = await import("react-i18next");
  const { default: ReceiptPartNotice } = await import("@/components/business-app/dossier/ReceiptPartNotice");
  const i18n = (await import("i18next")).default.createInstance();
  await i18n.init({ lng: "es-419", resources: { "es-419": { translation: (await import("@/public/locales/es-419/common.json")).default } } });
  const file = { receipt_id: "id", filename: "factura.pdf", size_bytes: 100, media_type: "application/pdf", channel: "web", sent_by: null, received_at: "2026-12-09T00:00:00Z", read_state: state, display_fields: [] } satisfies ReceiptPart;
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  try {
    await act(async () => root.render(<I18nextProvider i18n={i18n}><ReceiptPartNotice part={file} /></I18nextProvider>));
    assert.equal(host.textContent, word);
  } finally {
    await act(async () => root.unmount());
    host.remove();
  }
});
