import sharp from "sharp";
import { expect, test, type Page, type Route } from "@playwright/test";
import type { ReceiptSummary } from "../lib/business-api";
import { bandejaRows, installReceiptBusiness, reviewAction } from "./support/business-receipt-fixture";

/** Each route answers after its production-shaped wait (#2676), so the order of requests decides what the person waits for. */
const LATENCY = { detail: 600, dossier: 300, preview: 300, approve: 800, list: 600, check: 600, read: 300 } as const;
type Kind = keyof typeof LATENCY | "other";

/** What each action may cost once the dossier works from data it already holds. */
const CEILING = {
  openFields: 450,
  openImage: 500,
  nextFields: 100,
  nextImage: 100,
  listOpen: 100,
  acceptNext: 100,
};

const LISTOS = ["Imprenta Caribe", "Gasolinera Ruta 3", "Suplidora Duarte", "Repuestos El Cibao", "Limpieza Total"];
const IMPRENTA_DRAFT = "80000000-0000-4000-8000-000000000003";

/** A list read that names the version it holds is the workspace's change check, which runs on its own clock. */
function kindOf(method: string, parts: string[], headers: Record<string, string>): Kind {
  if (parts[0] === "receipts" && parts.length === 1) return headers["if-none-match"] ? "check" : "list";
  if (parts[0] === "receipts" && parts.length === 2) return "detail";
  if (parts[0] === "receipts" && parts[2] === "preview") return "preview";
  if (parts[0] === "receipts" && parts[2] === "read" && method === "POST") return "read";
  if (parts[0] === "drafts" && parts[2] === "dossier") return "dossier";
  if (parts[0] === "drafts" && parts[2] === "approve") return "approve";
  return "other";
}

type Seen = { at: number; kind: Kind; path: string };

/** The fixture Business with every route slowed to its wait, approvals the spec decides, and every request kept in order. */
async function slowBusiness(page: Page, { refuse }: { refuse?: string } = {}) {
  const requests: Seen[] = [];
  const accepted = new Set<string>();
  /** Every Bandeja label the server sent for each receipt. */
  const sentLabels = new Map<string, Set<string>>();
  let listVersion = 1;
  const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));
  const asAccepted = (row: ReceiptSummary): ReceiptSummary => accepted.has(row.id) ? { ...row, status: "confirmed", bandeja: { por_revisar: false, con_problema: false, leyendo: false }, bandeja_group: { group: null, reason: null, label: "accepted", draft_id: null, version: null } } : row;
  /** Each preview is drawn before the clock starts, so a preview costs its wait and nothing else. */
  const previews = new Map<string, Promise<{ body: Buffer; contentType: string }>>();
  const draw = async (source: Awaited<ReturnType<typeof installReceiptBusiness>>, id: string) => {
    const blob = await source.receiptSource(id);
    const body = Buffer.from(await blob.arrayBuffer());
    return blob.type === "image/svg+xml" ? { body: await sharp(body).png().toBuffer(), contentType: "image/png" } : { body, contentType: blob.type };
  };
  const source = await installReceiptBusiness(page, (parts, route: Route, source) => {
    const request = route.request();
    const kind = kindOf(request.method(), parts, request.headers());
    if (kind === "other") return undefined;
    requests.push({ at: Date.now(), kind, path: `${request.method()} ${parts.join("/")}` });
    return (async () => {
      await wait(LATENCY[kind]);
      if (kind === "list" || kind === "check") {
        const view = new URL(request.url()).searchParams.get("view") === "all" ? "all" : "inbox";
        const version = `"v${listVersion}"`;
        if (request.headers()["if-none-match"] === version) { await route.fulfill({ status: 304 }); return null; }
        const answer = await source.receiptPage!(view);
        const items = answer.items.map(asAccepted).filter((row) => view === "all" || !accepted.has(row.id));
        for (const row of items) {
          const labels = sentLabels.get(row.id) ?? new Set<string>();
          if (row.bandeja_group?.label) labels.add(row.bandeja_group.label);
          sentLabels.set(row.id, labels);
        }
        await route.fulfill({ json: { ...answer, items }, headers: { ETag: version } });
        return null;
      }
      if (kind === "detail") return source.receipt(parts[1]);
      if (kind === "dossier") return source.dossier(parts[1]);
      if (kind === "preview") {
        await route.fulfill(await previews.get(parts[1])!);
        return null;
      }
      if (kind === "read") return { state: "ready", unread: false, completion_cursor: JSON.parse(request.postData() ?? "{}").completion_cursor ?? null };
      if (kind === "approve") {
        const dossier = await source.dossier(parts[1]);
        if (dossier.title === refuse) {
          await route.fulfill({ status: 409, json: { code: "unresolved_facts" } });
          return null;
        }
        const { version, action } = JSON.parse(request.postData() ?? "{}");
        const answer = await source.approveDraft(parts[1], version, "spec", action, {});
        const rows = (await source.receiptPage!("all")).items;
        const row = rows.find((item) => item.bandeja_group?.draft_id === parts[1]);
        if (row) accepted.add(row.id);
        listVersion += 1;
        return { ...answer, inbox_counts: (await source.receiptPage!("inbox")).activity };
      }
      throw new Error(`unhandled ${kind}`);
    })();
  });
  for (const row of (await source.receiptPage!("all")).items) previews.set(row.id, draw(source, row.id));
  await Promise.all(previews.values());
  return { requests, sentLabels };
}

/**
 * Arms timers in the page: from the next `event` (the click or key itself) to the first frame whose DOM passes each
 * check. The frame's own clock is the one the browser paints by.
 */
async function arm(page: Page, event: "pointerdown" | "keydown", checks: Record<string, string>) {
  await page.evaluate(({ event, checks }) => {
    const holder = window as unknown as { __speed?: Promise<Record<string, number>> };
    holder.__speed = new Promise((resolve) => {
      document.addEventListener(event, (start) => {
        const pending = Object.entries(checks).map(([name, source]) => [name, new Function(`return (${source})();`) as () => boolean] as const);
        const times: Record<string, number> = {};
        const frame = (now: number) => {
          for (const [name, check] of pending) if (times[name] === undefined && check()) times[name] = Math.max(0, now - start.timeStamp);
          if (Object.keys(times).length === pending.length) resolve(times);
          else requestAnimationFrame(frame);
        };
        requestAnimationFrame(frame);
      }, { capture: true, once: true });
    });
  }, { event, checks });
}
const measured = (page: Page) => page.evaluate(() => (window as unknown as { __speed: Promise<Record<string, number>> }).__speed);

/** The dossier shows this record's own fields, not a loading frame. */
const fieldsOf = (title: string) => `() => document.getElementById("receipt-review-title")?.textContent === ${JSON.stringify(title)} && !!document.querySelector('[data-testid="receipt-review-fields"] [data-fact="counterparty"]')`;
/** The dossier's original is decoded and drawn. */
const imageOf = (title: string) => `() => document.getElementById("receipt-review-title")?.textContent === ${JSON.stringify(title)} && [...document.querySelectorAll('[data-testid="receipt-image-zoom"] img')].some((image) => image.complete && image.naturalWidth > 0)`;
const jumpRows = `() => document.querySelectorAll('[data-testid="dossier-jump-card"] [role="option"]').length > 0`;

/** The requests a person's action set off: every Business request from its start until the page has been quiet for two seconds. */
async function requestsAfter(page: Page, requests: Seen[], from: number) {
  let count = -1;
  while (count !== requests.length) {
    count = requests.length;
    await page.waitForTimeout(2000);
  }
  return requests.filter((request) => request.at >= from);
}

/** The requests of one kind, and of one record when `about` names its draft or receipt. */
const madeOf = (made: Seen[], kind: Kind, about = "") => made.filter((request) => request.kind === kind && request.path.includes(about));

function report(name: string, ms: number, made: Seen[]) {
  const kinds = [...new Set(made.map((request) => request.kind))].map((kind) => `${kind} ${madeOf(made, kind).length}`).join(", ");
  const line = `${name}: ${Math.round(ms)} ms; ${made.length} requests (${kinds})`;
  test.info().annotations.push({ type: "speed", description: line });
  console.log(`[dossier-speed] ${line}`);
}

async function openListos(page: Page) {
  await page.setViewportSize({ width: 1600, height: 1000 });
  await page.goto("/biz?view=inbox&tab=listos");
  await expect(bandejaRows(page)).toBeVisible();
  await page.getByRole("tab", { name: /^Listos/ }).click();
  await expect(bandejaRows(page).getByTestId("reception-row").first()).toContainText(LISTOS[0]);
}

test.describe("the dossier opens, moves and accepts without waiting (#2676)", () => {
  test.describe.configure({ mode: "default" });

  test("opening a row paints its fields and its image after one round of parallel reads", async ({ page }) => {
    const { requests } = await slowBusiness(page);
    await openListos(page);
    await requestsAfter(page, requests, Date.now());
    await arm(page, "pointerdown", { fields: fieldsOf(LISTOS[0]), image: imageOf(LISTOS[0]) });
    const from = Date.now();
    await reviewAction(page, new RegExp(LISTOS[0])).click();
    const { fields, image } = await measured(page);
    const made = await requestsAfter(page, requests, from);
    report("click row to fields painted", fields, made);
    report("click row to image painted", image, made);
    expect.soft(madeOf(made, "detail"), "a prepared row opens without the record detail read").toHaveLength(0);
    const [dossier, preview] = [madeOf(made, "dossier", IMPRENTA_DRAFT), madeOf(made, "preview", "rcpt-listo-imprenta")];
    expect.soft(dossier, "one dossier read for the record").toHaveLength(1);
    expect.soft(preview, "one preview read for the record").toHaveLength(1);
    expect.soft(Math.abs((dossier[0]?.at ?? 0) - (preview[0]?.at ?? Infinity)), "its dossier and its preview are asked together").toBeLessThan(50);
    expect.soft(fields, "click row to fields painted").toBeLessThan(CEILING.openFields);
    expect.soft(image, "click row to image painted").toBeLessThan(CEILING.openImage);
  });

  test("the next arrow paints the next record from what the dossier already holds", async ({ page }) => {
    const { requests } = await slowBusiness(page);
    await openListos(page);
    await reviewAction(page, new RegExp(LISTOS[0])).click();
    await expect(page.getByTestId("receipt-review-fields").locator('[data-fact="counterparty"]')).toBeVisible();
    await requestsAfter(page, requests, Date.now());
    await arm(page, "pointerdown", { fields: fieldsOf(LISTOS[1]), image: imageOf(LISTOS[1]) });
    const from = Date.now();
    await page.getByTestId("receipt-place").locator('button[aria-keyshortcuts*="ArrowDown"]').click();
    const { fields, image } = await measured(page);
    const made = await requestsAfter(page, requests, from);
    report("next arrow to fields painted", fields, made);
    report("next arrow to image painted", image, made);
    expect.soft(madeOf(made, "detail"), "the move reads no record detail").toHaveLength(0);
    expect.soft(madeOf(made, "preview", "rcpt-listo-gasolinera"), "the next record's preview is not downloaded again").toHaveLength(0);
    expect.soft(fields, "next arrow to fields painted").toBeLessThan(CEILING.nextFields);
    expect.soft(image, "next arrow to image painted").toBeLessThan(CEILING.nextImage);
  });

  test("the list button opens its rows from the list on screen", async ({ page }) => {
    const { requests } = await slowBusiness(page);
    await openListos(page);
    await reviewAction(page, new RegExp(LISTOS[0])).click();
    await expect(page.getByTestId("receipt-review-fields").locator('[data-fact="counterparty"]')).toBeVisible();
    await requestsAfter(page, requests, Date.now());
    await arm(page, "pointerdown", { rows: jumpRows });
    const from = Date.now();
    await page.getByTestId("dossier-jump").click();
    const { rows } = await measured(page);
    const made = await requestsAfter(page, requests, from);
    report("list button open", rows, made);
    await expect(page.getByTestId("dossier-jump-card").getByRole("option")).toHaveCount(LISTOS.length);
    expect.soft(madeOf(made, "list"), "the card asks the server for no list").toHaveLength(0);
    expect.soft(rows, "list button open").toBeLessThan(CEILING.listOpen);
  });

  test("Aceptar y siguiente shows the next record at once; the row shows only what the server says", async ({ page }) => {
    const { requests, sentLabels } = await slowBusiness(page);
    await openListos(page);
    await page.getByRole("tab", { name: /^Todos/ }).click();
    const titles = await bandejaRows(page).getByTestId("reception-row").evaluateAll((rows) => rows.map((row) => row.querySelector("button")?.textContent ?? ""));
    const accepted = LISTOS[0];
    const next = titles[titles.indexOf(accepted) + 1];
    expect(LISTOS, "the next row of Todos is a prepared record").toContain(next);
    await reviewAction(page, new RegExp(accepted)).click();
    await expect(page.getByTestId("receipt-review-fields").locator('[data-fact="counterparty"]')).toBeVisible();
    await requestsAfter(page, requests, Date.now());
    await page.evaluate((title) => {
      const shown: string[] = [];
      (window as unknown as { __chips: string[] }).__chips = shown;
      const look = () => {
        const row = [...document.querySelectorAll('[data-testid="reception-row"]')].find((item) => item.querySelector("button")?.textContent === title);
        const label = row?.querySelector('[data-testid="status-pill"]')?.getAttribute("data-label") ?? (row ? "none" : "gone");
        if (shown[shown.length - 1] !== label) shown.push(label);
      };
      look();
      new MutationObserver(look).observe(document.body, { subtree: true, childList: true, characterData: true, attributes: true });
    }, accepted);
    await arm(page, "pointerdown", { fields: fieldsOf(next) });
    const from = Date.now();
    await page.getByRole("button", { name: /^Aceptar y siguiente/ }).click();
    const { fields } = await measured(page);
    const made = await requestsAfter(page, requests, from);
    report("Aceptar y siguiente to next record painted", fields, made);
    await expect(bandejaRows(page).getByTestId("reception-row").filter({ hasText: accepted }).getByTestId("status-pill")).toHaveAttribute("data-label", "accepted");
    const chips = await page.evaluate(() => (window as unknown as { __chips: string[] }).__chips);
    const sent = sentLabels.get("rcpt-listo-imprenta") ?? new Set<string>();
    expect(chips[0], "the row shows its server label before the click").toBe("ready");
    expect(chips.at(-1), "the row ends on the label the server sent once it recorded").toBe("accepted");
    expect(chips.filter((label) => !sent.has(label)), "the row never shows a label the server did not send").toEqual([]);
    expect.soft(madeOf(made, "list").filter((request) => request.at < from + LATENCY.approve), "nothing reads the whole list to pick the next record").toHaveLength(0);
    expect.soft(madeOf(made, "detail"), "the next record opens without its record detail read").toHaveLength(0);
    expect.soft(fields, "Aceptar y siguiente to next record painted").toBeLessThan(CEILING.acceptNext);
  });

  test("a refused acceptance names the record, keeps its row's label and leads back to it", async ({ page }) => {
    const refused = LISTOS[0];
    await slowBusiness(page, { refuse: refused });
    await openListos(page);
    await reviewAction(page, new RegExp(refused)).click();
    await expect(page.getByTestId("receipt-review-fields").locator('[data-fact="counterparty"]')).toBeVisible();
    await page.getByRole("button", { name: /^Aceptar y siguiente/ }).click();
    await expect(page.locator("#receipt-review-title")).toHaveText(LISTOS[1], { timeout: LATENCY.approve / 2 });
    const notice = page.getByTestId("accept-failed");
    await expect(notice).toContainText(refused);
    await expect(notice).toContainText("La aceptación no terminó. Consulta el registro actual antes de realizar otra acción.");
    await expect(bandejaRows(page).getByTestId("reception-row").filter({ hasText: refused }).getByTestId("status-pill")).toHaveAttribute("data-label", "ready");
    await notice.getByRole("button", { name: "Abrir registro", exact: true }).click();
    await expect(page.locator("#receipt-review-title")).toHaveText(refused);
    await expect(page.getByTestId("accept-failed")).toHaveCount(0);
  });
});
