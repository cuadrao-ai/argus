import { isEmailOtp } from "./email-otp-contract";
import { confirmSignupWithEmail, loginWithEmail } from "./argus-api";
import { browserAuthGeneration } from "./browser-auth-generation";
import { acquirePasswordAuthCaptchaToken } from "./auth-captcha";
import { parseRetryAfterDelaySeconds } from "./retry-after";

export class EmailOtpError extends Error {
  constructor(
    readonly code: "otp_rejected" | "otp_expired" | "otp_transient" | "too_many_requests" | "captcha_unavailable",
    readonly retryAfterSeconds?: number,
  ) {
    super(code);
    this.name = "EmailOtpError";
  }
}

export class EmailOtpRejectedError extends EmailOtpError {
  constructor() {
    super("otp_rejected");
    this.name = "EmailOtpRejectedError";
  }
}

type ServiceError = {
  message: string;
  code?: string;
  status?: number;
  retryAfterSeconds?: number;
};

function safeError(error: unknown): EmailOtpError {
  if (error instanceof EmailOtpError) return error;
  if (typeof error !== "object" || error === null) return new EmailOtpError("otp_transient");
  const code = "code" in error ? error.code : undefined;
  const status = "status" in error && typeof error.status === "number" ? error.status : undefined;
  if (code === "captcha_unavailable" || code === "captcha_failed") return new EmailOtpError("captcha_unavailable");
  if (status === 429 || code === "over_email_send_rate_limit" || code === "over_request_rate_limit") {
    const delay = "retryAfterSeconds" in error ? error.retryAfterSeconds : undefined;
    return new EmailOtpError("too_many_requests", typeof delay === "number" && Number.isFinite(delay) && delay >= 0 ? delay : undefined);
  }
  if (code === "otp_expired") return new EmailOtpError("otp_expired");
  if (status && status >= 400 && status < 500) return new EmailOtpRejectedError();
  return new EmailOtpError("otp_transient");
}

export function normalizeEmailOtp(value: string): string | null {
  const digits = value.replace(/\s+/g, "");
  return isEmailOtp(digits) ? digits : null;
}

type SignupConfirmationInput = { email: string; code: string; password: string };
type ConfirmationOptions = { signal?: AbortSignal; requestTimeoutMs?: number };

export async function confirmSignupEmail(
  input: SignupConfirmationInput,
  options: ConfirmationOptions = {},
  confirm: (input: SignupConfirmationInput, options: ConfirmationOptions) => Promise<unknown> = confirmSignupWithEmail,
  login: typeof loginWithEmail = loginWithEmail,
): Promise<void> {
  const email = input.email.trim();
  const code = normalizeEmailOtp(input.code);
  if (!code || !email) throw new EmailOtpRejectedError();
  const generation = browserAuthGeneration();
  try {
    options.signal?.throwIfAborted();
    await confirm({ email, code, password: input.password }, options);
  } catch (error) {
    const failure = safeError(error);
    if (failure.code === "otp_transient" && !options.signal?.aborted && generation === browserAuthGeneration()) {
      try {
        const result = await login({ email, password: input.password }, { signal: options.signal });
        if (result.session?.access_token && result.session.refresh_token) return;
      } catch {
        // Keep the code step's outcome, not the fallback login's error.
      }
    }
    throw failure;
  }
}

export type EmailResendAcceptance = { retryAfterSeconds?: number };
type SignupResender = (input: { email: string; type: "signup" }) => Promise<EmailResendAcceptance & { error: ServiceError | null }>;

async function sendSignupConfirmation(input: { email: string; type: "signup" }): Promise<EmailResendAcceptance & { error: ServiceError | null }> {
  const origin = process.env.NEXT_PUBLIC_SUPABASE_URL;
  const key = process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY;
  if (!origin || !key) throw new EmailOtpError("otp_transient");
  const captchaToken = await acquirePasswordAuthCaptchaToken();
  const response = await fetch(`${origin.replace(/\/$/, "")}/auth/v1/resend`, {
    method: "POST",
    headers: { apikey: key, "Content-Type": "application/json" },
    body: JSON.stringify({ ...input, gotrue_meta_security: { captcha_token: captchaToken } }),
    credentials: "omit",
    cache: "no-store",
    signal: AbortSignal.timeout(15_000),
  });
  const parsedDelay = parseRetryAfterDelaySeconds(response.headers.get("Retry-After"));
  const retryAfterSeconds = parsedDelay !== null && parsedDelay >= 0 ? parsedDelay : undefined;
  if (response.ok) return { error: null, retryAfterSeconds };
  const body: unknown = await response.json().catch(() => null);
  const code = body && typeof body === "object" && "code" in body && typeof body.code === "string" ? body.code : undefined;
  return { error: { message: "confirmation_request_failed", status: response.status, code, retryAfterSeconds } };
}

export async function resendSignupEmail(
  input: { email: string },
  send: SignupResender = sendSignupConfirmation,
): Promise<EmailResendAcceptance> {
  const email = input.email.trim();
  if (!email || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) throw new EmailOtpRejectedError();
  try {
    const result = await send({ email, type: "signup" });
    if (result.error) throw safeError(result.error);
    return { retryAfterSeconds: result.retryAfterSeconds };
  } catch (error) {
    throw safeError(error);
  }
}
