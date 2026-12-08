import { expect, test, type Locator, type Page } from "@playwright/test";
import { createFixtureBusinessDataSource } from "../components/business-app/fixture-data";
import { fulfillAcceptedBusinessConsent, installBreakpointFixture } from "./support/breakpoint-fixture";


const SPACE = "6038d05e-0000-4000-8000-000000000001";
const PNG = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAIAAAABCAIAAAB7QOjdAAAAEUlEQVR4nGNkYPjPwMDAAAAECAEBT2vd0wAAAABJRU5ErkJggg==", "base64");
const FILLS: [string, string][] = [["Esmeralda", "rgb(35, 83, 71)"], ["Salvia", "rgb(142, 182, 155)"], ["Menta", "rgb(218, 241, 222)"]];

async function liveProfile(page: Page, theme: "light" | "dark", pictureTransport?: { edge: number; media_types: string[] }) {
  await page.route("**/*", (route) => ["localhost", "127.0.0.1"].includes(new URL(route.request().url()).hostname) ? route.continue() : route.abort("blockedbyclient"));
  await installBreakpointFixture(page, { language: "es-419", theme, emptyChat: true });
  const source = createFixtureBusinessDataSource({ chatAvailable: false });
  const state = { appearance: { kind: "default" } as Record<string, unknown>, revision: 1, uploads: 0, pictureRequests: [] as { key: string; mime: string; bytes: string }[], failPicture: false, patches: [] as unknown[], pauseSave: null as Promise<void> | null };
  await page.route("**/fixture-image/**", (route) => route.fulfill({ contentType: "image/png", body: PNG }));
  await page.route("**/api/v1/business/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname.split("/business/")[1];
    if (path === "consent") return fulfillAcceptedBusinessConsent(route);
    if (path === "spaces") return route.fulfill({ json: { spaces: [{ space_id: SPACE, name: "La Palma", grant_id: "owner-grant", role: "owner", business_role: "owner", permissions: ["read", "manage"], capabilities: ["read", "prepare", "approve"], access_seen: true }], can_start_business: true, countries: ["DO"] } });
    if (path === "space") return route.fulfill({ json: { id: SPACE, name: "La Palma" } });
    if (path === "workspace") return route.fulfill({ json: await source.workspace() });
    if (path === "overview") return route.fulfill({ json: await source.overview("2026-10-01", "2026-10-31") });
    if (path === "fiscal-profile") return route.fulfill({ json: { name: "La Palma", tax_id: null, can_edit: true } });
    if (path === "receipts" || path === "captures") return route.fulfill({ json: { items: [], activity: { reading_count: 0, unread_count: 0, presentation: "none" } } });
    if (path === "owned-spaces") return route.fulfill({ json: { spaces: [] } });
    if (path === `spaces/${SPACE}/appearance/assets`) {
      if (request.headers()["content-type"] === "image/svg+xml") {
        return route.fulfill({ status: 415, json: { code: "image_media_type_unsupported" } });
      }
      state.pictureRequests.push({
        key: request.headers()["idempotency-key"],
        mime: request.headers()["content-type"],
        bytes: request.postDataBuffer()?.toString("base64") ?? "",
      });
      if (state.failPicture) {
        state.failPicture = false;
        return route.fulfill({ status: 503, json: { code: "profile_image_storage_unavailable" } });
      }
      expect(url.searchParams.get("expected_revision")).toBe(String(state.revision));
      state.uploads++;
      state.appearance = { kind: "image", asset_id: "asset-1", crop: JSON.parse(url.searchParams.get("crop")!) };
      state.patches.push(state.appearance);
      state.revision++;
    }
    if (path === `spaces/${SPACE}/profile` || path === `spaces/${SPACE}/appearance/assets`) {
      if (request.method() === "PATCH") {
        await state.pauseSave;
        state.pauseSave = null;
        state.appearance = request.postDataJSON().appearance;
        state.patches.push(state.appearance);
        state.revision++;
      }
      const origin = new URL(request.url()).origin;
      return route.fulfill({ json: { space_id: SPACE, name: "La Palma", country: "DO", currency: "DOP", revision: state.revision, picture_transport: pictureTransport, details: {}, appearance: state.appearance, image: state.appearance.kind === "image" ? { asset_id: "asset-1", width: 2, height: 1, source_url: `${origin}/fixture-image/source.png`, rendered_url: `${origin}/fixture-image/rendered.png` } : null } });
    }
    return route.fulfill({ status: 404, json: { code: "fixture_only" } });
  });
  await page.goto("/biz?view=business");
  await expect(page.getByTestId("business-settings")).toBeVisible();
  return state;
}
async function openEditor(page: Page) {
  await page.getByRole("button", { name: "Cambiar imagen", exact: true }).click();
  const editor = page.getByTestId("identity-editor");
  await expect(editor).toBeVisible();
  return editor;
}
const tiles = (editor: Locator) => editor.locator('[data-testid="identity-upload"], [role="radiogroup"] label');
async function rowsOf(editor: Locator) {
  const boxes = await tiles(editor).evaluateAll((items) => items.map((item) => Math.round(item.getBoundingClientRect().top)));
  return [...new Set(boxes)].length;
}
async function capture(page: Page, name: string) {
  if (!process.env.CUADRAO_RECORD_EVIDENCE_DIR) return;
  await page.evaluate(() => Promise.all(document.getAnimations().map((animation) => animation.finished)));
  await page.screenshot({ path: `${process.env.CUADRAO_RECORD_EVIDENCE_DIR}/${name}.png` });
}
async function save(editor: Locator, draftOnly = false) {
  await editor.getByRole("button", { name: "Guardar imagen", exact: true }).click();
  if (draftOnly) await expect(editor).toHaveCount(0);
  else await expect(editor.getByRole("status")).toHaveText("Guardado");
}

async function reopenEditor(page: Page) {
  await page.getByRole("dialog").getByRole("button", { name: "Cerrar", exact: true }).click();
  return openEditor(page);
}

for (const theme of ["light", "dark"] as const) {
  for (const width of [1280, 390]) {
    const phone = width < 720;
    test.describe(`Cambiar imagen ${width}px ${theme}`, () => {
      test.use({ viewport: { width, height: 844 }, hasTouch: phone, isMobile: phone });

      test("five even tiles hold their fills, and a color and a file save through the live profile", async ({ page }) => {
        const state = await liveProfile(page, theme);
        const editor = await openEditor(page);

        await expect(tiles(editor)).toHaveCount(5);
        expect(await rowsOf(editor)).toBe(1);
        await expect(page.getByTestId("side-drawer")).toHaveCount(0);
        const container = phone ? page.locator('[role="dialog"][data-snap="fit"]') : page.getByTestId("business-image-dialog");
        await expect(container.getByTestId("identity-editor")).toBeVisible();
        await page.evaluate(() => Promise.all(document.getAnimations().map((animation) => animation.finished)));
        const box = (await container.boundingBox())!;
        if (!phone) expect(Math.abs(box.x + box.width / 2 - width / 2)).toBeLessThanOrEqual(1);
        const preview = (await editor.getByTestId("identity-preview").boundingBox())!;
        expect(Math.round(preview.width)).toBe(160);
        for (const part of [editor.getByTestId("identity-preview"), ...await tiles(editor).all()]) {
          const edge = (await part.boundingBox())!;
          expect(edge.x >= box.x && edge.x + edge.width <= box.x + box.width, "the preview and every tile sit inside the dialog").toBe(true);
        }
        await expect(editor).not.toContainText("10 MB");
        await expect(editor.getByRole("button", { name: "Volver", exact: true })).toHaveCount(0);
        const border = await page.evaluate(() => {
          const probe = document.createElement("span");
          probe.style.color = "var(--segment-thumb-border)";
          document.body.append(probe);
          const color = getComputedStyle(probe).color;
          probe.remove();
          return color;
        });
        for (const tile of await tiles(editor).all()) await expect(tile).toHaveCSS("border-top-width", "1px");
        for (const tile of await tiles(editor).all()) await expect(tile).toHaveCSS("border-top-color", border);
        for (const [label, fill] of FILLS) {
          const tile = editor.locator("label", { has: page.getByRole("radio", { name: label, exact: true }) });
          await expect(tile.locator("span").first()).toHaveCSS("background-color", fill);
        }
        await capture(page, `tray-${width}-${theme}`);

        await editor.locator('input[type="file"]').setInputFiles({ name: "unsafe.svg", mimeType: "image/svg+xml", buffer: Buffer.from("<svg/>") });
        await editor.getByRole("button", { name: "Guardar imagen", exact: true }).click();
        await expect(editor.getByRole("alert")).toHaveText("No pudimos abrir esa imagen. Prueba con otra.");
        await capture(page, `wrong-file-${width}-${theme}`);

        await editor.locator("label", { has: page.getByRole("radio", { name: "Menta", exact: true }) }).click();
        const saveButton = editor.getByRole("button", { name: /^(Guardar imagen|Guardando…)$/ });
        await saveButton.scrollIntoViewIfNeeded();
        const atRest = await saveButton.boundingBox();
        let complete = () => {};
        state.pauseSave = new Promise<void>(resolve => { complete = resolve; });
        try {
          await saveButton.click();
          await expect(saveButton).toHaveText("Guardando…");
          await expect(saveButton.locator("svg")).toBeVisible();
          expect(await saveButton.boundingBox()).toEqual(atRest);
        } finally {
          complete();
        }
        await expect(editor.getByRole("status")).toHaveText("Guardado");
        expect(await saveButton.boundingBox()).toEqual(atRest);
        expect(state.patches).toEqual([{ kind: "avatar", token: "plum", mark: "initials" }]);

        const reopenedColor = await reopenEditor(page);
        await expect(reopenedColor.getByRole("radio", { name: "Menta", exact: true })).toBeChecked();
        await expect(reopenedColor.getByRole("button", { name: "Guardar imagen", exact: true })).toBeDisabled();

        await reopenedColor.locator('input[type="file"]').setInputFiles({ name: "logo.png", mimeType: "image/png", buffer: PNG });
        const upload = reopenedColor.getByTestId("identity-upload");
        await expect(upload).toHaveAttribute("aria-pressed", "true");
        await expect(upload.locator("img")).toHaveCount(1);
        await expect(tiles(reopenedColor)).toHaveCount(5);
        await expect(upload.locator("span.absolute")).toHaveCSS("opacity", phone ? "1" : "0");
        await capture(page, `filled-${width}-${theme}`);
        if (!phone) {
          await upload.hover();
          await expect(upload.locator("span.absolute")).toHaveCSS("opacity", "1");
        }
        await save(reopenedColor);
        expect(state.uploads).toBe(1);
        expect(state.patches.at(-1)).toEqual({ kind: "image", asset_id: "asset-1", crop: { mode: "fit", zoom: 1, x: 0, y: 0 } });

        const reopenedImage = await reopenEditor(page);
        await expect(reopenedImage.getByTestId("identity-upload")).toHaveAttribute("aria-pressed", "true");
        await expect(reopenedImage.getByTestId("identity-preview").locator("img")).toHaveCount(1);
        await reopenedImage.getByRole("button", { name: "Quitar imagen", exact: true }).click();
        await save(reopenedImage);
        expect(state.patches.at(-1)).toEqual({ kind: "default" });

        const reopenedDefault = await reopenEditor(page);
        await expect(reopenedDefault.getByRole("radio", { name: "Ícono predeterminado", exact: true })).toBeChecked();
        await expect(reopenedDefault.getByTestId("identity-upload").locator("img")).toHaveCount(0);
        expect(state.uploads).toBe(1);
      });

      test("Añadir negocio uses the same tray and keeps the choice as a draft until the Business exists", async ({ page }) => {
        const state = await liveProfile(page, theme);
        await page.getByRole("button", { name: "La Palma", exact: true }).first().click();
        await page.getByText("Añadir negocio", { exact: true }).click();
        await page.getByRole("button", { name: "Añadir imagen · Opcional", exact: true }).click();
        const editor = page.getByTestId("identity-editor");
        await expect(tiles(editor)).toHaveCount(5);
        await capture(page, `add-business-${width}-${theme}`);
        await editor.locator("label", { has: page.getByRole("radio", { name: "Esmeralda", exact: true }) }).click();
        await save(editor, true);
        expect(state.patches).toEqual([]);
        await expect(page.getByRole("button", { name: "Cambiar imagen", exact: true }).last()).toBeVisible();
      });

      test("a saved image with a stored crop reopens as saved and writes nothing", async ({ page }) => {
        const state = await liveProfile(page, theme);
        const stored = { kind: "image", asset_id: "asset-1", crop: { mode: "fill", zoom: 2, x: 0.25, y: -0.5 } };
        state.appearance = stored;
        await page.reload();
        const editor = await openEditor(page);
        await expect(editor.getByTestId("identity-upload")).toHaveAttribute("aria-pressed", "true");
        await expect(editor.getByRole("button", { name: "Guardar imagen", exact: true })).toBeDisabled();
        await editor.locator("label", { has: page.getByRole("radio", { name: "Esmeralda", exact: true }) }).click();
        await editor.getByTestId("identity-upload").click();
        await expect(editor.getByRole("button", { name: "Guardar imagen", exact: true })).toBeDisabled();
        expect(state.patches).toEqual([]);
        expect(state.appearance).toEqual(stored);
      });
    });
  }
}

test("the picked transport is previewed and retried byte-for-byte", async ({ page }) => {
  const state = await liveProfile(page, "light", { edge: 120, media_types: ["image/png", "image/jpeg", "image/webp"] });
  const editor = await openEditor(page);
  const image = await page.evaluate(() => {
    const canvas = document.createElement("canvas");
    canvas.width = 640;
    canvas.height = 320;
    const context = canvas.getContext("2d")!;
    context.fillStyle = "#306755";
    context.fillRect(0, 0, 640, 320);
    return canvas.toDataURL("image/png").split(",")[1];
  });
  await editor.locator('input[type="file"]').setInputFiles({ name: "opaque.png", mimeType: "image/png", buffer: Buffer.from(image, "base64") });
  const preview = editor.getByTestId("identity-preview").locator("img");
  await expect(preview).toHaveAttribute("src", /^data:image\/jpeg;base64,/);
  expect(await preview.evaluate((img: HTMLImageElement) => [img.naturalWidth, img.naturalHeight])).toEqual([120, 60]);
  const picked = (await preview.getAttribute("src"))!.split(",")[1];
  expect(state.pictureRequests.length).toBe(0);

  state.failPicture = true;
  await editor.getByRole("button", { name: "Guardar imagen", exact: true }).click();
  await expect(editor.getByRole("button", { name: "Reintentar", exact: true })).toBeVisible();
  await editor.getByRole("button", { name: "Reintentar", exact: true }).click();
  await expect(editor.getByRole("status")).toHaveText("Guardado");
  expect(state.pictureRequests.length).toBe(2);
  expect(state.pictureRequests[0].key).not.toBe("");
  expect(state.pictureRequests[0].mime).toBe("image/jpeg");
  expect(state.pictureRequests[0].bytes).toBe(picked);
  expect(state.pictureRequests[1]).toEqual(state.pictureRequests[0]);
});
