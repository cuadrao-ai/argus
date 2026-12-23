import { mkdir, readFile, writeFile } from "node:fs/promises";
import { join } from "node:path";
import { expect, test, type Locator, type Page } from "@playwright/test";
import { createBusinessReportHttpFixture } from "../__tests__/fixtures/business-report-http-fixture";
import { fulfillAcceptedBusinessConsent, installBreakpointFixture, type Language, type Theme } from "./support/breakpoint-fixture";
import { fulfillSyntheticBusinessFallback } from "./support/synthetic-business-fallback";

async function open606(page: Page, theme: Theme = "light", sale = false) {
  const fixture = createBusinessReportHttpFixture();
  fixture.controls.bandejaCount = 3;
  const purchases = fixture.records.filter((row) => row.family === (sale ? "sale" : "purchase"));
  purchases.forEach((row) => { row.currency = "DOP"; row.fiscal_data = "complete"; row.stage = "ready_for_export"; });
  purchases[0].fiscal_data = "missing";
  purchases[0].ready = false;
  purchases[0].missing = [sale ? "income_type_missing" : "expense_type_missing"];
  purchases[0].stage = "needs_fiscal_data";
  purchases[1].currency = "USD";
  fixture.controls.rncSuppliers = Array.from({ length: 12 }, (_, index) => ({
    name: `Proveedor sintético ${String(index + 1).padStart(2, "0")}`,
    rnc: `1310000${String(index + 1).padStart(2, "0")}`,
    estado: "SUSPENDIDO",
    status: index % 2 ? "rnc_unverified" : "rnc_inactive",
    record_count: 1,
  }));
  if (sale) await page.addInitScript(() => { delete (window as { showSaveFilePicker?: unknown }).showSaveFilePicker; });
  await installBreakpointFixture(page, { language: "es-419", theme, emptyChat: true });
  await page.route("**/api/v1/business/**", async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (/\/(reports\/|report-views(?:\/|$))/.test(path)) {
      if (sale && process.env.DGII_607_EVIDENCE_DIR && path.endsWith("/reports/export")) {
        const choice = request.postDataJSON() as { mode: string; format: "csv" | "xlsx" };
        if (choice.mode === "dgii") {
          const xlsx = choice.format === "xlsx";
          return route.fulfill({
            body: await readFile(join(process.env.DGII_607_EVIDENCE_DIR, `download-source.${choice.format}`)),
            headers: {
              "Content-Type": xlsx ? "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" : "text/csv; charset=utf-8",
              "Content-Disposition": `attachment; filename="607.${choice.format}"`,
            },
          });
        }
      }
      const response = await fixture.request(request.url(), { method: request.method(), headers: request.headers(), body: request.postData() ?? undefined });
      return route.fulfill({ status: response.status, headers: Object.fromEntries(response.headers), body: Buffer.from(await response.arrayBuffer()) });
    }
    return fulfillSyntheticBusinessFallback(route, { fulfillConsent: () => fulfillAcceptedBusinessConsent(route) });
  });
  await page.route("**/*", (route) => ["localhost", "127.0.0.1"].includes(new URL(route.request().url()).hostname) ? route.fallback() : route.abort("blockedbyclient"));
  await page.goto("/biz?view=transactions");
  if (sale) await page.getByRole("tab", { name: "Ventas", exact: true }).click();
  await page.getByTestId("records-export").click();
  const download = page.getByTestId("records-export-download");
  await expect(download).toBeEnabled();
  const bandeja = page.getByTestId("records-export-bandeja-notice");
  await expect(page.getByTestId("records-export-mode-table").getByTestId("records-export-notices").locator(":scope > li")).toHaveText(["3 comprobantes de este período siguen en la Bandeja.Ver en Bandeja"]);
  await page.getByTestId("records-export-mode-dgii").getByRole("radio").check();
  if (sale) await expect(page.getByTestId("records-export-rnc-notice")).toHaveCount(0);
  else await expect(page.getByTestId("records-export-rnc-notice")).toBeVisible();
  await expect(page.getByTestId("records-export-mode-dgii")).toContainText("3 comprobantes de este período siguen en la Bandeja.");
  await expect(page.getByTestId("records-export-mode-table").getByTestId("records-export-notices")).toHaveCount(0);
  return { download, fixture, bandeja };
}

/** The action sits in its own right-hand column of the notice, level with the sentence's first line. */
async function columnAction(link: Locator) {
  const geometry = await link.evaluate((button) => {
    const column = button.parentElement!;
    const notice = column.parentElement!;
    const sentence = notice.querySelector("p")!;
    const style = getComputedStyle(button);
    return {
      notice: notice.tagName,
      inSentence: sentence.contains(button),
      fontSize: style.fontSize,
      padding: [style.paddingTop, style.paddingRight, style.paddingBottom, style.paddingLeft],
      height: button.getBoundingClientRect().height,
      lineHeight: Number.parseFloat(style.lineHeight),
      columnWidth: column.getBoundingClientRect().width,
      gap: column.getBoundingClientRect().left - sentence.getBoundingClientRect().right,
      actionRight: button.getBoundingClientRect().right,
      noticeRight: notice.getBoundingClientRect().right,
      sentenceTop: sentence.getBoundingClientRect().top,
      actionTop: button.getBoundingClientRect().top,
    };
  });
  expect(geometry.notice).toBe("LI");
  expect(geometry.inSentence).toBe(false);
  expect(geometry.fontSize).toBe("14px");
  expect(geometry.padding).toEqual(["0px", "0px", "0px", "0px"]);
  expect(geometry.height).toBeLessThanOrEqual(geometry.lineHeight + 1);
  expect(geometry.columnWidth).toBeGreaterThanOrEqual(112);
  expect(geometry.gap).toBeGreaterThanOrEqual(16);
  expect(Math.abs(geometry.actionRight - geometry.noticeRight)).toBeLessThanOrEqual(1);
  expect(Math.abs(geometry.sentenceTop - geometry.actionTop)).toBeLessThanOrEqual(3);
}

async function fullyVisible(download: Locator, page: Page) {
  await expect(download).toBeEnabled();
  await expect(download).toBeInViewport({ ratio: 1 });
  const box = await download.boundingBox();
  expect(box).not.toBeNull();
  const viewport = page.viewportSize()!;
  expect(box!.x).toBeGreaterThanOrEqual(0);
  expect(box!.y).toBeGreaterThanOrEqual(0);
  expect(box!.x + box!.width).toBeLessThanOrEqual(viewport.width);
  expect(box!.y + box!.height).toBeLessThanOrEqual(viewport.height);
}

for (const viewport of [{ width: 1280, height: 900 }, { width: 390, height: 844 }]) {
  test(`606 keeps 12 suppliers in a bordered scroll box with export visible at ${viewport.width}px`, async ({ page }) => {
    await page.setViewportSize(viewport);
    const { download, fixture, bandeja } = await open606(page);
    const notice = page.getByTestId("records-export-rnc-notice");
    const toggle = page.getByTestId("records-export-rnc-toggle");
    const review = page.getByTestId("records-export-notices").getByRole("button", { name: "Revisar", exact: true });
    const openBandeja = bandeja.getByRole("button", { name: "Ver en Bandeja", exact: true });
    for (const action of [toggle, review, openBandeja]) await columnAction(action);
    const rows = await page.getByTestId("records-export-notices").locator(":scope > li").evaluateAll((notices) => notices.map((row) => {
      const icon = row.querySelector("svg")!.getBoundingClientRect();
      const paragraph = row.querySelector("p")!.getBoundingClientRect();
      return { iconTop: icon.top, paragraphTop: paragraph.top };
    }));
    expect(rows).toHaveLength(4);
    for (const row of rows) expect(Math.abs(row.iconTop - row.paragraphTop)).toBeLessThanOrEqual(3);
    await expect(page.getByTestId("records-export-notices").locator(":scope > li").last()).toHaveAttribute("data-testid", "records-export-bandeja-notice");
    const between = await page.getByTestId("records-export-notices").locator(":scope > li").evaluateAll((notices) => notices.slice(1).map((row, index) => row.getBoundingClientRect().top - notices[index].getBoundingClientRect().bottom));
    expect(between).toEqual([10, 10, 10]);
    const subtextGap = await notice.locator("p").evaluateAll(([title, body]) => body.getBoundingClientRect().top - title.getBoundingClientRect().bottom);
    expect(Math.abs(subtextGap)).toBeLessThanOrEqual(1);
    await fullyVisible(download, page);
    await toggle.click();
    await expect(toggle).toHaveText("Ocultar");
    await columnAction(toggle);
    const list = page.getByTestId("records-export-rnc-suppliers");
    await expect(list).toBeVisible();
    await expect(list).toHaveAttribute("tabindex", "0");
    await expect(list).toHaveAttribute("aria-label", "Ver proveedores");
    await expect(list.locator(":scope > li")).toHaveCount(12);
    const scroll = await list.evaluate((element) => {
      const style = getComputedStyle(element);
      return { scrollHeight: element.scrollHeight, clientHeight: element.clientHeight, maxHeight: Number.parseFloat(style.maxHeight), height: element.getBoundingClientRect().height, overflow: style.overflowY, borders: [style.borderTopWidth, style.borderRightWidth, style.borderBottomWidth, style.borderLeftWidth].map(Number.parseFloat) };
    });
    expect(scroll.scrollHeight).toBeGreaterThan(scroll.clientHeight);
    expect(scroll.maxHeight).toBeLessThanOrEqual(132);
    expect(scroll.height).toBeLessThanOrEqual(132);
    expect(scroll.overflow).toBe("auto");
    for (const border of scroll.borders) expect(border).toBeGreaterThan(0);
    const first = list.locator(":scope > li").first();
    await expect(first.locator(":scope > div > span").first()).toHaveText("Proveedor sintético 01");
    await expect(first.locator(":scope > div > span").last()).toHaveText("No activo");
    await expect(list.locator(":scope > li").nth(1).locator(":scope > div > span").last()).toHaveText("Sin verificar");
    await expect(first.locator(":scope > span")).toHaveText(fixture.controls.rncSuppliers[0].rnc);
    await expect(first.locator(":scope > div > span").last().locator("span").first()).toHaveCSS("background-color", "rgb(246, 235, 212)");
    await expect(list.locator(":scope > li").nth(1).locator(":scope > div > span").last().locator("span")).toHaveCSS("background-color", "rgb(237, 236, 230)");
    const supplier = await first.evaluate((element) => {
      const line = element.firstElementChild!;
      const name = line.firstElementChild!.getBoundingClientRect();
      const status = line.lastElementChild!.getBoundingClientRect();
      const rnc = element.lastElementChild!;
      return { nameTop: name.top, statusTop: status.top, statusRight: status.right, lineRight: line.getBoundingClientRect().right, rncTop: rnc.getBoundingClientRect().top, nameBottom: name.bottom, font: getComputedStyle(rnc).fontFamily, statusColor: getComputedStyle(line.lastElementChild!.firstElementChild!).color, nameColor: getComputedStyle(line.firstElementChild!).color };
    });
    expect(supplier.nameTop).toBe(supplier.statusTop);
    expect(supplier.statusRight).toBe(supplier.lineRight);
    expect(supplier.rncTop).toBeGreaterThanOrEqual(supplier.nameBottom);
    expect(supplier.font).toContain("monospace");
    expect(supplier.statusColor).not.toBe(supplier.nameColor);
    await fullyVisible(download, page);
    await list.hover();
    await page.mouse.wheel(0, 180);
    await expect.poll(() => list.evaluate((element) => element.scrollTop)).toBeGreaterThan(0);
    await list.evaluate((element) => { element.scrollTop = 0; });
    await list.focus();
    await page.keyboard.press("End");
    await expect.poll(() => list.evaluate((element) => element.scrollTop)).toBeGreaterThan(0);
    await fullyVisible(download, page);
    await toggle.click();
    await expect(list).toBeHidden();
    await expect(toggle).toHaveText("Ver proveedores");
    await fullyVisible(download, page);
  });
}

for (const theme of ["light", "dark"] as const) {
  test(`the Bandeja line uses the notice colors and Ver en Bandeja opens the Bandeja (${theme})`, async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 900 });
    const { download, bandeja } = await open606(page, theme);
    const dark = theme === "dark";
    const pending = page.getByTestId("records-export-notices").locator(":scope > li").nth(1);
    for (const part of ["svg", "p", "button"]) {
      const color = await bandeja.locator(part).evaluate((element) => getComputedStyle(element).color);
      expect(color).toBe(await pending.locator(part).evaluate((element) => getComputedStyle(element).color));
    }
    if (!dark) await expect(bandeja.locator("svg")).toHaveCSS("color", "rgb(125, 138, 132)");
    await expect(download).toBeEnabled();
    if (process.env.EVIDENCE_DIR) {
      await mkdir(process.env.EVIDENCE_DIR, { recursive: true });
      await page.getByTestId("records-export-dialog").screenshot({ path: join(process.env.EVIDENCE_DIR, `exportar-bandeja-606-${theme}.png`), animations: "disabled" });
    }
    await bandeja.getByRole("button", { name: "Ver en Bandeja", exact: true }).click();
    await expect(page.getByTestId("records-export-panel")).toHaveCount(0);
    await expect(page.getByTestId("transacciones-records")).toHaveCount(0);
    await expect(page.locator("h1")).toHaveText("Bandeja");
  });
}

for (const viewport of [{ width: 1280, height: 900 }, { width: 390, height: 844 }]) {
  test(`Ver en Bandeja survives a reload and Back returns to Registros at ${viewport.width}px`, async ({ page }) => {
    await page.setViewportSize(viewport);
    const { bandeja } = await open606(page);
    const dialog = page.getByTestId("records-export-panel");
    const records = page.getByTestId("transacciones-records");
    const heading = page.getByRole("heading", { name: "Bandeja", exact: true }).first();
    await bandeja.getByRole("button", { name: "Ver en Bandeja", exact: true }).click();
    await expect(dialog).toHaveCount(0);
    await expect(heading).toBeVisible();
    await expect(page).toHaveURL(/[?&]view=inbox(&|$)/);

    await page.reload();
    await expect(heading).toBeVisible();
    await expect(records).toHaveCount(0);
    await expect(page).toHaveURL(/[?&]view=inbox(&|$)/);

    await page.goBack();
    await expect(records).toBeVisible();
    await expect(page).toHaveURL(/[?&]view=transactions(&|$)/);
    await expect(dialog).toHaveCount(0);

    await page.goForward();
    await expect(heading).toBeVisible();
    await expect(page).toHaveURL(/[?&]view=inbox(&|$)/);
  });
}

// TEMPORARY TRACE START (#2418)
const shortUrl = (value: string) => value.replace(/report=[^&"\\]*/g, (part) => `report=#${part.length}`).replace(/report_scope=[^&"\\]*/g, "report_scope=#").replace("http://localhost:3101", "");

async function traceHistory(page: Page, name: string) {
  const start = Date.now();
  const say = (text: string) => console.log(`TRACE|${name}|${String(Date.now() - start).padStart(6)}|${shortUrl(text).slice(0, 900)}`);
  page.on("console", (message) => { if (message.text().startsWith("H|")) say(message.text()); else if (message.type() === "error" || message.type() === "warning") say(`console ${message.type()} ${message.text().slice(0, 300)}`); });
  page.on("pageerror", (error) => say(`pageerror ${error.message.slice(0, 300)}`));
  page.on("framenavigated", (frame) => { if (frame === page.mainFrame()) say(`framenavigated ${frame.url()}`); });
  page.on("request", (request) => { if (request.isNavigationRequest()) say(`DOCUMENT request ${request.url()}`); else if (/[?&]_rsc=/.test(request.url())) say(`router fetch ${request.url()} tree=${decodeURIComponent(request.headers()["next-router-state-tree"] ?? "none")}`); });
  page.on("response", (response) => { if (/[?&]_rsc=/.test(response.url())) say(`router answer ${response.status()} ${response.headers()["content-type"]} ${response.url()}`); });
  page.on("requestfailed", (request) => { if (request.isNavigationRequest() || /[?&]_rsc=/.test(request.url())) say(`request failed ${request.failure()?.errorText} ${request.url()}`); });
  await page.addInitScript(() => {
    if (window.top !== window.self) return;
    const out = (text: string) => console.log(`H|${Math.round(performance.now())}|${text}`);
    const caller = () => (new Error().stack ?? "").split("\n").slice(3, 11).map((line) => line.trim().replace(/^at /, "").replace(/\(?https?:\/\/[^)]*\/([^/)]*)\)?/, "$1").slice(0, 90)).join(" < ");
    const brief = (state: unknown) => {
      const held = state as { __NA?: boolean; argusOverlay?: string; __PRIVATE_NEXTJS_INTERNALS_TREE?: { tree?: unknown; renderedSearch?: string } } | null;
      return JSON.stringify(held && { na: held.__NA, overlay: held.argusOverlay, search: held.__PRIVATE_NEXTJS_INTERNALS_TREE?.renderedSearch, page: /__PAGE__[^\]]*/.exec(JSON.stringify(held.__PRIVATE_NEXTJS_INTERNALS_TREE?.tree ?? null))?.[0].slice(0, 160) });
    };
    for (const kind of ["pushState", "replaceState"] as const) {
      const original = History.prototype[kind];
      History.prototype[kind] = function (this: History, state: unknown, unused: string, url?: string | URL | null) {
        out(`${kind} from=${location.pathname}${location.search} to=${String(url)} state=${brief(state)} by=${caller()}`);
        return original.call(this, state, unused, url);
      };
    }
    window.addEventListener("popstate", (event) => out(`popstate url=${location.pathname}${location.search} state=${brief(event.state)} length=${history.length}`), true);
    const nav = (window as unknown as { navigation: EventTarget }).navigation;
    nav.addEventListener("navigate", (event) => {
      const detail = event as Event & { navigationType: string; userInitiated: boolean; destination: { url: string; sameDocument: boolean; index: number } };
      out(`navigate type=${detail.navigationType} sameDocument=${detail.destination.sameDocument} index=${detail.destination.index} to=${detail.destination.url} by=${caller()}`);
    });
    window.addEventListener("pagehide", (event) => out(`pagehide persisted=${event.persisted}`));
    window.addEventListener("pageshow", (event) => out(`pageshow persisted=${event.persisted} url=${location.href}`));
  });
  const look = async (moment: string) => {
    const seen = await page.evaluate(() => {
      const entries = (window as unknown as { navigation: { entries(): { url: string; index: number; sameDocument: boolean; key: string }[]; currentEntry: { index: number } } }).navigation;
      const held = history.state as { __NA?: boolean; argusOverlay?: string; __PRIVATE_NEXTJS_INTERNALS_TREE?: { tree?: unknown; renderedSearch?: string } } | null;
      return {
        length: history.length, at: entries.currentEntry?.index, url: location.href,
        entries: entries.entries().map((entry) => `${entry.index}:${entry.key.slice(0, 4)}:${entry.sameDocument}:${entry.url}`),
        na: held?.__NA, overlay: held?.argusOverlay, search: held?.__PRIVATE_NEXTJS_INTERNALS_TREE?.renderedSearch,
        page: /__PAGE__[^\]]*/.exec(JSON.stringify(held?.__PRIVATE_NEXTJS_INTERNALS_TREE?.tree ?? null))?.[0].slice(0, 160),
        headings: Array.from(document.querySelectorAll("h1, h2")).map((node) => node.textContent).slice(0, 5),
        records: document.querySelectorAll('[data-testid="transacciones-records"]').length,
        dialog: document.querySelectorAll('[data-testid="records-export-panel"]').length,
        text: document.body.innerText.replace(/\s+/g, " ").slice(0, 160),
      };
    }).catch((error: Error) => ({ unreadable: error.message.slice(0, 200) }));
    say(`LOOK ${moment} ${JSON.stringify(seen)}`);
  };
  const back = async () => {
    await look("before Back");
    const pressed = page.goBack({ timeout: 10_000 }).then(() => say("goBack resolved"), (error: Error) => say(`goBack failed ${error.message.slice(0, 160)}`));
    await look("Back +0s");
    await page.waitForTimeout(1_000);
    await look("Back +1s");
    await page.waitForTimeout(4_000);
    await look("Back +5s");
    await pressed;
    await page.waitForTimeout(3_000);
    await look("Back +8s");
  };
  return { look, back };
}

for (const viewport of [{ width: 1280, height: 900 }, { width: 390, height: 844 }]) {
  for (const way of ["dialog", "dialog-no-reload", "navigation", "tab-then-navigation"] as const) {
    test(`trace ${way} ${viewport.width}`, async ({ page }) => {
      test.setTimeout(90_000);
      await page.setViewportSize(viewport);
      const heading = page.getByRole("heading", { name: "Bandeja", exact: true }).first();
      const trace = await traceHistory(page, `${way}-${viewport.width}`);
      if (way.startsWith("dialog")) {
        const { bandeja } = await open606(page);
        await trace.look("before the click");
        await bandeja.getByRole("button", { name: "Ver en Bandeja", exact: true }).click();
      } else {
        await openReadinessRecords(page);
        if (way === "tab-then-navigation") {
          await page.getByRole("tab", { name: "Ventas", exact: true }).click();
          await expect(page.getByTestId("transacciones-records")).toBeVisible();
        }
        await trace.look("before the click");
        await page.getByTestId(viewport.width === 390 ? "business-bottom-tabs" : "business-sidebar-nav").getByText("Bandeja", { exact: true }).first().click();
      }
      await expect(heading).toBeVisible();
      await page.waitForTimeout(1_000);
      await trace.look("after the click");
      if (way !== "dialog-no-reload") {
        await page.reload();
        await expect(heading).toBeVisible();
        await trace.look("after the reload");
      }
      await trace.back();
    });
  }
}
// TEMPORARY TRACE END (#2418)

async function openReadinessRecords(page: Page, language: Language = "es-419", theme: Theme = "light") {
  const fixture = createBusinessReportHttpFixture();
  const purchases = fixture.records.filter((row) => row.family === "purchase");
  purchases[0].ready = false;
  purchases[0].missing = ["expense_type_missing", "payment_method_missing", "missing_rnc"];
  purchases[0].stage = "ready_for_export";
  purchases[1].ready = true;
  purchases[1].technical_state = null;
  purchases[1].report_date = "2026-10-20";
  purchases[1].currency = "DOP";
  purchases[1].gross_amount = "100.00";
  purchases[1].missing = ["missing_ncf"];
  purchases[1].stage = "needs_fiscal_data";
  purchases[2].ready = false;
  purchases[2].missing = ["missing_ncf"];
  await installBreakpointFixture(page, { language, theme, emptyChat: true });
  await page.route("**/api/v1/business/**", async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (/\/(reports\/|report-views(?:\/|$))/.test(path)) {
      const response = await fixture.request(request.url(), { method: request.method(), headers: request.headers(), body: request.postData() ?? undefined });
      if (path.endsWith("/reports/query")) {
        const answer = await response.json();
        // A deliberately different count proves the card renders the server aggregate.
        answer.overview.not_ready = 17;
        return route.fulfill({ status: response.status, json: answer });
      }
      return route.fulfill({ status: response.status, headers: Object.fromEntries(response.headers), body: Buffer.from(await response.arrayBuffer()) });
    }
    return fulfillSyntheticBusinessFallback(route, { fulfillConsent: () => fulfillAcceptedBusinessConsent(route) });
  });
  await page.route("**/*", (route) => ["localhost", "127.0.0.1"].includes(new URL(route.request().url()).hostname) ? route.fallback() : route.abort("blockedbyclient"));
  await page.goto("/biz?view=transactions");
  await expect(page.getByTestId("transacciones-records")).toBeVisible();
  return fixture;
}

for (const language of ["es-419", "en"] as const) {
  test(`server readiness, filter, and all row heights in ${language}`, async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    const fixture = await openReadinessRecords(page, language);
    const spanish = language === "es-419";
    const table = page.getByTestId("transacciones-records");
    const rows = table.locator("tbody tr");
    const missing = rows.nth(0).locator("[data-record-status]");
    const ready = rows.nth(1).locator('[data-col="stage"]');
    await expect(missing).toHaveText(spanish ? "Faltan 3 datos" : "3 details missing");
    await expect(ready).toBeEmpty();
    await expect(table.locator('[data-col="missing"], [data-col="funding"]')).toHaveCount(0);
    for (const [density, label, height] of [["compacto", spanish ? "Compacto" : "Compact", 40], ["normal", "Normal", 48], ["amplio", spanish ? "Amplio" : "Roomy", 56]] as const) {
      await page.getByRole("button", { name: spanish ? "Opciones de vista" : "View options", exact: true }).click();
      await page.getByRole("radio", { name: spanish ? "Altura de filas" : "Row height", exact: true }).check();
      await page.getByRole("radio", { name: label, exact: true }).check();
      await page.keyboard.press("Escape");
      await expect(table).toHaveAttribute("data-density", density);
      const geometry = await rows.evaluateAll((elements) => elements.map((row) => ({ height: row.getBoundingClientRect().height, chips: Array.from(row.querySelectorAll("[data-record-status]")).map((chip) => ({ width: chip.getBoundingClientRect().width, height: chip.getBoundingClientRect().height, lineHeight: Number.parseFloat(getComputedStyle(chip).lineHeight), whiteSpace: getComputedStyle(chip).whiteSpace })) })));
      for (const row of geometry) {
        expect(row.height).toBe(height);
        for (const chip of row.chips) {
          expect(chip.width).toBe(120);
          expect(chip.height).toBeLessThan(height);
          expect(chip.whiteSpace).toBe("nowrap");
          expect(chip.height).toBeLessThan(chip.lineHeight * 2);
        }
      }
    }
    const card = page.locator('[data-overview-card="fiscal"]');
    await expect(card).toContainText("17");
    await expect(card).toContainText(spanish ? "Complétalos antes de declarar" : "Complete them before filing");
    await card.click();
    await expect(card).toHaveAttribute("aria-pressed", "true");
    await expect.poll(() => fixture.calls.filter((call) => call.path.endsWith("/reports/query")).some((call) => (call.body as { filters?: { ready?: boolean } }).filters?.ready === false)).toBe(true);
    await expect(table.locator('[data-record-status="ready"]')).toHaveCount(0);
    await expect(rows).toHaveCount(2);
  });
}

for (const width of [1440, 390]) {
  for (const theme of ["light", "dark"] as const) {
    test(`readiness Registros ${width}px ${theme} es-419`, async ({ page }, testInfo) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await openReadinessRecords(page, "es-419", theme);
      const records = page.getByTestId("transacciones-records");
      await expect(records.locator('[data-record-status="missing"]').first()).toHaveText("Faltan 3 datos");
      await expect(records.locator('[data-record-status="ready"]')).toHaveCount(0);
      if (width === 390) {
        await expect(records.locator("[data-record-missing]")).toHaveCount(0);
        await expect(records).not.toContainText("Falta el tipo de gasto");
        await expect(records).not.toContainText("+2");
      }
      await page.getByRole("button", { name: "Ocultar guía", exact: true }).click();
      await records.locator("[data-record-status]").first().scrollIntoViewIfNeeded();
      const screenshot = testInfo.outputPath(`receipt-upload-registros-${width}-${theme}-es-419.png`);
      await page.screenshot({ path: screenshot, fullPage: true, animations: "disabled" });
      await testInfo.attach(`Registros ${width}px ${theme} es-419`, { path: screenshot, contentType: "image/png" });
      if (process.env.EVIDENCE_DIR) {
        await mkdir(process.env.EVIDENCE_DIR, { recursive: true });
        await page.screenshot({ path: join(process.env.EVIDENCE_DIR, `registros-${width}-${theme}-es-419.png`), fullPage: true, animations: "disabled" });
      }
    });
  }
}


for (const viewport of [{ width: 1280, height: 900 }, { width: 390, height: 844 }]) {
  for (const theme of ["light", "dark"] as const) {
    test(`607 shows the sales filing notices and opens sales review at ${viewport.width}px (${theme})`, async ({ page }) => {
      await page.setViewportSize(viewport);
      const { download } = await open606(page, theme, true);
      await expect(page.getByTestId("records-export-mode-dgii")).toContainText("Formato DGII 607");
      await expect(page.getByTestId("records-export-notices").locator(":scope > li").first()).toContainText("1 venta tiene datos fiscales pendientes y no se incluye.");
      await expect(page.getByTestId("records-export-notices").locator(":scope > li").nth(1)).toContainText("1 venta en USD necesita tasa y no se incluye.");
      await fullyVisible(download, page);
      if (process.env.DGII_607_EVIDENCE_DIR) {
        await mkdir(process.env.DGII_607_EVIDENCE_DIR, { recursive: true });
        await page.screenshot({ path: join(process.env.DGII_607_EVIDENCE_DIR, `607-${viewport.width}-${theme}.png`), animations: "disabled" });
      }
      await page.getByRole("button", { name: "Revisar", exact: true }).click();
      await expect(page.getByRole("tab", { name: "Ventas", exact: true })).toHaveAttribute("aria-selected", "true");
      await expect(page.getByText("Datos fiscales: Faltan", { exact: true })).toBeVisible();
      if (process.env.DGII_607_EVIDENCE_DIR && viewport.width === 1280 && theme === "light") {
        await page.screenshot({ path: join(process.env.DGII_607_EVIDENCE_DIR, "607-review-ventas.png"), animations: "disabled" });
        for (const format of ["xlsx", "csv"] as const) {
          await page.getByTestId("records-export").click();
          await page.getByTestId("records-export-mode-dgii").getByRole("radio").check();
          if (format === "csv") await page.getByText("CSV", { exact: true }).click();
          await expect(download).toBeEnabled();
          const downloaded = page.waitForResponse((response) => new URL(response.url()).pathname.endsWith("/reports/export"));
          await download.click();
          const response = await downloaded;
          expect(response.ok()).toBe(true);
          const body = await response.body();
          const generated = await readFile(join(process.env.DGII_607_EVIDENCE_DIR, `download-source.${format}`));
          if (format === "csv") {
            const utf8 = (bytes: Buffer) => bytes.toString("utf8").replace(/^﻿/, "");
            expect(utf8(body)).toEqual(utf8(generated));
          } else expect(body).toEqual(generated);
          await writeFile(join(process.env.DGII_607_EVIDENCE_DIR, `downloaded.${format}`), body);
        }
      }
    });
  }
}
