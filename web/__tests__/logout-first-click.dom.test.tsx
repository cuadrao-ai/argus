import assert from "node:assert/strict";
import { afterAll, beforeAll, describe, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import { endedSurface, leaveEndedElsewhere, leaveSession, resetLeavingSession, signedOutLanding, signOutPhase, subscribeSignOutPhase, type LeaveSessionDeps } from "@/lib/logout-flow";
import { openOverlayEntries, recordOverlayEntry, resetOverlayEntries } from "@/lib/overlay-history";

// A real DOM: the Log out control is clicked once and the flow runs from that click.
beforeAll(() => {
  GlobalRegistrator.register({ url: "http://localhost" });
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
});
afterAll(async () => {
  resetLeavingSession();
  await GlobalRegistrator.unregister();
});

type Log = string[];

async function mount(options: { businessBuild: boolean; revocation?: "complete" | "failed"; throws?: boolean; cookieSync?: "cleared" | "failed"; accountDeleted?: LeaveSessionDeps["accountDeleted"] }) {
  const { act } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const log: Log = [];
  const deps = {
    boundary: { beginConversion: () => log.push("beginConversion"), finishConversion: (id: string | null) => log.push(`finishConversion:${id}`) },
    currentUserId: "user-1",
    signOut: async () => {
      log.push("signOut");
      if (options.throws) throw new Error("network");
      return { revocation: options.revocation ?? ("complete" as const), cookieSync: options.cookieSync ?? "cleared" as const };
    },
    clearLocalState: () => log.push("clear"),
    navigate: (href: string) => log.push(`navigate:${href}`),
    businessBuild: options.businessBuild,
    accountDeleted: options.accountDeleted,
  };
  const host = document.createElement("div");
  document.body.appendChild(host);
  const root = createRoot(host);
  await act(async () => {
    root.render(<button type="button" onClick={() => void leaveSession(deps)}>Cerrar sesión</button>);
  });
  const button = host.querySelector("button")!;
  const clickOnce = () => act(async () => { button.click(); await Promise.resolve(); await Promise.resolve(); await Promise.resolve(); });
  return { act, root, clickOnce, log };
}

describe("logout on the first click", () => {
  test("Business build: one click tells the boundary, signs out, clears local state and lands on login", async () => {
    const page = await mount({ businessBuild: true });
    await page.clickOnce();
    assert.deepEqual(page.log, ["beginConversion", "signOut", "clear", "navigate:/?auth=login"]);
    await page.act(async () => page.root.unmount());
  });

  test("build without the Business flag: the same click lands on the old landing page, never on /biz", async () => {
    const page = await mount({ businessBuild: false });
    await page.clickOnce();
    assert.deepEqual(page.log, ["beginConversion", "signOut", "clear", "navigate:/"]);
    assert.equal(signedOutLanding(false), "/");
    assert.equal(signedOutLanding(true), "/?auth=login");
    await page.act(async () => page.root.unmount());
  });

  for (const answer of [{ revocation: "complete" }, { revocation: "failed" }, { cookieSync: "failed" }, { throws: true }] as const) {
    test(`a deleted account with no answer on screen lands on the landing page on a Business build too, whatever the sign-out says (${JSON.stringify(answer)})`, async () => {
      const page = await mount({ businessBuild: true, accountDeleted: { confirmation: null }, ...answer });
      await page.clickOnce();
      assert.deepEqual(page.log, ["beginConversion", "signOut", "clear", "navigate:/"]);
      assert.equal(signedOutLanding(true, true), "/");
      await page.act(async () => page.root.unmount());
    });
  }

  test("a failed revocation stays signed in and says so", async () => {
    const page = await mount({ businessBuild: true, revocation: "failed" });
    await page.clickOnce();
    assert.deepEqual(page.log, ["beginConversion", "signOut", "finishConversion:user-1"]);
    assert.equal(signOutPhase(), "failed");
    await page.act(async () => page.root.unmount());
  });

  test("failed API cookie clearing stays signed in and says so", async () => {
    const page = await mount({ businessBuild: true, cookieSync: "failed" });
    await page.clickOnce();
    assert.deepEqual(page.log, ["beginConversion", "signOut", "finishConversion:user-1"]);
    assert.equal(signOutPhase(), "failed");
    await page.act(async () => page.root.unmount());
  });

  test("a sign-out that throws stays signed in and says so", async () => {
    const page = await mount({ businessBuild: true, throws: true });
    await page.clickOnce();
    assert.deepEqual(page.log, ["beginConversion", "signOut", "finishConversion:user-1"]);
    assert.equal(signOutPhase(), "failed");
    await page.act(async () => page.root.unmount());
  });

  test("a second click after a failed sign-out sends a new sign-out request", async () => {
    const page = await mount({ businessBuild: true, revocation: "failed" });
    await page.clickOnce();
    assert.deepEqual(page.log, ["beginConversion", "signOut", "finishConversion:user-1"]);
    page.log.length = 0;
    await page.clickOnce();
    assert.deepEqual(page.log, ["beginConversion", "signOut", "finishConversion:user-1"]);
    await page.act(async () => page.root.unmount());
  });

  test("a failed sign-out never navigates", async () => {
    const page = await mount({ businessBuild: true, revocation: "failed" });
    await page.clickOnce();
    assert.equal(page.log.includes("clear"), false);
    assert.equal(page.log.some((entry) => entry.startsWith("navigate")), false);
    await page.act(async () => page.root.unmount());
  });

  test("a second click while sign-out is in flight does not send the request again", async () => {
    const { act } = await import("react");
    const { createRoot } = await import("react-dom/client");
    const log: Log = [];
    let release: (value: { revocation: "failed"; cookieSync: "failed" }) => void = () => {};
    const gate = new Promise<{ revocation: "failed"; cookieSync: "failed" }>((resolve) => {
      release = resolve;
    });
    const deps = {
      boundary: { beginConversion: () => log.push("beginConversion"), finishConversion: () => log.push("finishConversion") },
      currentUserId: "user-1",
      signOut: () => {
        log.push("signOut");
        return gate;
      },
      clearLocalState: () => log.push("clear"),
      navigate: (href: string) => log.push(`navigate:${href}`),
      businessBuild: true,
    };
    const host = document.createElement("div");
    document.body.appendChild(host);
    const root = createRoot(host);
    await act(async () => {
      root.render(<button type="button" onClick={() => void leaveSession(deps)}>Cerrar sesión</button>);
    });
    const button = host.querySelector("button")!;
    await act(async () => {
      button.click();
      button.click();
    });
    assert.deepEqual(log, ["beginConversion", "signOut"]);
    await act(async () => {
      release({ revocation: "failed", cookieSync: "failed" });
      await gate;
      await Promise.resolve();
      await Promise.resolve();
    });
    assert.deepEqual(log, ["beginConversion", "signOut", "finishConversion"]);
    assert.equal(log.some((entry) => entry.startsWith("navigate")), false);
    await act(async () => root.unmount());
  });
});

describe("the sign-out phase", () => {
  type Outcome = { revocation: "complete" | "failed"; cookieSync: "cleared" | "failed" };
  function attempt(log: Log, accountDeleted?: LeaveSessionDeps["accountDeleted"]) {
    const signedOut = Promise.withResolvers<Outcome>();
    const left = leaveSession({
      boundary: { beginConversion: () => log.push("beginConversion"), finishConversion: () => log.push("finishConversion") },
      currentUserId: "user-1",
      signOut: () => { log.push("signOut"); return signedOut.promise; },
      clearLocalState: () => log.push("clear"),
      navigate: (href) => log.push(`navigate:${href}`),
      businessBuild: true,
      accountDeleted,
    });
    return { left, answer: signedOut.resolve };
  }
  const turn = () => new Promise((resolve) => setTimeout(resolve, 0));
  /** A deleted account whose confirmation is on screen: what the screen draws, and its way out. */
  function deletedWithConfirmation(log: Log) {
    let close = () => {};
    const flight = attempt(log, { confirmation: (leave) => { close = leave; return "Tu cuenta está eliminada."; } });
    return { ...flight, close: () => close() };
  }

  test("a subscriber hears leaving at the tap, before any sign-out step runs, and it holds until the browser has left", async () => {
    resetLeavingSession();
    const log: Log = [];
    const unsubscribe = subscribeSignOutPhase(() => log.push(`phase:${signOutPhase()}`));
    try {
      assert.equal(signOutPhase(), "idle");
      const { left, answer } = attempt(log);
      assert.deepEqual(log, ["phase:leaving", "beginConversion", "signOut"]);
      answer({ revocation: "complete", cookieSync: "cleared" });
      assert.equal(await left, "left");
      assert.deepEqual(log, ["phase:leaving", "beginConversion", "signOut", "clear", "navigate:/?auth=login"]);
      assert.equal(signOutPhase(), "leaving");
    } finally { unsubscribe(); }
  });

  test("a failed sign-out tells the subscriber the person is back, and the next tap leaves", async () => {
    resetLeavingSession();
    const log: Log = [];
    const unsubscribe = subscribeSignOutPhase(() => log.push(`phase:${signOutPhase()}`));
    try {
      const first = attempt(log);
      first.answer({ revocation: "failed", cookieSync: "cleared" });
      assert.equal(await first.left, "failed");
      assert.deepEqual(log, ["phase:leaving", "beginConversion", "signOut", "finishConversion", "phase:failed"]);
      log.length = 0;
      const second = attempt(log);
      second.answer({ revocation: "complete", cookieSync: "cleared" });
      assert.equal(await second.left, "left");
      assert.deepEqual(log, ["phase:leaving", "beginConversion", "signOut", "clear", "navigate:/?auth=login"]);
    } finally { unsubscribe(); }
  });

  for (const answer of [{ revocation: "complete", cookieSync: "cleared" }, { revocation: "failed", cookieSync: "failed" }] as const) {
    test(`a deleted account's confirmation goes up before any sign-out step runs and holds until the person closes it (sign-out ${answer.revocation})`, async () => {
      resetLeavingSession();
      const log: Log = [];
      const unsubscribe = subscribeSignOutPhase(() => log.push(`phase:${signOutPhase()}`));
      try {
        assert.equal(endedSurface(), null);
        const deleted = deletedWithConfirmation(log);
        assert.deepEqual(log, ["phase:ended", "beginConversion", "signOut"]);
        assert.equal(endedSurface(), "Tu cuenta está eliminada.");
        deleted.answer(answer);
        await turn();
        assert.deepEqual(log, ["phase:ended", "beginConversion", "signOut", "clear"]);
        assert.equal(signOutPhase(), "ended");
        deleted.close();
        deleted.close();
        assert.equal(await deleted.left, "left");
        assert.deepEqual(log, ["phase:ended", "beginConversion", "signOut", "clear", "phase:leaving", "navigate:/"]);
      } finally { unsubscribe(); }
    });
  }

  test("closing the confirmation before the sign-out answers shows the way out at once and leaves when it answers", async () => {
    resetLeavingSession();
    const log: Log = [];
    const unsubscribe = subscribeSignOutPhase(() => log.push(`phase:${signOutPhase()}`));
    try {
      const deleted = deletedWithConfirmation(log);
      endedSurface();
      deleted.close();
      await turn();
      assert.deepEqual(log, ["phase:ended", "beginConversion", "signOut", "phase:leaving"]);
      deleted.answer({ revocation: "complete", cookieSync: "cleared" });
      assert.equal(await deleted.left, "left");
      assert.deepEqual(log, ["phase:ended", "beginConversion", "signOut", "phase:leaving", "clear", "navigate:/"]);
    } finally { unsubscribe(); }
  });

  test("a session that ended somewhere else takes the surface down first and leaves once", () => {
    resetLeavingSession();
    const log: Log = [];
    const unsubscribe = subscribeSignOutPhase(() => log.push(`phase:${signOutPhase()}`));
    try {
      leaveEndedElsewhere(() => log.push("leave"));
      leaveEndedElsewhere(() => log.push("leave"));
      assert.deepEqual(log, ["phase:leaving", "leave"]);
    } finally { unsubscribe(); }
  });

  test("while the session ends here, an ending heard from elsewhere leaves the way out alone", async () => {
    resetLeavingSession();
    const log: Log = [];
    const signingOut = attempt(log);
    leaveEndedElsewhere(() => log.push("leave"));
    signingOut.answer({ revocation: "failed", cookieSync: "cleared" });
    await signingOut.left;
    const deleted = deletedWithConfirmation(log);
    endedSurface();
    leaveEndedElsewhere(() => log.push("leave"));
    assert.equal(log.includes("leave"), false);
    deleted.answer({ revocation: "complete", cookieSync: "cleared" });
    deleted.close();
    await deleted.left;
  });

  test("a failed sign-out is over: a session that then ends somewhere else leaves", async () => {
    resetLeavingSession();
    const log: Log = [];
    const signingOut = attempt(log);
    signingOut.answer({ revocation: "failed", cookieSync: "cleared" });
    await signingOut.left;
    leaveEndedElsewhere(() => log.push("leave"));
    assert.equal(log.at(-1), "leave");
    assert.equal(signOutPhase(), "leaving");
  });

  test("every way out claims the open overlays' history entries, so a closing overlay cannot step back over it", async () => {
    resetLeavingSession();
    resetOverlayEntries();
    try {
      recordOverlayEntry("ajustes");
      leaveEndedElsewhere(() => assert.deepEqual(openOverlayEntries(), []));
      resetLeavingSession();
      const log: Log = [];
      const signingOut = attempt(log);
      recordOverlayEntry("ajustes");
      signingOut.answer({ revocation: "complete", cookieSync: "cleared" });
      await signingOut.left;
      assert.deepEqual(openOverlayEntries(), []);
    } finally { resetOverlayEntries(); }
  });

  test("a screen that stopped listening hears nothing more", async () => {
    resetLeavingSession();
    const log: Log = [];
    subscribeSignOutPhase(() => log.push(`phase:${signOutPhase()}`))();
    const { left, answer } = attempt(log);
    answer({ revocation: "failed", cookieSync: "failed" });
    await left;
    assert.deepEqual(log, ["beginConversion", "signOut", "finishConversion"]);
  });
});

describe("the closed-Business notice", () => {
  const SAYS = "No pudimos cerrar la sesión en este navegador. Inténtalo de nuevo.";

  test("says a sign-out failed, still says so when it comes back, and stops saying so at the next tap", async () => {
    resetLeavingSession();
    const { act } = await import("react");
    const { createRoot } = await import("react-dom/client");
    const { default: i18next } = await import("i18next");
    const { I18nextProvider } = await import("react-i18next");
    const { default: spanish } = await import("@/public/locales/es-419/common.json");
    const { BusinessClosedNotice } = await import("@/components/status/BusinessClosedNotice");
    const i18n = i18next.createInstance();
    await i18n.init({ lng: "es-419", resources: { "es-419": { translation: spanish } }, interpolation: { escapeValue: false } });
    const originalFetch = globalThis.fetch;
    const answer = Promise.withResolvers<Response>();
    globalThis.fetch = (() => answer.promise) as unknown as typeof fetch;
    const host = document.createElement("div");
    document.body.appendChild(host);
    const root = createRoot(host);
    const notice = () => <I18nextProvider i18n={i18n}><BusinessClosedNotice navigate={() => {}} /></I18nextProvider>;
    const alert = () => host.querySelector('[role="alert"]')?.textContent ?? null;
    try {
      await act(async () => root.render(notice()));
      assert.equal(alert(), null);
      await act(async () => {
        await leaveSession({
          boundary: { beginConversion() {}, finishConversion() {} },
          currentUserId: null,
          signOut: async () => ({ revocation: "failed" }),
          clearLocalState() {},
          navigate() {},
          businessBuild: true,
        });
      });
      assert.equal(alert(), SAYS);
      await act(async () => root.render(null));
      await act(async () => root.render(notice()));
      assert.equal(alert(), SAYS);
      await act(async () => host.querySelector("button")!.click());
      assert.equal(signOutPhase(), "leaving");
      assert.equal(alert(), null);
    } finally {
      answer.resolve(Response.json({}, { status: 503 }));
      await act(async () => { for (let turn = 0; turn < 50 && signOutPhase() === "leaving"; turn += 1) await new Promise((resolve) => setTimeout(resolve, 5)); });
      await act(async () => root.unmount());
      host.remove();
      globalThis.fetch = originalFetch;
    }
  });
});
