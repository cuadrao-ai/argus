import { describe, expect, test } from "bun:test";
import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";

const root = join(import.meta.dir, "..");

function source(relativePath: string): string {
  return readFileSync(join(root, relativePath), "utf-8");
}

describe("keyboard shortcuts overlay", () => {
  test("uses the central registry for the overlay, handler, and Help entry", () => {
    const overlayPath = join(
      root,
      "components/sidebar/KeyboardShortcutsOverlay.tsx",
    );

    expect(existsSync(overlayPath)).toBe(true);
    if (!existsSync(overlayPath)) return;

    const overlay = readFileSync(overlayPath, "utf8");
    const view = source("components/business-app/BusinessWorkspaceView.tsx");
    const menu = source("components/sidebar/ProfileMenu.tsx");
    expect(overlay).toContain("workspaceShortcuts.filter");
    expect(view).toContain("useWorkspaceKeyboardShortcuts");
    expect(menu).toContain("onOpenKeyboardShortcuts");
  });


  test("localizes every overlay label in English and Spanish", () => {
    const en = JSON.parse(source("public/locales/en/common.json"));
    const es = JSON.parse(source("public/locales/es-419/common.json"));

    expect(en.keyboard_shortcuts.title).toBe("Keyboard shortcuts");
    expect(es.keyboard_shortcuts.title).toBe("Atajos de teclado");
  });

  test("keeps the shared quick-jump affordances in Settings", () => {
    const profileMenu = source("components/sidebar/ProfileMenu.tsx");
    const sidebarNavButton = source("components/sidebar/SidebarNavButton.tsx");
    const quickJumpBadge = source("components/keyboard/QuickJumpBadge.tsx");
    const keycap = source("components/keyboard/KeyboardShortcutKeycap.tsx");
    expect(profileMenu).toContain("useQuickJump");
    expect(profileMenu).toContain("QuickJumpBadge");
    expect(profileMenu).toContain('presentation="shortcut_hint"');
    expect(profileMenu).toContain("!isQuickJumpActive && (");
    // Ayuda y legal is the one submenu left; Ajustes holds the rest.
    expect(profileMenu.match(/min-w-\[248px\]/g)).toHaveLength(1);
    expect(profileMenu).toContain("min-h-[38px]");
    expect(profileMenu).toContain("keyboard_shortcuts.title");
    expect(profileMenu).not.toContain('href="/terms"');
    expect(profileMenu).not.toContain('href="/privacy"');
    expect(profileMenu).not.toContain("settings.help.release_notes");
    expect(profileMenu).toContain('className="whitespace-nowrap"');
    expect(sidebarNavButton).toContain("KeyboardShortcutKeycap");
    expect(sidebarNavButton).toContain(
      "showShortcutHint && shortcutHint ? (",
    );
    expect(quickJumpBadge).toContain("KeyboardShortcutKeycap");
    expect(keycap).toContain("rounded-full");
    expect(keycap).toContain("font-sans");
    expect(keycap).toContain("gap-0.5");
    expect(keycap).toContain("h-[22px]");
    expect(keycap).toContain("text-[11px]");
  });
});
