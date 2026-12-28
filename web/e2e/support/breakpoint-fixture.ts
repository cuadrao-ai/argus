import type { Page, Route } from "@playwright/test";

export type Language = "en" | "es-419";
export type Theme = "dark" | "light";

const USER_ID = "breakpoint-user";
/** The server's answer for a person who already accepted the Business consent screen. */
export function fulfillAcceptedBusinessConsent(route: Route) {
  const version = new URL(route.request().url()).searchParams.get("version") ?? "";
  return route.fulfill({ json: { version, accepted_at: "2026-10-18T12:00:00.000Z" } });
}

function json(route: Route, body: unknown, status = 200) {
  return route.fulfill({
    status,
    contentType: "application/json",
    body: JSON.stringify(body),
  });
}

export async function installBreakpointFixture(
  page: Page,
  options: {
    language?: Language;
    theme?: Theme;
    emptyChat?: boolean;
    consent?: "accepted" | "required";
    /** Whether the account ever saved its language. Default true; false leaves the row default. */
    languageChosen?: boolean;
    whatsappSettings?: boolean;
    personalInvitationsEnabled?: boolean;
    publicSignup?: boolean;
  } = {},
): Promise<void> {
  const language = options.language ?? "en";
  const theme = options.theme ?? "dark";
  const consent = options.consent ?? "accepted";
  const languageChosen = options.languageChosen ?? true;
  const isSpanish = language === "es-419";

  await page.addInitScript(
    ([lang, storedTheme]) => {
      if (window.top !== window.self) return;
      window.localStorage.setItem("i18nextLng", lang);
      window.localStorage.setItem("argus:sidebar_mode", "expanded");
      window.localStorage.setItem("argus-theme", storedTheme);
    },
    [language, theme],
  );
  await page.route("**/api/v1/**", async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname;

    if (path.endsWith("/api/v1/business/consent") && consent === "accepted") {
      return fulfillAcceptedBusinessConsent(route);
    }

    if (path.endsWith("/api/v1/me")) {
      return json(route, {
        user: {
          id: USER_ID,
          email: "alexandra.breakpoint@example.com",
          username: "alexandra-breakpoint",
          /* Long enough to truncate in a 390px profile row on purpose. */
          display_name: "Alexandra Featherstonehaugh",
          language,
          locale: isSpanish ? "es-419" : "en-US",
          onboarding: {
            completed: true,
            stage: "completed",
            language_confirmed: languageChosen,
            primary_goal: null,
          },
        },
        account_kind: "registered",
        capabilities: {
          can_create_additional_conversation: true,
          can_manage_conversation: true,
          can_save_decision: true,
          can_manage_account: true,
          can_use_omnisearch: true,
          can_search_current_workspace: true,
          can_use_grounded_discovery: true,
          can_submit_feedback: true,
        },
        public_account_access_enabled: options.publicSignup ?? false,
        personal_invitations_enabled: options.personalInvitationsEnabled ?? false,
        whatsapp_settings: options.whatsappSettings ?? false,
        /* No guide card dismissed yet, so every Business guide shows. */
        dismissed_guide_cards: [],
      });
    }

    if (path.endsWith("/starter-prompts")) {
      return json(route, { prompts: [] });
    }

    return json(route, {});
  });
}

/**
 * Chrome that is either dev-only or non-deterministic, and would otherwise make
 * every capture differ from the last one by a few bytes.
 */
export const FREEZE_CSS = `
  nextjs-portal { display: none !important; }
  /* DevModeBadge renders only under NEXT_PUBLIC_MOCK_AUTH, which is exactly how
     these captures run, so without this it floats over the transcript in every
     capture and sits inside every committed baseline while never shipping to a
     user. It carries no attribute of its own, so it is matched through the
     button it owns. */
  div:has(> button[aria-label="Show dev tools"]),
  div:has(> button[aria-label="Hide dev tools"]) { display: none !important; }
  *, *::before, *::after {
    animation: none !important;
    transition: none !important;
    animation-duration: 0s !important;
    transition-duration: 0s !important;
    scroll-behavior: auto !important;
  }
  /* The caret blink is native rather than a CSS animation, so the rule above
     does not stop it. */
  * { caret-color: transparent !important; }
`;
