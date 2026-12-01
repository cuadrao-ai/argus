/** The Business's calendar: the zone the server reads its `today` in. */
export const BUSINESS_TIME_ZONE = "America/Santo_Domingo";

/**
 * The Business's day at an instant, as `YYYY-MM-DD`. The server's `today` is the clock; this stands in for it only
 * until a response carries one, so the device's own calendar never names the day.
 */
export function businessDay(at: Date = new Date()): string {
  const parts = new Intl.DateTimeFormat("en-US", { timeZone: BUSINESS_TIME_ZONE, year: "numeric", month: "2-digit", day: "2-digit" }).formatToParts(at);
  const part = (type: Intl.DateTimeFormatPartTypes) => parts.find((item) => item.type === type)?.value ?? "";
  return `${part("year")}-${part("month")}-${part("day")}`;
}
