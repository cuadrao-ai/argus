import { describe, expect, test } from "bun:test";
import { existsSync, readFileSync } from "node:fs";
import assert from "node:assert/strict";
import { join } from "node:path";
const root = join(import.meta.dir, "..");

describe("Argus Alpha frontend contract", () => {
  test("legacy collections and strategies surfaces are removed", () => {
    for (const file of ["components/views/CollectionsView.tsx", "components/chat/CollectionPicker.tsx", "components/views/StrategiesView.tsx"]) {
      expect(existsSync(join(root, file))).toBe(false);
    }
  });

  test("sidebar logo swap preserves toggle behavior and archives the legacy mark", () => {
    const sidebar = readFileSync(
      join(root, "components/sidebar/SidebarHeader.tsx"),
      "utf-8",
    );
    const logo = readFileSync(join(root, "components/ArgusLogo.tsx"), "utf-8");
    const legacyPath = join(root, "components/ArgusLogoLegacy.tsx");
    const faviconPath = join(root, "app/favicon.ico");

    expect(sidebar).toContain("onClick={onToggle}");
    expect(sidebar).toContain(
      '<PanelLeft className="h-5 w-5 text-black/60 dark:text-white/60" />',
    );
    // One brand on every surface: the approved Cuadrao mark in both themes, never the Argus mark.
    assert.ok(sidebar.includes("<CuadraoMark size={32}") && !sidebar.includes("ArgusLogo") && !sidebar.includes("useConversationSurface"));
    const mark = readFileSync(join(root, "components/CuadraoMark.tsx"), "utf-8");
    assert.ok(mark.includes('src="/brand/cuadrao-mark-light.svg"') && mark.includes('src="/brand/cuadrao-mark-dark.svg"'));
    expect(existsSync(legacyPath)).toBe(true);
    expect(existsSync(faviconPath)).toBe(true);

    const legacy = existsSync(legacyPath)
      ? readFileSync(legacyPath, "utf-8")
      : "";
    const favicon = existsSync(faviconPath)
      ? readFileSync(faviconPath)
      : Buffer.from([]);
    expect(legacy).toContain("Outer Portal - The Sandbox / Gateway");
    expect(legacy).toContain(
      '<circle cx="12" cy="15" r="1.5" fill="currentColor" />',
    );
    expect(favicon.length).toBeGreaterThan(1024);
    expect([...favicon.subarray(0, 4)]).toEqual([0, 0, 1, 0]);
    expect(logo).toContain("argus-angular-a-mark");
    expect(logo).toContain("vtracer-t120-polygon");
    expect(logo).toContain('viewBox="0 0 473 447"');
    expect(logo).toContain('fill="currentColor"');
    expect(logo).not.toContain("Outer Portal - The Sandbox / Gateway");
    expect(logo).not.toContain('stroke="currentColor"');
  });

  test("Spanish is always registered with the enabled languages", () => {
    const languages = readFileSync(
      join(root, "lib/language-features.ts"),
      "utf-8",
    );
    const i18n = readFileSync(join(root, "lib/i18n.ts"), "utf-8");

    expect(languages).toContain('code: "es-419"');
    expect(i18n).toContain("ENABLED_LANGUAGE_CODES");
  });

  test("feedback dialog provides rich feedback surfaces", () => {
    const dialog = readFileSync(
      join(root, "components/feedback/FeedbackDialog.tsx"),
      "utf-8",
    );

    expect(dialog).toContain("FeedbackType");
    expect(dialog).toContain("bugTitle");
    expect(dialog).toContain("steps");
    expect(dialog).toContain("expected");
    expect(dialog).toContain("actual");
    expect(dialog).toContain("includeConversationContext");
    expect(dialog).toContain("ChevronDown");
    expect(dialog).not.toContain("attachmentCount");
    expect(dialog).not.toContain("Paperclip");
    expect(dialog).not.toContain("type=\"file\"");
    expect(dialog).not.toContain("attachments_with_count");
    expect(dialog).not.toContain("Maximum 5 files");
    expect(dialog).toContain("General Feedback");
    expect(dialog).toContain("Report a Bug");
    expect(dialog).toContain("Request a Feature");
    expect(dialog).toContain("Include approved context from this conversation");
    expect(dialog).toContain("hasConversationContext");
    expect(dialog).toContain('event.key === "Escape"');
    expect(dialog).toContain('document.addEventListener("keydown"');
    expect(dialog).toContain('type === "bug"');
    expect(dialog).toContain('const title = "Provide feedback";');
    expect(dialog).toContain('"File a bug report."');
    expect(dialog).toContain('"Share feedback about your Cuadrao experience."');
    expect(dialog).toContain('"What worked well in this response?"');
    expect(dialog).toContain('"What should be improved in this response?"');
    expect(dialog).toContain(
      "Approved conversation identifiers will be included. The transcript is not attached.",
    );
    expect(dialog).toContain(
      "No conversation transcript or contact information is attached.",
    );
    expect(dialog).toContain("Learn more");
    expect(dialog).not.toContain("Provide positive feedback");
    expect(dialog).not.toContain("Provide negative feedback");
    expect(dialog).not.toContain(
      "File a bug report, request a feature, or send general feedback.",
    );
    expect(dialog).not.toContain(
      "Tell us what made this response land or miss.",
    );
    expect(dialog).not.toContain("ThumbsUp");
    expect(dialog).not.toContain("ThumbsDown");

    const en = JSON.parse(
      readFileSync(join(root, "public/locales/en/common.json"), "utf-8"),
    );
    const es = JSON.parse(
      readFileSync(join(root, "public/locales/es-419/common.json"), "utf-8"),
    );
    for (const locale of [en, es]) {
      expect(locale.feedback).not.toHaveProperty("attachments");
      expect(locale.feedback).not.toHaveProperty("attachments_with_count");
      expect(locale.feedback).not.toHaveProperty("attach_files");
      expect(locale.feedback).not.toHaveProperty("attach_files_feature");
      expect(locale.feedback).not.toHaveProperty("max_files");
    }
  });

  test("profile menu is isolated from sidebar hover expansion", () => {
    const sidebar = readFileSync(
      join(root, "components/sidebar/BusinessSidebar.tsx"),
      "utf-8",
    );
    const profileMenu = readFileSync(
      join(root, "components/sidebar/ProfileMenu.tsx"),
      "utf-8",
    );

    expect(profileMenu).toContain('import { createPortal } from "react-dom"');
    expect(profileMenu).toContain("data-profile-menu-surface");
    expect(profileMenu).toContain("handleSubmenuToggle");
    expect(profileMenu).toContain("createPortal(menu, document.body)");
    expect(sidebar).toContain("isPointerInsideSidebarRef");
    expect(sidebar).toContain("if (isProfileMenuOpen) return");
  });

  test("profile modal leaves the language to Ajustes and keeps the in-app deletion command", () => {
    const profileMenu = readFileSync(
      join(root, "components/sidebar/ProfileMenu.tsx"),
      "utf-8",
    );
    const languageFeatures = readFileSync(
      join(root, "lib/language-features.ts"),
      "utf-8",
    );
    const deleteRequestDialog = readFileSync(
      join(root, "components/settings/AccountDeletionConfirm.tsx"),
      "utf-8",
    );
    const detailsDialog = readFileSync(
      join(root, "components/sidebar/ProfileDetailsDialog.tsx"),
      "utf-8",
    );
    const api = readFileSync(join(root, "lib/argus-api.ts"), "utf-8");
    const en = readFileSync(
      join(root, "public/locales/en/common.json"),
      "utf-8",
    );
    const es = readFileSync(
      join(root, "public/locales/es-419/common.json"),
      "utf-8",
    );

    expect(languageFeatures).toContain("languageDisplayAbbreviation");
    expect(languageFeatures).toContain("localeForLanguage");
    // Perfil no longer repeats the language shortcut; Idioma de la app lives
    // in Ajustes. The menu still keeps the deletion command's language.
    expect(detailsDialog).not.toContain("ENABLED_LANGUAGES");
    expect(detailsDialog).not.toContain("argus-profile-language-trigger");
    expect(profileMenu).toContain("localeForLanguage");
    // Lane 6: the delete button runs the deletion command; with the command
    // off (404) it falls back to the support ticket. Success or in_progress
    // signs out on the result; Done leaves. See account-deletion-api.test.ts.
    // Cuenta confirms in the pane (#1495); the menu keeps the deletion
    // command's language and ends the session on its result.
    expect(deleteRequestDialog).toContain("requestAccountDeletion(profileLanguage)");
    expect(profileMenu).toContain("profileLanguage: currentLanguage");
    expect(profileMenu).toContain("onLogout();");
    expect(deleteRequestDialog).toContain(
      "settings.profile.request_deletion.in_progress",
    );
    expect(deleteRequestDialog).not.toContain("useModalSurface");
    expect(detailsDialog).toContain("useModalSurface");
    expect(profileMenu).not.toContain("settings.profile.language_save_error");
    expect(detailsDialog).not.toContain(
      "overflow-hidden rounded-[10px] border border-black/5 bg-black/[0.015]",
    );
    expect(profileMenu).not.toContain('profile?.language ?? "en"');
    expect(api).toContain('"account_deletion_request"');
    const deletionApi = readFileSync(
      join(root, "lib/account-deletion-api.ts"),
      "utf-8",
    );
    expect(deletionApi).toContain('"/account/delete"');
    expect(deletionApi).toContain("JSON.stringify({ confirm: true })");
    expect(deletionApi).toContain('type: "account_deletion_request"');
    expect(deletionApi).toContain('code === "account_deletion_incomplete"');
    expect(deleteRequestDialog).toContain(
      "settings.profile.request_deletion.requested",
    );
    expect(deleteRequestDialog).toContain(
      "settings.profile.delete_account",
    );
    expect(deleteRequestDialog).toContain(
      "settings.profile.request_deletion.unavailable",
    );
    expect(deleteRequestDialog).toContain('state === "unavailable" ? <DeletionSupportLink /> : null');
    expect(en).not.toContain('"title": "Delete your account?"');
    expect(en).toContain(
      "Permanently delete your Cuadrao account and your data.",
    );
    expect(en).toContain('"body": "We delete your account and your personal data. This can\'t be undone."');
    expect(en).toContain("Your account is deleted. You're signed out.");
    expect(en).toContain("Your account is being deleted. You're signed out now");
    expect(en).not.toContain('"shared_plans"');
    expect(en).not.toContain("Support will follow up by email.");
    expect(es).not.toContain('"title": "¿Eliminar tu cuenta?"');
    expect(es).toContain(
      "Elimina para siempre tu cuenta de Cuadrao y tus datos.",
    );
    expect(es).toContain('"body": "Borramos tu cuenta y tus datos personales, y no se puede deshacer."');
    expect(es).toContain("Tu cuenta está eliminada. Ya cerraste sesión.");
    expect(es).toContain("Estamos eliminando tu cuenta.");
  });

  test("Ajustes groups Preferencias and Controles de datos; the menu keeps Ayuda y legal", () => {
    const profileMenu = readFileSync(
      join(root, "components/sidebar/ProfileMenu.tsx"),
      "utf-8",
    );
    const registry = readFileSync(
      join(root, "components/sidebar/ProfileSettingsPanels.tsx"),
      "utf-8",
    );
    const settingsWindow = readFileSync(
      join(root, "components/settings/SettingsWindow.tsx"),
      "utf-8",
    );
    const en = readFileSync(
      join(root, "public/locales/en/common.json"),
      "utf-8",
    );
    const es = readFileSync(
      join(root, "public/locales/es-419/common.json"),
      "utf-8",
    );
    const enCatalog = JSON.parse(en);
    const esCatalog = JSON.parse(es);

    const legalStart = profileMenu.indexOf('{activeSubmenu === "help"');
    expect(legalStart).toBeGreaterThan(-1);
    const legalBlock = profileMenu.slice(legalStart);
    expect(profileMenu).toContain('openModal("settings-window")');
    expect(profileMenu).not.toContain('{activeSubmenu === "data"');
    expect(profileMenu).not.toContain('{activeSubmenu === "settings"');

    expect(en).toContain('"title": "Data Controls"');
    expect(en).toContain('"title": "Preferences"');
    expect(en).toContain('"title": "Help & Legal"');
    expect(es).toContain('"title": "Controles de datos"');
    expect(es).toContain('"title": "Preferencias"');
    expect(es).toContain('"title": "Ayuda y legal"');

    expect(registry).toContain('settings: ["settings.app.title", "Preferences"]');
    expect(registry).toContain('data: ["settings.data.title", "Data Controls"]');
    for (const label of ["settings.app.appearance", "settings.app.language", "settings.app.sidebar"]) {
      expect(registry).toContain(`label: ["${label}"`);
    }
    // Seguridad and Eliminar cuenta live in the one Cuenta section (#1495).
    expect(registry).toContain('label: ["settings.account.title"');
    expect(settingsWindow).not.toContain("settings.profile.delete_account");
    expect(settingsWindow).not.toContain("onDeleteAccount");
    expect(settingsWindow).not.toContain("cursor-not-allowed");
    expect(settingsWindow).not.toContain("settings.app.security");
    expect(legalBlock).toContain("keyboard_shortcuts.title");
    expect(legalBlock).toContain("landing.terms");
    expect(legalBlock).toContain("settings.help.privacy");
    expect(legalBlock).not.toContain('href="/terms"');
    expect(legalBlock).not.toContain('href="/privacy"');
    expect(legalBlock).not.toContain("settings.help.release_notes");
    expect(enCatalog.settings.help).not.toHaveProperty("release_notes");
    expect(esCatalog.settings.help).not.toHaveProperty("release_notes");
    expect(profileMenu).not.toContain('href="/terms"');
    expect(profileMenu).not.toContain('href="/privacy"');
  });

  test("profile menu does not offer delete all conversations", () => {
    const api = readFileSync(join(root, "lib/argus-api.ts"), "utf-8");
    const sidebar = readFileSync(
      join(root, "components/sidebar/BusinessSidebar.tsx"),
      "utf-8",
    );
    const profileMenu = readFileSync(
      join(root, "components/sidebar/ProfileMenu.tsx"),
      "utf-8",
    );
    const en = readFileSync(
      join(root, "public/locales/en/common.json"),
      "utf-8",
    );
    const es = readFileSync(
      join(root, "public/locales/es-419/common.json"),
      "utf-8",
    );

    expect(api).not.toContain("deleteAllConversations");
    expect(profileMenu).not.toContain("onDeleteAllConversations");
    expect(profileMenu).not.toContain("delete_all_conversations");
    expect(
      readFileSync(join(root, "components/settings/AccountSettings.tsx"), "utf-8"),
    ).toContain("settings.profile.delete_account");
    expect(sidebar).not.toContain("deleteAllConversations");
    expect(sidebar).not.toContain("delete_all_confirm");
    expect(en).not.toContain("delete_all_");
    expect(es).not.toContain("delete_all_");
    expect(es).toContain("Eliminar cuenta");
  });

  test("interactive controls expose pointer cursor affordance globally", () => {
    const globals = readFileSync(join(root, "app/globals.css"), "utf-8");

    expect(globals).toContain("button:not(:disabled)");
    expect(globals).toContain('[role="button"]:not([aria-disabled="true"])');
    expect(globals).toContain("a[href]");
    expect(globals).toContain("label[for]");
    expect(globals).toContain("cursor: pointer;");
    expect(globals).toContain("button:disabled");
    expect(globals).toContain('[aria-disabled="true"]');
    expect(globals).toContain("cursor: not-allowed;");
  });

  test("account recovery and session controls expose localized dedicated surfaces", () => {
    const forgot = join(root, "app/auth/forgot-password/page.tsx");
    const recovery = join(root, "app/auth/recovery/page.tsx");
    const security = join(root, "app/account/security/page.tsx");
    const recoveryRoute = join(root, "app/api/auth/recovery/route.ts");
    const authForm = readFileSync(
      join(root, "components/auth/AuthForm.tsx"),
      "utf-8",
    );
    const en = JSON.parse(
      readFileSync(join(root, "public/locales/en/common.json"), "utf-8"),
    );
    const es = JSON.parse(
      readFileSync(join(root, "public/locales/es-419/common.json"), "utf-8"),
    );

    expect(authForm).toContain("/auth/forgot-password");
    expect(existsSync(forgot)).toBe(true);
    expect(existsSync(recovery)).toBe(true);
    expect(existsSync(security)).toBe(true);
    expect(existsSync(recoveryRoute)).toBe(true);
    expect(en.auth.recovery.generic_sent).toBeTruthy();
    expect(es.auth.recovery.generic_sent).toBeTruthy();
    expect(en.account_security.sessions.sign_out_others).toBeTruthy();
    expect(es.account_security.sessions.sign_out_others).toBeTruthy();
    expect(en.common.confirm).toBe("Confirm");
    expect(es.common.confirm).toBe("Confirmar");
    expect(en.account_security.session_check_unavailable).toBeTruthy();
    expect(es.account_security.session_check_unavailable).toBeTruthy();
  });

  test("Ajustes' Security row navigates to account security and closes the window", () => {
    const menu = readFileSync(
      join(root, "components/sidebar/ProfileMenu.tsx"),
      "utf-8",
    );
    const cuenta = readFileSync(
      join(root, "components/settings/AccountSettings.tsx"),
      "utf-8",
    );
    const en = JSON.parse(
      readFileSync(join(root, "public/locales/en/common.json"), "utf-8"),
    );
    const es = JSON.parse(
      readFileSync(join(root, "public/locales/es-419/common.json"), "utf-8"),
    );

    // Cuenta's whole Seguridad row is the link; leaving closes Ajustes first (#1495).
    expect(menu).toContain("onLeave: (href) => navigateFromOverlay(href, closeSettingsWindow)");
    expect(cuenta).toContain('<a href="/account/security" onClick={leaveWith(onLeave)}');
    expect(en.settings.data.security).toBeTruthy();
    expect(es.settings.data.security).toBeTruthy();
  });

  test("landing redirects authenticated sessions straight into the workspace", () => {
    const page = readFileSync(join(root, "app/page.tsx"), "utf-8");

    expect(page).toContain("await getMe()");
    expect(page).toContain("router.replace(postAuthPath())");
    expect(page).toContain("skipAuthenticatedRedirect");
    expect(page).toContain("<CuadraoLockup width={268} />");
  });

  test("landing front door adapts signup and login inline", () => {
    const page = readFileSync(join(root, "app/page.tsx"), "utf-8");
    const authForm = readFileSync(
      join(root, "components/auth/AuthForm.tsx"),
      "utf-8",
    );

    const sharedField = readFileSync(join(root, "components/ui/FormField.tsx"), "utf-8");
    expect(authForm).toContain("<PasswordField");
    expect(authForm).toContain("EyeClosed");
    expect(sharedField).toContain('type={shown ? "text" : "password"}');
    expect(sharedField).toContain("auth.password.show");
    expect(sharedField).toContain("auth.password.hide");
    expect(page).toContain("signupWithEmail");
    expect(page).toContain("loginWithEmail");
    expect(page).toContain('type AuthMode = "signup" | "login"');
    expect(page).toContain("onModeChange={updateAuthMode}");
    expect(authForm).toContain("acceptanceLinks(i18n.language)");
    expect(page).not.toContain('href="/terms"');
    expect(page).not.toContain('href="/privacy"');
    expect(page).not.toContain('const authHref = "/chat"');
    expect(page).not.toContain("href={authHref}");
    expect(page).not.toContain('href="/login"');
    expect(page).not.toContain('href="#"');
  });

  test("auth exits return to the clean front door", () => {
    const chat = readFileSync(
      join(root, "components/business-app/BusinessWorkspaceView.tsx"),
      "utf-8",
    );

    expect(existsSync(join(root, "app/chat/page.tsx"))).toBe(false);
    expect(chat).toContain("leaveSession(");
    expect(chat).not.toContain('window.location.href = "/?auth=login"');
    expect(chat).not.toContain('window.location.href = "/login"');
  });

  test("ordinary logout leaves only after provider revocation and clears private state", () => {
    const chat = readFileSync(join(root, "components/business-app/BusinessWorkspaceView.tsx"), "utf-8");
    const flow = readFileSync(join(root, "lib/logout-flow.ts"), "utf-8");
    expect(chat).toContain("synchronizeBusinessAccount(null)");
    expect(flow).toContain('result.revocation === "failed"');
    expect(flow.indexOf('return "failed"')).toBeLessThan(flow.indexOf("deps.clearLocalState()"));
    expect(flow).toContain("finishConversion(deps.currentUserId)");
    expect(flow.indexOf("deps.clearLocalState()")).toBeLessThan(
      flow.indexOf("deps.navigate(signedOutLanding(deps.businessBuild, Boolean(deps.accountDeleted)))"),
    );
    const closedHome = readFileSync(join(root, "components/status/BusinessClosedNotice.tsx"), "utf-8");
    expect(closedHome).toContain('useSignOutPhase() === "failed"');
    expect(closedHome).toContain('t("settings.logout_error")');
    expect(closedHome).toContain("mailto:${supportEmail}");
  });

  test("front door auth states stay interactive during auth entry", () => {
    const page = readFileSync(join(root, "app/page.tsx"), "utf-8");

    expect(page).toContain(
      'authMode === "signup" ||\n    authMode === "login"',
    );
    expect(page).toContain('params.get("preview") === "true"');
  });

  test("no settings surface offers a subscription", () => {
    // The only subscription section lived in the unreachable full-page view.
    expect(existsSync(join(root, "components/views/SettingsView.tsx"))).toBe(
      false,
    );
  });

  test("sidebar keeps Business search", () => {
    const sidebar = readFileSync(join(root, "components/sidebar/BusinessSidebar.tsx"), "utf-8");
    expect(sidebar).toContain("{showSearch && (");
    expect(sidebar).toContain("onClick={onOpenSearch}");
  });

  test("strategies view is no longer shipped", () => {
    expect(
      existsSync(join(root, "components/views/StrategiesView.tsx")),
    ).toBe(false);
  });

  test("apiFetch does not leak request options to the console", () => {
    const api = readFileSync(join(root, "lib/argus-api.ts"), "utf-8");
    expect(api).not.toContain("[argus-api] Fetching");
  });
});
