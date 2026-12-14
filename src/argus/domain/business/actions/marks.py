"""The marks a record carries, read one way for every view: Personal, who
marked it when that was not the owner, the fiscal number, the 606 answer and
sin comprobante.
Receipt lists, expense lists and the record itself all take them from here."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from argus.domain.business.contracts.authority import PersonName
from argus.domain.business.contracts.facts import (
    BusinessFacts,
    fiscal_inclusion,
    fiscal_question_applies,
    fiscal_value,
    is_personal,
    is_sin_comprobante,
)
from argus.domain.business.document_type import DocumentType
from argus.domain.business.people import named, people
from argus.domain.business.purchase_review import kept_off_606_purchase

# The people behind the latest revision that changed business_share (who
# marked or unmarked Personal) and the latest that changed fiscal.include_606
# (who answered the 606). Joined beside an import event aliased ``e``.
MARKER_JOIN = (
    " left join lateral ("
    "   select r.actor->>'actor_id' as marker_id"
    "   from public.business_draft_revisions r"
    "   where r.space_id=e.owner_space_id and r.draft_id=e.id"
    "   and (r.before_facts->'business_share') is distinct from (r.after_facts->'business_share')"
    "   order by r.version desc limit 1"
    " ) m on true"
    " left join lateral ("
    "   select r.actor->>'actor_id' as answer_id"
    "   from public.business_draft_revisions r"
    "   where r.space_id=e.owner_space_id and r.draft_id=e.id"
    "   and (r.before_facts->'fiscal'->'include_606')"
    "   is distinct from (r.after_facts->'fiscal'->'include_606')"
    "   order by r.version desc limit 1"
    " ) a on true"
)
MARKER_COLUMNS = " m.marker_id, a.answer_id"


def marker_people(tx, rows: list[dict[str, Any]]) -> dict[str, PersonName | None]:  # noqa: ANN001
    """The people the rows' MARKER_JOIN columns name, read live for the caller."""

    return people(
        tx.connection,
        tx.authorization,
        [row.get(key) for row in rows for key in ("marker_id", "answer_id")],
    )


def record_marks(
    facts: BusinessFacts,
    row: dict[str, Any],
    found: Mapping[str, PersonName | None],
) -> dict:
    """The wire marks of one record from its facts and its MARKER_JOIN columns,
    each person named from ``found`` (``marker_people``).
    ``personal_marked_by`` names whoever last changed the mark only while the
    record is Personal and its saved origin identifies a member mark;
    ``include_606_by`` names whoever gave the 606 answer while it applies.
    ``fiscal_known`` says the record's facts exist, so an empty
    ``fiscal_value`` means no fiscal number rather than nothing read yet."""

    personal = is_personal(facts)
    marker = row.get("marker_id")
    answer = fiscal_inclusion(facts)
    return {
        "fiscal_known": True,
        "personal": personal,
        "personal_marked_by": named(found, marker)
        if personal and marker and facts.business_share.origin == "member_set"
        else None,
        "fiscal_value": fiscal_value(facts),
        "include_606": answer,
        "include_606_by": named(found, row["answer_id"])
        if answer is not None and row.get("answer_id")
        else None,
        "sin_comprobante": is_sin_comprobante(facts),
    }


def question_606_applies(document_type: DocumentType, facts: BusinessFacts) -> bool:
    """Whether "¿Incluir en 606?" is a question on this record: its facts ask
    it (``fiscal_question_applies``) and the 606 can list it. A purchase on a
    consumer comprobante (``kept_off_606_purchase``) has no 606 answers. The
    dossier's ``fiscal_question_applies`` and ``fiscal_inclusion_available``,
    and ``decide_606``, read this."""

    return fiscal_question_applies(facts) and not kept_off_606_purchase(
        document_type, facts
    )


def fiscal_inclusion_available(
    tx, document_type: DocumentType, facts: BusinessFacts, state: str  # noqa: ANN001
) -> bool:
    """Whether the caller may answer the 606 question on this draft now: the
    gate ``decide_606`` enforces, read without acting. A member holding
    prepare who is not the owner, on an open or accepted draft, when the
    question applies to it (``question_606_applies``)."""

    actor = tx.context.actor
    return (
        "prepare" in tx.authorization.permissions
        and actor.actor_kind == "member"
        and "assign_owner" not in tx.authorization.permissions
        and state in ("open", "accepted")
        and question_606_applies(document_type, facts)
    )


def draft_marks(
    tx, draft_id: Any, document_type: DocumentType, facts: BusinessFacts  # noqa: ANN001
) -> dict:
    """The marks of one draft, read through the same join the lists use."""

    rows = tx.rows(
        "select"
        + MARKER_COLUMNS
        + " from public.financial_import_events e"
        + MARKER_JOIN
        + " where e.id=%s and e.owner_space_id=%s",
        (str(draft_id), tx.context.actor.space_id),
    )
    return {
        **record_marks(
            facts, rows[0] if rows else {}, marker_people(tx, rows)
        ),
        "fiscal_question_applies": question_606_applies(document_type, facts),
    }
