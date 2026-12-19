import assert from "node:assert/strict";
import { afterAll, afterEach, beforeAll, beforeEach, describe, mock, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import type { ChatShellBridge } from "@/components/chat/ChatWorkspace";

// A link to a record (`/biz?receipt=<id>`, `/biz?expense=<id>`, `/biz?draft=<id>`, `/biz?email=<id>`) restores its panel from the address. A record
// the server no longer has (404) closes that panel, returns to its list with the address cleared and says so
// once; any other failure keeps the panel with the shared retry line, never a guess that it was removed.
let search = "";
mock.module("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(search),
  useRouter: () => ({ push: () => undefined, replace: () => undefined }),
  usePathname: () => "/biz",
}));

type Source = ReturnType<typeof import("@/components/business-app/fixture-data").createFixtureBusinessDataSource>;
type Viewport = { name: string; width: number };
const DESKTOP: Viewport = { name: "desktop", width: 1440 };
const PHONE: Viewport = { name: "phone", width: 390 };

const cleanups: (() => Promise<void>)[] = [];
beforeAll(() => {
  GlobalRegistrator.register({ url: "http://localhost/biz", width: DESKTOP.width, height: 900 });
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
});
beforeEach(async () => {
  const { clearToasts } = await import("@/components/business-app/foundation/toasts");
  clearToasts();
});
afterEach(async () => {
  for (const cleanup of cleanups.splice(0)) await cleanup();
  const { clearToasts } = await import("@/components/business-app/foundation/toasts");
  clearToasts();
  document.body.innerHTML = "";
  window.history.replaceState(null, "", "/biz");
});
afterAll(async () => { await GlobalRegistrator.unregister(); });

function failure(status: number, code: string) {
  return Object.assign(new Error(code), { status, code, requestId: `req-${status}` });
}

async function mount(url: string, viewport: Viewport, override: (fixture: Source) => Partial<Pick<Source, "receipt" | "expense" | "dossier" | "emailDelivery" | "emailDeliveries" | "retryEmailDelivery">>) {
  (window as unknown as { happyDOM: { setViewport: (size: { width: number; height: number }) => void } }).happyDOM.setViewport({ width: viewport.width, height: 900 });
  search = url.slice(url.indexOf("?"));
  window.history.replaceState(null, "", url);
  const { act, useEffect } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const i18next = (await import("i18next")).default;
  const { I18nextProvider } = await import("react-i18next");
  const spanish = (await import("@/public/locales/es-419/common.json")).default;
  const { BusinessWorkspaceProvider, useBusiness } = await import("@/components/business-app/BusinessWorkspace");
  const { BusinessConsentTestProvider } = await import("@/components/business-app/business-consent-context");
  const { createFixtureBusinessDataSource } = await import("@/components/business-app/fixture-data");
  const { default: BusinessPanel } = await import("@/components/business-app/BusinessPanel");
  const { useChatWorkspace } = await import("@/components/chat/ChatWorkspace");
  const { useToasts } = await import("@/components/business-app/foundation/toasts");
  const { ToastBoundary } = await import("@/components/business-app/foundation/ToastViewport");
  const { setChosenGrant } = await import("@/lib/business-grant");
  setChosenGrant(null);
  const i18n = i18next.createInstance();
  await i18n.init({ lng: "es-419", resources: { "es-419": { translation: spanish } }, interpolation: { escapeValue: false } });
  const fixture = createFixtureBusinessDataSource();
  const asked: string[] = [];
  const custom = { ...fixture, ...override(fixture) };
  const source: Source = {
    ...custom,
    receipt: (id, signal) => { asked.push(id); return custom.receipt(id, signal); },
    expense: (id) => { asked.push(id); return custom.expense(id); },
    dossier: (id) => { asked.push(id); return custom.dossier(id); },
    emailDelivery: (id) => { asked.push(id); return custom.emailDelivery(id); },
  };
  const isBelowTablet = viewport.width < 720;
  const shell: ChatShellBridge = { currentView: "workspace", conversationId: null, isBelowTablet, sidebarCollapsed: false, greetingName: null, showWorkspace: () => undefined, newChat: () => undefined, prepareQuestion: () => undefined };
  const toasts = new Map<number, string>();
  let api: ReturnType<typeof useBusiness> | null = null;
  function Shell() {
    api = useBusiness();
    const workspace = useChatWorkspace();
    const onShellChange = workspace?.onShellChange;
    useEffect(() => { onShellChange?.(shell); }, [onShellChange]);
    for (const toast of useToasts()) toasts.set(toast.id, toast.text);
    return null;
  }
  const host = document.createElement("div");
  document.body.appendChild(host);
  const root = createRoot(host);
  await act(async () => {
    root.render(
      <I18nextProvider i18n={i18n}>
        <BusinessConsentTestProvider accepted>
          <ToastBoundary><BusinessWorkspaceProvider source={source} userId="user-1">
            <Shell />
            <BusinessPanel />
          </BusinessWorkspaceProvider></ToastBoundary>
        </BusinessConsentTestProvider>
      </I18nextProvider>,
    );
  });
  cleanups.push(async () => { await act(async () => root.unmount()); host.remove(); });
  const settle = async (done: () => boolean, label: string) => {
    for (let i = 0; i < 80 && !done(); i += 1) await act(async () => { await new Promise((resolve) => setTimeout(resolve, 25)); });
    assert.ok(done(), label);
  };
  const quiet = async () => { await act(async () => { await new Promise((resolve) => setTimeout(resolve, 200)); }); };
  return { host, settle, quiet, asked, toasts, api: () => api!, text: () => document.body.textContent ?? "" };
}

describe("a link to a receipt the server no longer has", () => {
  for (const viewport of [DESKTOP, PHONE]) {
    test(`${viewport.name}: returns to the Bandeja with the address cleared and one notice`, async () => {
      const page = await mount("/biz?receipt=rcpt-gone", viewport, (fixture) => ({ receipt: async (id, signal) => {
        if (id === "rcpt-gone") throw failure(404, "receipt_not_found");
        return fixture.receipt(id, signal);
      } }));
      await page.settle(() => page.api().panel.kind === "inbox", "the dead panel closed onto its list");
      await page.settle(() => Boolean(page.host.querySelector('[data-testid="reception-preview"]')), "the Bandeja shows");
      await page.quiet();
      assert.ok(page.host.querySelector('[data-testid="receipt-load-error"]') === null, "no dead panel");
      assert.ok(document.querySelector('[data-testid="side-drawer"]') === null, "no record tray");
      assert.equal(new URLSearchParams(window.location.search).get("receipt"), null, window.location.search);
      assert.deepEqual([...page.toasts.values()], ["Ese documento ya no está"], "one notice");
      assert.equal(document.querySelectorAll('[data-testid="toast-viewport"] [data-testid="toast"]').length, 1);
      assert.deepEqual(page.asked, ["rcpt-gone"], "a gone receipt is asked for once");
      assert.ok(!page.text().includes("quitado"));
    });
  }

  test("a receipt opened from Registros returns to Registros", async () => {
    const page = await mount("/biz?view=transactions", DESKTOP, (fixture) => ({ receipt: async (id, signal) => {
      if (id === "rcpt-gone") throw failure(404, "receipt_not_found");
      return fixture.receipt(id, signal);
    } }));
    await page.settle(() => page.api().records.inbox !== null, "the workspace loaded");
    const { act } = await import("react");
    await act(async () => { page.api().openPanel({ kind: "receipt", receiptId: "rcpt-gone", list: "transactions" }); });
    await page.settle(() => page.api().panel.kind === "transactions", "back on Registros");
    assert.deepEqual([...page.toasts.values()], ["Ese documento ya no está"]);
    assert.equal(new URLSearchParams(window.location.search).get("receipt"), null);
  });
});

/** The receipt's dossier is drawn: its General tab and its name as the title. */
const loaded = () => Boolean(document.querySelector('[data-testid="receipt-review-fields"]')) && document.querySelector("#receipt-review-title")?.textContent === "Ferretería La Esquina";

describe("a receipt link that fails for any other reason", () => {
  test("keeps the panel with the shared retry line, and Reintentar loads it", async () => {
    let down = true;
    const page = await mount("/biz?receipt=rcpt-ferreteria", DESKTOP, (fixture) => ({ receipt: async (id, signal) => {
      if (down) throw failure(500, "internal_error");
      return fixture.receipt(id, signal);
    } }));
    await page.settle(() => Boolean(page.host.querySelector('[data-testid="receipt-load-error"]') ?? document.querySelector('[data-testid="receipt-load-error"]')), "the retry card shows");
    const card = document.querySelector('[data-testid="receipt-load-error"]')!;
    assert.ok(card.querySelector('[role="alert"]')?.textContent?.includes("No pudimos actualizar."), card.textContent ?? "");
    assert.ok(card.querySelector('[data-testid="error-reference"]')?.textContent?.includes("Ref."));
    assert.ok(!page.text().includes("quitado"));
    assert.equal(page.api().panel.kind, "receipt");
    assert.equal(new URLSearchParams(window.location.search).get("receipt"), "rcpt-ferreteria");
    assert.equal(page.toasts.size, 0, "no notice");
    assert.ok(!loaded(), "no dossier behind the retry line");
    down = false;
    const { act } = await import("react");
    const retry = [...card.querySelectorAll("button")].find((button) => button.textContent === "Reintentar")!;
    await act(async () => { retry.click(); });
    await page.settle(() => loaded(), "the receipt loads");
  });
});

describe("a link to a receipt that exists", () => {
  test("opens it", async () => {
    const page = await mount("/biz?receipt=rcpt-ferreteria", DESKTOP, () => ({}));
    await page.settle(() => loaded(), "the receipt opens");
    assert.equal(page.api().panel.kind, "receipt");
    assert.equal(new URLSearchParams(window.location.search).get("receipt"), "rcpt-ferreteria");
    assert.equal(page.toasts.size, 0);
  });
});

describe("a link to an expense the server no longer has", () => {
  for (const viewport of [DESKTOP, PHONE]) {
    test(`${viewport.name}: returns to Registros with the address cleared and one notice`, async () => {
      const page = await mount("/biz?expense=exp-gone", viewport, () => ({}));
      await page.settle(() => page.api().panel.kind === "transactions", "the dead panel closed onto Registros");
      await page.settle(() => Boolean(page.host.querySelector('[data-testid="transacciones"]')), "Registros shows");
      await page.quiet();
      assert.ok(document.querySelector('[data-testid="business-record-review"]') === null, "no dead panel");
      assert.ok(document.querySelector('[data-testid="side-drawer"]') === null, "no record tray");
      assert.equal(new URLSearchParams(window.location.search).get("expense"), null, window.location.search);
      assert.deepEqual([...page.toasts.values()], ["Ese gasto ya no está"], "one notice");
      assert.equal(document.querySelectorAll('[data-testid="toast-viewport"] [data-testid="toast"]').length, 1);
      assert.deepEqual(page.asked, ["exp-gone"], "a gone expense is asked for once");
      assert.ok(!page.text().includes("quitado"));
    });
  }
});

describe("an expense link that fails for any other reason", () => {
  test("keeps the panel with the shared retry line, and Reintentar loads it", async () => {
    let down = true;
    const page = await mount("/biz?expense=exp-gas", DESKTOP, (fixture) => ({ expense: async (id) => {
      if (down) throw failure(500, "internal_error");
      return fixture.expense(id);
    } }));
    await page.settle(() => Boolean(document.querySelector('[data-testid="receipt-load-error"]')), "the retry card shows");
    const card = document.querySelector('[data-testid="receipt-load-error"]')!;
    assert.ok(card.querySelector('[role="alert"]')?.textContent?.includes("No pudimos actualizar."), card.textContent ?? "");
    assert.ok(card.querySelector('[data-testid="error-reference"]')?.textContent?.includes("Ref."));
    assert.ok(!page.text().includes("quitado"));
    assert.equal(page.api().panel.kind, "expense");
    assert.equal(new URLSearchParams(window.location.search).get("expense"), "exp-gas");
    assert.equal(page.toasts.size, 0, "no notice");
    down = false;
    const { act } = await import("react");
    const retry = [...card.querySelectorAll("button")].find((button) => button.textContent === "Reintentar")!;
    await act(async () => { retry.click(); });
    await page.settle(() => document.querySelector("#receipt-review-title")?.textContent === "Estación Ruta 3" && Boolean(document.querySelector('[data-testid="business-record-review"]')), "the record opens in the dossier");
  });
});

describe("a link to a draft the server no longer has", () => {
  for (const viewport of [DESKTOP, PHONE]) {
    test(`${viewport.name}: returns to the Bandeja with the address cleared and one notice`, async () => {
      const page = await mount("/biz?draft=draft-gone", viewport, () => ({}));
      await page.settle(() => page.api().panel.kind === "inbox", "the dead panel closed onto its list");
      await page.settle(() => Boolean(page.host.querySelector('[data-testid="reception-preview"]')), "the Bandeja shows");
      await page.quiet();
      assert.ok(document.querySelector('[data-testid="receipt-load-error"]') === null, "no dead panel");
      assert.ok(document.querySelector('[data-testid="side-drawer"]') === null, "no record tray");
      assert.equal(new URLSearchParams(window.location.search).get("draft"), null, window.location.search);
      assert.deepEqual([...page.toasts.values()], ["Ese documento ya no está"], "one notice");
      assert.equal(document.querySelectorAll('[data-testid="toast-viewport"] [data-testid="toast"]').length, 1);
      assert.deepEqual(page.asked, ["draft-gone"], "a gone draft is asked for once");
      assert.ok(!page.text().includes("acceso actual"));
    });
  }
});

describe("a draft link that fails for any other reason", () => {
  test("keeps the panel with the shared retry line, and Reintentar loads it", async () => {
    const { dossierFixtureIds } = await import("@/components/business-app/dossier-fixtures");
    let down = true;
    const page = await mount(`/biz?draft=${dossierFixtureIds.ready}`, DESKTOP, (fixture) => ({ dossier: async (id) => {
      if (down) throw failure(500, "internal_error");
      return fixture.dossier(id);
    } }));
    await page.settle(() => Boolean(document.querySelector('[data-testid="receipt-load-error"]')), "the retry card shows");
    const card = document.querySelector('[data-testid="receipt-load-error"]')!;
    assert.ok(card.querySelector('[role="alert"]')?.textContent?.includes("No pudimos actualizar."), card.textContent ?? "");
    assert.ok(card.querySelector('[data-testid="error-reference"]')?.textContent?.includes("Ref."));
    assert.ok(!page.text().includes("acceso actual"));
    assert.equal(page.api().panel.kind, "draft");
    assert.equal(new URLSearchParams(window.location.search).get("draft"), dossierFixtureIds.ready);
    assert.equal(page.toasts.size, 0, "no notice");
    down = false;
    const { act } = await import("react");
    const retry = [...card.querySelectorAll("button")].find((button) => button.textContent === "Reintentar")!;
    await act(async () => { retry.click(); });
    await page.settle(() => Boolean(document.querySelector('[data-testid="business-record-review"]')) && !document.querySelector('[data-testid="receipt-load-error"]'), "the draft loads");
  });

  test("a refusal of access still says so", async () => {
    const page = await mount("/biz?draft=draft-refused", DESKTOP, () => ({ dossier: async () => { throw failure(403, "permission_denied"); } }));
    await page.settle(() => Boolean(document.querySelector('[data-testid="receipt-load-error"]')), "the refusal shows");
    assert.ok(document.querySelector('[data-testid="receipt-load-error"]')?.textContent?.includes("Este registro no está disponible con tu acceso actual."));
    assert.equal(page.api().panel.kind, "draft");
    assert.equal(page.toasts.size, 0);
  });
});

describe("a link to an email the server no longer has", () => {
  for (const viewport of [DESKTOP, PHONE]) {
    test(`${viewport.name}: returns to the Bandeja with the address cleared and one notice`, async () => {
      const page = await mount("/biz?email=email-gone", viewport, () => ({}));
      await page.settle(() => page.api().panel.kind === "inbox", "the dead panel closed onto the Bandeja");
      await page.settle(() => Boolean(page.host.querySelector('[data-testid="reception-preview"]')), "the Bandeja shows");
      await page.quiet();
      assert.ok(document.querySelector('[data-testid="email-record"]') === null, "no stuck email panel");
      assert.ok(document.querySelector('[data-testid="side-drawer"]') === null, "no record tray");
      assert.equal(new URLSearchParams(window.location.search).get("email"), null, window.location.search);
      assert.deepEqual([...page.toasts.values()], ["No encontramos este correo."], "one notice");
      assert.equal(document.querySelectorAll('[data-testid="toast-viewport"] [data-testid="toast"]').length, 1);
      assert.deepEqual(page.asked, ["email-gone"], "a gone email is asked for once");
    });
  }
});

describe("an email link the loaded list does not carry", () => {
  test("asks the server for it and opens it", async () => {
    const page = await mount("/biz?email=email-ferreteria", DESKTOP, (fixture) => ({
      emailDeliveries: async () => (await fixture.emailDeliveries()).filter((item) => item.id !== "email-ferreteria"),
    }));
    await page.settle(() => Boolean(document.querySelector('[data-testid="email-detail"]')), "the email opens");
    assert.equal(page.api().panel.kind, "email");
    assert.equal(new URLSearchParams(window.location.search).get("email"), "email-ferreteria");
    assert.equal(page.toasts.size, 0);
  });

  test("any other failure keeps the panel with the shared retry line, and Reintentar loads it", async () => {
    let down = true;
    const page = await mount("/biz?email=email-ferreteria", DESKTOP, (fixture) => ({
      emailDeliveries: async () => (await fixture.emailDeliveries()).filter((item) => item.id !== "email-ferreteria"),
      emailDelivery: async (id) => {
        if (down) throw failure(500, "internal_error");
        return fixture.emailDelivery(id);
      },
    }));
    await page.settle(() => Boolean(document.querySelector('[data-testid="email-load-error"]')), "the retry line shows");
    const card = document.querySelector('[data-testid="email-load-error"]')!;
    assert.ok(card.querySelector('[role="alert"]')?.textContent?.includes("No pudimos actualizar."), card.textContent ?? "");
    assert.ok(card.querySelector('[data-testid="error-reference"]')?.textContent?.includes("Ref."));
    assert.ok(!page.text().includes("No encontramos este correo."));
    assert.equal(page.api().panel.kind, "email");
    assert.equal(new URLSearchParams(window.location.search).get("email"), "email-ferreteria");
    assert.equal(page.toasts.size, 0, "no notice");
    down = false;
    const { act } = await import("react");
    const retry = [...card.querySelectorAll("button")].find((button) => button.textContent === "Reintentar")!;
    await act(async () => { retry.click(); });
    await page.settle(() => Boolean(document.querySelector('[data-testid="email-detail"]')), "the email loads");
  });
});

// A check of the current record that answers after the person moved on belongs to a panel that is gone:
// even a 404 must not pull them off the place they went to, nor say a record they left is gone.
const DESTINATIONS = [
  { name: "a list", panel: { kind: "transactions" } },
  { name: "another receipt", panel: { kind: "receipt", receiptId: "rcpt-confirmed", list: "transactions" } },
] as const;

function held() {
  let reject: (error: unknown) => void = () => undefined;
  const promise = new Promise<never>((_, fail) => { reject = fail; });
  return { promise, reject };
}

function button(label: string) {
  const found = [...document.querySelectorAll("button")].find((item) => item.textContent === label);
  assert.ok(found, `a ${label} button shows`);
  return found;
}

describe("a receipt check that answers after the person left", () => {
  for (const destination of DESTINATIONS) {
    test(`after moving to ${destination.name}, a late 404 neither moves them nor shows a notice`, async () => {
      let late: ReturnType<typeof held> | null = null;
      const page = await mount("/biz?receipt=rcpt-ferreteria", DESKTOP, (fixture) => ({ receipt: async (id, signal) => {
        if (id === "rcpt-ferreteria" && late) return late.promise;
        const detail = await fixture.receipt(id, signal);
        return id === "rcpt-ferreteria" ? { ...detail, draft_id: null, enterable: false } : detail;
      } }));
      await page.settle(() => [...document.querySelectorAll("button")].some((item) => item.textContent === "Consultar registro actual"), "the check shows");
      const check = button("Consultar registro actual");
      late = held();
      const { act } = await import("react");
      await act(async () => { check.click(); });
      await act(async () => { page.api().openPanel(destination.panel); });
      await act(async () => { late!.reject(failure(404, "receipt_not_found")); });
      await page.quiet();
      assert.equal(page.api().panel.kind, destination.panel.kind, "the person stays where they went");
      if (destination.panel.kind === "receipt") assert.equal((page.api().panel as { receiptId?: string }).receiptId, "rcpt-confirmed");
      assert.equal(page.toasts.size, 0, "no notice about the receipt they left");
    });
  }
});

describe("a draft check that answers after the person left", () => {
  for (const destination of DESTINATIONS) {
    test(`after moving to ${destination.name}, a late 404 neither moves them nor shows a notice`, async () => {
      const { dossierFixtureIds } = await import("@/components/business-app/dossier-fixtures");
      let late: ReturnType<typeof held> | null = null;
      const page = await mount(`/biz?draft=${dossierFixtureIds.ready}`, DESKTOP, (fixture) => ({ dossier: async (id) => {
        if (id !== dossierFixtureIds.ready) return fixture.dossier(id);
        if (late) return late.promise;
        throw failure(500, "internal_error");
      } }));
      await page.settle(() => Boolean(document.querySelector('[data-testid="receipt-load-error"]')), "the retry card shows");
      const retry = button("Reintentar");
      late = held();
      const { act } = await import("react");
      await act(async () => { retry.click(); });
      await act(async () => { page.api().openPanel(destination.panel); });
      await act(async () => { late!.reject(failure(404, "business_record_not_found")); });
      await page.quiet();
      assert.equal(page.api().panel.kind, destination.panel.kind, "the person stays where they went");
      if (destination.panel.kind === "receipt") assert.equal((page.api().panel as { receiptId?: string }).receiptId, "rcpt-confirmed");
      assert.equal(page.toasts.size, 0, "no notice about the draft they left");
    });
  }
});

describe("retrying an email the loaded list does not carry", () => {
  test("asks the server for it again, so its new state shows", async () => {
    let retried = false;
    const page = await mount("/biz?email=email-ferreteria", DESKTOP, (fixture) => ({
      emailDeliveries: async () => (await fixture.emailDeliveries()).filter((item) => item.id !== "email-ferreteria"),
      emailDelivery: async (id) => {
        const delivery = await fixture.emailDelivery(id);
        if (retried) return delivery;
        return { ...delivery, state: "partial", retryable: true, parts: delivery.parts.map((part) => ({ ...part, state: "pending", document_id: null })) };
      },
      retryEmailDelivery: async (id) => { retried = true; return { id }; },
    }));
    const attachment = () => document.querySelector('[data-testid="email-detail"] li')?.textContent ?? "";
    await page.settle(() => attachment().includes("En espera"), "the email opens with its attachment waiting");
    const detail = document.querySelector('[data-testid="email-detail"]')!;
    const retry = [...detail.querySelectorAll("button")].find((item) => item.textContent === "Reintentar")!;
    const { act } = await import("react");
    await act(async () => { retry.click(); });
    await page.settle(() => attachment().includes("Guardado"), "the attachment shows as saved");
    assert.equal(page.api().panel.kind, "email");
  });
});
