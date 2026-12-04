import assert from "node:assert/strict";
import { test } from "bun:test";
import { button, fill, registerReceiptReviewPage, setup } from "./fixtures/receipt-review-page";
import { clearToasts } from "@/components/business-app/foundation/toasts";

registerReceiptReviewPage();

type Page = Awaited<ReturnType<typeof setup>>;
const actions = {
  approveDraft: async (page: Page) => {
    await page.act(async () => button(page.host, "Aceptar").click());
  },
  reviewDraft: async (page: Page) => {
    await page.openRow("counterparty");
    await fill(page, '[data-testid="edit-counterparty"] input', "Ferretería Norte");
    await page.check("counterparty");
  },
  captureNote: async (page: Page) => {
    await page.wait(() => Boolean(page.api().records.workspace?.typed_notes_available));
    await page.act(async () => page.host.querySelector<HTMLButtonElement>('[data-testid="receipt-more"]')!.click());
    await page.act(async () => button(page.host, "Agregar nota").click());
    await fill({ ...page, host: document }, '[role="dialog"] textarea', "Pintura", HTMLTextAreaElement);
    await page.act(async () => button(document.body, "Guardar nota").click());
  },
};

for (const [write, submit] of Object.entries(actions)) {
  test(`${write} returns a missing record to the list and keeps access refusals in place`, async () => {
    for (const [status, code] of [[404, "not_found"], [403, "permission_denied"], [404, "business_unavailable"]] as const) {
      clearToasts();
      let calls = 0;
      const page = await setup("ready", dossier => { dossier.fiscal_known = false; }, fixture => ({
        workspace: async () => ({ ...await fixture.workspace(), typed_notes_available: true }),
        [write]: async () => { calls++; throw Object.assign(new Error(code), { status, code }); },
      }));
      try {
        await submit(page);
        assert.equal(calls, 1);
        const toast = page.host.querySelector('[data-testid="toast-viewport"]')?.textContent ?? "";
        if (code === "not_found") {
          assert.equal(page.api().panel.kind, "inbox");
          assert.ok(toast.includes(page.i18n.t("business.review.gone")));
        } else {
          assert.equal(page.api().panel.kind, "draft");
          const accessKey = write === "captureNote" ? "business.capture.unavailable" : "business.dossier.unavailable";
          assert.ok(document.body.textContent.includes(page.i18n.t(accessKey)));
          assert.equal(toast, "");
        }
      } finally {
        await page.close();
        page.host.remove();
      }
    }
  });
}
