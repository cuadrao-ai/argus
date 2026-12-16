import { businessDay } from "@/lib/business-day";
import { dueDistance } from "@/lib/business-month-close";
import { currencyDigits, currencySymbol } from "@/lib/money-entry";

/**
 * What a value the system does not know looks like: a plain short dash, never the long one.
 * A negative amount keeps its minus sign in front of the number, so a lone dash is never a sign.
 */
export const UNKNOWN_VALUE = "-";

const DECIMAL_AMOUNT = /^(-?)(\d+)(?:\.(\d+))?$/;

/** The server sends null for a Business that keeps its starting name; the reader shows `fallback` in its own language. */
export function formatBusinessName(name: string | null | undefined, fallback: string): string {
  return name?.trim() ? name : fallback;
}

function separators(locale: string): { group: string; decimal: string } {
  try {
    const parts = new Intl.NumberFormat(locale).formatToParts(11111.1);
    return {
      group: parts.find((part) => part.type === "group")?.value ?? ",",
      decimal: parts.find((part) => part.type === "decimal")?.value ?? ".",
    };
  } catch {
    return { group: ",", decimal: "." };
  }
}

function groupDigits(whole: string, group: string): string {
  let grouped = "";
  for (let index = 0; index < whole.length; index += 1) {
    if (index > 0 && (whole.length - index) % 3 === 0) grouped += group;
    grouped += whole[index];
  }
  return grouped;
}

/**
 * Without `decimals` an amount is exact: padded to the currency's digits and never rounded. With it, the
 * amount rounds to that many places, half up on its size, from the decimal text and never through a float.
 * Overview totals pass `decimals: 0`; detail screens pass nothing.
 */
export type AmountOptions = { decimals?: number };

/** An unsigned decimal at `digits` places, rounded half up, the carry moving into the whole part. */
function roundHalfUp(whole: string, fraction: string, digits: number): { whole: string; fraction: string } {
  if (fraction.length <= digits) return { whole, fraction: fraction.padEnd(digits, "0") };
  const kept = BigInt(`${whole}${fraction.slice(0, digits)}`) + (fraction[digits] >= "5" ? BigInt(1) : BigInt(0));
  const text = kept.toString().padStart(digits + 1, "0");
  return { whole: text.slice(0, text.length - digits), fraction: text.slice(text.length - digits) };
}

/** The number alone, for a row under a header that already names the currency. */
export function formatAmount(amount: string | null, currency: string | null, locale: string, options: AmountOptions = {}): string {
  if (amount === null || currency === null) return "";
  const match = DECIMAL_AMOUNT.exec(amount.trim());
  if (!match) return amount;
  const [, sign, rawWhole, rawFraction = ""] = match;
  const digits = options.decimals ?? Math.max(currencyDigits(currency), rawFraction.length);
  const { whole, fraction } = roundHalfUp(rawWhole, rawFraction, digits);
  const { group, decimal } = separators(locale);
  const grouped = groupDigits(whole, group);
  // A rounded amount that reads zero carries no minus sign.
  const signed = options.decimals !== undefined && !/[1-9]/.test(whole + fraction) ? "" : sign;
  return `${signed}${digits > 0 ? `${grouped}${decimal}${fraction}` : grouped}`;
}

/** The saved amount with its currency symbol, which names which dollar it is. */
export function formatMoney(
  amount: string | null,
  currency: string | null,
  locale: string,
  options: AmountOptions = {},
): string {
  if (amount === null || currency === null) return "";
  const match = DECIMAL_AMOUNT.exec(amount.trim());
  if (!match) return `${currency} ${amount}`;
  const number = formatAmount(amount, currency, locale, options);
  const negative = number.startsWith("-");
  return `${negative ? "-" : ""}${currencySymbol(currency)} ${negative ? number.slice(1) : number}`;
}

/**
 * A non-zero amount that whole units would show as 0, rounding half up from the decimal text: an overview total says
 * "menos de RD$ 1" instead, never "RD$ 0".
 */
export function belowOneUnit(amount: string | null): boolean {
  const match = DECIMAL_AMOUNT.exec(amount?.trim() ?? "");
  if (!match) return false;
  const [, , whole, fraction = ""] = match;
  return !/[1-9]/.test(whole) && /[1-9]/.test(fraction) && fraction[0] < "5";
}

/**
 * The one owner of how a month reads in a Business date: it starts with a capital in every language.
 * Not for a month inside a sentence ("22 de noviembre"), which keeps the language's own case.
 */
export function formatDate(date: Date, locale: string, options: Intl.DateTimeFormatOptions): string {
  return new Intl.DateTimeFormat(locale, options).formatToParts(date)
    .map(({ type, value }) => type === "month" ? value.charAt(0).toLocaleUpperCase(locale) + value.slice(1) : value).join("");
}

/** A day as "4 Nov 2026". */
export function formatDay(day: string | null, locale: string): string {
  if (!day) return "";
  const date = new Date(`${day.slice(0, 10)}T12:00:00`);
  if (Number.isNaN(date.getTime())) return day;
  return formatDate(date, locale, { day: "numeric", month: "short", year: "numeric" });
}

export function formatTimestamp(iso: string, locale: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return formatDate(date, locale, { day: "numeric", month: "short", year: "numeric", hour: "numeric", minute: "2-digit" });
}

/** Relative wording ("hace 3 días") holds under this many days; after it a date reads better. */
export const RELATIVE_WINDOW_DAYS = 7;
const DAY_MS = 86_400_000;

/** "12 Oct", with the year only when it is not this year. */
function shortDate(date: Date, locale: string, now: Date): string {
  const year = date.getFullYear() === now.getFullYear() ? {} : { year: "numeric" as const };
  return formatDate(date, locale, { day: "numeric", month: "short", ...year });
}

/** A `YYYY-MM-DD` day as "12 Oct", with the year only when it is not the Business's year. */
export function formatShortDay(day: string, locale: string, now = new Date()): string {
  const date = new Date(`${day.slice(0, 10)}T12:00:00`);
  if (Number.isNaN(date.getTime())) return day;
  const year = day.slice(0, 4) === businessDay(now).slice(0, 4) ? {} : { year: "numeric" as const };
  return formatDate(date, locale, { day: "numeric", month: "short", ...year });
}

/**
 * A span of days as "Ene" to "Dic 2025", or "Ene" to "21 Oct 2026": the month
 * alone where the span starts on its first day or ends on its last, and the
 * year once when both ends share it. `to` is null when one label says it all.
 */
export function formatDaySpan(from: string, to: string, locale: string): { from: string; to: string | null } {
  const day = (value: string) => new Date(`${value.slice(0, 10)}T00:00:00Z`);
  const [start, end] = [day(from), day(to)];
  if (Number.isNaN(start.getTime()) || Number.isNaN(end.getTime())) return { from, to };
  const label = (date: Date, withDay: boolean, withYear: boolean) =>
    formatDate(date, locale, { timeZone: "UTC", month: "short", ...(withDay ? { day: "numeric" as const } : {}), ...(withYear ? { year: "numeric" as const } : {}) });
  const startsMonth = start.getUTCDate() === 1;
  const endsMonth = new Date(end.getTime() + DAY_MS).getUTCDate() === 1;
  const sameYear = start.getUTCFullYear() === end.getUTCFullYear();
  const sameMonth = sameYear && start.getUTCMonth() === end.getUTCMonth();
  if (sameMonth && ((startsMonth && endsMonth) || start.getTime() === end.getTime())) return { from: label(end, !endsMonth || !startsMonth, true), to: null };
  return { from: label(start, !startsMonth, !sameYear), to: label(end, !endsMonth, true) };
}

export function isRelativeTimestamp(iso: string, now: Date): boolean {
  return Math.abs(Date.parse(iso) - now.getTime()) < RELATIVE_WINDOW_DAYS * DAY_MS;
}

/** "hace 15 minutos", "ayer", "hace 3 días" under seven days; "12 Oct" from then on. */
export function formatRelativeTime(iso: string | null, locale: string, now = new Date()): string {
  if (!iso) return "";
  const date = new Date(iso);
  const then = date.getTime();
  if (Number.isNaN(then)) return "";
  const elapsed = then - now.getTime();
  if (!isRelativeTimestamp(iso, now)) return shortDate(date, locale, now);
  const minutes = Math.round(elapsed / 60_000);
  const rtf = new Intl.RelativeTimeFormat(locale, { numeric: "auto" });
  if (Math.abs(minutes) < 60) return rtf.format(minutes, "minute");
  const hours = Math.round(minutes / 60);
  if (Math.abs(hours) < 24) return rtf.format(hours, "hour");
  return rtf.format(Math.trunc(elapsed / DAY_MS), "day");
}

/** A calendar day against today: "hoy", "ayer", "hace 3 días", "en 2 días" under seven days; "12 Oct" from then on. */
export function formatRelativeDay(day: string, today: string, locale: string): string {
  const at = (value: string) => Date.UTC(Number(value.slice(0, 4)), Number(value.slice(5, 7)) - 1, Number(value.slice(8, 10)));
  const days = Math.round((at(day) - at(today)) / DAY_MS);
  if (Number.isNaN(days)) return day;
  if (Math.abs(days) >= RELATIVE_WINDOW_DAYS) return formatShortDay(day, locale, new Date(`${today}T12:00:00`));
  return new Intl.RelativeTimeFormat(locale, { numeric: "auto" }).format(days, "day");
}

export type Lateness = { tone: "overdue" | "today" | "upcoming"; text: string };

/** A pending document's due day against today, in calendar days: "30 días tarde", "vence hoy", "vence en 8 días". Null when the day is not a calendar day. */
export function formatLateness(dueOn: string, today: string, t: (key: string, options: { count?: number; defaultValue: string }) => string): Lateness | null {
  const distance = dueDistance(dueOn, today);
  if (!distance) return null;
  if (distance.direction === "past") return { tone: "overdue", text: t("business.month_close.late_days", { count: distance.days, defaultValue: "{{count}} days late" }) };
  if (distance.direction === "today") return { tone: "today", text: t("business.month_close.due_today", { defaultValue: "due today" }) };
  return { tone: "upcoming", text: t("business.month_close.due_in_days", { count: distance.days, defaultValue: "due in {{count}} days" }) };
}

export type PeriodKey = "this_month" | "last_month" | "this_year" | "last_30_days" | "all" | "custom";
/** `to` null means "through today by the server's clock": the API fills it. */
export type Period = { key: PeriodKey; from: string; to: string | null };
export const PERIOD_PRESETS: PeriodKey[] = ["this_month", "last_month", "last_30_days", "all"];
/** "All" starts before any receipt this product can hold. */
export const ALL_FROM = "2000-01-01";

export type WholePeriodKey = "this_month" | "last_month" | "this_year";
const WHOLE_PERIOD_KEYS: readonly WholePeriodKey[] = ["this_month", "last_month", "this_year"];

/** The one definition of a whole period: the days the server resolves for that report kind. */
export function wholePeriod(key: WholePeriodKey, today: string): { from: string; to: string } {
  const [year, month] = today.split("-").map(Number);
  const day = (y: number, m: number, d: number) => new Date(Date.UTC(y, m, d)).toISOString().slice(0, 10);
  if (key === "this_year") return { from: day(year, 0, 1), to: day(year, 12, 0) };
  const shift = key === "this_month" ? 0 : -1;
  return { from: day(year, month - 1 + shift, 1), to: day(year, month + shift, 0) };
}

/** The whole period a range is exactly, if it is one. */
export function wholePeriodKeyOf(range: { from: string; to: string }, today: string): WholePeriodKey | null {
  return WHOLE_PERIOD_KEYS.find((key) => { const whole = wholePeriod(key, today); return whole.from === range.from && whole.to === range.to; }) ?? null;
}

/** A confirmed range as the page's period: a whole period by its name, any other range as custom. */
export function namedPeriod(range: { from: string; to: string }, today: string): Period {
  const key = wholePeriodKeyOf(range, today);
  return { key: key ?? "custom", ...range };
}

export function periodRange(key: PeriodKey, now = new Date()): Period {
  const today = businessDay(now);
  if (key === "all") return { key, from: ALL_FROM, to: null };
  if (key === "custom" || key === "last_30_days") {
    const [year, month, day] = today.split("-").map(Number);
    const utcDay = (y: number, m: number, d: number) => new Date(Date.UTC(y, m, d)).toISOString().slice(0, 10);
    if (key === "custom") return { key, from: utcDay(year, month - 1, 1), to: today };
    return { key, from: utcDay(year, month - 1, day - 29), to: null };
  }
  return { key, ...wholePeriod(key, today) };
}


/** The month a day falls in, as a title: "Octubre de 2026". */
export function formatMonthYear(day: string, locale: string): string {
  return formatDate(new Date(`${day}T12:00:00`), locale, { month: "long", year: "numeric" });
}

/** A range the person typed; both days are required and in order. */
export function customPeriod(from: string, to: string): Period | null {
  const day = /^\d{4}-\d{2}-\d{2}$/;
  if (!day.test(from) || !day.test(to) || from > to) return null;
  return { key: "custom", from, to };
}

/** The first period filter whose range holds `day`, if any does. */
export function periodContaining(day: string, now = new Date()): PeriodKey | null {
  const keys: PeriodKey[] = ["this_month", "last_month", "last_30_days"];
  return (
    keys.find((key) => {
      const { from, to } = periodRange(key, now);
      return from <= day && day <= (to ?? businessDay(now));
    }) ?? null
  );
}

/** A currency's own name in the reader's language, as a list beside its ISO code says it: "Peso dominicano". */
export function currencyName(code: string, locale: string): string {
  try {
    const name = new Intl.DisplayNames([locale], { type: "currency" }).of(code) ?? code;
    return `${name.charAt(0).toLocaleUpperCase(locale)}${name.slice(1)}`;
  } catch {
    return code;
  }
}
