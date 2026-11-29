import { z } from "zod";

export const resendCooldownCode = "business_invite_resend_cooldown";
const capMessages = {
  business_invite_daily_cap_reached: "business_access.resend_daily_cap",
  business_invite_send_cap_reached: "business_access.resend_send_cap",
} as const;

type ResendCap = keyof typeof capMessages;

export const resendRefusalSchema = z.union([z.literal(resendCooldownCode), z.enum(Object.keys(capMessages) as [ResendCap, ...ResendCap[]])]);
export type ResendRefusal = z.infer<typeof resendRefusalSchema>;

/** Wording for the two caps; a cooldown continues to use the existing timer. */
export function resendCapMessage(code: ResendRefusal | null | undefined) {
  return code && code !== resendCooldownCode ? capMessages[code] : undefined;
}

/** Read the server's typed reason; a status or Retry-After alone is not an invitation limit. */
export function readResendRefusal(error: unknown) {
  if (!error || typeof error !== "object" || !("code" in error)) return null;
  const parsed = resendRefusalSchema.safeParse(error.code);
  if (!parsed.success) return null;
  const seconds = "retryAfterSeconds" in error ? error.retryAfterSeconds : undefined;
  return { code: parsed.data, seconds: typeof seconds === "number" ? seconds : 0 };
}
