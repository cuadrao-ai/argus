import assert from "node:assert/strict";
import { describe, test } from "bun:test";
import { button, fill, registerReceiptReviewPage, setup } from "./fixtures/receipt-review-page";

registerReceiptReviewPage();

type Problem = { status: number; code: string };
/** Someone else purged the record, or moved it to Eliminados. */
const GONE: Problem[] = [{ status: 404, code: "business_record_not_found" }, { status: 409, code: "business_record_deleted" }];
/** The person's access ended; a Business that is gone for them answers 404 too. */
const DENIED: Problem[] = [{ status: 403, code: "business_permission_denied" }, { status: 404, code: "business_unavailable" }];
const CHANGED: Problem = { status: 409, code: "stale_version" };
const refuse = (problem: Problem) => async () => { throw Object.assign(new Error(problem.code), problem, { requestId: "req-write" }); };

type Page = Awaited<ReturnType<typeof setup>>;

async function watchToasts(page: Page) {
  const { createRoot } = await import("react-dom/client");
  const { clearToasts, useToasts } = await import("@/components/business-app/foundation/toasts");
  clearToasts();
  let shown: string[] = [];
  function Probe() {
    shown = useToasts().map((toast) => toast.text);
    return null;
  }
  const root = createRoot(document.createElement("div"));
  await page.act(async () => root.render(<Probe />));
  return { texts: () => shown, close: () => page.act(async () => root.unmount()) };
}

const WRITES = {
  Aceptar: {
    source: (problem: Problem) => ({ approveDraft: refuse(problem) }),
    send: async (page: Page) => page.act(async () => button(page.host, "Aceptar").click()),
    changed: "Este registro cambió. Abre la revisión actual y revísala antes de realizar otra acción.",
  },
  Guardar: {
    source: (problem: Problem) => ({ reviewDraft: refuse(problem) }),
    send: async (page: Page) => {
      await page.openRow("counterparty");
      await fill(page, '[data-fact="counterparty"] input', "Otro suplidor");
      await page.check("counterparty");
    },
    changed: "Este registro cambió mientras editabas. Ya ves la versión actual y tu cambio sigue aquí.",
  },
} as const;

for (const [name, write] of Object.entries(WRITES)) {
  describe(`${name} on a record someone else changed under the person`, () => {
    for (const problem of GONE) {
      test(`a deleted record (${problem.status} ${problem.code}) closes onto its list with the gone notice`, async () => {
        const page = await setup("fiscal", undefined, () => write.source(problem));
        const toasts = await watchToasts(page);
        try {
          await write.send(page);
          await page.wait(() => page.api().panel?.kind === "inbox");
          assert.deepEqual(page.api().panel, { kind: "inbox" });
          assert.deepEqual(toasts.texts(), ["Ese recibo ya no está"]);
          assert.ok(document.querySelector('[role="alertdialog"]') === null, "nothing asks about the edit of a record that is gone");
          assert.ok(!document.body.textContent?.includes("no está disponible con tu acceso"), "a deleted record is not an access problem");
        } finally { await toasts.close(); await page.close(); }
      });
    }

    test("a deleted record closes onto the list it was opened from", async () => {
      const { dossierFixtureIds } = await import("@/components/business-app/dossier-fixtures");
      const page = await setup("fiscal", undefined, () => write.source(GONE[1]));
      const toasts = await watchToasts(page);
      try {
        await page.open({ kind: "draft", draftId: dossierFixtureIds.fiscal, list: "records" }, () => Boolean(page.host.querySelector('[data-testid="receipt-current-facts"]')));
        await write.send(page);
        await page.wait(() => page.api().panel?.kind === "records");
        assert.deepEqual(toasts.texts(), ["Ese recibo ya no está"]);
      } finally { await toasts.close(); await page.close(); }
    });

    for (const problem of DENIED) {
      test(`lost access (${problem.status} ${problem.code}) keeps the access line and the record's panel`, async () => {
        const page = await setup("fiscal", undefined, () => write.source(problem));
        const toasts = await watchToasts(page);
        try {
          await write.send(page);
          await page.wait(() => Boolean(page.host.textContent?.includes("Este registro no está disponible con tu acceso actual.")));
          assert.equal(page.api().panel?.kind, "draft");
          assert.deepEqual(toasts.texts(), []);
        } finally { await toasts.close(); await page.close(); }
      });
    }

    test("a real version conflict keeps its own line and the record's panel", async () => {
      const page = await setup("fiscal", undefined, () => write.source(CHANGED));
      const toasts = await watchToasts(page);
      try {
        await write.send(page);
        await page.wait(() => Boolean(page.host.textContent?.includes(write.changed)));
        assert.equal(page.api().panel?.kind, "draft");
        assert.deepEqual(toasts.texts(), []);
      } finally { await toasts.close(); await page.close(); }
    });
  });
}
