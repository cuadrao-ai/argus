import assert from "node:assert/strict";
import { mock, test } from "bun:test";
import type { BusinessDataSource } from "@/components/business-app/business-data";
import { button, fill, mount, registerReceiptReviewPage } from "./fixtures/receipt-review-page";

// Happy DOM has no PDF worker. As in the viewer's own DOM tests, the
// rendering adapter answers with two pages; the real workspace and viewer
// still own the navigation and its lifetime.
mock.module("@/components/business-app/receipt-pdf-renderer", () => ({
  loadReceiptPdf: async (blob: Blob) => ({
    pageCount: await blob.text() === "single" ? 1 : 2,
    drawPage: async (page: number, canvas: HTMLCanvasElement) => {
      canvas.width = page === 1 ? 600 : 400;
      canvas.height = 800;
      return { width: canvas.width, height: canvas.height };
    },
    destroy: async () => {},
  }),
}));

registerReceiptReviewPage();

const resize = (width: number) => (window as unknown as {
  happyDOM: { setViewport: (size: { width: number; height: number }) => void };
}).happyDOM.setViewport({ width, height: 900 });
const review = () => document.querySelector<HTMLElement>('[data-testid="business-record-review"]');
const confirmation = () => document.querySelector('[role="alertdialog"]');

const cases = [
  { tab: "general", fact: "counterparty", selector: '[data-testid="edit-counterparty"] input', typed: "Otro nombre", draft: "fiscal" },
  { tab: "fiscal", fact: "itbis_cost", selector: '[data-testid="fiscal-declaration-itbis_cost"]', typed: "12.00", draft: "fiscal" },
  { tab: "detalles", fact: null, selector: '[data-testid="dossier-note"] textarea', typed: "Nota todavía sin guardar", draft: "ready" },
] as const;

for (const { tab, fact, selector, typed, draft } of cases) {
  for (const startingAt of [1280, 900]) test(`${tab}: typing stays when the open record crosses 1024px from ${startingAt} and back`, async () => {
    const actualFetch = globalThis.fetch;
    globalThis.fetch = async () => Response.json({});
    resize(startingAt);
    const { dossierFixtureIds } = await import("@/components/business-app/dossier-fixtures");
    const withNote = (fixture: BusinessDataSource): Partial<BusinessDataSource> => ({
      mode: "live",
      dossier: async (id) => ({ ...await fixture.dossier(id), space_id: "fixture-space", current_note: "Nota guardada", note_edit_available: true }),
    });
    const page = await mount(tab === "detalles" ? withNote : undefined, tab === "detalles" ? "synthetic-person" : undefined);
    const field = () => review()?.querySelector<HTMLInputElement | HTMLTextAreaElement>(selector);
    try {
      await page.open({
        kind: "draft", draftId: dossierFixtureIds[draft], list: "inbox",
        ...(tab === "detalles" ? { detailsCard: "note" } : {}),
      }, () => !!review()?.querySelector('[data-testid="receipt-current-facts"]'));
      await page.act(async () => review()!.querySelector<HTMLButtonElement>(`[data-tab="${tab}"]`)!.click());
      if (fact) {
        const row = review()!.querySelector(`[data-tab-panel="${tab}"] [data-fact="${fact}"]`)!;
        const control = row.querySelector<HTMLButtonElement>("button[data-row-value]") ?? row.querySelector<HTMLButtonElement>("button");
        assert.ok(control);
        await page.act(async () => control.click());
      }
      await page.wait(() => !!field());
      await fill({ ...page, host: document }, selector, typed, tab === "detalles" ? HTMLTextAreaElement : HTMLInputElement);
      const original = field()!;
      assert.notEqual(original.value, tab === "detalles" ? "Nota guardada" : "");
      const value = original.value;
      await page.act(async () => {
        original.focus();
        original.setSelectionRange(1, 2);
        original.closest<HTMLElement>('[role="tabpanel"]')!.scrollTop = 64;
      });
      for (const width of [startingAt === 1280 ? 900 : 1280, startingAt]) {
        await page.act(async () => resize(width));
        const presentation = width === 1280 ? "tray" : "page";
        await page.wait(() => review()?.getAttribute("data-presentation") === presentation);
        assert.ok(confirmation() === null, "resizing never asks to discard an edit");
        assert.equal(review()?.querySelector(`[data-tab="${tab}"]`)?.getAttribute("aria-selected"), "true");
        assert.equal(field()?.value, value, "the typed value remains");
        assert.ok(field() === original, "the person's editor stays mounted");
        assert.ok(document.activeElement === original, "the cursor remains on the editor");
        assert.equal(original.selectionStart, 1);
        assert.equal(original.selectionEnd, 2);
        assert.equal(original.closest<HTMLElement>('[role="tabpanel"]')?.scrollTop, 64);
        if (presentation === "page") {
          const back = review()!.querySelector<HTMLButtonElement>("header button");
          assert.ok(back);
          await page.act(async () => back.click());
        } else {
          await page.act(async () => document.body.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true })));
        }
        assert.ok(confirmation()?.textContent?.includes("¿Descartar los cambios?"), "leaving the record still asks");
        await page.act(async () => button(confirmation()!, "Seguir editando").click());
        assert.equal(field()?.value, value);
        // The person resumes typing before turning the device again.
        await page.act(async () => { original.focus(); original.setSelectionRange(1, 2); });

      }
      await page.act(async () => page.api().openPanel({ kind: "draft", draftId: dossierFixtureIds.unknown, list: "inbox" }));
      assert.ok(confirmation()?.textContent?.includes("¿Descartar los cambios?"), "opening a different record still asks");
    } finally {
      await page.act(async () => page.root.unmount());
      page.host.remove();
      globalThis.fetch = actualFetch;
    }
  });
}

for (const open of ["viewer", "PDF page", "full screen", "delete confirmation", "jump card", "viewer after transient dossier failure"] as const) {
  test(`a finished read keeps the open ${open}`, async () => {
    resize(1280);
    const receiptId = "rcpt-reading";
    const otherId = "rcpt-listo-gasolinera";
    const deletes: string[] = [];
    let finished = false;
    let preparedDraft = "";
    const failingDossier = open === "viewer after transient dossier failure";
    let outage = failingDossier;
    let dossierReads = 0;
    const actualFetch = globalThis.fetch;
    if (failingDossier) globalThis.fetch = async () => Response.json({});
    const media = open === "PDF page" ? { media_type: "application/pdf", preview_media_type: "application/pdf", filename: "prueba.pdf" } : {};
    const page = await mount((fixture) => ({
      ...(failingDossier ? { mode: "live" as const, receiptChanges: async () => null } : {}),
      receipt: async (id, signal) => {
        if (id !== receiptId || !finished) {
          const receipt = await fixture.receipt(id, signal);
          return { ...receipt, ...media, delete_available: true };
        }
        const ready = await fixture.receipt(otherId, signal);
        assert.ok(ready.draft_id);
        preparedDraft = ready.draft_id;
        return { ...ready, ...media, id, delete_available: true };
      },
      dossier: async (id) => {
        dossierReads += 1;
        if (outage) throw Object.assign(new Error("Temporarily unavailable"), { status: 500 });
        const dossier = await fixture.dossier(id);
        const original = dossier.original_connection_id;
        return { ...dossier, delete_available: true, original_connection_id: receiptId,
          sources: dossier.sources.map(source => source.connection_id === original ? { ...source, ...media, connection_id: receiptId } : source),
        };
      },
      receiptSource: open === "PDF page" ? async () => new Blob(["multi"], { type: "application/pdf" }) : fixture.receiptSource,
      deleteDocument: async (id) => { deletes.push(id); const { activity } = await fixture.receiptPage!("inbox"); assert.ok(activity); return { document_id: id, deleted: true, inbox_counts: activity }; },
    }));
    const by = (selector: string) => document.querySelector<HTMLElement>(selector);
    const well = () => by('[data-testid="receipt-image-zoom"]');
    const fullScreen = () => by('[data-testid="receipt-viewer-overlay"]');
    const card = () => by('[data-testid="dossier-jump-card"]');
    try {
      await page.open({ kind: "receipt", receiptId, list: "inbox", reviewList: { scope: "batch", receiptIds: [receiptId, otherId] } }, () => !!well());
      const frame = review();
      let choice: Element | null | undefined;
      let zoom: string | null = null;
      if (open === "viewer" || open === "full screen" || failingDossier) {
        await page.act(async () => well()!.dispatchEvent(new MouseEvent("dblclick", { bubbles: true, clientX: 30, clientY: 30 })));
        zoom = well()!.getAttribute("data-zoom");
        assert.notEqual(well()!.getAttribute("data-fit"), "fit-page");
        if (open === "full screen") {
          await page.act(async () => by('[data-viewer-focus="fullscreen"]')!.click());
          await page.wait(() => !!fullScreen());
          choice = fullScreen();
        } else choice = well();
      } else if (open === "PDF page") {
        await page.wait(() => !!well()?.querySelector('canvas[data-page="1"]'));
        await page.act(async () => by('[data-viewer-focus="Página siguiente"]')!.click());
        await page.wait(() => !!well()?.querySelector('canvas[data-page="2"]'));
        choice = well();
      } else if (open === "delete confirmation") {
        await page.act(async () => button(document.querySelector("[data-footer-slot]")!, "Eliminar documento").click());
        await page.wait(() => !!confirmation());
        choice = confirmation();
      } else {
        await page.act(async () => by('[data-testid="dossier-jump"]')!.click());
        await page.wait(() => !!card()?.querySelector(`[data-receipt="${otherId}"]`));
        await page.act(async () => card()!.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true })));
        assert.equal(card()?.querySelector("[data-active]")?.getAttribute("data-receipt"), otherId);
        choice = card();
      }
      finished = true;
      await page.act(async () => page.api().reload());
      if (failingDossier) {
        await page.wait(() => dossierReads > 0);
        assert.ok(review() === frame, "a passing failure keeps the open frame");
        assert.ok(well() === choice, "the file is not withdrawn while its prepared record is temporarily unavailable");
        outage = false;
        await page.act(async () => window.dispatchEvent(new Event("focus")));
      }
      await page.wait(() => !!review()?.querySelector('[data-testid="receipt-current-facts"]'));
      assert.ok(review() === frame, "the same frame shows the prepared record");
      if (open === "viewer" || open === "full screen" || failingDossier) {
        assert.ok((open === "full screen" ? fullScreen() : well()) === choice, "the person's viewer stays open");
        assert.equal(well()?.getAttribute("data-zoom"), zoom);
      } else if (open === "PDF page") {
        assert.ok(well() === choice, "the same PDF viewer stays");
        assert.equal(well()?.querySelector("canvas")?.getAttribute("data-page"), "2");
      } else if (open === "delete confirmation") {
        assert.ok(confirmation() === choice, "the person's confirmation stays open");
        await page.act(async () => button(confirmation()!, "Eliminar").click());
        await page.wait(() => deletes.length > 0);
        assert.deepEqual(deletes, [preparedDraft], "confirmation is answered against the same receipt's current prepared record");
      } else {
        assert.ok(card() === choice, "the jump card stays open");
        assert.equal(card()?.querySelector("[data-active]")?.getAttribute("data-receipt"), otherId);
      }
    } finally {
      await page.act(async () => page.root.unmount());
      page.host.remove();
      globalThis.fetch = actualFetch;
    }
  });
}

test("settling the way back for a linked record on resize does not reset the chosen tab", async () => {
  resize(900);
  const { dossierFixtureIds } = await import("@/components/business-app/dossier-fixtures");
  const page = await mount();
  try {
    await page.open({ kind: "draft", draftId: dossierFixtureIds.fiscal, detailsCard: "note" }, () => !!review()?.querySelector('[data-testid="receipt-current-facts"]'));
    await page.act(async () => review()!.querySelector<HTMLButtonElement>('[data-tab="general"]')!.click());
    const row = review()!.querySelector('[data-fact="counterparty"]')!;
    await page.act(async () => (row.querySelector<HTMLButtonElement>("button[data-row-value]") ?? row.querySelector<HTMLButtonElement>("button"))!.click());
    const selector = '[data-testid="edit-counterparty"] input';
    await fill({ ...page, host: document }, selector, "Otro nombre");
    await page.act(async () => resize(1280));
    await page.wait(() => review()?.getAttribute("data-presentation") === "tray");
    await page.wait(() => { const panel = page.api().panel; return panel.kind === "draft" && panel.list === "inbox"; });
    assert.equal(review()?.querySelector('[data-tab="general"]')?.getAttribute("aria-selected"), "true");
    assert.equal(review()?.querySelector<HTMLInputElement>(selector)?.value, "Otro nombre");
  } finally {
    await page.act(async () => page.root.unmount());
    page.host.remove();
  }
});

for (const width of [1280, 900]) test(`a finished read of several documents keeps its PDF page and zoom at ${width}px`, async () => {
  resize(width);
  const receiptId = "rcpt-reading";
  const readyId = "rcpt-listo-gasolinera";
  const media = { media_type: "application/pdf", preview_media_type: "application/pdf", filename: "varios.pdf" };
  let finished = false;
  const page = await mount((fixture) => ({
    receipt: async (id, signal) => ({ ...await fixture.receipt(id === receiptId && finished ? readyId : id, signal), ...media, id }),
    dossier: async (id) => {
      const dossier = await fixture.dossier(id);
      return { ...dossier, original_connection_id: receiptId,
        sources: dossier.sources.map(source => source.connection_id === dossier.original_connection_id ? { ...source, ...media, connection_id: receiptId } : source),
        document_list: { converted: false, create_available: true, documents: [
          { index: 1, merchant: "Compra primera", page: 1, amount: "250", occurred_on: "2026-12-14", currency: "DOP" },
          { index: 2, merchant: "Compra segunda", page: 2, amount: "200", occurred_on: "2026-12-14", currency: "DOP" },
        ] },
      };
    },
    receiptSource: async () => new Blob(["multi"], { type: "application/pdf" }),
  }));
  const well = () => document.querySelector<HTMLElement>('[data-testid="receipt-image-zoom"]');
  const drawn = () => well()?.querySelector('canvas')?.getAttribute('data-page');
  try {
    await page.open({ kind: "receipt", receiptId, list: "inbox" }, () => !!well());
    if (width === 900) await page.act(async () => review()!.querySelector<HTMLButtonElement>('[data-tab="documento"]')!.click());
    await page.wait(() => drawn() === "1");
    await page.act(async () => document.querySelector<HTMLButtonElement>('[data-viewer-focus="Página siguiente"]')!.click());
    await page.wait(() => drawn() === "2");
    await page.act(async () => well()!.dispatchEvent(new MouseEvent("dblclick", { bubbles: true, clientX: 30, clientY: 30 })));
    const viewer = well();
    const zoom = viewer?.getAttribute("data-zoom");
    assert.equal(viewer?.getAttribute("data-fit"), "manual");
    finished = true;
    await page.act(async () => page.api().reload());
    await page.wait(() => !!review()?.textContent?.includes("Compra segunda"));
    await page.wait(() => !!well());
    assert.ok(well() === viewer, "the person's PDF viewer stays mounted when the list of documents lands");
    assert.equal(drawn(), "2", "the page the person was reading remains");
    assert.equal(well()?.getAttribute("data-zoom"), zoom, "the person's zoom remains");
    const first = [...review()!.querySelectorAll<HTMLButtonElement>('button')].find(node => node.textContent?.includes("Compra primera"));
    assert.ok(first);
    await page.act(async () => first.click());
    await page.wait(() => drawn() === "1");
    assert.equal(well()?.getAttribute("data-zoom"), zoom, "choosing another page does not reset zoom");
  } finally {
    await page.act(async () => page.root.unmount());
    page.host.remove();
  }
});
