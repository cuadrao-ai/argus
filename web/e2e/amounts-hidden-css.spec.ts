import { readFile } from "node:fs/promises";
import { resolve } from "node:path";
import { expect, test } from "@playwright/test";
import tailwindcss from "@tailwindcss/postcss";
import { transform } from "lightningcss";
import postcss from "postcss";
import english from "../public/locales/en/common.json" with { type: "json" };
import spanish from "../public/locales/es-419/common.json" with { type: "json" };

let css: string;
let markup: string;
let names: Record<string, { name: string }>;
let inter: string;

test.beforeAll(async () => {
  const globalsPath = resolve("app/globals.css");
  const overviewPath = resolve("components/business-app/transacciones/records-overview-preview.module.css");
  const globals = await postcss([tailwindcss()]).process(await readFile(globalsPath, "utf8"), { from: globalsPath });
  const overview = transform({ filename: overviewPath, code: await readFile(overviewPath), cssModules: true });
  if (!overview.exports) throw new Error("Overview CSS module did not export its classes");
  names = overview.exports;
  inter = (await readFile(resolve("app/fonts/InterVariable.woff2"))).toString("base64");
  css = `${globals.css}\n${overview.code.toString()}`;
  const amount = `<div class="${names.family.name}"><div class="${names.moneyValue.name}"><span class="cuadrao-amount ${names.amount.name}"><span aria-hidden="true">1,234<sup>.56</sup></span><span class="sr-only">DOP 1,234.56</span></span></div></div>`;
  markup = `<main class="business-foundation"><div class="${names.cards.name}">${["total", "itbis", "quantity", "goods", "services", "fiscal"].map((metric) => `<div class="${names.card.name} ${names[metric].name}" data-overview-card="${metric}">${metric === "quantity" || metric === "fiscal" ? `<span class="${names.count.name}">12</span>` : amount}</div>`).join("")}</div></main>`;
});

for (const theme of ["light", "dark"]) {
  for (const reducedMotion of ["reduce", "no-preference"] as const) {
    test(`amounts hide immediately in ${theme} with motion ${reducedMotion}`, async ({ page }) => {
      await page.emulateMedia({ reducedMotion });
      await page.setContent(`<html class="${theme}"><head><style>${css}</style></head><body>${markup}</body></html>`);
      const result = await page.evaluate(() => {
        const amounts = [...document.querySelectorAll<HTMLElement>(".cuadrao-amount, .cuadrao-amount *")];
        const visible = amounts.map((node) => getComputedStyle(node).color);
        document.documentElement.dataset.amountsHidden = "true";
        const hidden = amounts.map((node) => {
          const style = getComputedStyle(node);
          return { color: style.color, shadow: style.textShadow, selection: style.userSelect, transitions: node.getAnimations().filter((animation) => animation instanceof CSSTransition).length };
        });
        delete document.documentElement.dataset.amountsHidden;
        return { visible, hidden, restored: amounts.map((node) => getComputedStyle(node).color) };
      });
      expect(result.hidden).toHaveLength(16);
      for (const amount of result.hidden) {
        expect(amount.color).toBe("rgba(0, 0, 0, 0)");
        expect(amount.shadow).not.toBe("none");
        expect(amount.selection).toBe("none");
        expect(amount.transitions).toBe(0);
      }
      expect(result.visible.every((color) => color !== "rgba(0, 0, 0, 0)")).toBe(true);
      expect(result.restored).toEqual(result.visible);
    });
  }
}

/** Each tab's six card titles, in the words the screen shows. */
function cardTitles({ business }: typeof spanish, tab: "purchases" | "sales") {
  const { overview, workflow } = business.transactions.layout;
  return [business.terms[`net_card_${tab}`], overview.itbis.title, overview.quantity.title, overview.goods.title, overview.services.title, workflow.not_ready];
}

for (const width of [360, 375, 390, 430, 719, 720, 768]) {
  const phone = width < 720;
  test(`Registros card titles break only between words, with the icon ${phone ? "above" : "beside"} them, at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    const cards = [spanish, english].flatMap((words) => (["purchases", "sales"] as const).map((tab) => `<div class="${names.cards.name}">${cardTitles(words, tab).map((title) => `<div class="${names.card.name}"><span class="${names.heading.name}"><svg></svg><span data-title>${title}</span></span></div>`).join("")}</div>`));
    const font = `@font-face{font-family:Inter;src:url(data:font/woff2;base64,${inter});font-weight:100 900}`;
    await page.setContent(`<html><head><style>${css}${font}</style></head><body style="--font-inter:Inter;padding:0 ${phone ? "16px" : "32px 0 96px"}" class="font-sans">${cards.join("")}</body></html>`);
    await page.evaluate(() => document.fonts.ready);
    const titles = await page.locator("[data-title]").evaluateAll((nodes) => nodes.map((node) => {
      const text = node.textContent!;
      const split = [...text.matchAll(/\S+/g)].filter((word) => {
        const range = document.createRange();
        range.setStart(node.firstChild!, word.index);
        range.setEnd(node.firstChild!, word.index + word[0].length);
        return range.getClientRects().length > 1;
      }).map((word) => word[0]);
      const box = node.closest("div")!;
      const icon = box.querySelector("svg")!.getBoundingClientRect();
      const title = node.getBoundingClientRect();
      const place = icon.bottom <= title.top && icon.left === title.left ? "above" : icon.left >= title.right && icon.top === title.top ? "beside" : "elsewhere";
      const inside = title.right <= box.getBoundingClientRect().right - Number.parseFloat(getComputedStyle(box).paddingRight) + 0.5;
      return { text, split, place, size: getComputedStyle(node).fontSize, fits: inside && node.scrollWidth <= node.clientWidth };
    }));
    expect(await page.evaluate(() => document.fonts.check("600 11px Inter"))).toBe(true);
    expect(titles).toHaveLength(24);
    expect(titles.filter(({ split, fits }) => split.length > 0 || !fits)).toEqual([]);
    expect([...new Set(titles.map(({ place, size }) => `${place} ${size}`))]).toEqual([phone ? "above 11px" : "beside 13px"]);
  });
}
