"use client";

import { useTranslation } from "react-i18next";
import { formatAmount, formatDate, UNKNOWN_VALUE } from "../business-format";
import { currencySymbol } from "@/lib/money-entry";
import { validIsoDate } from "./invoice-draft";
import styles from "./invoicing-preview.module.css";

export function useInvoiceWords() {
  const { t, i18n } = useTranslation();
  return { word: (key: string, values?: Record<string, string | number>) => t(`business.invoicing_preview.${key}`, values), t, locale: i18n.language };
}
type Money = { currency: string; numberOnly?: boolean };
/** A number is cents; a string is the server's exact amount. */
const moneyText = (amount: number | string, { currency, numberOnly }: Money, locale: string) => `${numberOnly ? "" : `${currencySymbol(currency)} `}${formatAmount(typeof amount === "string" ? amount : (amount / 100).toFixed(2), currency, locale)}`;
export function InvoiceMoney({ amount, ...money }: Money & { amount: number | string }) {
  const { locale } = useInvoiceWords();
  return <span className="cuadrao-amount whitespace-nowrap tabular-nums">{moneyText(amount, money, locale)}</span>;
}
/** An amount, or «-» while nobody knows it. «-» takes the room of `was`, the amount that showed before it, so nothing moves when they take turns. */
export function InvoiceAmount({ amount, was = null, ...money }: Money & { amount: number | string | null; was?: number | string | null }) {
  const { locale } = useInvoiceWords();
  if (amount !== null) return <InvoiceMoney amount={amount} {...money} />;
  return was === null ? UNKNOWN_VALUE : <span className={`${styles.room} tabular-nums`} data-room={moneyText(was, money, locale)}><span>{UNKNOWN_VALUE}</span></span>;
}
export function InvoiceDate({ date }: { date: string }) {
  const { locale } = useInvoiceWords();
  return <>{validIsoDate(date) ? formatDate(new Date(`${date}T12:00:00Z`), locale, { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" }) : "-"}</>;
}
