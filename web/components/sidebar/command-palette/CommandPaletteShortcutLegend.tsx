"use client";

import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { KeyboardShortcutKeycap } from "@/components/keyboard/KeyboardShortcutKeycap";
import { isKeyboardShortcutHintModifierActive } from "@/lib/keyboard-shortcuts";

export function useCommandPaletteShortcutLegend() {
  const [isModifierActive, setIsModifierActive] = useState(false);
  const [isHovered, setIsHovered] = useState(false);
  useEffect(() => {
    const nextUsesCommandKey = /Mac|iPhone|iPad|iPod/.test(navigator.userAgent);
    const update = (event: KeyboardEvent) =>
      setIsModifierActive(
        isKeyboardShortcutHintModifierActive(event, nextUsesCommandKey),
      );
    const clear = () => setIsModifierActive(false);
    document.addEventListener("keydown", update);
    document.addEventListener("keyup", update);
    window.addEventListener("blur", clear);
    return () => {
      document.removeEventListener("keydown", update);
      document.removeEventListener("keyup", update);
      window.removeEventListener("blur", clear);
    };
  }, []);
  return {
    isVisible: isHovered && isModifierActive,
    actionRegionProps: {
      onMouseEnter: () => setIsHovered(true),
      onMouseLeave: () => setIsHovered(false),
    },
  };
}

export function CommandPaletteShortcutLegend({ compact = false }: { compact?: boolean }) {
  const { t } = useTranslation();
  return (
    <div
      className={`hidden min-w-0 items-center font-medium text-black/70 md:flex dark:text-white/70 ${
        compact ? "gap-2 text-[11px]" : "gap-4 text-[12px]"
      }`}
      data-command-palette-shortcut-legend
    >
      <ShortcutAction
        compact={compact}
        label={t("command_palette.shortcut_legend.go", "Go")}
        shortcut="↵"
      />
    </div>
  );
}

function ShortcutAction({
  compact,
  label,
  shortcut,
}: {
  compact: boolean;
  label: string;
  shortcut: string;
}) {
  return (
    <span
      className={`inline-flex shrink-0 items-center whitespace-nowrap ${
        compact ? "gap-1" : "gap-1.5"
      }`}
      data-command-palette-shortcut-action
    >
      <span>{label}</span>
      <KeyboardShortcutKeycap
        className={`!h-6 !min-w-0 !rounded-md !border !border-black/10 !bg-black/[0.025] !text-[11px] !text-black/55 dark:!border-white/12 dark:!bg-white/[0.06] dark:!text-white/65 ${
          compact ? "!px-1.5" : "!px-2"
        }`}
      >
        {shortcut}
      </KeyboardShortcutKeycap>
    </span>
  );
}
