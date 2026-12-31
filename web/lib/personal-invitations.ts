import { apiFetch, apiFetchNoContent } from "./argus-api-transport";
import type { ApiLanguage } from "./argus-api";

const PATH = "/personal-invitations";

export type PersonalInvitation = Readonly<{
  id: string;
  email: string;
  created_at: string;
  status: "pending" | "joined";
}>;
export type PersonalInvitationPage = Readonly<{
  link: string;
  sent: number;
  joined: number;
  history: readonly PersonalInvitation[];
  next_cursor: string | null;
}>;
export type PersonalInvitationSend = Readonly<{ email: string; language: ApiLanguage; idempotency_key: string }>;
export type PersonalInvitationSource = Readonly<{
  read: (cursor?: string) => Promise<PersonalInvitationPage>;
  send: (request: PersonalInvitationSend) => Promise<PersonalInvitationPage>;
}>;

export function personalInvitationSource(expectedUserId: string): PersonalInvitationSource {
  return {
    read: (cursor) => apiFetch<PersonalInvitationPage>(cursor ? `${PATH}?cursor=${encodeURIComponent(cursor)}` : PATH, { expectedUserId }),
    send: (request) => apiFetch<PersonalInvitationPage>(PATH, {
      method: "POST", expectedUserId, body: JSON.stringify(request),
    }),
  };
}

/** The card after a clean export was drawn, or closed for good. The server keeps the count; a failed write shows nothing. */
export function recordInvitationCard(event: "shown" | "closed", expectedUserId: string): void {
  void apiFetchNoContent(`${PATH}/card/${event}`, { method: "POST", expectedUserId }).catch(() => undefined);
}

export const PERSONAL_INVITE_DUPLICATE = "personal_invite_email_duplicate";

/** The only translation of personal invitation refusals to window words. */
export function personalInvitationFailure(error: unknown) {
  const code = (error as { code?: unknown } | null)?.code;
  switch (code) {
    case PERSONAL_INVITE_DUPLICATE: return "cuadrao_invitation.email_duplicate";
    case "personal_invite_email_invalid": return "cuadrao_invitation.email_invalid";
    case "personal_invite_sender_limit": return "cuadrao_invitation.sender_limit";
    case "personal_invite_send_failed":
    default: return "cuadrao_invitation.send_failed";
  }
}
