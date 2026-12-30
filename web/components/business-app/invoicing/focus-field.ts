import { useCallback, useLayoutEffect, useState } from "react";
import { prefersReducedMotion } from "@/components/ui/spring";

const CONTROL = "input,textarea,[role=combobox],button:not([tabindex='-1'])";

/** The id of the control that holds a field, by the name that the server gives to the field. The ITBIS of a line has two names and one control. */
export const controlId = (field: string) => `invoice-${field.replace(/^(items|customer_input)\./, "").replace(/\.tax$/, ".tax_treatment").replaceAll(".", "-").replace(/_([a-z])/g, (_, letter: string) => letter.toUpperCase())}`;
/** Gives the focus to a field: to its own control, or to the first one of a group of buttons. */
export function focusField(field: Element | null | undefined): boolean {
  const control = field?.matches(CONTROL) ? field : field?.querySelector(CONTROL);
  if (!(control instanceof HTMLElement)) return false;
  control.focus();
  return true;
}
/** Takes the person to the first answer that is missing or wrong. */
export const focusInvalid = (within: ParentNode | null): boolean => focusField(within?.querySelector('[aria-invalid="true"],[data-invalid]'));

/** Gives the focus to a control as soon as the change that draws it is on the page. */
export function useFocusNext(): (id: string) => void {
  const [next, setNext] = useState<{ id: string } | null>(null);
  useLayoutEffect(() => { if (next) document.getElementById(next.id)?.focus(); }, [next]);
  return useCallback(id => setNext({ id }), []);
}

/** Brings into view what a tap opened under it. */
export function reveal(opened: Element | null): void {
  opened?.scrollIntoView?.({ block: "nearest", behavior: prefersReducedMotion() ? "auto" : "smooth" });
}
