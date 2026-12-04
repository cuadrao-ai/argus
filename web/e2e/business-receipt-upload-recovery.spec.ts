import { expect, test, type Page } from "@playwright/test";
import { createFixtureBusinessDataSource } from "../components/business-app/fixture-data";
import { fulfillAcceptedBusinessConsent, installBreakpointFixture } from "./support/breakpoint-fixture";

async function openIntake(page: Page, reading = false) {
  // All external traffic is refused. Every Business request is fixture-only.
  await page.route("**/*", (route) => ["localhost", "127.0.0.1"].includes(new URL(route.request().url()).hostname) ? route.continue() : route.abort("blockedbyclient"));
  await installBreakpointFixture(page, { language: "es-419", theme: "light", emptyChat: true });
  const source = createFixtureBusinessDataSource({ chatAvailable: false, receiptReading: { enabled: reading } });
  const attempts: { key: string; consent: string | undefined; bytes: Buffer; documentType?: string }[] = [];
  const state: { status: number; limitOnce?: string; beforeReply?: (filename: string) => Promise<void> } = { status: 422 };
  await page.route("**/api/v1/business/**", async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname.split("/business/")[1];
    if (path === "workspace") {
      const workspace = await source.workspace();
      return route.fulfill({ json: { ...workspace, receipt_limits: { ...workspace.receipt_limits, media_types: [...workspace.receipt_limits.media_types, "application/xml", "text/xml"] } } });
    }
    if (path === "receipts" && request.method() === "POST") {
      attempts.push({ key: request.headers()["idempotency-key"], consent: request.headers()["x-extraction-consent"], bytes: request.postDataBuffer() ?? Buffer.alloc(0), documentType: request.headers()["x-document-type"] });
      const filename = decodeURIComponent(request.headers()["x-document-filename"] ?? "");
      // Several requests are in flight at once: each answer names the attempt it belongs to.
      const attempt = attempts.length;
      if (state.limitOnce === filename) {
        state.limitOnce = undefined;
        return route.fulfill({ status: 429, headers: { "Retry-After": "2", "Access-Control-Expose-Headers": "Retry-After" }, json: { code: "document_rate_limited", detail: "Wait before uploading another document." } });
      }
      await state.beforeReply?.(filename);
      if (state.status === 201) return route.fulfill({ status: 201, json: { id: `receipt-${attempt}`, channel: "web", filename, media_type: "image/jpeg", size_bytes: 1, received_at: "2026-10-19T12:00:00Z", status: "saved", error_code: null, attention: null, preparable: true, enterable: true, expense_id: null, merchant: null, occurred_on: null, amount: null, currency: null, category_id: null, account_id: null } });
      return route.fulfill({ status: state.status, json: { code: state.status === 415 ? "document_media_type_unsupported" : "invalid_document", detail: "PRIVATE_VALIDATION_DETAIL" } });
    }
    if (path === "space") return route.fulfill({ json: { id: "fixture-space", name: "Negocio de prueba" } });
    if (path === "overview") return route.fulfill({ json: await source.overview("2026-10-01", "2026-10-31") });
    if (path === "receipts" || path === "captures") return route.fulfill({ json: { items: [], activity: { reading_count: 0, unread_count: 0, presentation: "none" } } });
    // The server lists the own Business first, and Agregar is its prepare capability; an empty directory shows no Agregar.
    if (path === "spaces") return route.fulfill({ json: { spaces: (await source.spaces()).slice(0, 1) } });
    if (path === "consent") return fulfillAcceptedBusinessConsent(route);
    return route.fulfill({ status: 404, json: { code: "fixture_only" } });
  });
  await page.goto("/biz");
  await expect(page.getByTestId("workspace-panel-region")).toBeVisible();
  await page.getByTestId("business-primary-upload").click();
  return { dialog: page.getByRole("dialog"), attempts, state };
}

for (const width of [1280, 390]) {
  test.describe(`Receipt upload recovery ${width}px`, () => {
    test.use({ viewport: { width, height: 844 } });
    test("failed upload stays inline, retries the same file and idempotency key, and offers replacement for an unsupported file", async ({ page }, testInfo) => {
      const { dialog, attempts, state } = await openIntake(page);
      const picker = dialog.locator('input[type="file"]').first();
      const content = Buffer.alloc(Math.round(4.1 * 1024 * 1024), 1);
      await picker.setInputFiles({ name: "synthetic.jpg", mimeType: "image/jpeg", buffer: content });
      await expect(dialog.getByTestId("receipt-ai-consent")).toHaveCount(0);
      const reading = dialog.getByTestId("receipt-reading-control");
      await reading.scrollIntoViewIfNeeded();
      const readingBounds = await reading.boundingBox();
      if (!readingBounds) throw new Error("Reading setting must render");
      expect(readingBounds.y).toBeGreaterThanOrEqual(0);
      expect(readingBounds.y + readingBounds.height).toBeLessThanOrEqual(844);
      // The review action waits for a saved receipt.
      await expect(dialog.getByTestId("receipt-intake-review")).toBeDisabled();
      await page.screenshot({ path: testInfo.outputPath(`receipt-upload-reading-${width}.png`) });
      await expect(dialog.getByRole("alert")).toHaveText("No se pudo subir. Tu archivo sigue aquí.");
      await expect(dialog).not.toContainText("PRIVATE_VALIDATION_DETAIL");
      await expect(dialog).not.toContainText("422");
      await expect(dialog).not.toContainText("XML, XML");
      expect(attempts[0].consent).toBeUndefined();
      state.status = 415;
      await dialog.getByRole("button", { name: /^Reintentar / }).click();
      await expect(dialog.getByRole("alert")).toContainText("Este archivo no es compatible. Prueba con");
      expect(attempts).toHaveLength(2);
      expect(attempts[1]).toEqual(attempts[0]);
      await expect(dialog.getByRole("button", { name: /^Reintentar / })).toHaveCount(0);
      await page.screenshot({ path: testInfo.outputPath(`receipt-upload-unsupported-${width}.png`) });
      await dialog.getByRole("button", { name: "Elegir otro archivo", exact: true }).click();
      await picker.setInputFiles({ name: "replacement.png", mimeType: "image/png", buffer: Buffer.from("synthetic fixture") });
      await expect(dialog.getByTestId("receipt-upload-queue")).toContainText("replacement.png");
      await expect(dialog.getByTestId("receipt-upload-queue")).not.toContainText("synthetic.jpg");
      // A chosen file uploads at once, under a key of its own.
      await expect.poll(() => attempts.length).toBe(3);
      expect(attempts[2].key).not.toBe(attempts[0].key);
      expect(attempts[2].bytes.toString()).toBe("synthetic fixture");
    });

    test("the island counts all thirteen files after the upload panel closes twice", async ({ page }, testInfo) => {
      const { dialog, attempts, state } = await openIntake(page);
      state.status = 201;
      const held = new Map<number, () => void>();
      // The first four files fill the lanes and are held, so the rest wait in line.
      const gates = new Map([1, 2, 3, 4].map(index => [`run-${index}.jpg`, new Promise<void>(resolve => held.set(index, resolve))]));
      state.beforeReply = async filename => { await gates.get(filename); };
      const files = Array.from({ length: 13 }, (_, index) => ({
        name: `run-${index + 1}.jpg`, mimeType: "image/jpeg", buffer: Buffer.from(`synthetic receipt ${index + 1}`),
      }));
      await dialog.locator('input[type="file"]').first().setInputFiles(files);
      const island = page.getByTestId("receipt-upload-island");
      try {
        await expect.poll(() => attempts.length).toBe(4);
        await dialog.getByRole("button", { name: "Cerrar", exact: true }).click();
        await expect.poll(() => island.getAttribute("aria-label")).toBe("Subiendo 1 de 13");
        await island.click();
        await expect(dialog.getByTestId("receipt-upload-saved-fold")).toHaveCount(0);
        for (const index of [1, 2, 3]) held.get(index)!();

        await expect.poll(() => attempts.length).toBe(13);
        await dialog.getByRole("button", { name: "Cerrar", exact: true }).click();
        await expect.poll(() => island.getAttribute("aria-label")).toBe("Subiendo 13 de 13");
        held.get(4)!();
        await expect.poll(() => island.getAttribute("aria-label")).toBe("13 subidos");
        await page.screenshot({ path: testInfo.outputPath(`receipt-upload-whole-run-${width}.png`) });
      } finally {
        for (const release of held.values()) release();
      }
    });

    test("nine files under the upload limit wait it out, show their place and all save", async ({ page }, testInfo) => {
      const { dialog, attempts, state } = await openIntake(page);
      state.status = 201;
      state.limitOnce = "recibo-6.jpg";
      const files = Array.from({ length: 9 }, (_, index) => ({ name: `recibo-${index + 1}.jpg`, mimeType: "image/jpeg", buffer: Buffer.from(`synthetic receipt ${index + 1}`) }));
      await dialog.locator('input[type="file"]').first().setInputFiles(files);
      // The other files save while the limited one waits, so it is the ninth still going.
      await expect(dialog.getByTestId("receipt-upload-summary")).toContainText("Subiendo 9 de 9…");
      // With files listed the zone is one line; only a screen that can take a drop asks for one.
      await expect(dialog.getByTestId("intake-drop-zone")).toContainText(width < 720 ? "Sube tus documentos" : "Arrastra más archivos aquí");
      await page.screenshot({ path: testInfo.outputPath(`receipt-upload-limit-${width}.png`) });
      await expect(dialog).not.toContainText("No pudimos leer el recibo");
      await expect(dialog.getByRole("button", { name: "Revisar 9 documentos", exact: true })).toBeEnabled({ timeout: 15_000 });
      // The X closes the sheet; the footer holds the next step alone.
      await expect(dialog.getByTestId("receipt-intake-footer").getByRole("button")).toHaveCount(1);
      await expect(dialog.getByRole("button", { name: "Listo", exact: true })).toHaveCount(0);
      // Nine saved files fold into one line that opens to the rows.
      const fold = dialog.getByTestId("receipt-upload-saved-fold");
      await expect(fold).toContainText("9 guardados");
      await fold.getByRole("button").click();
      await expect(fold.getByTestId("receipt-upload-row")).toHaveCount(9);
      await expect(fold.getByText("Guardado", { exact: true })).toHaveCount(9);
      await expect(dialog).not.toContainText("No pudimos leer el recibo");
      expect(attempts).toHaveLength(10);
      const sixth = attempts.filter((attempt) => attempt.bytes.toString() === "synthetic receipt 6");
      expect(sixth).toHaveLength(2);
      expect(sixth[1].key).toBe(sixth[0].key);
    });
  });
}

test("a Venta upload names its type, and its retry keeps it", async ({ page }) => {
  const { dialog, attempts, state } = await openIntake(page);
  await dialog.locator('[data-segment="venta"]').click();
  await dialog.locator('input[type="file"]').first().setInputFiles({ name: "factura.jpg", mimeType: "image/jpeg", buffer: Buffer.from("synthetic fixture") });
  await expect(dialog.getByRole("alert")).toBeVisible();
  await dialog.locator('[data-segment="recibo"]').click();
  state.status = 201;
  await dialog.getByRole("button", { name: /^Reintentar / }).click();
  await expect.poll(() => attempts.length).toBe(2);
  expect(attempts.map((attempt) => attempt.documentType)).toEqual(["venta", "venta"]);
});

test("an unpicked type sends no document type, so the server detects it", async ({ page }) => {
  const { dialog, attempts, state } = await openIntake(page, true);
  await expect(dialog.locator('[data-segment="auto"]')).toHaveAttribute("aria-checked", "true");
  state.status = 201;
  await dialog.locator('input[type="file"]').first().setInputFiles({ name: "recibo.jpg", mimeType: "image/jpeg", buffer: Buffer.from("synthetic fixture") });
  await expect.poll(() => attempts.length).toBe(1);
  expect(attempts[0].documentType).toBeUndefined();
});

test("with reading off Detectar is not offered and the batch goes as Compras", async ({ page }) => {
  const { dialog, attempts, state } = await openIntake(page);
  await expect(dialog.locator('[data-segment="auto"]')).toBeDisabled();
  await expect(dialog.locator('[data-segment="recibo"]')).toHaveAttribute("aria-checked", "true");
  await expect(dialog.getByTestId("intake-type-help")).toHaveText("Sin lectura, eliges tú.");
  state.status = 201;
  await dialog.locator('input[type="file"]').first().setInputFiles({ name: "recibo.jpg", mimeType: "image/jpeg", buffer: Buffer.from("synthetic fixture") });
  await expect.poll(() => attempts.length).toBe(1);
  expect(attempts[0].documentType).toBe("recibo");
});

test("a picked Compra names its type, which turns detection off", async ({ page }) => {
  const { dialog, attempts, state } = await openIntake(page);
  state.status = 201;
  await dialog.locator('[data-segment="recibo"]').click();
  await dialog.locator('input[type="file"]').first().setInputFiles({ name: "recibo.jpg", mimeType: "image/jpeg", buffer: Buffer.from("synthetic fixture") });
  await expect.poll(() => attempts.length).toBe(1);
  expect(attempts[0].documentType).toBe("recibo");
});
