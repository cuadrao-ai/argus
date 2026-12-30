"use client";

import { useRef, useState, type FocusEvent, type MouseEvent, type PointerEvent, type ReactNode } from "react";
import lines from "@cuadrao/shared/invoice-lines.json";
import { moneyMessage } from "@/components/money/money-message";
import { useMoneyEntry } from "@/components/money/useMoneyEntry";
import { FormField } from "@/components/ui/FormField";
import { currencySymbol, moneyPlaceholder, type MoneyProblem } from "@/lib/money-entry";
import { useInvoiceWords } from "./invoice-display";
import { LINE_LIMITS } from "./invoice-words";

const { whole_digits, decimals, max_quantity } = lines.numbers;
const LIMITS = {
  amount: { wholeDigits: whole_digits, decimals, message: "error_price" },
  quantity: { wholeDigits: String(max_quantity).length, decimals, quantity: true, message: "error_quantity" },
} as const;

/** Selects the whole value when the focus comes, so the next key replaces it. WebKit places its caret when the tap that brought the focus ends, so that end does nothing. */
function useWholeOnFocus() {
  const arriving = useRef(false);
  return {
    onPointerDown: ({ currentTarget }: PointerEvent<HTMLInputElement>) => { arriving.current = currentTarget !== document.activeElement; },
    onFocus: ({ currentTarget }: FocusEvent<HTMLInputElement>) => currentTarget.setSelectionRange(0, currentTarget.value.length),
    onMouseUp: (event: MouseEvent<HTMLInputElement>) => { if (arriving.current) event.preventDefault(); arriving.current = false; },
  };
}

type NumberFieldProps = {
  kind: keyof typeof LIMITS;
  id: string;
  label: ReactNode;
  currency: string;
  /** A plain number: the commas are only on the screen. */
  value: string;
  onChange: (value: string) => void;
  onBlur?: () => void;
  /** What is wrong with the value. It waits while a refused key has something to say. */
  error: string | null;
  /** Grows each time that somebody asks to go on, so `error` has the last word. */
  attempt: number;
  readOnly?: boolean;
  /** The class of a message that stands beside the field's own block. */
  noteApart?: string;
};
/** A quantity or an amount of an invoice: only numbers land in it, and it says why when something else is typed. */
export default function InvoiceNumberField({ kind, id, label, currency, value, onChange, onBlur, error, attempt, readOnly, noteApart }: NumberFieldProps) {
  const { word, t } = useInvoiceWords();
  const { message, ...limits } = LIMITS[kind], unit = kind === "amount" ? currency : "";
  const { field, problem, holdsNumber, dismiss } = useMoneyEntry({ ...limits, currency: unit, allowNegative: false, allowZero: true, value: value || null, onValueChange: next => onChange(next.value ?? "") });
  const [seen, setSeen] = useState(attempt), whole = useWholeOnFocus();
  if (seen !== attempt) { setSeen(attempt); dismiss(); }
  const why = (refused: MoneyProblem) => refused.code === "precision" || refused.code === "too_long" ? word(message, LINE_LIMITS) : refused.code === "negative" ? t("money.invalid") : moneyMessage(refused, t);
  // A save that is on its way holds what the field had when it left.
  const leave = () => { if (readOnly) return; field.onBlur(); if (holdsNumber) dismiss(); onBlur?.(); };
  return <FormField {...field} {...(kind === "quantity" ? whole : null)} id={id} label={label} inputMode="decimal" autoComplete="off" readOnly={readOnly} inputPrefix={currencySymbol(unit) || undefined} placeholder={unit && moneyPlaceholder(unit)}
    reserveMessages={[]} noteApart={noteApart} alertOnError error={problem ? why(problem) : error} onBlur={leave} />;
}
