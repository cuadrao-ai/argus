import { expect, test, type BrowserContext, type Page } from "@playwright/test";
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
  const fixture = createFixtureBusinessDataSource();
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
    if (path === "/me") return route.fulfill({ json: { user: { ...user(newId), display_name: "New Owner", username: null, language: "en", locale: "en-US", onboarding: { completed: true, stage: "completed", language_confirmed: true, primary_goal: null } }, account_kind: "registered", public_account_access_enabled: false, whatsapp_settings: false, capabilities: { can_create_additional_conversation: true, can_manage_conversation: true, can_manage_account: true, can_use_omnisearch: true, can_submit_feedback: true } } });
    if (path === "/business/workspace") return route.fulfill({ json: await fixture.workspace() });
    if (path === "/business/spaces") return route.fulfill({ json: { spaces: [{ space_id: "new-space", name: "New Business", grant_id: "new-owner-grant", role: "owner", capabilities: ["read", "prepare", "approve"], access_seen: true }] } });
    if (path === "/business/receipts") return route.fulfill({ json: { items: [], activity: { unread_count: 0, pending_review_count: 0, reading_count: 0, needs_attention_count: 0, presentation: "none" } } });
    if (path === "/business/captures") return route.fulfill({ json: { items: [], next_cursor: null } });
    return route.fulfill({ status: 404, json: { code: "fixture_route_unavailable" } });
  });
  for (const navigate of [() => page.goto("/biz"), () => page.reload()]) {
    const captureCount = () => calls.filter(path => path === "/business/captures").length;
    const before = captureCount();
    await navigate();
    await expect(page.getByText("New Business", { exact: true }).first()).toBeVisible();
    await expect.poll(captureCount).toBeGreaterThan(before);
    expect(calls.filter(path => /^\/(conversations|history)(\/|$)/.test(path))).toEqual([]);
    expect(failures).toEqual([]);
  }
});

const clientGrant = "55555555-5555-4555-8555-555555555555";
const ownBusiness = { space_id: "new-space", name: "New Business", grant_id: "new-owner-grant", role: "owner", capabilities: ["read", "prepare", "approve"], access_seen: true };
const clientBusiness = { space_id: "client-space", name: "Colmado Cliente", grant_id: clientGrant, role: "accountant", capabilities: ["read", "prepare"], access_seen: true };
const pause = (ms: number) => new Promise(resolve => setTimeout(resolve, ms));

/**
 * A signed-in Business tab, watched from the moment its session ends here:
 * every Business request, every watched text the screen paints, every
 * navigation the tab starts out of /biz, and whether the server sign-out
 * finished. Both sign-out answers are slow, so a workspace that stays mounted
 * has time to show itself.
 */
async function businessTabThatEnds(page: Page, context: BrowserContext, baseURL: string, spaces: (typeof ownBusiness)[], shown: typeof ownBusiness, providerSignOut: "answers" | "fails" = "answers") {
  const fixture = createFixtureBusinessDataSource();
  const session = { access_token: token(newId), refresh_token: "new-refresh", expires_at: Math.floor(Date.now() / 1000) + 3600, token_type: "bearer", user: user(newId) };
  await context.addCookies([{ name: "sb-127-auth-token", value: `base64-${Buffer.from(JSON.stringify(session)).toString("base64url")}`, url: baseURL }]);
  const ending = { started: false, businessRequests: [] as string[], seen: [] as string[], navigations: [] as string[], logout: "not sent" };
  page.on("requestfinished", request => { if (new URL(request.url()).pathname === "/api/v1/auth/logout") ending.logout = "completed"; });
  page.on("requestfailed", request => { if (new URL(request.url()).pathname === "/api/v1/auth/logout") ending.logout = `aborted: ${request.failure()?.errorText}`; });
  page.on("request", request => {
    const softNavigation = request.headers()["rsc"] !== undefined || request.url().includes("_rsc=");
    const startedByTab = !request.redirectedFrom() && (request.isNavigationRequest() || softNavigation);
    if (ending.started && startedByTab && new URL(page.url()).pathname === "/biz") ending.navigations.push(new URL(request.url()).pathname + new URL(request.url()).search);
  });
  await page.exposeFunction("sessionEndingStarted", () => { ending.started = true; });
  await page.exposeFunction("sessionEndingSaw", (text: string) => { if (!ending.seen.includes(text)) ending.seen.push(text); });
  await page.route("**/auth/v1/logout?**", async route => { await pause(300); await route.fulfill(providerSignOut === "answers" ? { status: 204 } : { status: 500, json: { message: "fixture sign-out failure" } }); });
  await page.route("**/api/v1/**", async route => {
    const path = new URL(route.request().url()).pathname.replace("/api/v1", "");
    if (ending.started && path.startsWith("/business/")) { ending.businessRequests.push(path); return route.fulfill({ status: 401, json: { code: "unauthorized" } }); }
    if (path === "/auth/logout") { await pause(1200); return route.fulfill({ json: { success: true } }).catch(() => undefined); }
    if (path === "/account/deletion") return route.fulfill({ json: { allowed: true, blockers: [], notices: [] } });
    if (path === "/account/delete") { ending.started = true; return route.fulfill({ json: { status: "deleted", pending: [] } }); }
    if (path === "/business/consent") return fulfillAcceptedBusinessConsent(route);
    if (path === "/business/space") return route.fulfill({ json: { id: shown.space_id, name: shown.name } });
    if (path === "/me") return route.fulfill({ json: { user: { ...user(newId), display_name: "New Owner", username: null, language: "es", locale: "es-419", onboarding: { completed: true, stage: "completed", language_confirmed: true, primary_goal: null } }, account_kind: "registered", public_account_access_enabled: false, whatsapp_settings: false, capabilities: { can_create_additional_conversation: true, can_manage_conversation: true, can_manage_account: true, can_use_omnisearch: true, can_submit_feedback: true } } });
    if (path === "/business/workspace") return route.fulfill({ json: await fixture.workspace() });
    if (path === "/business/month-close") return route.fulfill({ json: monthCloseWire(new URL(route.request().url()).searchParams.get("month") ?? "2026-10") });
    if (path === "/business/spaces") return route.fulfill({ json: { spaces } });
    if (path === "/business/receipts") return route.fulfill({ json: { items: [], activity: { unread_count: 0, pending_review_count: 0, reading_count: 0, needs_attention_count: 0, presentation: "none" } } });
    if (path === "/business/captures") return route.fulfill({ json: { items: [], next_cursor: null } });
    return route.fulfill({ status: 404, json: { code: "fixture_route_unavailable" } });
  });
  await page.goto("/biz");
  await expect(page.getByText(shown.name, { exact: true }).first()).toBeVisible();
  return ending;
}

/** Watches the screen for `texts` from now on and answers the ones it already shows. `onNextClick` starts the ending at the next click. */
function watchScreen(page: Page, texts: string[], onNextClick: boolean) {
  return page.evaluate(([watched, startOnClick]) => {
    const hooks = window as unknown as { sessionEndingSaw: (text: string) => void; sessionEndingStarted: () => void };
    const shown = () => watched.filter(text => document.body.innerText.includes(text));
    const before = shown();
    new MutationObserver(() => shown().forEach(hooks.sessionEndingSaw)).observe(document.documentElement, { subtree: true, childList: true, characterData: true, attributes: true });
    if (startOnClick) document.addEventListener("click", () => hooks.sessionEndingStarted(), { capture: true, once: true });
    return before;
  }, [texts, onNextClick] as const);
}

for (const viewer of ["owner", "accountant in a client Business"] as const) {
test(`signing out of Business as ${viewer} opens login without the account-changed alert`, async ({ page, context, baseURL }, testInfo) => {
  const shown = viewer === "owner" ? ownBusiness : clientBusiness;
  if (viewer !== "owner") await page.addInitScript(([userId, grantId]) => {
    window.localStorage.setItem("argus:business-grant:v1", JSON.stringify({ userId, grantId }));
  }, [newId, clientGrant]);
  const ending = await businessTabThatEnds(page, context, baseURL!, viewer === "owner" ? [ownBusiness] : [ownBusiness, clientBusiness], shown);
  await page.getByRole("button", { name: "Ajustes" }).click();
  const signOut = page.getByRole("button", { name: "Cerrar sesión" });
  await expect(signOut).toBeVisible();
  expect(await watchScreen(page, ["No pudimos cargar", ...(viewer === "owner" ? [] : [ownBusiness.name])], true)).toEqual([]);
  await signOut.click();
  await page.waitForURL(url => url.pathname === "/");
  await expect.soft(page).toHaveURL(/\/\?auth=login$/);
  await expect.soft(page.getByText("Tu cuenta cambió")).toHaveCount(0);
  expect.soft(ending.logout).toBe("completed");
  expect.soft(ending.businessRequests).toEqual([]);
  expect.soft(ending.seen).toEqual([]);
  expect.soft(ending.navigations).toEqual(["/?auth=login"]);
  await page.screenshot({
    path: testInfo.outputPath("business-sign-out-login.png"),
    fullPage: true,
  });
});
}

test("deleting the account keeps its answer on screen, signed out, and leaves once when Ajustes closes", async ({ page, context, baseURL }) => {
  const ending = await businessTabThatEnds(page, context, baseURL!, [ownBusiness], ownBusiness);
  await page.getByRole("button", { name: "Ajustes" }).click();
  await page.getByTestId("profile-menu-settings").click();
  await page.getByTestId("settings-nav-account").click();
  await page.getByRole("button", { name: "Eliminar cuenta" }).click();
  await expect(page.getByTestId("account-deletion-confirm")).toBeVisible();
  expect(await watchScreen(page, ["No pudimos cargar", "No pudimos cerrar la sesión"], false)).toEqual([]);
  await page.getByRole("button", { name: "Eliminar cuenta" }).last().click();
  await expect.poll(() => ending.logout, { timeout: 10_000 }).not.toBe("not sent");
  await page.waitForTimeout(1500);
  expect.soft(ending.logout).toBe("completed");
  expect.soft(ending.seen).toEqual([]);
  expect.soft(ending.businessRequests).toEqual([]);
  expect.soft(ending.navigations).toEqual([]);
  expect(new URL(page.url()).pathname).toBe("/biz");
  await expect(page.getByText("Tu cuenta está eliminada. Ya cerraste sesión.")).toBeVisible();
  await expect(page.getByText(ownBusiness.name, { exact: true })).toHaveCount(0);
  await page.getByTestId("settings-window-close").click();
  await page.waitForURL(url => url.pathname === "/");
  await expect.soft(page.getByText("Tu sesión terminó")).toHaveCount(0);
  expect.soft(ending.navigations).toEqual(["/"]);
});

test("a failed sign-out brings the workspace back and says so once", async ({ page, context, baseURL }) => {
  const ending = await businessTabThatEnds(page, context, baseURL!, [ownBusiness], ownBusiness, "fails");
  await page.getByRole("button", { name: "Ajustes" }).click();
  const signOut = page.getByRole("button", { name: "Cerrar sesión" });
  await expect(signOut).toBeVisible();
  expect(await watchScreen(page, ["No pudimos cargar"], false)).toEqual([]);
  await signOut.click();
  const failure = page.getByRole("alert").filter({ has: page.getByText("No pudimos cerrar la sesión.", { exact: true }) });
  await expect(failure).toHaveCount(1);
  await expect(failure).toBeVisible();
  const retry = failure.getByRole("button", { name: "Reintentar", exact: true });
  await expect(retry).toBeVisible();
  await expect(page.getByText(ownBusiness.name, { exact: true }).first()).toBeVisible();
  expect(new URL(page.url()).pathname).toBe("/biz");
  expect.soft(ending.seen).toEqual([]);
  const retried = page.waitForRequest(request => new URL(request.url()).pathname === "/auth/v1/logout");
  await retry.click();
  await retried;
  await expect(failure).toHaveCount(1);
  await expect(page.getByText(ownBusiness.name, { exact: true }).first()).toBeVisible();
  expect.soft(ending.navigations).toEqual([]);
});

for (const open of ["the workspace", "Ajustes"] as const) {
test(`a session that ended somewhere else with ${open} open takes it down and opens sign-in once`, async ({ page, context, baseURL }) => {
  const ending = await businessTabThatEnds(page, context, baseURL!, [ownBusiness], ownBusiness);
  await page.route(url => url.pathname === "/", async route => { await pause(1200); await route.continue(); });
  if (open === "Ajustes") {
    await page.getByRole("button", { name: "Ajustes" }).click();
    await page.getByTestId("profile-menu-settings").click();
    await expect(page.getByTestId("settings-window")).toBeVisible();
  }
  expect(await watchScreen(page, ["No pudimos cargar"], false)).toEqual([]);
  ending.started = true;
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await page.waitForURL(url => url.pathname === "/");
  await expect.soft(page).toHaveURL(/notice=session_ended/);
  expect.soft(ending.seen).toEqual([]);
  expect.soft(ending.navigations).toEqual(["/?return_to=%2Fbiz&auth=login&notice=session_ended"]);
});
}

const approvalId = "66c1583f-bc11-4c28-9790-220ccae64a06";
const approvalPage = `/auth/access-requests/${approvalId}`;
const approvalEmail = "solicitud@example.test";
const approvalAPI = `**/api/v1${approvalPage}`;

test("access approval reads the request first and only the button sends mail", async ({ page }) => {
  let posts = 0;
  await page.route(approvalAPI, route => {
    expect(route.request().method()).toBe("GET");
    return route.fulfill({ json: { email: approvalEmail, state: "waiting" } });
  });
  await page.route(`${approvalAPI}/approve`, route => {
    expect(route.request().method()).toBe("POST");
    posts++;
    return route.fulfill({ json: { email: approvalEmail, state: posts === 1 ? "mail_failed" : "approved" } });
  });
  await page.goto(approvalPage);
  await expect(page.getByRole("heading", { name: `¿Aprobar el acceso de ${approvalEmail}?` })).toBeVisible();
  expect(posts).toBe(0);
  await page.getByRole("button", { name: "Aprobar acceso" }).click();
  await expect(page.getByRole("heading", { name: "El acceso está aprobado, pero no pudimos enviar el correo. Inténtalo de nuevo." })).toBeVisible();
  await page.getByRole("button", { name: "Aprobar acceso" }).click();
  await expect(page.getByRole("heading", { name: `Acceso aprobado. Le enviamos un correo a ${approvalEmail}.` })).toBeVisible();
  await expect(page.getByRole("button", { name: "Aprobar acceso" })).toHaveCount(0);
  expect(posts).toBe(2);
});

test("access approval does not expose email to a non-admin or an unknown request", async ({ page }) => {
  let status = 403;
  await page.route(approvalAPI, route => route.fulfill({ status, json: { code: "not_available" } }));
  await page.route("**/api/v1/me", route => route.fulfill({ status: 401, json: { code: "unauthorized" } }));
  await page.goto(approvalPage);
  await expect(page.getByRole("heading", { name: "No tienes acceso a esta página." })).toBeVisible();
  await expect(page.getByRole("button", { name: "Aprobar acceso" })).toHaveCount(0);
  status = 404;
  await page.reload();
  await expect(page.getByRole("heading", { name: "No encontramos esta página." })).toBeVisible();
  await expect(page.getByRole("button", { name: "Aprobar acceso" })).toHaveCount(0);
});

test("access approval redirects a signed-out visitor to sign-in with only the opaque id", async ({ page }) => {
  await page.route(approvalAPI, route => route.fulfill({ status: 401, json: { code: "unauthorized" } }));
  await page.goto(`${approvalPage}?approve=true&email=discard`);
  await expect(page).toHaveURL(/auth=login/);
  const url = new URL(page.url());
  expect(url.searchParams.get("return_to")).toBe(approvalPage);
  expect(url.searchParams.has("email")).toBe(false);
  expect(url.searchParams.has("approve")).toBe(false);
});

for (const width of [390, 1280]) {
  for (const colorScheme of ["light", "dark"] as const) {
    test(`access approval local evidence ${width} ${colorScheme}`, async ({ page }) => {
      const evidence = process.env.PLAYWRIGHT_ACCESS_APPROVAL_EVIDENCE_DIR;
      test.skip(!evidence, "Local founder evidence only");
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      await page.emulateMedia({ colorScheme });
      await page.addInitScript(() => localStorage.setItem("i18nextLng", "es-419"));
      let state = "waiting", status = 200, approved = false;
      await page.route(approvalAPI, route => route.fulfill({
        status, json: status === 200 ? { email: approvalEmail, state } : { code: "not_available" },
      }));
      await page.route(`${approvalAPI}/approve`, route => {
        approved = true;
        return route.fulfill({ json: { email: approvalEmail, state: "approved" } });
      });
      await page.route("**/api/v1/me", route => route.fulfill({ status: 401, json: { code: "unauthorized" } }));
      const save = async (name: string) => {
        await page.screenshot({ path: `${evidence}/page-${name}-${width}-${colorScheme}.png`, animations: "disabled" });
      };
      const heading = (name: string) => page.getByRole("heading", { name });
      await page.goto(approvalPage);
      await expect(heading(`¿Aprobar el acceso de ${approvalEmail}?`)).toBeVisible();
      await save("waiting");
      await page.getByRole("button", { name: "Aprobar acceso" }).click();
      await expect(heading(`Acceso aprobado. Le enviamos un correo a ${approvalEmail}.`)).toBeVisible();
      expect(approved).toBe(true);
      await save("approved");
      for (const [next, title] of [
        ["already_approved", "Este acceso ya está aprobado."],
        ["mail_failed", "El acceso está aprobado, pero no pudimos enviar el correo. Inténtalo de nuevo."],
      ]) {
        state = next;
        await page.reload();
        await expect(heading(title)).toBeVisible();
        await save(next);
      }
      status = 403;
      await page.reload();
      await expect(heading("No tienes acceso a esta página.")).toBeVisible();
      await save("forbidden");
      status = 404;
      await page.reload();
      await expect(heading("No encontramos esta página.")).toBeVisible();
      await save("unknown");
    });
  }
}
