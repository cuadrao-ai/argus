import type { Page } from "@playwright/test";
import { FREEZE_CSS, installBreakpointFixture, type Language } from "./breakpoint-fixture";

export type Cell = { width: number; language: Language; theme?: "dark" | "light"; motion?: "on" };
export const AUDIT_CELLS: Cell[] = [
  ...[390, 720, 900, 1024, 1280].map((width): Cell => ({ width, language: "en", theme: "dark" })),
  { width: 390, language: "es-419", theme: "light" },
];
export function auditTag(cell: Cell) { return `${cell.language}-${cell.theme ?? "dark"}-${cell.width}`; }

export async function openFixture(page: Page, cell: Cell, url: string) {
  await page.setViewportSize({ width: cell.width, height: 900 });
  await page.emulateMedia({ colorScheme: cell.theme ?? "dark", reducedMotion: cell.motion === "on" ? "no-preference" : "reduce" });
  // Deny all external requests; the fixture installed afterwards owns API reads.
  await page.route("**/*", (route) => {
    const url = new URL(route.request().url());
    return ["127.0.0.1", "localhost"].includes(url.hostname)
      ? route.continue()
      : route.abort("blockedbyclient");
  });
  await installBreakpointFixture(page, { ...cell, emptyChat: true });
  // A menu walk must never submit a turn, a simulation, or a mutation.
  await page.route("**/api/v1/**", (route) => {
    const method = route.request().method();
    if (method !== "GET" && !route.request().url().endsWith("/read")) {
      throw new Error(`Unexpected API write in menu audit: ${method} ${route.request().url()}`);
    }
    return route.fallback();
  });
  await page.goto(url, { waitUntil: "networkidle" });
  if (cell.motion !== "on") await page.addStyleTag({ content: FREEZE_CSS });
}
