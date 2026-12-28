import type { NavGlyph } from "./nav-glyphs";

type BusinessScreen = Readonly<{
  kind: NavGlyph["name"];
  label: string;
  phoneTab: boolean;
  /** The number key that opens it; Facturación has none, so the others keep theirs. */
  digit?: number;
}>;

const SCREENS: readonly BusinessScreen[] = [
  { kind: "overview", label: "business.nav.overview", phoneTab: true, digit: 1 },
  { kind: "inbox", label: "business.nav.inbox", phoneTab: true, digit: 2 },
  { kind: "transactions", label: "business.nav.transactions", phoneTab: true, digit: 3 },
  { kind: "invoicing", label: "business.invoicing_preview.title", phoneTab: true },
  { kind: "activity", label: "business.nav.activity", phoneTab: false, digit: 4 },
];

/** The screens in their one order, for the side menu, the phone tabs and the number keys. */
export function businessScreens({ invoicing }: { invoicing: boolean }): readonly BusinessScreen[] {
  return SCREENS.filter((screen) => screen.kind !== "invoicing" || invoicing);
}
