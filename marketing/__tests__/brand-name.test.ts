import { expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import brand from "@cuadrao/shared/brand.json";
import { generateMetadata } from "../app/[locale]/[[...slug]]/page";
import { SITE_ROUTES, slugSegments } from "../lib/site-routes";

const page = readFileSync(join(import.meta.dir, "../app/[locale]/[[...slug]]/page.tsx"), "utf-8");

test("every page names the site from the shared brand file", async () => {
  for (const route of SITE_ROUTES) {
    const metadata = await generateMetadata({
      params: Promise.resolve({ locale: route.locale, slug: slugSegments(route.locale, route.page) }),
    });
    expect(metadata.applicationName).toBe(brand.name);
    expect(metadata.openGraph).toMatchObject({ siteName: brand.name });
  }
});

test("the site page assigns no second copy of the brand name", () => {
  const literals = [...page.matchAll(/(["'`])(.*?)\1/g)].map((match) => match[2]);
  expect(literals).not.toContain(brand.name);
});
