"""Domain failures for beta invitations and admission."""

from __future__ import annotations


class InviteError(Exception):
    code: str
    detail: str

    def __init__(self, detail: str | None = None) -> None:
        self.detail = detail or self.detail
        super().__init__(self.detail)


class InvitationNotFound(InviteError):
    code = "invitation_not_found"
    detail = "No such invitation."


class InvitationExpired(InviteError):
    code = "invitation_expired"
    detail = "This invitation has expired."


class InvitationRevoked(InviteError):
    code = "invitation_revoked"
    detail = "This invitation was revoked."


class InvitationConsumed(InviteError):
    code = "invitation_consumed"
    detail = "This invitation was already used."


class BetaQuotaExhausted(InviteError):
    code = "beta_invite_quota_exhausted"
    detail = "You have used all of your beta invites."


class FounderRequired(InviteError):
    code = "founder_required"
    detail = "Only the founder can do that."


class BetaInviteRequired(InviteError):
    code = "beta_invite_required"
    detail = "An invite code is required to use Cuadrao."


class GroupLinkFull(InviteError):
    code = "group_link_full"
    detail = "This invite link is full. You are on the waitlist."


class InviteRuleViolation(InviteError):
    code = "invite_request_invalid"
    detail = "The invite request is not valid."


class VerifiedUserRequired(InviteError):
    code = "verified_user_required"
    detail = "Sign in to use invites."


class InviteCodesUnavailable(InviteError):
    code = "invite_codes_unavailable"
    detail = "Invite codes are not configured on this server."
