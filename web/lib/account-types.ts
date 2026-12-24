import type { PictureTransport } from "./identity-upload";
import type { AvatarTheme } from "./avatar-theme";
import type { BusinessGuideCardId } from "./business-guide-api";

type LegacyOnboardingStage =
  | "language_selection"
  | "primary_goal_selection"
  | "ready"
  | "completed";

type LegacyPrimaryGoal =
  | "learn_basics"
  | "build_passive_strategy"
  | "test_stock_idea"
  | "explore_crypto"
  | "surprise_me";

export type PersonAppearanceKind = "photo" | "color";

export type ApiUser = {
  id: string;
  email: string | null;
  username: string | null;
  display_name: string | null;
  /** Name chosen for greetings, independent of the display name. */
  preferred_name?: string | null;
  /** The language the web may show for the account: null on Business until the person saved one. */
  language: "en" | "es-419" | null;
  locale: "en-US" | "es-419";
  appearance_kind?: PersonAppearanceKind;
  avatar_theme?: AvatarTheme;
  photo_url?: string | null;
  /** Names the photo `photo_url` downloads; the server's, never derived here. */
  photo_version?: string | null;
  picture_transport?: PictureTransport;
  country?: string | null;
  currency_override?: string | null;
  currency?: string | null;
  /** Row height for dense tables such as Transacciones; registered-only, `normal` until chosen. */
  table_density?: "compacto" | "normal" | "amplio";
  onboarding: {
    completed: boolean;
    stage: LegacyOnboardingStage;
    language_confirmed: boolean;
    primary_goal: LegacyPrimaryGoal | null;
  };
};

/** /me keeps the stored URL for the editor even when it is not selected. */
export function activeProfilePhoto(profile?: ApiUser | null) {
  return profile?.appearance_kind === "photo" ? profile.photo_url : null;
}

export type AccountCapabilities = {
  can_create_additional_conversation: boolean;
  can_manage_conversation: boolean;
  can_save_decision: boolean;
  can_manage_account: boolean;
  can_use_omnisearch: boolean;
  can_search_current_workspace: boolean;
  can_use_grounded_discovery: boolean;
  can_submit_feedback: boolean;
};

export type UserResponse = {
  user: ApiUser;
  account_kind: "registered";
  capabilities: AccountCapabilities;
  public_account_access_enabled: boolean;
  personal_invitations_enabled?: boolean;
  /** Whether Ajustes lists WhatsApp for this person. */
  whatsapp_settings: boolean;
  /** Guide cards this person dismissed; null when the server could not read them. */
  dismissed_guide_cards?: BusinessGuideCardId[] | null;
};
