import type { ApiUser, UserResponse } from "./account-types";

/**
 * Fold a `PATCH /me` response into the shell's account snapshot, which is the
 * copy surfaces render from. The profile menu's own copy is a different one.
 */
export function applyProfileUpdate<T extends { user: ApiUser }>(
  account: T | null,
  user: ApiUser,
): T | null {
  return account ? { ...account, user } : account;
}

export function greetingNameFor(account: UserResponse | null): string | null {
  return account?.user.preferred_name ?? null;
}

/** One name input for the account's avatar and editor. */
export function profileAvatarName(user?: ApiUser | null): string | undefined {
  return user?.display_name?.trim() || user?.username?.trim() || user?.email?.trim() || undefined;
}

export const profileAppearanceChanged = "cuadrao-profile-appearance-changed";
