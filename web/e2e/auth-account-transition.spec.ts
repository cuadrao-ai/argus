import { expect, test } from "@playwright/test";
import { createFixtureBusinessDataSource } from "../components/business-app/fixture-data";
import { fulfillAcceptedBusinessConsent } from "./support/breakpoint-fixture";
import { monthCloseWire } from "./support/month-close-wire";
const oldId = "11111111-1111-4111-8111-111111111111";
const newId = "22222222-2222-4222-8222-222222222222";
function token(id: string) {
  const encode = (value: object) => Buffer.from(JSON.stringify(value)).toString("base64url");
  return `${encode({ alg: "HS256" })}.${encode({ sub: id, exp: Math.floor(Date.now() / 1000) + 3600 })}.test-signature`;
}
function user(id: string) { return { id, aud: "authenticated", role: "authenticated", email: `${id}@example.test`, app_metadata: {}, user_metadata: {}, created_at: "2026-10-01T00:00:00Z" }; }
test("a retired chat link admits a registered person through password sign-in", async ({ page, context }) => {
  const member = user(newId);
  const password = "fixture-password";
  const accessToken = token(newId);
  let loginRequests = 0;
  await page.route("**/auth/v1/user", async (route) => {
    expect(route.request().headers().authorization).toBe(`Bearer ${accessToken}`);
    await route.fulfill({ json: member });
  });
  await page.route("**/api/v1/auth/login", async (route) => {
    expect(route.request().method()).toBe("POST");
    expect(route.request().postDataJSON()).toEqual({
      email: member.email, password, captcha_token: "argus-local-browser-qa",
    });
    loginRequests++;
    await route.fulfill({ json: {
      authenticated: true, user: member, account_kind: "registered",
      session: { access_token: accessToken, refresh_token: "fixture-refresh" },
    } });
  });

  await page.goto("/chat");
  await expect(page).toHaveURL(/\/\?auth=login$/);
  await page.locator('input[type="email"]').fill(member.email);
  await page.locator('form button[type="submit"]').click();
  await page.locator('input[autocomplete="current-password"]').fill(password);
  await page.locator('form button[type="submit"]').click();
  await expect(page).toHaveURL(/\/biz(?:[?#]|$)/);
  expect(loginRequests).toBe(1);
  expect((await context.cookies()).some(({ name }) => name === "sb-127-auth-token")).toBe(true);
});

for (const existingSession of [true, false]) {
test(`verified signup installs the new account with existing session ${existingSession}`, async ({ page, context, baseURL }) => {
  const events: string[] = [];
  const oldToken = token(oldId);
  const newToken = token(newId);
  if (existingSession) await context.addCookies([{ name: "sb-127-auth-token", value: `base64-${Buffer.from(JSON.stringify({ access_token: oldToken, refresh_token: "old-refresh", expires_at: Math.floor(Date.now() / 1000) + 3600, token_type: "bearer", user: user(oldId) })).toString("base64url")}`, url: baseURL! }]);
  await page.route("**/auth/v1/logout?**", async route => { events.push("end-old"); await route.fulfill({ status: 204 }); });
  await page.route("**/auth/v1/user", async route => { events.push("verify-new"); await route.fulfill({ json: user(newId) }); });
  await page.route("**/api/v1/auth/logout", async route => { events.push("clear-cookies"); await route.fulfill({ json: { success: true } }); });
  await page.route("**/api/v1/me", async route => { events.push(route.request().headers().authorization === `Bearer ${newToken}` ? "read-new" : "read-old"); await route.fulfill({ status: 401, json: { code: "unauthorized" } }); });
  await page.goto(`/#access_token=${newToken}&refresh_token=new-refresh&type=signup`);
  await expect.poll(() => events).toContain("read-new");
  if (existingSession) expect(events.indexOf("end-old")).toBeLessThan(events.indexOf("verify-new"));
  expect(events).not.toContain("read-old");
  await expect(page).not.toHaveURL(/access_token/);
  await page.reload();
  await expect(page.getByRole("textbox", { name: "Correo electrónico" })).toBeVisible();
  expect(events.filter(value => value === "read-new").length).toBe(1);
  expect(events).not.toContain("read-old");
});

}

for (const failure of ["invalid-link", "cookie-clear-failed"]) {
  test(`${failure} never resumes the previous account`, async ({ page, context, baseURL }) => {
    const oldToken = token(oldId);
    await context.addCookies([{ name: "sb-127-auth-token", value: `base64-${Buffer.from(JSON.stringify({ access_token: oldToken, refresh_token: "old-refresh", expires_at: Math.floor(Date.now() / 1000) + 3600, token_type: "bearer", user: user(oldId) })).toString("base64url")}`, url: baseURL! }]);
    const reads: string[] = [];
    await page.route("**/auth/v1/logout?**", route => route.fulfill({ status: 204 }));
    await page.route("**/auth/v1/user", route => route.fulfill({ status: 401, json: { message: "Invalid token" } }));
    await page.route("**/api/v1/auth/logout", route => route.fulfill({ status: failure === "cookie-clear-failed" ? 503 : 200, json: { success: failure !== "cookie-clear-failed" } }));
    await page.route("**/api/v1/me", route => { reads.push(route.request().headers().authorization ?? "none"); return route.fulfill({ status: 401, json: { code: "unauthorized" } }); });
    await page.goto(`/#access_token=${token(newId)}&refresh_token=new-refresh&type=signup`);
    await expect(page.getByRole("alert").filter({ hasText: /\S/ })).toBeVisible();
    expect(reads).toEqual([]);
    await expect(page).not.toHaveURL(/access_token/);
    await page.reload();
    await expect(page.getByRole("textbox", { name: "Correo electrónico" })).toBeVisible();
    expect(reads).toEqual([]);
    expect(reads).not.toContain(`Bearer ${oldToken}`);
    const cookies = await context.cookies();
    expect(cookies.some(cookie => cookie.name.startsWith("sb-127-auth-token"))).toBe(false);
  });
}

test("a fresh account drops persisted old Business context and never creates a Business on load", async ({ page, context, baseURL }) => {
  const fixture = createFixtureBusinessDataSource({ chatAvailable: true });
  const session = { access_token: token(newId), refresh_token: "new-refresh", expires_at: Math.floor(Date.now() / 1000) + 3600, token_type: "bearer", user: user(newId) };
  await context.addCookies([{ name: "sb-127-auth-token", value: `base64-${Buffer.from(JSON.stringify(session)).toString("base64url")}`, url: baseURL! }]);
  await page.addInitScript((oldId) => {
    window.localStorage.setItem("argus:business-grant:v1", JSON.stringify({ userId: oldId, grantId: "44444444-4444-4444-8444-444444444444" }));
  }, oldId);
  const calls: string[] = [];
  const failures: string[] = [];
  await page.route("**/api/v1/**", async route => {
    const path = new URL(route.request().url()).pathname.replace("/api/v1", "");
    calls.push(path);
    const grant = route.request().headers()["x-business-grant"];
    if (grant && grant !== "new-owner-grant") failures.push(`old-grant:${path}`);
    if (path === "/business/consent") return fulfillAcceptedBusinessConsent(route);
    if (path === "/business/space") { failures.push(`created-on-load:${route.request().method()}`); return route.fulfill({ json: { id: "new-space", name: "New Business" } }); }
    if (path === "/me") return route.fulfill({ json: { user: { ...user(newId), display_name: "New Owner", username: null, language: "en", locale: "en-US", onboarding: { completed: true, stage: "completed", language_confirmed: true, primary_goal: null } }, account_kind: "registered", public_account_access_enabled: false, capabilities: { can_create_additional_conversation: true, can_manage_conversation: true, can_manage_account: true, can_use_omnisearch: true, can_submit_feedback: true } } });
    if (path === "/business/workspace") return route.fulfill({ json: await fixture.workspace() });
    if (path === "/business/overview") return route.fulfill({ json: await fixture.overview("2026-10-01", "2026-10-31") });
    if (path === "/business/spaces") return route.fulfill({ json: { spaces: [{ space_id: "new-space", name: "New Business", grant_id: "new-owner-grant", role: "owner", capabilities: ["read", "prepare", "approve"], access_seen: true }] } });
    if (path === "/business/receipts") return route.fulfill({ json: { items: [], activity: { unread_count: 0, pending_review_count: 0, reading_count: 0, needs_attention_count: 0, presentation: "none" } } });
    if (path === "/business/captures" || path === "/conversations") return route.fulfill({ json: { items: [], next_cursor: null } });
    return route.fulfill({ status: 404, json: { code: "fixture_route_unavailable" } });
  });
  await page.goto("/biz");
  await expect(page.getByText("New Business", { exact: true }).first()).toBeVisible();
  await expect.poll(() => calls.includes("/conversations") && calls.includes("/business/captures")).toBe(true);
  expect(failures).toEqual([]);
  await page.reload();
  await expect(page.getByText("New Business", { exact: true }).first()).toBeVisible();
  expect(failures).toEqual([]);
});

const clientGrant = "55555555-5555-4555-8555-555555555555";
for (const viewer of ["owner", "accountant in a client Business"] as const) {
test(`signing out of Business as ${viewer} opens login without the account-changed alert`, async ({ page, context, baseURL }, testInfo) => {
  const fixture = createFixtureBusinessDataSource({ chatAvailable: true });
  const session = { access_token: token(newId), refresh_token: "new-refresh", expires_at: Math.floor(Date.now() / 1000) + 3600, token_type: "bearer", user: user(newId) };
  await context.addCookies([{ name: "sb-127-auth-token", value: `base64-${Buffer.from(JSON.stringify(session)).toString("base64url")}`, url: baseURL! }]);
  const own = { space_id: "new-space", name: "New Business", grant_id: "new-owner-grant", role: "owner", capabilities: ["read", "prepare", "approve"], access_seen: true };
  const client = { space_id: "client-space", name: "Colmado Cliente", grant_id: clientGrant, role: "accountant", capabilities: ["read", "prepare"], access_seen: true };
  const shown = viewer === "owner" ? own : client;
  if (viewer !== "owner") await page.addInitScript(([userId, grantId]) => {
    window.localStorage.setItem("argus:business-grant:v1", JSON.stringify({ userId, grantId }));
  }, [newId, clientGrant]);
  const afterTap = { tapped: false, businessRequests: [] as string[], seen: [] as string[], navigations: [] as string[], logout: "not sent" };
  const pause = (ms: number) => new Promise(resolve => setTimeout(resolve, ms));
  page.on("requestfinished", request => { if (new URL(request.url()).pathname === "/api/v1/auth/logout") afterTap.logout = "completed"; });
  page.on("requestfailed", request => { if (new URL(request.url()).pathname === "/api/v1/auth/logout") afterTap.logout = `aborted: ${request.failure()?.errorText}`; });
  page.on("request", request => {
    const softNavigation = request.headers()["rsc"] !== undefined || request.url().includes("_rsc=");
    if (afterTap.tapped && (request.isNavigationRequest() || softNavigation)) afterTap.navigations.push(new URL(request.url()).pathname + new URL(request.url()).search);
  });
  await page.exposeFunction("signOutTapped", () => { afterTap.tapped = true; });
  await page.exposeFunction("signOutSaw", (text: string) => { if (!afterTap.seen.includes(text)) afterTap.seen.push(text); });
  await page.route("**/auth/v1/logout?**", async route => { await pause(300); await route.fulfill({ status: 204 }); });
  await page.route("**/api/v1/**", async route => {
    const path = new URL(route.request().url()).pathname.replace("/api/v1", "");
    if (afterTap.tapped && path.startsWith("/business/")) { afterTap.businessRequests.push(path); return route.fulfill({ status: 401, json: { code: "unauthorized" } }); }
    if (path === "/auth/logout") { await pause(1200); return route.fulfill({ json: { success: true } }).catch(() => undefined); }
    if (path === "/business/consent") return fulfillAcceptedBusinessConsent(route);
    if (path === "/business/space") return route.fulfill({ json: { id: shown.space_id, name: shown.name } });
    if (path === "/me") return route.fulfill({ json: { user: { ...user(newId), display_name: "New Owner", username: null, language: "es", locale: "es-419", onboarding: { completed: true, stage: "completed", language_confirmed: true, primary_goal: null } }, account_kind: "registered", public_account_access_enabled: false, capabilities: { can_create_additional_conversation: true, can_manage_conversation: true, can_manage_account: true, can_use_omnisearch: true, can_submit_feedback: true } } });
    if (path === "/business/workspace") return route.fulfill({ json: await fixture.workspace() });
    if (path === "/business/overview") return route.fulfill({ json: await fixture.overview("2026-10-01", "2026-10-31") });
    if (path === "/business/month-close") return route.fulfill({ json: monthCloseWire(new URL(route.request().url()).searchParams.get("month") ?? "2026-10") });
    if (path === "/business/spaces") return route.fulfill({ json: { spaces: viewer === "owner" ? [own] : [own, client] } });
    if (path === "/business/receipts") return route.fulfill({ json: { items: [], activity: { unread_count: 0, pending_review_count: 0, reading_count: 0, needs_attention_count: 0, presentation: "none" } } });
    if (path === "/business/captures" || path === "/conversations") return route.fulfill({ json: { items: [], next_cursor: null } });
    return route.fulfill({ status: 404, json: { code: "fixture_route_unavailable" } });
  });
  await page.goto("/biz");
  await expect(page.getByText(shown.name, { exact: true }).first()).toBeVisible();
  await page.getByRole("button", { name: "Ajustes" }).click();
  const signOut = page.getByRole("button", { name: "Cerrar sesión" });
  await expect(signOut).toBeVisible();
  const shownBeforeTap = await page.evaluate((watched) => {
    const hooks = window as unknown as { signOutSaw: (text: string) => void; signOutTapped: () => void };
    const shown = () => watched.filter(text => document.body.innerText.includes(text));
    const before = shown();
    new MutationObserver(() => shown().forEach(hooks.signOutSaw)).observe(document.documentElement, { subtree: true, childList: true, characterData: true, attributes: true });
    document.addEventListener("click", () => hooks.signOutTapped(), { capture: true, once: true });
    return before;
  }, ["No pudimos cargar", ...(viewer === "owner" ? [] : [own.name])]);
  expect(shownBeforeTap).toEqual([]);
  await signOut.click();
  await page.waitForURL(url => url.pathname === "/");
  await expect.soft(page).toHaveURL(/\/\?auth=login$/);
  await expect.soft(page.getByText("Tu cuenta cambió")).toHaveCount(0);
  expect.soft(afterTap.logout).toBe("completed");
  expect.soft(afterTap.businessRequests).toEqual([]);
  expect.soft(afterTap.seen).toEqual([]);
  expect.soft(afterTap.navigations).toEqual(["/?auth=login"]);
  await page.screenshot({
    path: testInfo.outputPath("business-sign-out-login.png"),
    fullPage: true,
  });
});
}
