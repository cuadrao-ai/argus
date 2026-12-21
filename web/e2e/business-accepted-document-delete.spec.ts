import { expect, test, type Locator } from "@playwright/test";
import { createBusinessReportHttpFixture } from "../__tests__/fixtures/business-report-http-fixture";
import { dossierFixtureIds } from "../components/business-app/dossier-fixtures";
import { join } from "node:path";
import { atMidMonth, installReceiptBusiness } from "./support/business-receipt-fixture";

/** Deliberately overlap an already open overlay with the live card without
 * changing either layer. Some anchors normally open far from the bottom. */
async function expectOverlayAboveToast(overlay: Locator, nested = false) {
  await expect(overlay).toBeVisible();
  // A loading popover can change size on the first frame. Sample its current
  // geometry until both layers share the same point in one settled frame.
  await expect.poll(() => overlay.evaluate(async (panel, nested) => {
    const card = document.querySelector<HTMLElement>('[data-testid="toast"]')!;
    const old = panel.getAttribute("style");
    // Put the anchor below the toast's stacking context. A child z-index alone cannot escape it.
    const header = nested ? panel.closest("header") : null;
    const oldHeader = header?.getAttribute("style");
    const toast = card.getBoundingClientRect();
    const box = panel.getBoundingClientRect();
    const x = toast.x + toast.width / 2;
    const y = toast.y + toast.height / 2;
    try {
      header?.style.setProperty("z-index", "1", "important");
      panel.style.setProperty("transform", `translate(${x - box.x - box.width / 2}px, ${y - box.y - box.height / 2}px)`, "important");
      await new Promise<void>(resolve => requestAnimationFrame(() => resolve()));
      const stack = document.elementsFromPoint(x, y);
      return { overlay: panel.contains(stack[0]), toast: stack.some(element => card.contains(element)), hit: stack[0]?.tagName };
    } finally {
      if (old === null) panel.removeAttribute("style"); else panel.setAttribute("style", old);
      if (header) {
        if (oldHeader == null) header.removeAttribute("style"); else header.setAttribute("style", oldHeader);
      }
    }
  }, nested)).toMatchObject({ overlay: true, toast: true });
}

for (const width of [1280, 1024]) test(`an accepted record can be deleted, undone, and restored from Eliminados at ${width}px`, async ({ page }, testInfo) => {
  await page.setViewportSize({ width, height: 900 });
  const theme = process.env.TOAST_EVIDENCE_THEME === "dark" ? "dark" : "light";
  await page.emulateMedia({ colorScheme: theme, reducedMotion: "reduce" });
  const now = "2026-10-20T15:00:00Z";
  const purgeAt = "2026-10-22T15:00:00Z";
  const merchant = "Taller Rivera";
  const receiptId = "rcpt-confirmed";
  const reports = createBusinessReportHttpFixture();
  const [record] = reports.records.splice(4, 1);
  const draftId = record.draft_id;
  if (!draftId) throw new Error("The report fixture must name a draft.");
  record.counterparty = merchant;
  record.gross_amount = record.recorded_amount = "123.45";
  record.attachment_sources = [{ source_id: draftId, receipt_id: receiptId, filename: "factura.pdf", media_type: "application/pdf", source_available: true, download_available: true }];
  reports.records.splice(0, reports.records.length, record, reports.records[5]);
  let deleted = false;
  const undoKeys: string[] = [];
  const deletion = {
    actor: { actor_id: "30000000-0000-4000-8000-000000000001", display_name: "Ana Peña", shown_as: "name" },
    at: now, purge_at: purgeAt, key: "delete-test", previous_state: { state: "accepted", group: null },
  };

  await page.clock.setFixedTime(new Date(now));
  await installReceiptBusiness(page, (parts, route, source) => {
    const request = route.request();
    if (parts[0] === "spaces") return source.spaces().then((spaces) => ({ spaces, notifications_available: true }));
    if (parts[0] === "reports" || parts[0] === "report-views") {
      return reports.request(request.url(), {
        method: request.method(), headers: request.headers(), body: request.postData() ?? undefined,
      }).then(async (response) => {
        await route.fulfill({ status: response.status, headers: Object.fromEntries(response.headers), body: Buffer.from(await response.arrayBuffer()) });
        return null;
      });
    }
    if (parts[0] === "receipts") {
      const group = {
        group: deleted ? "eliminados" : null,
        reason: null, label: deleted ? null : "accepted", draft_id: draftId, version: 4,
      };
      const receipt = source.receipt(receiptId).then((item) => ({
        ...item, draft_id: draftId, merchant, title: merchant, status: deleted ? "dismissed" : "confirmed",
        deleted: deleted ? deletion : null, delete_available: !deleted, restore_available: deleted, bandeja_group: group,
      }));
      if (parts[1] === receiptId && parts.length === 2) return receipt;
      if (parts.length === 1) {
        const view = new URL(request.url()).searchParams.get("view");
        return Promise.all([receipt, source.receiptPage!("inbox").then(({ activity }) => activity)]).then(([item, counts]) => ({
          items: view === "all" && deleted ? [item] : [],
          activity: { ...counts, bandeja_eliminados_count: deleted ? 1 : 0 },
        }));
      }
    }
    if (parts[0] === "drafts" && [draftId, receiptId].includes(parts[1])) {
      const [, id, action] = parts;
      if (action === "dossier") return source.dossier(dossierFixtureIds.recordedThenMarked).then((dossier) => ({
        ...dossier, draft_id: id, title: merchant, review_state: deleted ? "dismissed" : "accepted", personal: false,
        deleted: deleted ? deletion : null, delete_available: !deleted, restore_available: deleted,
        facts: { ...dossier.facts, counterparty: { ...dossier.facts.counterparty, value: merchant } },
      }));
      if (action === "delete" || action === "restore") {
        expect(request.method()).toBe("POST");
        expect(request.headers()["idempotency-key"]).toBeTruthy();
        if (action === "restore" && undoKeys.length < 3) {
          undoKeys.push(request.headers()["idempotency-key"]);
          if (undoKeys.length < 3) return route.fulfill({
            status: undoKeys.length === 1 ? 503 : 409,
            json: { code: undoKeys.length === 1 ? "service_unavailable" : "stale_version" },
          }).then(() => null);
        }
        deleted = action === "delete";
        if (deleted) reports.records.splice(reports.records.indexOf(record), 1);
        else reports.records.unshift(record);
        return source.receiptPage!("inbox").then(({ activity }) => activity).then((counts) => ({
          document_id: id, deleted, purge_at: deleted ? purgeAt : null,
          registros_count: reports.records.length,
          inbox_counts: { ...counts, bandeja_eliminados_count: deleted ? 1 : 0 },
        }));
      }
    }
    return undefined;
  }, theme);

  const registros = page.getByRole("grid", { name: "Registros" });
  const recordRow = registros.getByRole("row").filter({ has: page.getByRole("gridcell", { name: "123.45", exact: true }) });
  const dossier = page.getByTestId("business-record-review");
  const toast = page.getByTestId("toast-viewport");
  const deleteRecord = async (withToast = false) => {
    await expect(recordRow).toBeVisible();
    await recordRow.click();
    await expect(page.getByRole("heading", { name: merchant, exact: true })).toBeVisible();
    await page.getByRole("button", { name: "Más", exact: true }).click();
    const remove = page.getByRole("menuitem", { name: "Eliminar documento", exact: true });
    if (withToast) {
      await expect(toast.getByTestId("toast").first()).toBeVisible();
      await expect.poll(() => remove.evaluate(item => {
        const { left, top, width, height } = item.getBoundingClientRect();
        const hit = document.elementFromPoint(left + width / 2, top + height / 2);
        return hit === item || item.contains(hit);
      })).toBe(true);
      if (process.env.TOAST_EVIDENCE_DIR && width === 1024) await page.screenshot({
        path: join(process.env.TOAST_EVIDENCE_DIR, `mas-toast-1024-${theme}.png`), animations: "disabled",
      });
    }
    await remove.click();
    if (withToast) await expectOverlayAboveToast(page.getByRole("alertdialog"));
    await page.getByRole("button", { name: "Eliminar", exact: true }).click();
    await expect(toast).toContainText("Eliminado. Lo restauras en 2 días desde Eliminados.");
    await expect(dossier).toHaveCount(0);
    await expect(registros).toBeVisible();
    await expect(recordRow).toHaveCount(0);
  };

  await page.goto("/biz?view=transactions");
  await deleteRecord();
  await page.screenshot({ path: testInfo.outputPath("accepted-delete-undo.png"), animations: "disabled" });
  await toast.getByRole("button", { name: "Deshacer", exact: true }).click();
  const failedUndo = toast.getByRole("alert").filter({ hasText: "No pudimos deshacerlo." });
  await expect(failedUndo).toHaveCount(1);
  if (process.env.TOAST_EVIDENCE_DIR) await page.screenshot({
    path: join(process.env.TOAST_EVIDENCE_DIR, `record-undo-error-${width}-${theme}.png`), animations: "disabled",
  });
  await failedUndo.getByRole("button", { name: "Reintentar" }).click();
  await expect(failedUndo).toHaveCount(1);
  await failedUndo.getByRole("button", { name: "Reintentar" }).click();
  await expect(recordRow).toBeVisible();
  expect(undoKeys[1]).toBe(undoKeys[0]);
  expect(undoKeys[2]).not.toBe(undoKeys[1]);

  if (width === 1024) {
    const views = page.getByRole("button", { name: "Vistas", exact: true });
    await views.click();
    await expectOverlayAboveToast(page.getByRole("dialog", { name: "Vistas", exact: true }));
    await page.keyboard.press("Escape");
    const filters = page.getByRole("button", { name: "Filtros", exact: true });
    await filters.click();
    await expectOverlayAboveToast(page.getByRole("dialog", { name: "Filtros", exact: true }));
    await page.keyboard.press("Escape");
    const bell = page.getByTestId("business-notifications-trigger");
    await bell.click();
    const notices = page.getByTestId("business-notifications-popover");
    await expectOverlayAboveToast(notices);
    await expectOverlayAboveToast(notices, true);
    await page.keyboard.press("Escape");
    await expect(notices).toBeHidden();
    await expect(bell).toBeFocused();
    await page.getByTestId("business-switcher").getByRole("button").click();
    await expectOverlayAboveToast(page.getByRole("menu"));
    await page.keyboard.press("Escape");
  }

  await deleteRecord(true);
  await page.getByRole("button", { name: /^Bandeja/ }).click();
  await page.getByRole("tab", { name: /Eliminados/ }).click();
  const deletedRow = page.getByTestId("deleted-document-row").filter({ hasText: merchant });
  const previous = deletedRow.getByText("Registros", { exact: true });
  // The narrow grid collapses the Previous column, but still restores to Registros.
  await expect(previous).toHaveText("Registros");
  if (width === 1280) await expect(previous).toBeVisible();
  await expect(deletedRow.getByTestId("purge-countdown")).toHaveText("Borrado definitivo en 2 días");
  await page.screenshot({ path: testInfo.outputPath("accepted-delete-eliminados.png"), animations: "disabled" });
  await deletedRow.getByRole("button", { name: "Restaurar", exact: true }).click();
  await expect(toast).toContainText("Documento restaurado en Registros.");
  await expect(deletedRow).toHaveCount(0);
  await page.getByRole("button", { name: "Registros", exact: true }).click();
  await expect(recordRow).toBeVisible();
});

for (const width of [1440, 390]) test.describe(`Eliminados at ${width}px`, () => {
  test.use({ viewport: { width, height: width === 390 ? 844 : 900 }, hasTouch: width === 390 });

  for (const theme of ["light", "dark"] as const) test(`Ver keeps its position without Restaurar in ${theme}`, async ({ page }) => {
    await page.emulateMedia({ reducedMotion: "reduce", colorScheme: theme });
    await atMidMonth(page);
    const [canRestore, cannotRestore] = ["Materiales de oficina", "Factura de transporte"];
    await installReceiptBusiness(page, (parts, route, source) => {
      if (parts[0] !== "receipts" || parts.length !== 1) return undefined;
      return source.receiptPage!("all").then(({ items, activity }) => ({
        activity: { ...activity, bandeja_eliminados_count: 2 },
        items: new URL(route.request().url()).searchParams.get("view") !== "all" ? [] :
          [canRestore, cannotRestore].map((title, index) => ({
            ...items[index], title, status: "dismissed", delete_available: false, restore_available: index === 0,
            bandeja_group: { ...items[index].bandeja_group, group: "eliminados" },
            deleted: {
              actor: { actor_id: "30000000-0000-4000-8000-000000000001", display_name: "Ana Peña", shown_as: "name" },
              at: "2026-10-19T15:00:00Z", purge_at: "2026-10-26T15:00:00Z", key: `delete-${index}`,
              previous_state: { state: "accepted", group: null },
            },
          })),
      }));
    }, theme);
    await page.goto("/biz?view=inbox");
    await page.getByRole("tab", { name: /Eliminados/ }).click();
    const rows = page.getByTestId("deleted-document-row");
    await expect(rows).toHaveCount(2);
    const restorable = rows.filter({ hasText: canRestore });
    const notRestorable = rows.filter({ hasText: cannotRestore });
    const restore = { name: "Restaurar", exact: true };
    // Rows can paint before the directory has supplied the chosen grant's approval capability.
    await expect(restorable.getByRole("button", restore)).toBeVisible();
    await expect(restorable.getByTestId("purge-document")).toHaveCount(1);
    await expect(notRestorable.getByRole("button", restore)).toHaveCount(0);
    await expect(notRestorable.getByTestId("purge-document")).toHaveCount(0);
    const view = { name: "Ver", exact: true };
    const restorableView = restorable.getByRole("button", view);
    const notRestorableView = notRestorable.getByRole("button", view);
    const firstX = await restorableView.evaluate(button => button.getBoundingClientRect().x);
    const secondX = await notRestorableView.evaluate(button => button.getBoundingClientRect().x);
    expect(firstX).toBe(secondX);
    if (process.env.EVIDENCE_DIR) {
      await notRestorableView.scrollIntoViewIfNeeded();
      if (width === 1440) await restorable.hover();
      await expect(restorableView).toBeInViewport();
      await expect(notRestorableView).toBeInViewport();
      await page.screenshot({ path: join(process.env.EVIDENCE_DIR, `eliminados-${width}-${theme}.png`), animations: "disabled", style: "nextjs-portal { display: none }" });
    }
  });
});

test("two receipts join and separate; adding a file only confirms the part was saved", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  const first = "rcpt-need-info";
  const second = "rcpt-need-info-two";
  const draftId = dossierFixtureIds.ready;
  const otherId = "draft-part-two";
  let joined = false;
  let added = false;
  let joins = 0;
  let separations = 0;
  let attachments = 0;
  const group = (id: string) => ({ group: "attention" as const, reason: "missing_ncf" as const, label: "needs_attention" as const, draft_id: id, version: 2 });
  const part = (id: string, filename: string) => ({
    display_fields: id === first ? ["channel", "sent_by", "filename", "size_bytes"] as const : ["filename"] as const,
    receipt_id: id, filename, media_type: "image/png", size_bytes: 500, channel: "web" as const,
    sent_by: null, received_at: "2026-10-20T14:00:00Z", read_state: "read" as const,
  });

  await atMidMonth(page);
  await installReceiptBusiness(page, (path, route, source) => {
    const request = route.request();
    if (path[0] === "workspace") return source.workspace().then(workspace => ({ ...workspace, receipt_parts_available: true }));
    if (path[0] === "receipts" && path.length === 1) return source.receiptPage!("inbox").then(({ items, activity }) => {
      const base = items[0];
      const primary = { ...base, id: first, filename: "primera.png", title: "Factura primera", merchant: "Factura primera", join_available: !joined && !added, part_count: joined || added ? 2 : 1, bandeja_group: group(draftId) };
      const secondary = { ...base, id: second, filename: "segunda.png", title: "Factura segunda", merchant: "Factura segunda", join_available: true, part_count: 1, bandeja_group: group(otherId) };
      const part_origins = [{ channel: "whatsapp", sent_by: null, display_fields: ["channel", "sent_by"] }, { channel: "web", sent_by: null, display_fields: ["channel"] }] as const;
      return { items: joined ? [{ ...primary, part_origins }] : [primary, secondary], activity };
    });
    if (path[0] === "drafts" && path[1] === "join") {
      expect(request.method()).toBe("POST");
      expect(request.headers()["idempotency-key"]).toBeTruthy();
      expect((request.postDataJSON().draft_ids as string[]).sort()).toEqual([draftId, otherId].sort());
      joins += 1;
      joined = true;
      return Promise.resolve({ outcome: "applied", draft_id: draftId, version: 2 });
    }
    if (path[0] === "drafts" && path[2] === "dossier") return source.dossier(draftId).then(dossier => ({
      ...dossier, add_part_available: !joined && !added, separate_available: joined || added, hand_edits: false,
      parts: joined || added ? [part(first, "primera.png"), part(second, "segunda.png")] : [part(first, "primera.png")],
    }));
    if (path[0] === "drafts" && path[2] === "separate") {
      expect(request.method()).toBe("POST");
      expect(request.headers()["idempotency-key"]).toBeTruthy();
      separations += 1;
      joined = false;
      return Promise.resolve({ outcome: "applied", draft_id: draftId, version: 3 });
    }
    if (path[0] === "drafts" && path[2] === "parts") {
      expect(request.method()).toBe("POST");
      expect(request.headers()["content-type"]).toContain("multipart/form-data;");
      expect(request.postData()).toContain('name="file"; filename="parte.png"');
      expect(request.postData()).not.toContain('name="document_type"');
      attachments += 1;
      added = true;
      return Promise.resolve({ draft_id: draftId, version: 4, receipt_id: "uploaded-part" });
    }
    return undefined;
  });

  await page.goto("/biz?view=inbox");
  await page.getByRole("tab", { name: /Por resolver/ }).click();
  const row = (name: string) => page.getByTestId("reception-row").filter({ hasText: name });
  await row("Factura primera").getByRole("checkbox").check();
  await row("Factura segunda").getByRole("checkbox").check();
  await page.getByRole("button", { name: "Unir", exact: true }).click();
  await expect(row("Factura segunda")).toHaveCount(0);
  const attachment = row("Factura primera").getByRole("button", { name: "Documento con 2 partes" });
  await expect(attachment.locator(".lucide-images")).toBeVisible();
  const channels = row("Factura primera").getByRole("group", { name: "Parte 1 · WhatsApp, Parte 2 · Carga web", exact: true });
  await expect(channels).toBeVisible();
  await page.keyboard.press("Tab");
  await channels.focus();
  await expect(channels).toBeFocused();
  await expect(page.getByRole("tooltip")).toHaveText("Parte 1 · WhatsApp Parte 2 · Carga web");
  await page.keyboard.press("Escape");
  await row("Factura primera").getByRole("button", { name: "Documento con 2 partes" }).click();
  await page.getByRole("button", { name: "Más", exact: true }).click();
  await page.getByRole("menuitem", { name: "Separar", exact: true }).click();
  await expect(row("Factura segunda")).toBeVisible();
  await page.goto("/biz?draft=" + draftId);
  await page.getByRole("button", { name: "Más", exact: true }).click();
  await page.getByRole("menuitem", { name: "Agregar otra parte", exact: true }).click();
  const partPanel = page.getByRole("dialog", { name: "Agregar otra parte" });
  await expect(partPanel.getByTestId("intake-options")).toHaveCount(0);
  const close = partPanel.getByRole("button", { name: "Cerrar", exact: true });
  await expect(close.locator(".lucide-x")).toBeVisible();
  await expect(partPanel.getByRole("button", { name: "Atrás", exact: true })).toHaveCount(0);
  await expect(partPanel.getByText("PDF, JPG, PNG · hasta 10 MB cada uno")).toBeVisible();
  await partPanel.locator('input[type="file"]:not([capture])').setInputFiles({ name: "parte.png", mimeType: "image/png", buffer: Buffer.from("synthetic file") });
  const toast = page.getByTestId("toast-viewport");
  await expect(toast).toContainText("Parte agregada.");
  if (process.env.TOAST_EVIDENCE_DIR) {
    const partToast = toast.getByTestId("toast").filter({ hasText: "Parte agregada." });
    await expect(partToast).toBeVisible();
    await expect.poll(() => partToast.evaluate(element => document.elementsFromPoint(
      element.getBoundingClientRect().left + element.clientWidth / 2,
      element.getBoundingClientRect().top + element.clientHeight / 2,
    ).some(hit => element === hit || element.contains(hit)))).toBe(true);
    await page.screenshot({ path: join(process.env.TOAST_EVIDENCE_DIR, "part-upload-finished.png") });
  }
  await expect(toast.getByText("Deshacer")).toHaveCount(0);
  expect([joins, separations, attachments]).toEqual([1, 1, 1]);
});
