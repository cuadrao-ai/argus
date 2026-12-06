import assert from "node:assert/strict";
import { describe, test } from "bun:test";
import i18next from "i18next";
import { renderToStaticMarkup } from "react-dom/server";
import { I18nextProvider } from "react-i18next";

import english from "@/public/locales/en/common.json";
import spanish from "@/public/locales/es-419/common.json";
import ReceiptReadNotice from "../components/business-app/ReceiptReadNotice";
import type { ReceiptSummary } from "../lib/business-api";

type Served = Pick<ReceiptSummary, "activity" | "bandeja">;
const reading: Served = { activity: { state: "reading", unread: false, completion_cursor: null }, bandeja: { por_revisar: false, con_problema: false, leyendo: true } };
const savedUnread: Served = { activity: { state: "saved_unread", unread: true, completion_cursor: null }, bandeja: { por_revisar: false, con_problema: false, leyendo: false } };
const ready: Served = { activity: { state: "ready", unread: false, completion_cursor: null }, bandeja: { por_revisar: true, con_problema: false, leyendo: false } };
const readFailed: Served = { activity: { state: "read_failed", unread: false, completion_cursor: null }, bandeja: { por_revisar: false, con_problema: true, leyendo: false } };

async function render(receipt: Served, lng: "es-419" | "en", preparable = true) {
  const i18n = i18next.createInstance();
  await i18n.init({ lng, resources: { "es-419": { translation: spanish }, en: { translation: english } } });
  return renderToStaticMarkup(
    <I18nextProvider i18n={i18n}>
      <ReceiptReadNotice receipt={receipt} preparable={preparable} />
    </I18nextProvider>,
  );
}

describe("what a saved receipt says is happening to it", () => {
  test("the server's leyendo flag says the receipt is being read", async () => {
    const es = await render(reading, "es-419");
    assert.ok(es.includes("Leyendo tu documento. Puedes salir de esta página; el resultado te esperará en la bandeja."));
    assert.ok(es.includes('role="status"'));
    const en = await render(reading, "en");
    assert.ok(en.includes("Reading your document. You can leave this page; the result will wait in your inbox."));
  });

  test("a saved receipt that nothing will read says so", async () => {
    const es = await render(savedUnread, "es-419");
    assert.ok(es.includes("Guardado, sin leer. Pulsa «Preparar con IA» para que Cuadrao lo lea."));
    assert.ok(!es.includes("Leyendo tu recibo"));
  });

  test("the saved line names only what the person can do now", async () => {
    const aiOnly = await render(savedUnread, "es-419", true);
    assert.ok(aiOnly.includes("Guardado, sin leer. Pulsa «Preparar con IA» para que Cuadrao lo lea."));
    assert.ok(!aiOnly.includes("a mano"));
    const neither = await render(savedUnread, "es-419", false);
    assert.ok(neither.includes("Guardado, sin leer."));
    assert.ok(!neither.includes("a mano") && !neither.includes("lectura con IA"));
    const en = await render(savedUnread, "en", true);
    assert.ok(en.includes("Saved, unread. Press “Prepare with AI” so Cuadrao reads it."));
  });

  test("any other state says nothing, and an older server's receipt with no flags is not said to be read", async () => {
    assert.equal(await render(ready, "es-419"), "");
    assert.equal(await render(readFailed, "en"), "");
    assert.equal(await render({ activity: null, bandeja: null }, "es-419"), "");
  });
});
