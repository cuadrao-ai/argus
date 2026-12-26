"use client";

import { useId } from "react";
import { useTranslation } from "react-i18next";
import { currencySymbol, moneyPlaceholder, moneyProblemFromServer, type MoneyProblem } from "@/lib/money-entry";
import { useMoneyEntry, type MoneyInputChange } from "./useMoneyEntry";

export type { MoneyInputChange };

type MoneyInputProps = {
  /** The field's name without the currency; the accessible label adds it. */
  label: string;
  /** ISO code; empty while the user has not chosen one. */
  currency: string;
  /** Canonical dot-decimal value, or null for empty. */
  value: string | null;
  onValueChange: (change: MoneyInputChange) => void;
  allowNegative?: boolean;
  allowZero?: boolean;
  disabled?: boolean;
  /** A backend recording error code such as amount_precision. */
  serverError?: string | null;
  /** Read after the label, such as "Needed"; the visible label cannot reach the input. */
  description?: string | null;
  testId?: string;
  /** No room kept above it, for a field its parent already spaces. */
  flush?: boolean;
  numberOnly?: boolean;
};

export default function MoneyInput({
  label,
  currency,
  value,
  onValueChange,
  allowNegative = false,
  allowZero = false,
  disabled = false,
  serverError = null,
  description = null,
  testId,
  flush = false,
  numberOnly = false,
}: MoneyInputProps) {
  const { t } = useTranslation();
  const id = useId();
  const messageId = `${id}-message`;
  const descriptionId = `${id}-description`;
  const { field, problem, currencyNote } = useMoneyEntry({ currency, allowNegative, allowZero, value, onValueChange });

  const shown = problem ?? moneyProblemFromServer(serverError, currency);
  const symbol = currencySymbol(currency);
  const accessibleLabel = currency
    ? t("money.label", "{{label}} in {{currency}}", { label, currency: symbol === currency ? currency : `${currency} (${symbol})` })
    : label;

  return (
    <div>
      <div
        className={`${flush ? "" : "mt-1.5 "}flex min-h-11 w-full items-center gap-2 rounded-item border bg-white px-3 transition-colors focus-within:ring-[0.125rem] dark:bg-[#141517] ${
          shown
            ? "border-[#9e2f39]/60 focus-within:ring-[#9e2f39]/15 dark:border-[#ec9aa0]/60"
            : "border-[#7d8a84] focus-within:ring-black/10"
        } ${disabled ? "bg-black/[0.03] dark:bg-white/[0.03]" : ""}`}
      >
        {symbol && !numberOnly ? (
          <span aria-hidden="true" className="shrink-0 text-[16px] tabular-nums text-[#56635e] dark:text-white/60">
            {symbol}
          </span>
        ) : null}
        <input
          {...field}
          type="text"
          inputMode="decimal"
          autoComplete="off"
          spellCheck={false}
          className={`min-w-0 flex-1 bg-transparent py-2 text-[16px] tabular-nums text-black outline-none placeholder:text-black/30 disabled:text-black/50 dark:text-white dark:placeholder:text-white/30 ${numberOnly ? "text-right" : ""}`}
          placeholder={moneyPlaceholder(currency)}
          disabled={disabled}
          aria-label={accessibleLabel}
          aria-invalid={shown ? true : undefined}
          aria-describedby={description ? `${descriptionId} ${messageId}` : messageId}
          data-testid={testId}
        />
      </div>
      {description ? (
        <span id={descriptionId} className="sr-only">
          {description}
        </span>
      ) : null}
      <p
        id={messageId}
        aria-live="polite"
        className={
          shown
            ? "mt-1 text-[13px] text-[#9e2f39] dark:text-[#ec9aa0]"
            : currencyNote
              ? "mt-1 text-[13px] text-black/55 dark:text-white/55"
              : ""
        }
      >
        {shown
          ? moneyMessage(shown, t)
          : currencyNote
            ? t("money.same_amount", "Same amount, no conversion.")
            : ""}
      </p>
    </div>
  );
}

type Translate = ReturnType<typeof useTranslation>["t"];

function moneyMessage(problem: MoneyProblem, t: Translate): string {
  switch (problem.code) {
    case "invalid":
      return t("money.invalid", "Use digits and one decimal point.");
    case "decimal_twice":
      return t("money.decimal_twice", "An amount has only one decimal point.");
    case "negative":
      return t("money.negative", "Enter a positive amount.");
    case "grouping":
      return t("money.grouping", "Check the thousands commas, as in 1,250.50.");
    case "decimal_comma":
      return t("money.decimal_comma", "Use a point for decimals, as in 1,250.50.");
    case "precision":
      return problem.digits === 0
        ? t("money.precision_none", "{{currency}} has no decimals.", { currency: problem.currency })
        : t("money.precision", "{{currency}} allows up to {{count}} decimals.", { currency: problem.currency, count: problem.digits });
    case "too_long":
      return t("money.too_long", "Use at most {{count}} digits before the decimal point.", { count: problem.digits });
    case "out_of_range":
      return t("money.out_of_range", "This amount is too large to record.");
    case "ambiguous_currency":
      return t("money.ambiguous_currency", "$ could mean RD$ or US$. Enter the amount without a symbol, or with RD$ or US$.");
    case "currency_mismatch":
      return t("money.currency_mismatch", "This amount is in {{field}}, not {{typed}}.", {
        field: problem.field,
        typed: problem.typed,
      });
    case "zero":
      return t("money.zero", "Enter an amount greater than 0.");
  }
}
