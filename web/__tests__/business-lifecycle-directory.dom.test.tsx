import assert from "node:assert/strict";
import { afterAll, beforeAll, mock, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import { act, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import i18next from "i18next";
import { I18nextProvider } from "react-i18next";
import spanish from "@/public/locales/es-419/common.json";
import { getBusinessDirectory, getBusinessSpaces } from "@/lib/business-api";
import { liveBusinessDataSource } from "@/components/business-app/business-data";

let workspaceMounts = 0;
mock.module("@/components/business-app/BusinessWorkspace", () => ({ BusinessWorkspaceProvider: ({ children }: { children: ReactNode }) => { workspaceMounts += 1; return children; } }));
mock.module("@/components/business-app/BusinessNamingProvider", () => ({ default: ({ children }: { children: ReactNode }) => children }));
mock.module("@/components/chat/ChatInterface", () => ({ default: () => <input aria-label="Live workspace" /> }));
mock.module("@/components/chat/ConversationShellGuard", () => ({ default: () => null }));
mock.module("@/components/business-app/ConversationUnavailableNotice", () => ({ default: () => null }));
const original = { fetch: globalThis.fetch, auth: process.env.NEXT_PUBLIC_MOCK_AUTH, consent: liveBusinessDataSource.consent };
const closed = { space_id: "39d12d09-bebe-4992-b6dc-cb1a84d52438", name: "Colmado Rosa", grant_id: "af2d018e-6e6c-4fc7-9602-9b0b31ff9bc0", role: "accountant", closed_at: "2026-10-21T17:45:00Z", reopen_until: "2026-11-20T17:45:00Z" };
beforeAll(() => { GlobalRegistrator.register({ url: "http://localhost/biz" }); Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true }); process.env.NEXT_PUBLIC_MOCK_AUTH = "true"; });
afterAll(async () => { globalThis.fetch = original.fetch; if (original.auth === undefined) delete process.env.NEXT_PUBLIC_MOCK_AUTH; else process.env.NEXT_PUBLIC_MOCK_AUTH = original.auth; Object.assign(liveBusinessDataSource, { consent: original.consent }); await GlobalRegistrator.unregister(); });

test("directory retains closed grants while the legacy list exposes only live grants", async () => {
  const answer = { spaces: [], closed_spaces: [closed], invitations_available: false };
  globalThis.fetch = async () => Response.json(answer);
  assert.deepEqual(await getBusinessDirectory(), answer);
  assert.deepEqual(await getBusinessSpaces(), []);
});

async function render(element: ReactNode) {
  Object.assign(liveBusinessDataSource, { consent: async (version: string) => ({ version, accepted_at: "2026-10-21T00:00:00Z" }) });
  const i18n = i18next.createInstance(); await i18n.init({ lng: "es-419", resources: { "es-419": { translation: spanish } } });
  const host = document.createElement("div"); document.body.append(host); const root = createRoot(host);
  await act(async () => root.render(<I18nextProvider i18n={i18n}>{element}</I18nextProvider>));
  return { host, close: async () => { await act(async () => root.unmount()); host.remove(); } };
}

test("a closed-only member opens the shell, which shows the closed Business, and nothing is created", async () => {
  const calls: string[] = [];
  workspaceMounts = 0;
  globalThis.fetch = async (url, init) => {
    const path = new URL(String(url)).pathname;
    calls.push(`${init?.method ?? "GET"} ${path}`);
    return Response.json(path.endsWith("/spaces") ? { spaces: [], closed_spaces: [closed] } : { spaces: [] });
  };
  const { default: BusinessApp } = await import("@/components/business-app/BusinessApp");
  const page = await render(<BusinessApp />);
  try {
    assert.ok(workspaceMounts > 0, "the shell mounts");
    assert.ok(page.host.querySelector("input"));
    assert.equal(page.host.textContent?.includes("Mi negocio"), false);
    assert.ok(calls.every(call => call.startsWith("GET ")), "no Business is started");
  } finally { await page.close(); }
});

test("the closed-Business address opens that Business in the shell and leaves a plain address", async () => {
  const { getChosenGrant, setChosenGrant } = await import("@/lib/business-grant");
  setChosenGrant(null);
  window.history.replaceState(null, "", `/biz?lifecycle=manage&business=${closed.space_id}`);
  workspaceMounts = 0;
  globalThis.fetch = async () => Response.json({ spaces: [], closed_spaces: [{ ...closed, role: "owner" }] });
  const { default: BusinessApp } = await import("@/components/business-app/BusinessApp");
  const page = await render(<BusinessApp openBusiness={closed.space_id} />);
  try {
    assert.ok(workspaceMounts > 0);
    assert.equal(getChosenGrant(), closed.grant_id);
    assert.equal(window.location.search, "");
  } finally { await page.close(); setChosenGrant(null); }
});
