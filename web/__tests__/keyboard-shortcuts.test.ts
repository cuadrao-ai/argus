import { describe, expect, test } from "bun:test";
import { isKeyboardShortcutHintModifierActive, keyboardShortcutHintDisplay, quickJumpHintDisplay, quickJumpIndexForEvent } from "../lib/keyboard-shortcuts";

describe("workspace keyboard hints", () => {
  test("formats the sidebar and quick-jump hints on both platforms", () => {
    expect(keyboardShortcutHintDisplay("omnisearch", true)).toBe("⌘K");
    expect(keyboardShortcutHintDisplay("omnisearch", false)).toBe("Ctrl+K");
    expect(keyboardShortcutHintDisplay("open_settings", true)).toBe("⌘⇧;");
    expect(keyboardShortcutHintDisplay("open_settings", false)).toBe("Ctrl⇧;");
    expect(quickJumpHintDisplay(1, true)).toBe("⌘⌥1");
    expect(quickJumpHintDisplay(9, false)).toBe("Ctrl+Shift+9");
  });

  test("reveals shortcut hints while the platform primary modifier is held", () => {
    expect(
      isKeyboardShortcutHintModifierActive(
        {
          key: "Meta",
          code: "MetaLeft",
          metaKey: true,
          ctrlKey: false,
          shiftKey: false,
          altKey: false,
          repeat: false,
        },
        true,
      ),
    ).toBe(true);
    expect(
      isKeyboardShortcutHintModifierActive(
        {
          key: "Control",
          code: "ControlLeft",
          metaKey: false,
          ctrlKey: true,
          shiftKey: false,
          altKey: false,
          repeat: false,
        },
        false,
      ),
    ).toBe(true);
    expect(
      isKeyboardShortcutHintModifierActive(
        {
          key: "AltGraph",
          code: "AltRight",
          metaKey: false,
          ctrlKey: true,
          shiftKey: false,
          altKey: true,
          repeat: false,
        },
        false,
      ),
    ).toBe(false);
  });

  test("matches quick-jump digits by code across shifted layouts", () => {
    expect(
      quickJumpIndexForEvent(
        {
          key: "1",
          code: "Digit1",
          metaKey: true,
          ctrlKey: false,
          shiftKey: false,
          altKey: true,
          repeat: false,
        },
        true,
      ),
    ).toBe(0);
    expect(
      quickJumpIndexForEvent(
        {
          key: "@",
          code: "Digit2",
          metaKey: false,
          ctrlKey: true,
          shiftKey: true,
          altKey: false,
          repeat: false,
        },
        false,
      ),
    ).toBe(1);
    expect(
      quickJumpIndexForEvent(
        {
          key: "@",
          code: "Digit2",
          metaKey: false,
          ctrlKey: true,
          shiftKey: true,
          altKey: true,
          repeat: false,
        },
        false,
      ),
    ).toBeNull();
  });

  test("ignores auto-repeat for quick-jump digits", () => {
    expect(
      quickJumpIndexForEvent(
        {
          key: "1",
          code: "Digit1",
          metaKey: true,
          ctrlKey: false,
          shiftKey: false,
          altKey: true,
          repeat: true,
        },
        true,
      ),
    ).toBeNull();
  });
});
