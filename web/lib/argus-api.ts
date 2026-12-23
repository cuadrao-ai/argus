import { identityPictureRequest, type PictureTransport } from "./identity-upload";
import { browserAuthGeneration, browserLogoutGeneration, invalidateBrowserAuth, requireBrowserAuthGeneration } from "./browser-auth-generation";
import { clearBusinessSelectionOnSignOut, synchronizeBusinessAccount } from "./business-grant";
import { getSupabaseClient } from "./supabase-client";
import {
  accountLanguage,
  normalizeEnabledLanguage,
  type ArgusLocale,
} from "./language-features";
import type { PersonAppearanceKind } from "./account-types";
import type { AvatarTheme } from "./avatar-theme";
import { acquirePasswordAuthCaptchaToken } from "./auth-captcha";
import { PASSWORD_AUTH_REQUEST_TIMEOUT_MS, postPasswordAuth } from "./password-auth-request";
import { attributionBody } from "./landing-intent";
import {
  apiFetch,
  apiFetchNoContent,
  unauthenticatedApiFetch,
} from "./argus-api-transport";

export { apiFetch, unauthenticatedApiFetch } from "./argus-api-transport";
type AuthSessionPayload = {
  access_token?: string;
  refresh_token?: string;
  expires_in?: number;
};

export type AuthResponsePayload = {
  session?: AuthSessionPayload | null;
  user?: Record<string, unknown> | null;
};

export type ApiLanguage = "en" | "es-419";

export function normalizeApiLanguage(language?: string | null): ApiLanguage {
  return normalizeEnabledLanguage(language);
}

/**
 * Formats an ISO timestamp as a human-readable relative date string.
 * Returns "today", "yesterday", or a short locale date string.
 */
export function formatRelativeDate(
  isoString: string,
  labels: { today: string; yesterday: string },
  locale: string = "en-US",
): string {
  const date = new Date(isoString);
  const now = new Date();
  const todayStart = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const yesterdayStart = new Date(todayStart);
  yesterdayStart.setDate(yesterdayStart.getDate() - 1);

  if (date >= todayStart) return labels.today;
  if (date >= yesterdayStart) return labels.yesterday;

  return date.toLocaleDateString(locale, {
    month: "long",
    day: "numeric",
    year: "numeric",
  });
}

export async function persistBrowserSession(payload: AuthResponsePayload) {
  const session = payload.session;
  if (!session?.access_token || !session.refresh_token) {
    return;
  }
  const supabase = getSupabaseClient();
  if (!supabase) {
    return;
  }
  const logoutGeneration = browserLogoutGeneration();
  const { data, error } = await supabase.auth.setSession({
    access_token: session.access_token,
    refresh_token: session.refresh_token,
  });
  if (error) {
    throw error;
  }
  if (logoutGeneration !== browserLogoutGeneration()) throw new Error("Browser session changed");
  synchronizeBusinessAccount(data?.session?.user.id ?? null);
}

// ─── Profile ──────────────────────────────────────────────────────────────────

export type ProfilePatch = {
  language?: "en" | "es-419";
  locale?: ArgusLocale;
  display_name?: string;
  /** Empty clears it, which is how a user opts out of being addressed by name. */
  preferred_name?: string | null;
  appearance_kind?: PersonAppearanceKind;
  avatar_theme?: AvatarTheme;
  /** ISO 3166-1 alpha-2; null clears it, and a user with none sends no location. */
  country?: string | null;
  /** ISO 4217; null goes back to the currency the country implies. */
  currency_override?: string | null;
  table_density?: "compacto" | "normal" | "amplio";
};

type ProfileResponse = UserResponse & { photo_url?: string | null; photo_version?: string | null; picture_transport?: PictureTransport };

/** The account shell and editors share one profile snapshot. */
function readAccount({ photo_url, photo_version, picture_transport, ...response }: ProfileResponse): UserResponse {
  return { ...response, user: { ...response.user, language: accountLanguage(response.user), photo_url: photo_url ?? null, photo_version: photo_version ?? null, picture_transport } };
}

export async function getMe(expectedUserId?: string) {
  return readAccount(await apiFetch<ProfileResponse>("/me", { expectedUserId }));
}

export async function patchMe(patch: ProfilePatch) {
  return readAccount(
    await apiFetch<ProfileResponse>("/me", {
      method: "PATCH",
      body: JSON.stringify(patch),
    }),
  );
}

export async function putMyPhoto(picture: Blob, expectedUserId: string) {
  const { query, headers, body } = identityPictureRequest(picture, {
    mode: "fill", zoom: 1, x: 0, y: 0,
  });
  return readAccount(await apiFetch<ProfileResponse>(`/me/photo?${query}`, {
    method: "PUT", headers, body, expectedUserId,
  }));
}

export function deleteMyPhoto(expectedUserId: string) {
  return apiFetchNoContent("/me/photo", { method: "DELETE", expectedUserId });
}

// ─── Auth ─────────────────────────────────────────────────────────────────────

export async function signupWithEmail(payload: {
  email: string;
  password: string;
  language: ApiLanguage;
  display_name?: string | null;
}) {
  const generation = browserAuthGeneration();
  const captchaToken = await acquirePasswordAuthCaptchaToken();
  const response = await unauthenticatedApiFetch<AuthResponsePayload>("/auth/signup", {
    method: "POST",
    body: JSON.stringify({
      ...payload,
      captcha_token: captchaToken,
      ...attributionBody(),
    }),
  });
  requireBrowserAuthGeneration(generation);
  await persistBrowserSession(response);
  return { response, needsEmailConfirmation: !response.session };
}

export async function confirmSignupWithEmail(
  payload: { email: string; code: string; password: string },
  options?: { signal?: AbortSignal; requestTimeoutMs?: number },
) {
  const generation = browserAuthGeneration();
  const callerSignal = options?.signal;
  callerSignal?.throwIfAborted();
  const controller = new AbortController();
  const abortFromCaller = () => controller.abort(callerSignal?.reason);
  callerSignal?.addEventListener("abort", abortFromCaller, { once: true });
  const timer = setTimeout(() => controller.abort(), options?.requestTimeoutMs ?? PASSWORD_AUTH_REQUEST_TIMEOUT_MS);
  let response: AuthResponsePayload;
  try {
    response = await unauthenticatedApiFetch<AuthResponsePayload>("/auth/signup/confirm", {
      method: "POST", body: JSON.stringify(payload), signal: controller.signal,
    });
    controller.signal.throwIfAborted();
  } finally {
    clearTimeout(timer);
    callerSignal?.removeEventListener("abort", abortFromCaller);
  }
  requireBrowserAuthGeneration(generation);
  if (!response.session?.access_token || !response.session.refresh_token) {
    throw new Error("Confirmation did not return a session");
  }
  await persistBrowserSession(response);
  return response;
}

export async function loginWithEmail(
  payload: {
    email: string;
    password: string;
  },
  options?: { requestTimeoutMs?: number; signal?: AbortSignal },
) {
  const generation = browserAuthGeneration();
  options?.signal?.throwIfAborted();
  const captchaToken = await acquirePasswordAuthCaptchaToken();
  options?.signal?.throwIfAborted();
  const response = await postPasswordAuth<AuthResponsePayload>(
    "/auth/login",
    { ...payload, captcha_token: captchaToken },
    options?.requestTimeoutMs,
    options?.signal,
  );
  options?.signal?.throwIfAborted();
  requireBrowserAuthGeneration(generation);
  await persistBrowserSession(response);
  return response;
}

export async function clearArgusSessionCookies() {
  return unauthenticatedApiFetch<{ success: boolean }>("/auth/logout", {
    method: "POST",
  });
}

export type CurrentBrowserLogoutResult = {
  revocation: "complete" | "failed";
  cookieSync: "cleared" | "failed";
};

export async function synchronizeCurrentBrowserLogout<T>(
  revokeCurrentSession: () => Promise<{ error: unknown | null }>,
  clearCookies: () => Promise<T>,
): Promise<CurrentBrowserLogoutResult> {
  const [revocation, cookieSync] = await Promise.allSettled([
    Promise.resolve().then(revokeCurrentSession),
    Promise.resolve().then(clearCookies),
  ]);
  return {
    revocation:
      revocation.status === "fulfilled" && !revocation.value.error
        ? "complete"
        : "failed",
    cookieSync: cookieSync.status === "fulfilled" ? "cleared" : "failed",
  };
}

export async function logoutFromApi() {
  invalidateBrowserAuth();
  return synchronizeCurrentBrowserLogout(
    () => clearBusinessSelectionOnSignOut(async () => {
      const supabase = getSupabaseClient();
      if (!supabase) return { error: null };
      return supabase.auth.signOut({ scope: "local" });
    }),
    clearArgusSessionCookies,
  );
}

export async function postFeedback(payload: {
  type: "bug" | "feature" | "general" | "search" | "account_deletion_request";
  message: string;
  context?: Record<string, unknown>;
}) {
  return apiFetch<{ success: boolean }>("/feedback", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}
import type { UserResponse } from "./account-types";

export type {
  AccountCapabilities,
  ApiUser,
  UserResponse,
} from "./account-types";
