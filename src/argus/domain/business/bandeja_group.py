"""Which Bandeja group a row sits in, the one reason it is not Listos, and the
one label the list shows for it. The only owner of the rule: the receipt list,
the notes, the emails, the counts and every approval read it here. A group
decides what the Bandeja shows and what an approval admits. A Listos record is
accepted as it is. A record with gaps is accepted alone, never in a list, and
only when a person may accept over each gap and the accept names every one.
``confirmable_gaps`` says which gaps of a record a person may accept over and
``refusing`` which gaps refuse an accept: the dossier shows both and the
accept obeys them.

Listos is a record the server has confirmed in full, a sale, a receipt marked
Personal and one in a foreign currency included. A credit note and a record
with no comprobante stay out. A record names its other party by its side: a
purchase its issuer, a sale its client. A sale to a final consumer under the
DGII limit names no client, so it is not held for one or for its RNC; from the
limit up it is, by the rule the 607 export applies (``client_required``).
``RULE`` runs in order, so a receipt with several gaps names the first. A
receipt still being read is in neither tab until its read ends: a failed read
needs attention, a read still running does not yet, and neither does a read
the Business's read limit holds.

The year check lives here too. The reader often writes the wrong year, so an
issue date it read whose year is not the upload year waits for a person. The
review calendar offers the upload year on the same answer.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from typing import TYPE_CHECKING, Any, Literal, NamedTuple, get_args

from argus.domain.business.document_type import (
    SALE,
    DocumentType,
    SideProblem,
    SideReason,
    direction,
)
from argus.domain.business.fiscal_identity import (
    FILER_TAX_ID_LENGTH,
    client_required,
    identity_digits,
)
from argus.domain.business.ledger import business_day

# The deletion contract imports this type while receipt contracts initialize.
ApprovalGroup = Literal["listo", "attention"]

# Why a receipt needs the owner, in the words the owner sees. The web keys its
# message on this; ``error_code`` stays the precise cause.
Attention = Literal[
    "unreadable",
    "ai_unavailable",
    "interrupted",
    "outcome_unknown",
    "no_purchase_found",
    "not_a_receipt",
    "several_purchases",
    "source_unavailable",
    "check_details",
    "duplicate",
    "read_budget_day",
    "read_budget_month",
    "read_deadline_passed",
    "answer_cut_off",
    "other",
]

# The dossier contract imports these while the contracts initialize too.
BandejaGroupName = Literal[ApprovalGroup, "reading", "eliminados"]
ListoGap = Literal[
    "reading",
    "not_read",
    "duplicate",
    SideReason,
    "credit_note",
    "missing_merchant",
    "missing_client",
    "missing_date",
    "missing_amount",
    "missing_currency",
    "sin_comprobante",
    "missing_rnc",
    "invalid_rnc",
    "missing_ncf",
    "invalid_ncf",
    "ecf_check_failed",
    "missing_itbis",
    "review_flag",
    "blocked",
    "unverified_sender",
]
BandejaReason = Literal[Attention, ListoGap]
# ``reading``: a part's upload read runs now. ``held``: the read limit holds it.
ReadState = Literal["finished", "none", "unclear", "reading", "held"]
# The one word the Bandeja list shows for a row.
BandejaLabel = Literal["reading", "cant_read", "needs_attention", "ready", "accepted"]
# Another document is this draft's comprobante: ``open`` while every such one is
# an open draft, ``recorded`` once one is recorded or still restorable.
Repeat = Literal["open", "recorded"]

from argus.domain.business.contracts.facts import (  # noqa: E402
    BusinessFacts,
    FiscalFacts,
    Known,
    is_sin_comprobante,
)

if TYPE_CHECKING:
    from argus.domain.business.contracts.dossier import ReviewFlag


#: A read that ended with nothing to review: the list says it could not be read.
READ_FAILURES: frozenset[Attention] = frozenset(
    {
        "unreadable",
        "ai_unavailable",
        "interrupted",
        "outcome_unknown",
        "source_unavailable",
        "read_deadline_passed",
        "answer_cut_off",
        "not_a_receipt",
    }
)
#: A read the Business's read limit holds. It waits like a read still running.
READ_HELD: frozenset[Attention] = frozenset({"read_budget_day", "read_budget_month"})


@dataclass(frozen=True)
class DraftStanding:
    """What the rule reads of one open draft. ``sender`` is the email standing,
    None for a receipt that did not come by email. ``uploaded_on`` is the
    Business day its first source arrived. ``side`` is why the document is not this
    Business's, or not of its saved type (``document_type.side_problem``)."""

    draft_id: str
    version: int
    document_type: DocumentType
    facts: BusinessFacts
    read: ReadState
    read_attention: Attention | None
    credit_note: bool
    ecf_failed: bool
    repeated: Repeat | None
    blockers: tuple[str, ...]
    flags: tuple[ReviewFlag, ...]
    sender: str | None = None
    uploaded_on: date | None = None
    side: SideProblem | None = None


def _fiscal(draft: DraftStanding) -> FiscalFacts:
    return draft.facts.fiscal or FiscalFacts()


def _blank(fact: object) -> bool:
    return not isinstance(fact, Known) or not str(fact.value).strip()


def _lacks(draft: DraftStanding, name: str) -> bool:
    return _blank(getattr(draft.facts, name))


def _sale(draft: DraftStanding) -> bool:
    return direction(draft.document_type) is SALE


def _names_a_party(draft: DraftStanding) -> bool:
    """Every record names its other party but a sale the DGII lets go unnamed."""

    if not _sale(draft):
        return True
    fiscal = _fiscal(draft)
    number = next(
        (fact.value for fact in (fiscal.ecf, fiscal.ncf) if isinstance(fact, Known)),
        None,
    )
    total = draft.facts.amount
    return client_required(number, total.value if isinstance(total, Known) else None)


def _lacks_party(draft: DraftStanding) -> bool:
    return _names_a_party(draft) and _lacks(draft, "counterparty")


def _flagged(draft: DraftStanding, code: str) -> bool:
    return any(flag.code == code for flag in draft.flags)


#: The review flags and the blocker another row of the rule already names, so
#: one problem is one gap.
_FLAGS_NAMED = frozenset({"rnc_check_digit", "ncf_malformed"})
_BLOCKERS_NAMED = frozenset({"possible_duplicate"})


def _side(reason: SideReason) -> Callable[[DraftStanding], bool]:
    return lambda draft: draft.side is not None and draft.side.reason == reason


def _other_flag(draft: DraftStanding) -> bool:
    return any(flag.code not in _FLAGS_NAMED for flag in draft.flags)


def _other_blocker(draft: DraftStanding) -> bool:
    return any(code not in _BLOCKERS_NAMED for code in draft.blockers)


def _unverified_sender(draft: DraftStanding) -> bool:
    from argus.domain.ingestion.email_intake.sender_policy import sender_refusal

    return sender_refusal(draft.sender) is not None


def _no_number(draft: DraftStanding) -> bool:
    fiscal = _fiscal(draft)
    return _blank(fiscal.ecf) and _blank(fiscal.ncf)


def _invalid_rnc(draft: DraftStanding) -> bool:
    """A blank RNC is missing, not invalid: only a number can be wrong."""

    rnc = _fiscal(draft).rnc
    if _blank(rnc):
        return False
    digits = identity_digits(rnc.value)
    return len(digits or "") not in FILER_TAX_ID_LENGTH.values() or _flagged(draft, "rnc_check_digit")


def upload_day(first_received_at: datetime | None) -> date | None:
    """The Business day on which a draft's first source arrived."""

    return business_day(first_received_at) if first_received_at else None


def year_suggestion(facts: BusinessFacts, uploaded_on: date | None) -> date | None:
    """The reader's issue date in the latest year it had come round by the
    upload day, when the reader wrote another year; otherwise None. December
    uploaded in January is its own latest, so it is never questioned. A date
    from the QR or from a person is never checked. A later day of the upload
    year is the accepted date range's to refuse."""

    issued = facts.occurred_on
    if (
        uploaded_on is None
        or not isinstance(issued, Known)
        or issued.origin != "extracted"
        or issued.value.year == uploaded_on.year
    ):
        return None
    latest = _in_year(issued.value, uploaded_on.year)
    if latest > uploaded_on:
        latest = _in_year(issued.value, uploaded_on.year - 1)
    return latest if latest != issued.value else None


def _in_year(day: date, year: int) -> date:
    try:
        return day.replace(year=year)
    except ValueError:
        return day.replace(year=year, day=28)


def year_to_check(facts: BusinessFacts, uploaded_on: date | None) -> bool:
    return year_suggestion(facts, uploaded_on) is not None


class Gap(NamedTuple):
    """One row of the rule. ``confirmable``: the record can be recorded as it
    is, so a person may accept over the gap by naming it. The rest refuse
    every accept: a fact the money record needs, a blocker only a person's
    answer settles, a comprobante already recorded, or a sender nobody
    verified. A reason two rows find is confirmable only when every row that
    found it is."""

    reason: BandejaReason
    confirmable: bool
    found: Callable[[DraftStanding], bool]


RULE: tuple[Gap, ...] = (
    Gap("not_read", True, lambda draft: draft.read == "none"),
    Gap(
        "check_details",
        True,
        lambda draft: draft.read == "unclear" or draft.read_attention == "check_details",
    ),
    Gap(
        "several_purchases",
        True,
        lambda draft: draft.read_attention == "several_purchases",
    ),
    Gap(
        "no_purchase_found",
        False,
        lambda draft: draft.read_attention == "no_purchase_found",
    ),
    Gap("duplicate", False, lambda draft: "possible_duplicate" in draft.blockers),
    Gap("duplicate", False, lambda draft: draft.repeated == "recorded"),
    Gap("duplicate", True, lambda draft: draft.repeated == "open"),
    # At most one of these five finds a record.
    *(Gap(reason, True, _side(reason)) for reason in get_args(SideReason)),
    Gap("credit_note", True, lambda draft: draft.credit_note),
    Gap("missing_merchant", True, lambda draft: not _sale(draft) and _lacks_party(draft)),
    Gap("missing_client", True, lambda draft: _sale(draft) and _lacks_party(draft)),
    Gap("missing_date", False, lambda draft: _lacks(draft, "occurred_on")),
    Gap(
        "check_details",
        True,
        lambda draft: year_to_check(draft.facts, draft.uploaded_on),
    ),
    Gap("missing_amount", False, lambda draft: _lacks(draft, "amount")),
    Gap("missing_currency", False, lambda draft: _lacks(draft, "currency")),
    Gap("sin_comprobante", True, lambda draft: is_sin_comprobante(draft.facts)),
    Gap(
        "missing_rnc",
        True,
        lambda draft: _names_a_party(draft) and _blank(_fiscal(draft).rnc),
    ),
    Gap("invalid_rnc", True, _invalid_rnc),
    Gap("missing_ncf", True, _no_number),
    Gap("invalid_ncf", True, lambda draft: _flagged(draft, "ncf_malformed")),
    Gap("ecf_check_failed", True, lambda draft: draft.ecf_failed),
    Gap("missing_itbis", True, lambda draft: _blank(_fiscal(draft).itbis)),
    Gap("review_flag", True, _other_flag),
    Gap("blocked", False, _other_blocker),
    Gap("unverified_sender", False, _unverified_sender),
)


def listo_reason(draft: DraftStanding) -> BandejaReason | None:
    """The first gap between this draft and Listos, or None when it is Listos."""

    return next((gap.reason for gap in RULE if gap.found(draft)), None)


def listo_gaps(draft: DraftStanding) -> tuple[BandejaReason, ...]:
    """Every gap between this draft and Listos, in the rule's order."""

    return tuple(dict.fromkeys(gap.reason for gap in RULE if gap.found(draft)))


def confirmable_gaps(draft: DraftStanding) -> tuple[BandejaReason, ...]:
    """The gaps of this draft a person may accept it over, in the rule's order:
    each one every row that found it lets a person accept over."""

    found = [gap for gap in RULE if gap.found(draft)]
    held = {gap.reason for gap in found if not gap.confirmable}
    return tuple(dict.fromkeys(gap.reason for gap in found if gap.reason not in held))


def refusing(
    gaps: Iterable[BandejaReason],
    confirmable: Collection[BandejaReason],
    named: Collection[BandejaReason],
) -> tuple[BandejaReason, ...]:
    """The gaps that refuse an accept naming ``named``: each one no person may
    accept this record over, and each one the accept did not name."""

    return tuple(gap for gap in gaps if gap not in confirmable or gap not in named)


def in_leyendo(
    *, read_pending: bool, attention: Attention | None, read: ReadState | None = None
) -> bool:
    """A row the Bandeja shows as Leyendo."""

    return read_pending or read in ("reading", "held") or attention in READ_HELD


def _row_reason(
    view: Mapping[str, Any], draft: DraftStanding | None
) -> BandejaReason | None:
    if in_leyendo(
        read_pending=bool(view.get("read_pending")),
        attention=view.get("attention"),
        read=draft.read if draft else None,
    ):
        return "reading"
    if view.get("attention"):
        return view["attention"]
    if draft is None:
        return "not_read" if view["status"] in ("saved", "queued") else "check_details"
    return listo_reason(draft)


def draft_group(reason: BandejaReason | None) -> ApprovalGroup:
    """A finished draft is Listos exactly when it has no gap."""

    return "listo" if reason is None else "attention"


def bandeja_label(
    group: BandejaGroupName | None,
    reason: BandejaReason | None = None,
    *,
    accepted: bool = False,
) -> BandejaLabel | None:
    """The label of a row in ``group``. A row the Bandeja no longer lists has
    one only when it ended ``accepted``; a deleted row has none."""

    if group == "attention":
        return "cant_read" if reason in READ_FAILURES else "needs_attention"
    if group == "reading":
        return "reading"
    if group == "listo":
        return "ready"
    return "accepted" if group is None and accepted else None


def _row(
    group: BandejaGroupName | None,
    reason: BandejaReason | None = None,
    *,
    draft_id: object = None,
    version: int | None = None,
    accepted: bool = False,
) -> dict[str, Any]:
    """The one shape every Bandeja row carries as ``bandeja_group``."""

    return {
        "group": group,
        "reason": reason,
        "label": bandeja_label(group, reason, accepted=accepted),
        "draft_id": draft_id,
        "version": version,
    }


def group_of(
    view: Mapping[str, Any], draft: DraftStanding | None, *, accepting: bool = False
) -> dict[str, Any]:
    """The group of a receipt row. A closed receipt and the email itself have
    none. ``draft_id`` and ``version`` are what an approval of this row names.
    ``accepting``: the receipt's one draft is being approved now, so the row is
    ready and names nothing a second approval could take."""

    from argus.domain.business.receipt_activity import awaiting_owner, closed_as

    if view.get("deleted"):
        return _row("eliminados")
    if not awaiting_owner(view):
        return _row(None, accepted=closed_as(view, "confirmed"))
    if accepting:
        return _row("listo")
    reason = _row_reason(view, draft)
    return _row(
        "reading" if reason == "reading" else draft_group(reason),
        reason,
        draft_id=draft.draft_id if draft else None,
        version=draft.version if draft else None,
    )


def note_group(
    state: str, *, deleted: bool, draft_id: object, version: int
) -> dict[str, Any]:
    """The group of a typed note no receipt carries, by its draft's state. An
    open note waits for a person; one being approved is ready."""

    if deleted:
        return _row("eliminados")
    if state == "open":
        return _row("attention", "not_read", draft_id=draft_id, version=version)
    if state == "accepting":
        return _row("listo")
    return _row(None, accepted=state == "accepted")


def email_group(standing: str | None) -> dict[str, Any]:
    """The group of an email by its standing: being read, or it brought no
    receipt and needs a person. An email that is no row of its own has none.
    Why it brought nothing stays with the delivery's ``no_receipt_reason``."""

    if standing == "reading":
        return _row("reading", "reading")
    return _row("attention" if standing == "no_receipt" else None)
