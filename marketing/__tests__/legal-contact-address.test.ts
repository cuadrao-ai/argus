import { readFileSync } from "node:fs";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { expect, test } from "bun:test";
import { LegalPage, type LegalPageName } from "../components/legal-page";
import { businessContactEmail } from "../components/site-copy";
import { LOCALES, type BusinessLocale } from "../lib/site-routes";

const PAGES = ["privacy", "terms", "deletion", "appPrivacy", "appTerms"] as const satisfies readonly LegalPageName[];

const LINK_COUNTS: Record<LegalPageName, number> = {
  privacy: 6,
  terms: 2,
  deletion: 2,
  appPrivacy: 5,
  appTerms: 2,
};

const RENDERED_LINK = '<a href="mailto:hola@cuadrao.ai">hola@cuadrao.ai</a>';

function article(page: LegalPageName, locale: BusinessLocale): string {
  const html = renderToStaticMarkup(createElement(LegalPage, { page, locale }));
  const start = html.indexOf("<article");
  const end = html.indexOf("</article>") + "</article>".length;
  return html.slice(start, end);
}

test("legal pages render the site contact address as the same mailto link", () => {
  const owned = `<a href="mailto:${businessContactEmail}">${businessContactEmail}</a>`;
  for (const page of PAGES) {
    for (const locale of LOCALES) {
      const html = article(page, locale);
      const links = html.match(/<a href="mailto:[^"]*">[^<]*<\/a>/g) ?? [];
      expect(links).toEqual(Array(LINK_COUNTS[page]).fill(RENDERED_LINK));
      expect(links).toEqual(Array(LINK_COUNTS[page]).fill(owned));
    }
  }
  expect(article("privacy", "es")).toContain(
    `Este sitio es de <strong>Cuadrao LLC</strong> · 1209 Mountain Road Pl NE Ste N, Albuquerque, NM 87110, EE. UU. · ${RENDERED_LINK}`,
  );
  expect(article("privacy", "en")).toContain(
    `This site is run by <strong>Cuadrao LLC</strong> · 1209 Mountain Road Pl NE Ste N, Albuquerque, NM 87110, USA · ${RENDERED_LINK}`,
  );
  expect(article("privacy", "es")).toContain(
    `Escríbenos a ${RENDERED_LINK} con el asunto &quot;Eliminar mis datos&quot;. Lo hacemos en un máximo de 10 días hábiles. Más detalles en <a href="/eliminar-datos">/eliminar-datos</a>.`,
  );
});

test("the legal page reads that address from site copy", () => {
  const source = readFileSync(new URL("../components/legal-page.tsx", import.meta.url), "utf8");
  expect(source).toContain("businessContactEmail");
  expect(source).not.toContain("hola@cuadrao.ai");
});
