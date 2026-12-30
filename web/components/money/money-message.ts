import type { TFunction } from "i18next";
import type { MoneyProblem } from "@/lib/money-entry";

/** Why a number field refused what was typed. */
export function moneyMessage(problem: MoneyProblem, t: TFunction): string {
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
