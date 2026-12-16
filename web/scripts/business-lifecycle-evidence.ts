import { createHash } from "node:crypto";
import { execFileSync } from "node:child_process";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { chromium, expect } from "@playwright/test";
import { createFixtureBusinessDataSource } from "../components/business-app/fixture-data";
import { FREEZE_CSS, fulfillAcceptedBusinessConsent, installBreakpointFixture } from "../e2e/support/breakpoint-fixture";
import { monthCloseWire } from "../e2e/support/month-close-wire";
import { fulfillSyntheticBusinessFallback } from "../e2e/support/synthetic-business-fallback";

const baseURL = process.env.EVIDENCE_BASE_URL ?? "http://127.0.0.1:3198";
if (!["127.0.0.1", "localhost"].includes(new URL(baseURL).hostname)) throw new Error("Evidence requires a local server");
const head = execFileSync("git", ["rev-parse", "HEAD"], { encoding: "utf8" }).trim();
const tree = execFileSync("git", ["rev-parse", "HEAD^{tree}"], { encoding: "utf8" }).trim();
if (execFileSync("git", ["status", "--porcelain", "--untracked-files=no"], { encoding: "utf8" }).trim()) throw new Error("Exact-head evidence requires a clean tracked tree");
const output = resolve(process.env.EVIDENCE_OUTPUT ?? "../temp/1222-sofia/lifecycle-evidence");
mkdirSync(output, { recursive: true });
const allCases = ["owner-propiedad", "close-download", "close-downloaded", "close-confirm", "close-uncertain", "transfer-picker", "accept-confirm", "accept-uncertain", "closed-owner", "closed-reopening", "closed-refused", "closed-uncertain", "closed-expired", "closed-member", "closed-consent-outdated", "switcher", "switcher-closed", "deletion-owned", "deletion-closed"];
const cases = process.env.EVIDENCE_CASE ? allCases.filter(state => state === process.env.EVIDENCE_CASE) : allCases;
if (!cases.length) throw new Error("Unknown evidence case");
const owner = { space_id: "39d12d09-bebe-4992-b6dc-cb1a84d52438", grant_id: "af2d018e-6e6c-4fc7-9602-9b0b31ff9bc0", name: "Colmado Rosa", role: "owner", business_role: "owner", permissions: ["read", "prepare", "approve", "manage", "assign_owner", "download", "export"], capabilities: ["read", "prepare", "approve"], access_seen: true };
const client = { ...owner, space_id: "49767c9c-9f8a-4af7-82e3-bcc065e09a19", grant_id: "b3acd38c-2e99-49aa-888f-4ee3a6268066", name: "Taller Sol", role: "accountant", business_role: "editor", permissions: ["read", "prepare", "download", "export"], capabilities: ["read", "prepare"] };
const DAY = 86_400_000;
const closed = { space_id: "5e2f3a10-7c4b-4d8e-9f61-2a7b8c9d0e1f", grant_id: "6c3d4b21-8d5c-4e9f-a072-3b8c9d0e1f2a", name: "Ferretería Luz", role: "owner", closed_at: new Date(Date.now() - 8 * DAY).toISOString(), reopen_until: new Date(Date.now() + 22 * DAY).toISOString() };
const closedHere = (state: string) => state === "closed-member" ? { ...closed, role: "accountant" } : state === "closed-expired" ? { ...closed, reopen_until: new Date(Date.now() - DAY).toISOString() } : closed;
/** The server's name for each window's package, as `Content-Disposition` sends it. */
const PACKAGE_NAMES: Record<string, string> = { "2025-01-01": "Colmado Rosa - 132764196 - 2025-01 a 2025-12 - 2026-10-21 0915.zip", "2026-01-01": "Colmado Rosa - 132764196 - 2026-01-01 a 2026-10-21 - 2026-10-21 0915.zip" };
const owned = { ...owner, has_other_owner: false, member_count: 3, reopen_until: closed.reopen_until, export_windows: [{ start: "2025-01-01", end: "2025-12-31", record_count: 1204 }, { start: "2026-01-01", end: "2026-10-21", record_count: 310 }], members: [
  { grant_id: "4100626b-f480-4249-97bd-04bdc03f1a15", name: "Rosa Pérez", shown_as: "name", eligible: true, reason: null },
  { grant_id: "3200626b-f480-4249-97bd-04bdc03f1a15", name: "Ana López", shown_as: "name", eligible: false, reason: "not_admin" },
  { grant_id: "2100626b-f480-4249-97bd-04bdc03f1a15", name: "Luis Díaz", shown_as: "name", eligible: false, reason: "not_admin" },
] };
const transfer = { id: "14ed5edb-9a72-428e-9a4a-52f5ab77c342", space_id: owner.space_id, grant_id: client.grant_id, business_name: owner.name, owner_name: "María Rosa", owner_shown_as: "name", target_name: "Rosa Pérez", target_shown_as: "name", role: "target", status: "pending", expires_at: "2026-10-24T17:45:00Z" };
const evidence: { file: string; sha256: string; state: string; width: number; theme: string; posts: number; retryKeys?: string[] }[] = [];
const browser = await chromium.launch({ headless: true });
try {
  for (const state of cases) for (const width of [1440, 390]) for (const theme of ["light", "dark"] as const) {
    const page = await browser.newPage({ viewport: { width, height: width === 390 ? 844 : 1000 }, reducedMotion: "reduce", colorScheme: theme });
    const unexpected: string[] = [];
    const calls: { path: string; method: string; key: string | null }[] = [];
    await page.route("**/*", route => {
      const url = new URL(route.request().url());
      if (url.origin === new URL(baseURL).origin) return route.continue();
      unexpected.push(url.origin); return route.abort();
    });
    await installBreakpointFixture(page, { language: "es-419", theme, emptyChat: true, whatsappSettings: true });
    const source = createFixtureBusinessDataSource();
    await page.route("**/api/v1/business/**", async route => {
      const url = new URL(route.request().url());
      const path = url.pathname.split("/business/")[1];
      const method = route.request().method();
      calls.push({ path, method, key: route.request().headers()["idempotency-key"] ?? null });
      if (path.endsWith("/reopen")) {
        if (state === "closed-reopening") return;
        if (state === "closed-refused") return route.fulfill({ status: 409, json: { code: "business_rnc_registered", request_id: "4ea79978-ce17-4853-b232-b2a72f4c9ce7" } });
        return route.fulfill({ status: 503, json: { code: "internal_error", request_id: "4ea79978-ce17-4853-b232-b2a72f4c9ce7" } });
      }
      if (path.includes("/accept") || path.endsWith("/close")) return route.fulfill({ status: 503, json: { code: "internal_error", request_id: "4ea79978-ce17-4853-b232-b2a72f4c9ce7" } });
      if (path === "exports") { const name = PACKAGE_NAMES[url.searchParams.get("start") ?? ""]; return route.fulfill({ contentType: "application/zip", headers: { "Content-Disposition": `attachment; filename="${name}"; filename*=UTF-8''${encodeURIComponent(name)}` }, body: "synthetic zip" }); }
      if (path === "ownership-transfers") return route.fulfill({ json: { transfers: state.startsWith("accept-") ? [transfer] : [] } });
      if (path === "owned-spaces") return route.fulfill({ json: { spaces: [owned] } });
      if (path === "spaces") return route.fulfill({ json: { spaces: state.startsWith("closed-") || state === "switcher-closed" ? [] : state === "deletion-closed" ? [client] : [owner, client], closed_spaces: state.startsWith("closed-") ? [closedHere(state)] : state.startsWith("switcher") || state === "deletion-closed" ? [closed] : [], notifications_available: true } });
      if (path === "consent" && state === "closed-consent-outdated") return route.fulfill({ json: { version: url.searchParams.get("version"), accepted_at: null } });
      if (path === "consent") return fulfillAcceptedBusinessConsent(route);
      if (path === "space") return route.fulfill({ json: { id: owner.space_id, name: owner.name } });
      if (path === "workspace") return route.fulfill({ json: await source.workspace() });
      if (path === "fiscal-profile") return route.fulfill({ json: { ...await source.fiscalProfile(), name: owner.name } });
      if (path === "email") return route.fulfill({ json: { enabled: true, receiving_address: "recibos@example.invalid" } });
      if (path === "captures" || path === "email/deliveries" || path === "email/senders") return route.fulfill({ json: { items: [] } });
      if (path === "receipts") return route.fulfill({ json: { items: [], activity: { reading_count: 0, unread_count: 0, presentation: "none", pending_review_count: 0, ready_to_review_count: 0, confirmed_count: 0, dismissed_count: 0 } } });
      if (path === "month-close") return route.fulfill({ json: monthCloseWire("2026-10") });
      if (path === "open-items") { const none = { count: 0, totals: [], overdue: { count: 0, totals: [] }, items: [] }; return route.fulfill({ json: { today: "2026-10-21", cuentas_por_cobrar: none, cuentas_por_pagar: none } }); }
      if (path === "invitations") return route.fulfill({ json: [] });
      if (path === "notifications") return route.fulfill({ json: { items: [] } });
      const profileSpace = path.match(/^spaces\/([^/]+)\/profile$/)?.[1];
      if (profileSpace) return route.fulfill({ json: { space_id: profileSpace, name: [owner, client, closed].find(space => space.space_id === profileSpace)?.name ?? owner.name, country: "DO", currency: "DOP", revision: 0, details: {}, appearance: { kind: "default" }, image: null } });
      return fulfillSyntheticBusinessFallback(route);
    });
    // The delete alert renders the server's deletion rule, read before it opens.
    await page.route("**/api/v1/account/deletion", route => route.fulfill({ json: state === "deletion-owned"
      ? { allowed: false, blockers: [{ kind: "business_owner", business_id: owner.space_id, business_name: owner.name }], notices: [] }
      : { allowed: true, blockers: [], notices: state === "deletion-closed" ? [{ kind: "closed_business", business_id: closed.space_id, business_name: closed.name, purge_at: closed.reopen_until }] : [] } }));
    const query = state.startsWith("close-") ? `?lifecycle=close&business=${owner.space_id}` : state === "transfer-picker" ? `?lifecycle=transfer&business=${owner.space_id}` : state.startsWith("accept-") ? `?transfer=${transfer.id}` : state === "owner-propiedad" ? "?view=business&tab=propiedad" : state === "closed-owner" ? `?lifecycle=manage&business=${closed.space_id}` : "";
    try {
      await page.goto(`${baseURL}/biz${query}`);
      await page.addStyleTag({ content: FREEZE_CSS });
      if (state === "owner-propiedad") { await expect(page.getByTestId("business-lifecycle-controls")).toBeVisible(); await expect(page.getByTestId("business-settings-tabs").getByRole("radio", { name: "Propiedad", exact: true })).toBeChecked(); }
      if (state.startsWith("close-")) {
        const dialog = page.getByRole("dialog");
        await expect(dialog.getByRole("button", { name: "Descargar copia", exact: true })).toBeVisible();
        await expect(dialog).toContainText("Ene – Dic 2025 · 1,204 registros");
        if (state === "close-downloaded") { await dialog.getByRole("button", { name: "Descargar: Ene – Dic 2025", exact: true }).click(); await expect(dialog.getByTestId("business-close-period").first()).toHaveAttribute("data-status", "downloaded"); }
        if (state === "close-confirm" || state === "close-uncertain") {
          await dialog.getByRole("button", { name: "Continuar sin descargar", exact: true }).click();
          await expect(dialog).toContainText("3 miembros pierden acceso al cerrar."); await expect(dialog).toContainText("Podrás reabrirlo hasta el");
          expect(calls.filter(call => call.method === "POST")).toHaveLength(0);
          if (state === "close-uncertain") { await dialog.getByRole("textbox").fill(owner.name); await dialog.getByRole("button", { name: "Cerrar negocio", exact: true }).click(); await expect(dialog.getByRole("alert")).toBeVisible(); }
        }
      }
      // Transfer is one dialog over the app: no drawer and no second confirm.
      if (state === "transfer-picker" || state.startsWith("accept-")) { await expect(page.getByRole("dialog")).toHaveCount(1); await expect(page.getByRole("alertdialog")).toHaveCount(0); await expect(page.getByTestId("side-drawer")).toHaveCount(0); }
      if (state === "transfer-picker") { await expect(page.getByTestId("business-settings")).toBeAttached(); await expect(page.getByRole("radio", { name: /Rosa Pérez/ })).toBeVisible(); await expect(page.getByRole("radio", { name: /Ana López/ })).toBeDisabled(); await expect(page.getByRole("dialog").locator("label", { hasText: "Rosa Pérez" })).toHaveText(/Rosa Pérez$/); await expect(page.getByRole("dialog").locator("label", { hasText: "Ana López" })).toContainText("Primero cambia su acceso a Administrador."); }
      if (state.startsWith("accept-")) {
        const dialog = page.getByRole("dialog");
        await expect(dialog.getByRole("heading", { name: `¿Aceptar ${owner.name}?`, exact: true })).toBeVisible();
        await expect(dialog).toContainText("La lectura automática de documentos se apaga");
        await expect(dialog.getByRole("button", { name: "Rechazar", exact: true })).toBeVisible();
        expect(calls.filter(call => call.method === "POST")).toHaveLength(0);
        // On a phone the sheet is as tall as the question, not the screen.
        if (width === 390) expect((await dialog.boundingBox())!.height).toBeLessThan(844 * 0.6);
        if (state === "accept-uncertain") { await dialog.getByRole("button", { name: "Aceptar traspaso", exact: true }).click(); await expect(dialog.getByRole("alert")).toContainText("No pudimos confirmar la aceptación."); await expect(dialog.getByRole("button", { name: "Actualizar", exact: true })).toBeVisible(); await expect(page.getByRole("button", { name: "Aceptar traspaso", exact: true })).toHaveCount(0); }
      }
      if (state.startsWith("closed-")) {
        const view = page.getByTestId("business-closed");
        const reopen = view.getByRole("button", { name: "Reabrir negocio", exact: true });
        await expect(view.getByTestId("business-closed-status")).toHaveText("Cerrado");
        await expect(page.getByTestId("business-sidebar-nav")).toHaveCount(0);
        await expect(page.getByTestId("stable-search")).toHaveCount(0);
        await expect(page.getByTestId("amounts-toggle")).toBeVisible();
        // The bell waits for consent, like every Business notice.
        if (state === "closed-consent-outdated") await expect(page.getByTestId("business-notifications-trigger")).toHaveCount(0);
        else await expect(page.getByTestId("business-notifications-trigger")).toBeVisible();
        if (state === "closed-owner") { await expect(reopen).toBeVisible(); await expect(view.getByTestId("business-closed-lead")).toContainText("Podrás reabrirlo hasta el"); expect(new URL(page.url()).search).toBe(""); }
        if (state === "closed-reopening") { await reopen.click(); await expect(view.getByRole("button", { name: "Cargando...", exact: true })).toBeDisabled(); }
        if (state === "closed-refused" || state === "closed-uncertain") {
          await reopen.click();
          await expect(view.getByRole("alert")).toContainText(state === "closed-refused" ? "Este RNC ya está registrado en Cuadrao." : "No pudimos confirmar si se reabrió.");
          await expect(view.getByRole("alert").getByTestId("error-reference")).toHaveCount(state === "closed-refused" ? 0 : 1);
        }
        if (state === "closed-expired") { await expect(view.getByTestId("business-closed-lead")).toHaveText("Venció el plazo. Este negocio ya no se puede reabrir."); await expect(reopen).toHaveCount(0); }
        if (state === "closed-consent-outdated") { await expect(reopen).toBeVisible(); await expect(page.getByTestId("business-consent-screen")).toHaveCount(0); expect(calls.filter(call => call.method === "POST")).toHaveLength(0); }
        if (state === "closed-member") { await expect(view.getByTestId("business-closed-lead")).toHaveText("Ferretería Luz está cerrado. Para pedir copias de los comprobantes, contacta al dueño del negocio."); await expect(reopen).toHaveCount(0); expect(calls.every(call => call.method === "GET")).toBe(true); }
      }
      if (state.startsWith("switcher")) {
        const shown = state === "switcher" ? owner.name : closed.name;
        await page.getByRole("button", { name: shown, exact: true }).first().click();
        const menu = width === 390 ? page.getByRole("dialog", { name: shown, exact: true }) : page.getByRole("menu", { name: shown, exact: true });
        await expect(menu.getByText("Cerrados", { exact: true })).toBeVisible();
        if (state === "switcher") await expect(menu.getByTestId("business-member-access")).toHaveText("Tu acceso · Dueño");
        else { await expect(page.getByTestId("business-closed")).toBeVisible(); await expect(menu.getByTestId("business-member-access")).toHaveCount(0); }
      }
      if (state.startsWith("deletion-")) {
        await page.getByTestId("header-profile-trigger").click();
        const settingsRow = page.getByTestId("profile-menu-settings");
        await expect(settingsRow).toContainText("Ajustes");
        await settingsRow.click();
        // Ajustes settles its sections when the profile read answers, and settling reopens it on the first one.
        await expect(page.getByTestId("settings-window").getByTestId("settings-nav-whatsapp")).toBeVisible();
        await page.getByTestId("settings-window").getByTestId("settings-nav-account").click();
        // A phone opens Cuenta as its own pane over the settings list.
        const cuenta = page.getByTestId(width === 390 ? "settings-pane-account" : "settings-window");
        const start = cuenta.getByRole("button", { name: "Eliminar cuenta", exact: true });
        if (state === "deletion-owned") { await expect(cuenta.getByTestId("account-deletion-pending")).toBeVisible(); await expect(cuenta).toContainText("Cada negocio necesita otro dueño o cerrarse."); await expect(cuenta.getByTestId("account-owned-business")).toContainText(owner.name); await expect(start).toHaveCount(0); }
        else { await start.click(); await expect(cuenta).toContainText("nadie podrá reabrirlo"); await expect(cuenta).toContainText("hora de RD"); await expect(start.last()).toBeEnabled(); await start.last().scrollIntoViewIfNeeded(); }
      }
      await page.evaluate(label => { const stamp = document.createElement("div"); stamp.textContent = label; stamp.style.cssText = "position:fixed;bottom:4px;right:4px;background:#fff;color:#111;border:1px solid #999;padding:3px;z-index:99999;font:10px sans-serif"; document.body.append(stamp); }, `Synthetic fixture proof · ${head.slice(0, 7)}`);
      const file = `${state}-${width}-${theme}.png`;
      await page.screenshot({ path: resolve(output, file), fullPage: true });
      if (state === "transfer-picker") {
        await page.getByRole("radio", { name: /Rosa Pérez/ }).check();
        await page.getByRole("dialog").getByRole("textbox").fill(owner.name);
        const submit = page.getByRole("dialog").getByRole("button", { name: "Solicitar traspaso", exact: true });
        await expect(submit).toBeEnabled(); await submit.scrollIntoViewIfNeeded();
        const detail = `${state}-${width}-${theme}-confirmation.png`;
        await page.screenshot({ path: resolve(output, detail), fullPage: true });
        evidence.push({ file: detail, sha256: createHash("sha256").update(readFileSync(resolve(output, detail))).digest("hex"), state: "transfer-confirmation", width, theme, posts: calls.filter(call => call.method === "POST").length });
      }
      if (state === "close-uncertain") { await page.getByRole("dialog").getByRole("button", { name: "Cerrar negocio", exact: true }).click(); await expect.poll(() => calls.filter(call => call.path.endsWith("/close")).length).toBe(2); const keys = calls.filter(call => call.path.endsWith("/close")).map(call => call.key); expect(keys[0]).toBeTruthy(); expect(keys[1]).toBe(keys[0]); }
      if (state === "accept-uncertain") { await page.getByRole("button", { name: "Actualizar", exact: true }).click(); await expect(page.getByRole("button", { name: "Aceptar traspaso", exact: true })).toBeVisible(); expect(calls.filter(call => call.path.endsWith("/accept"))).toHaveLength(1); }
      expect(unexpected, "all requests stay local").toEqual([]);
      evidence.push({ file, sha256: createHash("sha256").update(readFileSync(resolve(output, file))).digest("hex"), state, width, theme, posts: calls.filter(call => call.method === "POST").length, retryKeys: state === "close-uncertain" ? calls.filter(call => call.path.endsWith("/close")).map(call => call.key!) : undefined });
      console.log(`Captured ${state} ${width} ${theme}`);
    } catch (error) { console.error(await page.locator("body").innerText()); throw error; }
    finally { await page.close(); }
  }
} finally {
  await browser.close();
  writeFileSync(resolve(output, "manifest.json"), JSON.stringify({ head, tree, proof: "synthetic local mocks only", generated_at: new Date().toISOString(), evidence }, null, 2));
}
console.log(`Captured ${evidence.length} synthetic screenshots at ${head}`);
