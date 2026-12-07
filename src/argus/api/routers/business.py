"""Business pilot: receipts in, reviewed expenses out. Thin transport.

Default-off. Each person's Business records live in their own space (see
``argus.domain.business.scope``), apart from Personal. Rules live in
``argus.domain.business``; each fact stays with its existing owner.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import (
    APIRouter,
    Depends,
    Header,
    HTTPException,
    Query,
    Request,
    Response,
)
from fastapi.concurrency import run_in_threadpool
from loguru import logger
from pydantic import BaseModel, ConfigDict, Field

from argus.api import business_search
from argus.api.business import (
    BusinessContext,
    BusinessPerson,
    MembershipRoute,
    manager_only,
    owner_only,
    owner_required_problem,
    require_business,
    require_business_document_write,
    require_business_management,
    require_business_person,
    require_business_surface,
    require_business_workspace,
    working_scope,
)
from argus.api.business_annotations import router as business_annotations_router
from argus.api.business_drafts import (
    action_problem,
    expense_detail,
    expenses_with_receipts,
    overview_with_drafts,
    receipt_detail,
    receipt_summary,
    require_legacy_receipt_write,
    unread_backlog,
    updates_with_drafts,
    upload_recorder,
)
from argus.api.business_guide import router as business_guide_router
from argus.api.business_invoicing import invoicing_available
from argus.api.business_naming import require_business_name
from argus.api.business_reports import router as business_reports_router
from argus.api.business_schemas import (
    AcceptBusinessConsent,
    BusinessAccess,
    BusinessAccount,
    BusinessConsent,
    BusinessExpense,
    BusinessInvitationAcceptance,
    BusinessInvitationBatchResult,
    BusinessNamingState,
    BusinessOverview,
    BusinessSearch,
    BusinessSearchGroups,
    BusinessSpaceInfo,
    BusinessSpaces,
    BusinessWorkspace,
    ConfirmBody,
    ConsentVersion,
    CreateBusinessAccount,
    ExpenseDetail,
    ExpenseInput,
    ExpensePage,
    GiveBusinessAccess,
    ReceiptActivity,
    ReceiptActivityCounts,
    ReceiptDetail,
    ReceiptPage,
    ReceiptReadBody,
    ReceiptReadingBody,
    ReceiptSummary,
    RenameBusinessSpace,
    SaveBusinessName,
    StartBusinessSpace,
    UpdatePage,
)
from argus.api.business_search_groups import list_matches, search_groups
from argus.api.business_spaces import (
    business_access,
    business_spaces,
    space_missing_problem,
    space_payload,
)
from argus.api.business_workspace import router as business_workspace_router
from argus.api.business_workspace_images import router as business_workspace_images_router
from argus.api.dependencies import (
    current_user,
    problem,
    require_standing_account,
    standing_account,
)
from argus.api.documents import (
    NO_STORE,
    dispatch_preparation,
    document_filename,
    document_problem,
    queued_after_dispatch,
    read_document_upload,
)
from argus.api.email_intake import (
    email_receipt_flags,
    email_receiving_available,
)
from argus.api.financial_accounts import domain_problem
from argus.api.ingestion import ingestion_hub
from argus.api.profile_images import person_appearances, picture_urls
from argus.api.request_access import follow_request_line
from argus.api.routers.business_bank import router as business_bank_router
from argus.api.routers.business_bank_movements import (
    router as business_bank_movements_router,
)
from argus.api.routers.business_logo import router as business_logo_router
from argus.api.routers.business_notifications import (
    router as business_notifications_router,
)
from argus.api.routers.business_search import router as business_search_router
from argus.api.routers.business_setup import router as business_setup_router
from argus.api.schemas import User
from argus.api.whatsapp import whatsapp_receiving_channel
from argus.domain.business.access import (
    AccessList,
    AccessStore,
    InvalidEmail,
    seen_access_person_ids,
)
from argus.domain.business.actions import BusinessActions
from argus.domain.business.authority import ActionError
from argus.domain.business.config import (
    business_settlement_enabled,
    business_typed_notes_enabled,
)
from argus.domain.business.country import DEFAULT_COUNTRY, offered_countries
from argus.domain.business.document_type import parse_document_type
from argus.domain.business.lifecycle import REOPEN_WINDOW
from argus.domain.business.notifications.config import notifications_available
from argus.domain.business.receipt_consent import RECEIPT_READING_PERMISSION
from argus.domain.business.roles import ROLE_PERMISSIONS, BusinessRole
from argus.domain.business.scope import BusinessScope
from argus.domain.business.search import MAX_QUERY_LENGTH, SearchKind
from argus.domain.business.search_index import IndexKind
from argus.domain.business.service import BusinessError
from argus.domain.business.space_name import GivenName, default_space_name
from argus.domain.business.spaces import Space
from argus.domain.business.transactions import GrantImportStore
from argus.domain.financial_search import InvalidCursor, StaleCursor
from argus.domain.ingestion.connections import ConnectionNotFound
from argus.domain.ingestion.documents.config import SOURCE_MEDIA_TYPES
from argus.domain.ingestion.documents.models import DocumentExtractionError
from argus.domain.ingestion.documents.service import DocumentServiceError
from argus.domain.ingestion.reconcile.model import (
    EventNotFound,
    ReconcileError,
    StaleEvent,
)
from argus.domain.recording.errors import AccountNotFound, StaleVersion
from argus.domain.recording.schemas import CreateFinancialAccountRequest


def _required_idempotency_key(request: Request, raw: str | None) -> str:
    from argus.api.routers.financial_accounts import _required_idempotency_key

    return _required_idempotency_key(request, raw)


def _no_store(response: Response) -> None:
    response.headers.update(NO_STORE)


router = APIRouter(
    prefix="/business",
    route_class=MembershipRoute,
    tags=["business"],
    dependencies=[Depends(require_business_surface), Depends(_no_store)],
    responses={
        403: {
            "description": "`business_grant_not_live`: the chosen grant (`X-Business-Grant`) is missing, someone else's, revoked or expired; `business_permission_denied`: the live grant does not allow this."
        }
    },
)
router.include_router(business_reports_router)
router.include_router(business_annotations_router)
router.include_router(business_workspace_router)
router.include_router(business_workspace_images_router)
router.include_router(business_bank_router)
router.include_router(business_bank_movements_router)
router.include_router(business_guide_router)
router.include_router(business_logo_router)
router.include_router(business_search_router)
router.include_router(business_notifications_router)
router.include_router(business_setup_router)
_CONFLICTS = frozenset(
    {
        "receipt_not_prepared",
        "draft_not_prepared",
        "import_already_accepted",
        "import_accept_in_progress",
        "possible_duplicate",
    }
)


def _refuse_email_original(
    request: Request, context: BusinessContext, receipt_id: str
) -> None:
    flags = email_receipt_flags(context.scope.owner.space_id)
    if receipt_id in flags and flags[receipt_id][1]:
        raise problem(
            request,
            status_code=409,
            code="email_original_not_a_receipt",
            title="Conflict",
            detail="This is the email itself. Its attachment is the receipt to review.",
            headers=NO_STORE,
        )


def _problem(request: Request, error: Exception) -> HTTPException:
    if isinstance(error, ActionError):
        return action_problem(request, error.result)
    if isinstance(error, (ConnectionNotFound, EventNotFound)):
        return problem(
            request,
            status_code=404,
            code="receipt_not_found",
            title="Not Found",
            detail="No such receipt.",
            headers=NO_STORE,
        )
    if isinstance(error, (StaleEvent, StaleVersion)):
        return problem(
            request,
            status_code=409,
            code="stale_version",
            title="Stale Version",
            detail="This receipt changed since you opened it. Reload and try again.",
            headers=NO_STORE,
        )
    if (
        isinstance(error, (BusinessError, ReconcileError))
        and error.code == "financial_account_not_found"
    ):
        # An account outside this space is not found, as on POST /expenses.
        return domain_problem(request, AccountNotFound())
    if isinstance(error, (BusinessError, ReconcileError)):
        return problem(
            request,
            status_code=409 if error.code in _CONFLICTS else 422,
            code=error.code,
            title=error.code.replace("_", " ").capitalize(),
            detail=getattr(error, "detail", error.code),
            headers=NO_STORE,
        )
    if isinstance(error, (DocumentServiceError, DocumentExtractionError)):
        return document_problem(request, error)
    return domain_problem(request, error)


def _identity(scope: BusinessScope) -> dict[str, str]:
    return {"country": scope.country, "currency": scope.currency}


@router.get("/space", response_model=BusinessSpaceInfo)
def get_space(
    request: Request,
    person: BusinessPerson = Depends(require_business_person),  # noqa: B008
) -> dict[str, Any]:
    scope = working_scope(request, person.spaces, person.person_id)
    space = person.spaces.get(scope.owner.space_id) if scope else None
    if space is None:
        raise space_missing_problem(request)
    return space_payload(space)


def _naming(space: Space) -> dict[str, Any]:
    return {
        **space_payload(space),
        "name_required": space.name_required,
    }


@router.get("/space/name", response_model=BusinessNamingState)
def get_business_name(
    request: Request, person: Annotated[BusinessPerson, Depends(require_business_person)]
) -> dict[str, Any]:
    scope = working_scope(request, person.spaces, person.person_id)
    space = person.spaces.get(scope.owner.space_id) if scope else None
    if space is None:
        raise space_missing_problem(request)
    return _naming(space)


@router.patch("/space/name", response_model=BusinessNamingState)
def save_business_name(
    request: Request,
    body: SaveBusinessName,
    person: Annotated[BusinessPerson, Depends(require_business_person)],
) -> dict[str, Any]:
    scope = working_scope(request, person.spaces, person.person_id)
    if scope is None or scope.owner.space_id != str(body.space_id):
        raise space_missing_problem(request)
    if "manage" not in scope.permissions:
        raise owner_required_problem(request)
    space = person.spaces.rename(person.person_id, body.name, str(body.space_id))
    if space is None:
        raise space_missing_problem(request)
    return _naming(space)


class ClosedSpaceInfo(BaseModel):
    """A closed Business the caller still holds a live grant on. It cannot be
    entered until its owner reopens it; removed access lists nothing."""

    model_config = ConfigDict(extra="forbid")
    space_id: str
    name: GivenName
    grant_id: str
    role: Literal["owner", "accountant"]
    closed_at: datetime
    reopen_until: datetime


class BusinessSpacesWithClosed(BusinessSpaces):
    closed_spaces: list[ClosedSpaceInfo] = []


@router.get("/spaces", response_model=BusinessSpacesWithClosed)
def list_spaces(
    request: Request,
    response: Response,
    person: BusinessPerson = Depends(require_business_person),  # noqa: B008
    user: User = Depends(current_user),  # noqa: B008
) -> dict[str, Any]:
    """Every Business the caller may enter through a live grant of theirs,
    their own first. Pending invites for the caller's confirmed email become
    grants first, so the read beside the first profile read already lists
    them. Names come from the spaces; the one-time access line is marked seen
    per grant, server side. ``closed_spaces`` lists the closed Businesses the
    caller's grants would otherwise open."""

    _no_store(response)
    access = _access_store(request)
    seen = access.seen_grants(person.person_id)
    granted = access.spaces_for(person.person_id)
    logos = picture_urls("business", [found.space_id for found in granted])
    from argus.api.business_invite_delivery import invitations_available

    return {
        "spaces": [
            {
                "space_id": found.space_id,
                "name": found.name
                or (person.spaces.get(found.space_id) or Space("", "")).name,
                "logo_url": logos[found.space_id],
                "grant_id": found.grant_id,
                "role": found.role,
                "business_role": found.business_role,
                "permissions": sorted(found.permissions),
                "capabilities": list(found.capabilities),
                "access_seen": found.role == "owner" or found.grant_id in seen,
            }
            for found in granted
        ],
        "closed_spaces": [
            {
                "space_id": closed.space_id,
                "name": closed.name,
                "grant_id": closed.grant_id,
                "role": closed.role,
                "closed_at": closed.closed_at,
                "reopen_until": closed.closed_at + REOPEN_WINDOW,
            }
            for closed in access.closed_spaces_for(person.person_id)
        ],
        "invitations_available": invitations_available(),
        "can_start_business": standing_account(request),
        "notifications_available": notifications_available(),
        "countries": list(offered_countries()),
    }


@router.post("/spaces/{grant_id}/seen", status_code=204)
def mark_space_seen(
    request: Request,
    grant_id: str,
    person: BusinessPerson = Depends(require_business_person),  # noqa: B008
) -> Response:
    """The caller dismissed the "you now have access" line for one of their
    grants: one ledger row, once; a grant that is not theirs changes nothing."""

    _access_store(request).mark_seen(person.person_id, grant_id)
    return Response(status_code=204, headers=NO_STORE)


@router.get("/consent", response_model=BusinessConsent)
def get_consent(
    version: Annotated[ConsentVersion, Query()],
    person: BusinessPerson = Depends(require_business_person),  # noqa: B008
) -> dict[str, Any]:
    """Whether the caller accepted this wording of the consent screen. It is
    the person's, so a chosen client grant does not change the answer."""

    return {
        "version": version,
        "accepted_at": person.spaces.consent_accepted_at(person.person_id, version),
    }


@router.post("/consent", response_model=BusinessConsent)
def accept_consent(
    request: Request,
    body: AcceptBusinessConsent,
    person: BusinessPerson = Depends(require_business_person),  # noqa: B008
) -> dict[str, Any]:
    """Idempotent: one acceptance per person and wording, naming the Business
    they work in (the chosen grant's, else their own), else one they joined,
    else the one that invited them, answered with the first acceptance time.
    None of these is a 404."""

    scope = working_scope(request, person.spaces, person.person_id)
    if scope is not None:
        space_id = scope.owner.space_id
    else:
        access = _access_store(request)
        joined = access.spaces_for(person.person_id)
        invited = sorted(
            access.invitations_for(person.person_id), key=lambda i: i["expires_at"]
        )
        if joined:
            space_id = joined[0].space_id
        elif invited:
            space_id = invited[0]["space_id"]
        else:
            raise space_missing_problem(request)
    accepted_at = person.spaces.accept_consent(person.person_id, space_id, body.version)
    return {"version": body.version, "accepted_at": accepted_at}


@router.post(
    "/space",
    response_model=BusinessSpaceInfo,
    status_code=201,
    dependencies=[Depends(require_standing_account)],
)
def start_space(
    request: Request,
    response: Response,
    body: StartBusinessSpace,
    person: BusinessPerson = Depends(require_business_person),  # noqa: B008
) -> dict[str, Any]:
    """Create the default Business or return it unchanged with live read access.

    An unavailable default Business returns 404 without restoring membership."""

    from argus.api.routers.business_lifecycle import lifecycle_problem
    from argus.domain.business.lifecycle import BusinessLifecycleError

    try:
        space, created = person.spaces.create(
            person.person_id,
            body.name or default_space_name(body.language),
            body.country or DEFAULT_COUNTRY,
        )
    except BusinessLifecycleError as error:
        raise lifecycle_problem(request, error) from None
    access = _access_store(request)
    initialized = access.ensure_owner_grant(space.id, person.person_id)
    if not initialized and "read" not in access.capabilities(space.id, person.person_id):
        raise lifecycle_problem(
            request, BusinessLifecycleError("business_record_not_found")
        )
    response.status_code = 201 if created else 200
    return space_payload(space)


def _access_store(request: Request) -> AccessStore:
    store = business_access()
    if store is None:
        raise problem(
            request,
            status_code=503,
            code="business_access_unavailable",
            title="Service Unavailable",
            detail="Business access is not available.",
            headers=NO_STORE,
        )
    return store


def _access(found: AccessList) -> dict[str, Any]:
    from argus.api.business_invite_delivery import invitations_available

    available = invitations_available()
    # A photo reaches the Business only once its person has acted on the grant.
    appearances = person_appearances(seen_access_person_ids(found.grants))
    return {
        "grants": [
            {
                "id": grant.id,
                "email": grant.email,
                "display_name": grant.display_name,
                **appearances.get(grant.grantee_id, {}),
                "capabilities": list(grant.capabilities),
                "business_role": grant.business_role,
                "permissions": sorted(ROLE_PERMISSIONS[grant.business_role]),
                "created_at": grant.created_at,
                "owner": grant.owner,
            }
            for grant in found.grants
        ],
        "invites": [
            {
                "id": invite.id,
                "email": invite.email,
                "created_at": invite.created_at,
                "expires_at": invite.expires_at,
                "state": invite.state,
                "requested_role": invite.requested_role,
                "resend_refusal": invite.resend_refusal,
                "resend_wait_seconds": invite.resend_wait_seconds,
            }
            for invite in found.invites
            if available
        ],
        "invitations_available": available,
    }


def _require_named_business(request: Request, space_id: str) -> None:
    """No invitation leaves a Business that has no name of its own: the person
    invited would read the fallback name, the same for every unnamed Business."""

    spaces = business_spaces()
    if spaces is None:
        raise space_missing_problem(request)
    require_business_name(request, spaces, space_id)


class AcceptInvitationBody(BaseModel):
    space_id: UUID


class ChangeMemberRole(BaseModel):
    role: BusinessRole


class InvitationRecipient(GiveBusinessAccess):
    command_key: str = Field(min_length=1, max_length=200)


class InvitationBatch(BaseModel):
    recipients: list[InvitationRecipient] = Field(min_length=1, max_length=50)


@router.post("/access/invitations", response_model=BusinessInvitationBatchResult)
def invite_recipients(
    body: InvitationBatch,
    request: Request,
    context: Annotated[BusinessContext, Depends(require_business_workspace)],
) -> dict:
    """Invite people without live grants. A live member returns already_member with no delivery."""
    from argus.api.business_invite_delivery import (
        deliver_invite,
        require_invitations_available,
    )
    from argus.domain.business.memberships import MembershipError

    manager_only(request, context)
    require_invitations_available(request)
    space_id, actor_id = context.scope.owner.space_id, context.scope.acting_person_id
    _require_named_business(request, space_id)
    store = _access_store(request)
    results = []
    for recipient in body.recipients:
        try:
            _, listing = store.give(
                space_id, actor_id, recipient.email, recipient.role, recipient.command_key
            )
            command = store.invitation_command(space_id, actor_id, recipient.command_key)
            if command is None or (
                command["state"] == "pending" and listing.has_member(recipient.email)
            ):
                command = {"invite_id": None, "state": "already_member", "delivery": None}
            if command["state"] == "pending":
                invite = next(i for i in listing.invites if i.id == command["invite_id"])
                command["delivery"] = deliver_invite(
                    request, listing, invite, space_id, actor_id
                )
            results.append(
                {
                    "command_key": recipient.command_key,
                    "email": recipient.email,
                    **command,
                }
            )
        except (MembershipError, InvalidEmail) as error:
            results.append(
                {
                    "command_key": recipient.command_key,
                    "email": recipient.email,
                    "state": "refused",
                    "code": getattr(error, "code", "invalid_email"),
                }
            )
    return {"results": results}


@router.post(
    "/invitations/{invite_id}/accept", response_model=BusinessInvitationAcceptance
)
def accept_invitation(
    invite_id: UUID,
    body: AcceptInvitationBody,
    request: Request,
    person: Annotated[BusinessPerson, Depends(require_business_person)],
) -> dict[str, str]:
    from argus.api.business_invite_delivery import require_invitations_available

    require_invitations_available(request)
    grant_id = _access_store(request).accept_invite(
        person.person_id, str(body.space_id), str(invite_id)
    )
    return {"space_id": str(body.space_id), "grant_id": grant_id}


@router.patch("/access/grants/{grant_id}", response_model=BusinessAccess)
def change_member_role(
    grant_id: UUID,
    body: ChangeMemberRole,
    request: Request,
    context: Annotated[BusinessContext, Depends(require_business_workspace)],
) -> dict[str, Any]:
    """Update a live grant immediately without an invitation or notification.

    An Owner or Admin may assign any role to another non-Owner member.
    Only an Owner may change another Owner. Self-changes and last-Owner demotion are refused.
    """
    manager_only(request, context)
    return _access(
        _access_store(request).change_role(
            context.scope.owner.space_id,
            context.scope.acting_person_id,
            str(grant_id),
            body.role,
        )
    )


@router.get("/access", response_model=BusinessAccess)
def list_access(
    request: Request,
    response: Response,
    context: Annotated[BusinessContext, Depends(require_business_workspace)],
) -> dict[str, Any]:
    manager_only(request, context)

    response.headers.update(NO_STORE)
    store = _access_store(request)
    return _access(
        store.list(context.scope.owner.space_id, context.scope.acting_person_id)
    )


@router.post("/access", response_model=BusinessAccess, status_code=201)
def give_access(
    request: Request,
    response: Response,
    body: GiveBusinessAccess,
    context: Annotated[BusinessContext, Depends(require_business_workspace)],
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> dict[str, Any]:
    manager_only(request, context)
    from argus.api.business_invite_delivery import require_invitations_available

    require_invitations_available(request)
    response.headers.update(NO_STORE)
    store = _access_store(request)
    space_id, owner_id = context.scope.owner.space_id, context.scope.acting_person_id
    _require_named_business(request, space_id)
    try:
        created, found = store.give(
            space_id,
            owner_id,
            body.email,
            body.role,
            idempotency_key,
        )
    except InvalidEmail:
        raise problem(
            request,
            status_code=422,
            code="invalid_email",
            title="Unprocessable Entity",
            detail="Enter one email address.",
            headers=NO_STORE,
        ) from None
    response.status_code = 201 if created else 200
    payload = _access(found)
    email = body.email.strip().lower()
    if found.invites and not found.has_member(email):
        invite = next(
            (i for i in found.invites if i.email == email), None
        )
        if invite is not None:
            from argus.api.business_invite_delivery import deliver_invite

            delivery = deliver_invite(request, found, invite, space_id, owner_id)
            # Listed again so the wait before Reenviar starts at this send.
            payload = {**_access(store.list(space_id, owner_id)), "invite_delivery": delivery}
    return payload


@router.post("/access/invites/{invite_id}/resend", response_model=BusinessAccess)
def resend_access_invite(
    invite_id: UUID,
    request: Request,
    response: Response,
    context: Annotated[BusinessContext, Depends(require_business_workspace)],
) -> dict[str, Any]:
    from argus.api.business_invite_delivery import require_invitations_available

    manager_only(request, context)
    require_invitations_available(request)
    space_id, owner_id = context.scope.owner.space_id, context.scope.acting_person_id
    _require_named_business(request, space_id)
    found = _access_store(request).resend(space_id, owner_id, str(invite_id))
    if found is None:
        raise problem(
            request,
            status_code=404,
            code="business_access_not_found",
            title="Not Found",
            detail="This invite is not available.",
            headers=NO_STORE,
        )
    response.headers.update(NO_STORE)
    from argus.api.business_invite_delivery import deliver_invite
    from argus.domain.business.memberships import InviteSendRefused

    invite = next((i for i in found.invites if i.id == str(invite_id)), None)
    if invite is None:
        invite = next(i for i in found.invites if i.supersedes_id == str(invite_id))
    try:
        delivery = deliver_invite(request, found, invite, space_id, owner_id, resend=True)
    except InviteSendRefused as refused:
        raise problem(
            request,
            status_code=429,
            code=refused.code,
            title="Too Many Requests",
            detail="This invitation cannot be sent again now.",
            context={"retry_after_seconds": refused.retry_after_seconds},
            headers={**NO_STORE, "Retry-After": str(refused.retry_after_seconds)},
        ) from None
    # Listed again so the wait the web counts down is the one this send started.
    return {
        **_access(_access_store(request).list(space_id, owner_id)),
        "invite_delivery": delivery,
    }


@router.delete("/access/grants/{grant_id}", status_code=204)
def revoke_access_grant(
    grant_id: UUID,
    request: Request,
    context: Annotated[BusinessContext, Depends(require_business_workspace)],
) -> Response:
    manager_only(request, context)
    store = _access_store(request)
    result = store.revoke_grant(
        context.scope.owner.space_id, context.scope.acting_person_id, str(grant_id)
    )
    if result == "own_grant":
        raise problem(
            request,
            status_code=409,
            code="owner_grant_required",
            title="Conflict",
            detail="The owner's own access cannot be removed.",
            headers=NO_STORE,
        )
    if result == "missing":
        raise problem(
            request,
            status_code=404,
            code="business_access_not_found",
            title="Not Found",
            detail="This access is not available.",
            headers=NO_STORE,
        )
    return Response(status_code=204, headers=NO_STORE)


@router.delete("/access/invites/{invite_id}", status_code=204)
def revoke_access_invite(
    invite_id: UUID,
    request: Request,
    context: Annotated[BusinessContext, Depends(require_business_workspace)],
) -> Response:
    manager_only(request, context)
    from argus.api.business_invite_delivery import require_invitations_available

    require_invitations_available(request)
    store = _access_store(request)
    if not store.revoke_invite(
        context.scope.owner.space_id, context.scope.acting_person_id, str(invite_id)
    ):
        raise problem(
            request,
            status_code=404,
            code="business_access_not_found",
            title="Not Found",
            detail="This invite is not available.",
            headers=NO_STORE,
        )
    return Response(status_code=204, headers=NO_STORE)


@router.patch("/space", response_model=BusinessSpaceInfo)
def rename_space(
    request: Request,
    body: RenameBusinessSpace,
    person: BusinessPerson = Depends(require_business_person),  # noqa: B008
) -> dict[str, Any]:
    scope = working_scope(request, person.spaces, person.person_id)
    if scope is None:
        raise space_missing_problem(request)
    if "manage" not in scope.permissions:
        raise owner_required_problem(request)
    space = person.spaces.rename(person.person_id, body.name, scope.owner.space_id)
    if space is None:
        raise space_missing_problem(request)
    return space_payload(space)


@router.get("/workspace", response_model=BusinessWorkspace)
def get_workspace(
    request: Request,
    context: Annotated[BusinessContext, Depends(require_business_workspace)],
    language: Literal["en", "es-419"] = "en",
) -> dict[str, Any]:
    space_id = context.scope.owner.space_id
    workspace = {
        **context.service.workspace(context.scope),
        "records_default_currency": context.scope.records_default_currency,
        "invoicing_available": invoicing_available(request),
        "settlement_available": business_settlement_enabled(),
        "typed_notes_available": business_typed_notes_enabled(),
        "receiving_channels": {
            "email": {"available": email_receiving_available()},
            "whatsapp": whatsapp_receiving_channel(context.scope.acting_person_id, space_id),
        },
        "logo_url": picture_urls("business", [space_id])[space_id],
        "receipt_reading": (
            receipt_reading(request, language, context)
            if context.service.documents.business_receipt_consent is not None
            else None
        ),
    }
    if "assign_owner" not in context.scope.permissions:
        # Business chat is the owner's: the client's shell shows no composer.
        workspace = {**workspace, "chat_available": False}
    return {**workspace, **_identity(context.scope)}


@router.post("/accounts", response_model=BusinessAccount, status_code=201)
def create_account(
    request: Request,
    response: Response,
    body: CreateBusinessAccount,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    context: BusinessContext = Depends(require_business_management, scope="function"),  # noqa: B008
) -> dict[str, Any]:
    manager_only(request, context)
    key = _required_idempotency_key(request, idempotency_key)
    try:
        account, created = context.service.create_account(
            context.scope,
            CreateFinancialAccountRequest(
                type=body.type, currency=body.currency, nickname=body.nickname
            ),
            key,
            connection=context.connection,
        )
    except Exception as error:
        raise _problem(request, error) from None
    response.status_code = 201 if created else 200
    return account


@router.post(
    "/receipts",
    response_model=ReceiptSummary,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                media: {"schema": {"type": "string", "format": "binary"}}
                for media in SOURCE_MEDIA_TYPES
            },
        }
    },
)
async def upload_receipt(
    request: Request,
    filename: str | None = Header(default=None, alias="X-Document-Filename"),
    document_type: str | None = Header(default=None, alias="X-Document-Type"),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    context: BusinessContext = Depends(require_business_document_write),  # noqa: B008
) -> dict[str, Any]:
    """The receipt's identity is its bytes, so a retry returns the same receipt.
    The Business receipt-reading setting decides whether it is read."""

    _required_idempotency_key(request, idempotency_key)
    try:
        chosen_type = parse_document_type(document_type)
    except ValueError:
        raise problem(
            request,
            status_code=422,
            code="document_type_invalid",
            title="Invalid document type",
            detail="The document type is recibo or venta.",
            headers=NO_STORE,
        ) from None
    media_type, content = await read_document_upload(request)
    try:
        receipt = await context.service.upload(
            context.scope,
            content=content,
            filename=document_filename(filename),
            media_type=media_type,
            consent=False,
            on_capture=upload_recorder(context, request),
            document_type=chosen_type,
        )
        try:
            if receipt.status == "queued":
                await dispatch_preparation(
                    context.service.documents,
                    context.scope.person_id,
                    receipt.id,
                    scope=context.scope.owner,
                )
        finally:
            follow_request_line(
                request,
                "document_saved",
                connection_id=receipt.id,
                duplicate=receipt.replayed,
                queued=not receipt.replayed
                and receipt.status == "queued"
                and await queued_after_dispatch(
                    context.service.documents, context.scope.person_id, receipt.id
                ),
            )
    except Exception as error:
        failure = _problem(request, error)
        # Match the existing receipt-source log path: the hosted sink keeps
        # message text. Domain codes are safe; never log source or error text.
        logger.warning(
            "receipt_upload_failed status={} code={} failure_mode={}",
            failure.status_code,
            error.code
            if isinstance(
                error,
                (
                    DocumentServiceError,
                    DocumentExtractionError,
                    BusinessError,
                    ReconcileError,
                ),
            )
            else "unknown",
            type(error).__name__,
        )
        raise failure from None
    return await run_in_threadpool(receipt_summary, context, receipt)


def receipt_reading(
    request: Request,
    language: Literal["en", "es-419"] = "en",
    context: Annotated[BusinessContext, Depends(require_business)] = None,
) -> dict:
    permission = context.service.documents.business_receipt_consent
    if permission is None:
        raise _problem(request, DocumentServiceError("business_preparation_unavailable"))
    return {
        **permission.status(
            context.scope.owner.space_id, context.scope.person_id, language
        ),
        "can_change": RECEIPT_READING_PERMISSION in context.scope.permissions,
    }


@router.post("/receipt-reading")
async def set_receipt_reading(
    request: Request,
    body: ReceiptReadingBody,
    context: Annotated[BusinessContext, Depends(require_business_document_write)] = None,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> dict:
    """A member with approve can turn automatic reading on or off."""

    key = _required_idempotency_key(request, idempotency_key)
    permission = context.service.documents.business_receipt_consent
    if permission is None:
        raise _problem(request, DocumentServiceError("business_preparation_unavailable"))
    try:
        state = await run_in_threadpool(
            permission.set,
            context.scope.owner.space_id,
            context.scope.person_id,
            actor_id=context.scope.acting_person_id,
            enabled=body.enabled,
            version=body.scope_version,
            disclosure_token=body.disclosure_token,
            language=body.language,
            idempotency_key=key,
        )
        if body.enabled and state["enabled"]:
            failure = None
            for receipt_id in await run_in_threadpool(unread_backlog, context):
                try:
                    await run_in_threadpool(
                        context.service.queue, context.scope, receipt_id
                    )
                    await dispatch_preparation(
                        context.service.documents,
                        context.scope.person_id,
                        receipt_id,
                        scope=context.scope.owner,
                    )
                except DocumentServiceError as error:
                    if error.retryable:
                        failure = error
            if failure is not None:
                raise failure
        return {**state, "can_change": True}
    except Exception as error:
        raise _problem(request, error) from None


@router.get("/receipt-activity", response_model=ReceiptActivityCounts)
def receipt_activity_counts(
    context: Annotated[BusinessContext, Depends(require_business)],
) -> dict:
    from argus.api.business_receipt_activity import counts_now

    return counts_now(context)


@router.post("/receipts/{receipt_id}/read", response_model=ReceiptActivity)
def mark_receipt_read(
    request: Request,
    receipt_id: str,
    body: ReceiptReadBody,
    context: Annotated[BusinessContext, Depends(require_business)] = None,
) -> dict:
    from argus.api.business_drafts import seen_activity

    try:
        receipt = context.service.receipt(context.scope, receipt_id)
        return seen_activity(context, receipt, receipt_id, body.completion_cursor)
    except Exception as error:
        raise _problem(request, error) from None


@router.get(
    "/receipts",
    response_model=ReceiptPage,
    responses={
        304: {
            "description": "The Business's lists have not changed since the "
            "version named in `If-None-Match`. No body."
        }
    },
)
def list_receipts(
    request: Request,
    response: Response,
    view: Literal["inbox", "all"] = "inbox",
    if_none_match: Annotated[
        str | None,
        Header(
            description="The `ETag` of an earlier answer. When the Business's "
            "lists still have that version the answer is 304 with no body."
        ),
    ] = None,
    context: BusinessContext = Depends(require_business),  # noqa: B008
) -> Any:
    try:
        from argus.api import business_list_version as versions
        from argus.api.business_receipt_activity import receipts_now
        from argus.domain.business.receipt_activity import listed
        from argus.domain.business.receipts import CLOSED

        stored = versions.stored_version(context)
        if stored and versions.unchanged(if_none_match, stored.version):
            return versions.not_modified(stored.version)
        items, activity = receipts_now(context)
        items = [item for item in items if listed(item)]
        if view == "inbox":
            items = [item for item in items if item["status"] not in CLOSED]
        answer = {
            "items": items,
            "activity": activity,
            "due_at": stored.due_at if stored else None,
        }
        if stored:
            version = stored.version
        else:
            version = versions.answer_version(context, answer)
            if versions.unchanged(if_none_match, version):
                return versions.not_modified(version)
        response.headers["ETag"] = versions.etag(version)
        return answer
    except Exception as error:
        raise _problem(request, error) from None


@router.get("/receipts/{receipt_id}", response_model=ReceiptDetail)
def get_receipt(
    request: Request,
    receipt_id: str,
    context: BusinessContext = Depends(require_business),  # noqa: B008
) -> dict[str, Any]:
    try:
        receipt = context.service.receipt(context.scope, receipt_id)
        return receipt_detail(context, receipt)
    except Exception as error:
        raise _problem(request, error) from None


@router.get("/receipts/{receipt_id}/source")
def get_receipt_source(
    request: Request,
    receipt_id: str,
    context: BusinessContext = Depends(require_business),  # noqa: B008
) -> Response:
    try:
        media_type, content = context.service.source(context.scope, receipt_id)
    except Exception as error:
        # The fields live in the message text: the hosted log sink keeps the
        # default format and drops keyword fields. Names and codes only, never
        # a URL, a token or a filename.
        failure = _problem(request, error)
        detail = failure.detail
        code = detail.get("code") if isinstance(detail, dict) else None
        logger.warning(
            f"receipt_source_failed receipt_id={receipt_id}"
            f" code={code or type(error).__name__} status={failure.status_code}"
        )
        raise failure from None
    logger.info(
        f"receipt_source_served receipt_id={receipt_id} media_type={media_type}"
        f" size_bytes={len(content)}"
    )
    return Response(
        content,
        media_type=media_type,
        headers={
            **NO_STORE,
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": f'attachment; filename="receipt.{SOURCE_MEDIA_TYPES[media_type]}"',
        },
    )


@router.post("/receipts/{receipt_id}/prepare", response_model=ReceiptSummary)
async def prepare_receipt(
    request: Request,
    receipt_id: str,
    consent: str | None = Header(default=None, alias="X-Extraction-Consent"),
    context: BusinessContext = Depends(require_business_document_write),  # noqa: B008
) -> dict[str, Any]:
    try:
        if consent != "true":
            raise DocumentServiceError("document_extraction_consent_required")
        await run_in_threadpool(_refuse_email_original, request, context, receipt_id)
        await run_in_threadpool(require_legacy_receipt_write, context, receipt_id)
        await run_in_threadpool(context.service.queue, context.scope, receipt_id)
        await dispatch_preparation(
            context.service.documents,
            context.scope.person_id,
            receipt_id,
            scope=context.scope.owner,
        )
        receipt = await run_in_threadpool(
            context.service.receipt, context.scope, receipt_id
        )
        return await run_in_threadpool(receipt_summary, context, receipt)
    except Exception as error:
        raise _problem(request, error) from None


@router.post(
    "/receipts/{receipt_id}/rebind",
    response_model=ReceiptDetail,
    responses={
        403: {
            "description": "`business_owner_required`: only the owner, as a person, may"
            " move a binding; `business_permission_denied` without prepare permission."
        },
        404: {
            "description": "`business_record_not_found`: no such receipt in this Business."
        },
        409: {
            "description": "`business_action_required`: the hosted bridge is not wired"
            " for this request."
        },
        422: {
            "description": "`business_preparation_binding_live`: the old grant still works;"
            " `business_preparation_binding_missing`: nothing is bound yet."
        },
    },
)
def rebind_receipt(
    request: Request,
    receipt_id: str,
    context: BusinessContext = Depends(require_business_document_write),  # noqa: B008
) -> dict[str, Any]:
    """Owner action: bind a receipt whose preparation grant is no longer live
    to the owner's current grant, with a ledger row. 409 while the old grant
    still works."""

    store = context.service.imports.store
    hub = ingestion_hub()
    pool = getattr(request.app.state, "financial_accounts_pool", None)
    if not isinstance(store, GrantImportStore) or hub is None or pool is None:
        raise _problem(request, BusinessError("business_action_required"))
    try:
        BusinessActions(pool, hub.sink).rebind_attachment_preparation(
            store.context, UUID(receipt_id)
        )
    except ActionError as error:
        raise action_problem(request, error.result) from None
    except ValueError:
        raise _problem(request, BusinessError("business_record_not_found")) from None
    return receipt_detail(context, context.service.receipt(context.scope, receipt_id))


@router.post("/receipts/{receipt_id}/confirm", response_model=ReceiptDetail)
def confirm_receipt(
    request: Request,
    receipt_id: str,
    body: ConfirmBody,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    context: BusinessContext = Depends(require_business),  # noqa: B008
) -> dict[str, Any]:
    key = _required_idempotency_key(request, idempotency_key)
    try:
        _refuse_email_original(request, context, receipt_id)
        if getattr(request.app.state, "financial_accounts_pool", None) is not None:
            raise BusinessError("draft_not_prepared")
        return receipt_detail(
            context, context.service.confirm(context.scope, receipt_id, body.version, key)
        )
    except Exception as error:
        raise _problem(request, error) from None


def _period(request: Request, start: date, end: date | None) -> None:
    """A range runs forward; an omitted end means the server's today."""

    if end is not None and start > end:
        raise problem(
            request,
            status_code=422,
            code="period_reversed",
            title="Invalid period",
            detail="The period must start on or before its end.",
            headers=NO_STORE,
        )


@router.get("/expenses", response_model=ExpensePage)
def list_expenses(
    request: Request,
    start: date = Query(alias="from"),  # noqa: B008
    end: date | None = Query(default=None, alias="to"),  # noqa: B008
    kind: Literal["expense", "income"] = "expense",
    context: BusinessContext = Depends(require_business),  # noqa: B008
) -> dict[str, Any]:
    """The period's saved records of one kind: expenses, or ventas as `income`.
    A venta's `merchant` is its client. Each item keeps its own currency."""

    _period(request, start, end)
    try:
        return {"items": expenses_with_receipts(context, start, end, kind=kind)}
    except Exception as error:
        raise _problem(request, error) from None


@router.get("/expenses/{expense_id}", response_model=ExpenseDetail)
def get_expense(
    request: Request,
    expense_id: str,
    context: BusinessContext = Depends(require_business),  # noqa: B008
) -> dict[str, Any]:
    try:
        return expense_detail(context, expense_id)
    except Exception as error:
        raise _problem(request, error) from None


@router.post("/expenses", response_model=BusinessExpense, status_code=201)
def record_expense(
    request: Request,
    body: ExpenseInput,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    context: BusinessContext = Depends(require_business),  # noqa: B008
) -> dict[str, Any]:
    owner_only(request, context)
    key = _required_idempotency_key(request, idempotency_key)
    entered = {**body.model_dump(), "account_id": str(body.account_id)}
    try:
        return context.service.record_expense(context.scope, entered, key)
    except Exception as error:
        raise _problem(request, error) from None


@router.get("/search", response_model=BusinessSearchGroups | BusinessSearch)
def search(
    request: Request,
    q: Annotated[str, Query(min_length=1, max_length=MAX_QUERY_LENGTH)],
    limit: Annotated[int | None, Query(ge=1, le=20)] = None,
    kind: SearchKind | None = None,
    cursor: Annotated[str | None, Query(max_length=2048)] = None,
    scope: Literal["bandeja"] | None = None,
    context: BusinessContext = Depends(require_business),  # noqa: B008
) -> dict[str, Any]:
    try:
        # The web asks with ``limit`` for the lists until it reads groups (#2744).
        if limit is None and kind is None and cursor is None:
            return search_groups(context, q, bandeja_only=scope == "bandeja")
        return business_search.search(
            context, q, kind=kind, limit=limit or 5, cursor=cursor
        )
    except (InvalidCursor, StaleCursor) as error:
        stale = isinstance(error, StaleCursor)
        raise problem(
            request,
            status_code=409 if stale else 422,
            code="business_search_stale_cursor"
            if stale
            else "business_search_invalid_cursor",
            title="Search changed" if stale else "Invalid cursor",
            detail="Search again from the first page.",
        ) from None
    except Exception as error:
        raise _problem(request, error) from None


@router.get("/search/matches", response_model=dict[IndexKind, list[str]])
def search_matches(
    request: Request,
    q: Annotated[str, Query(min_length=1, max_length=MAX_QUERY_LENGTH)],
    place: Annotated[Literal["bandeja", "registros"], Query(alias="list")],
    context: BusinessContext = Depends(require_business),  # noqa: B008
) -> dict[IndexKind, list[str]]:
    try:
        return list_matches(context, q, place=place)
    except Exception as error:
        raise _problem(request, error) from None


@router.get("/overview", response_model=BusinessOverview)
def get_overview(
    request: Request,
    start: date = Query(alias="from"),  # noqa: B008
    end: date | None = Query(default=None, alias="to"),  # noqa: B008
    context: BusinessContext = Depends(require_business),  # noqa: B008
) -> dict[str, Any]:
    _period(request, start, end)
    try:
        return {**overview_with_drafts(context, start, end), **_identity(context.scope)}
    except Exception as error:
        raise _problem(request, error) from None


@router.get("/updates", response_model=UpdatePage)
def list_updates(
    request: Request,
    context: BusinessContext = Depends(require_business),  # noqa: B008
) -> dict[str, Any]:
    try:
        return {"items": updates_with_drafts(context)}
    except Exception as error:
        raise _problem(request, error) from None
