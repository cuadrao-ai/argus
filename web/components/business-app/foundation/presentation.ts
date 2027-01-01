export const CANVAS = "#F7F5EE";
export const LOADING_TRACK = "#7d8a84";
export const MUTED_TEXT = "#56635e";
export const CONFIRM_ACTION = "#9e2f39";
export const ATTENTION_INK = "#9e2f39";
/** The one keyboard focus ring for every Business button, dialogs included. */
export const FOCUS_RING =
  "focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--cuadrao-green)]";

function channel(hex: string, index: number): number {
  const value = Number.parseInt(hex.slice(1 + index * 2, 3 + index * 2), 16) / 255;
  return value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4;
}

function luminance(hex: string): number {
  return 0.2126 * channel(hex, 0) + 0.7152 * channel(hex, 1) + 0.0722 * channel(hex, 2);
}

export function contrastRatio(foreground: string, background: string): number {
  const lighter = Math.max(luminance(foreground), luminance(background));
  const darker = Math.min(luminance(foreground), luminance(background));
  return (lighter + 0.05) / (darker + 0.05);
}

/** The hover of every red action, pill or menu row. */
export const dangerHoverLook = "hover:bg-[#f6dfe0]/50 dark:hover:bg-[#ec9aa0]/10";

export const TOAST_INK = "text-[#172b26] dark:text-white";
export const TOAST_CARD = `bg-white ${TOAST_INK} shadow-[0_3px_8px_var(--tw-shadow-color)] shadow-black/10 dark:bg-[#26292c] dark:shadow-black/40`;
const TOAST_HAIRLINE = "border-[#DCE0DA] dark:border-white/[.12]";
export const TOAST_TONES = {
  success: { ink: "text-[#2f5a49] dark:text-[#8fcbb0]", border: TOAST_HAIRLINE },
  info: { ink: "text-[#56635e] dark:text-white/70", border: TOAST_HAIRLINE },
  error: { ink: "text-[#9e2f39] dark:text-[#ec9aa0]", border: "border-[#9e2f39]/35 dark:border-[#ec9aa0]/40" },
} as const;
