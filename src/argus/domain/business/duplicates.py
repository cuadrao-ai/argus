"""A receipt that repeats another one, decided by its read facts.

Two receipts are a possible repeat when the read merchant, date, amount and
currency are all known and all equal. The mark is the import event's own
``possible_duplicate`` attention, so it is durable, every reader sees it, and
approval stays closed until a person settles it. Intake marks only the newer
event, so a retried read keeps the original clean. Restoration also marks
open counterparts because both purchases are waiting for review again.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from functools import cache
from typing import Protocol

from argus.domain.business.contracts.actions import DuplicateDecision
from argus.domain.business.contracts.facts import BusinessFacts, BusinessResolution, Known
from argus.domain.ingestion.reconcile import duplicates
from argus.domain.ingestion.reconcile.model import EventNotFound, ImportEvent, Observation
from argus.domain.ingestion.reconcile.store import ImportTx

DUPLICATE_FIELDS = ("counterparty", "occurred_on", "amount", "currency")
OPEN_OR_RECORDED = ("open", "accepting", "accepted")


def same_value(name: str, one: object, other: object) -> bool:
    """Whether two documents agree on one compared value, under the rule's
    own normal form. Two absent values agree."""

    return _norm(name, one) == _norm(name, other)


def recommendation(one: str | None, other: str | None) -> DuplicateDecision | None:
    """What two fiscal numbers say about a repeated read: equal numbers are
    one document, different numbers are two purchases, and a missing number
    on either side leaves the call to the person."""

    left, right = _norm("fiscal_number", one), _norm("fiscal_number", other)
    if left is None or right is None:
        return None
    return "same_purchase" if left == right else "different_purchase"


def _norm(name: str, value: object) -> object | None:
    if value is None:
        return None
    if name == "amount":
        try:
            return Decimal(str(value))
        except InvalidOperation:
            return None
    if name == "occurred_on":
        return value.isoformat() if isinstance(value, date) else str(value)
    if name == "currency":
        return str(value).strip().upper()
    return str(value).strip().casefold() or None


def _business_key(facts: BusinessFacts) -> tuple | None:
    values = []
    for name in DUPLICATE_FIELDS:
        fact = getattr(facts, name)
        value = _norm(name, fact.value) if isinstance(fact, Known) else None
        if value is None:
            return None
        values.append(value)
    return tuple(values)


def _observed_key(observations: list[Observation]) -> tuple | None:
    live = [o for o in observations if o.live]
    if len(live) != 1:
        return None
    candidate = live[0].candidate
    values = []
    for name, source in zip(
        DUPLICATE_FIELDS, ("merchant", "occurred_on", "amount", "currency"), strict=False
    ):
        value = _norm(name, candidate.get(source))
        if value is None:
            return None
        values.append(value)
    return tuple(values)


def event_key(
    event: ImportEvent, observations: Callable[[str], list[Observation]]
) -> tuple | None:
    """The four read facts, from the Business draft when it has one, else from
    the one live observation; None while any of them is unknown."""

    business = event.resolution.get("business")
    if business is not None:
        return _business_key(BusinessResolution.model_validate(business).facts)
    return _observed_key(observations(event.id))


class DuplicateEvidence(Protocol):
    def event(self, event_id: str) -> ImportEvent: ...
    def observations(self, event_id: str) -> list[Observation]: ...


@dataclass
class DuplicateSnapshot:
    """Only the events and observations the existing duplicate rule needs."""

    events: dict[str, ImportEvent]
    observed: dict[str, list[Observation]]
    decided: tuple[str, ...]

    @classmethod
    def read(cls, tx: ImportTx, events: Iterable[ImportEvent]) -> DuplicateSnapshot:
        chosen = {event.id: event for event in events}
        decided = {
            draft_id
            for event in chosen.values()
            for other in event.resolution.get("different_purchases", {})
            if other in chosen
            for draft_id in (event.id, other)
        }
        needed = decided | {event.id for event in chosen.values() if "business" not in event.resolution}
        return cls(chosen, tx.observations_of(sorted(needed)) if needed else {}, tuple(sorted(decided)))

    def event(self, event_id: str) -> ImportEvent:
        if event_id not in self.events:
            raise EventNotFound()
        return self.events[event_id]

    def observations(self, event_id: str) -> list[Observation]:
        return self.observed.get(event_id, [])


def evidence_signature(tx: DuplicateEvidence, event: ImportEvent) -> str:
    evidence = sorted(
        (
            {
                "id": o.id,
                "connection_id": o.connection_id,
                "fingerprint": o.fingerprint,
                "candidate": o.candidate,
            }
            for o in tx.observations(event.id)
            if o.live
        ),
        key=lambda item: item["id"],
    )
    payload = {"facts": event_key(event, tx.observations), "evidence": evidence}
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, default=str, separators=(",", ":")).encode()
    ).hexdigest()


def different_purchase(
    tx: DuplicateEvidence,
    event: ImportEvent,
    other: ImportEvent,
    source_signature: Callable[[str], str] | None = None,
) -> bool:
    for left, right in ((event, other), (other, event)):
        decision = left.resolution.get("different_purchases", {}).get(right.id)
        if decision is None:
            continue
        if decision.get("self") != evidence_signature(tx, left) or decision.get(
            "other"
        ) != evidence_signature(tx, right):
            continue
        if source_signature is not None and (
            decision.get("source_self") == source_signature(left.id)
            and decision.get("source_other") == source_signature(right.id)
        ):
            return True
    return False


def named_duplicates(event: ImportEvent) -> set[str]:
    return set(event.possible_duplicates) | set(event.resolution.get("different_purchases", {}))


def pending_duplicates(
    tx: DuplicateEvidence,
    event: ImportEvent,
    source_signature: Callable[[str], str] | None = None,
) -> tuple[str, ...]:
    """Keep existing warnings and reopen a decided pair when its evidence changes."""
    pending = []
    decisions = event.resolution.get("different_purchases", {})
    for other_id in named_duplicates(event):
        try:
            other = tx.event(other_id)
        except EventNotFound:
            continue
        if other.state not in OPEN_OR_RECORDED:
            continue
        if different_purchase(tx, event, other, source_signature):
            continue
        if other_id in event.possible_duplicates or (
            other_id in decisions
            and (key := event_key(event, tx.observations)) is not None
            and event_key(other, tx.observations) == key
        ):
            pending.append(other_id)
    return tuple(sorted(pending))


def flag_receipt_duplicates(
    tx: ImportTx,
    event_id: str,
    source_signature: Callable[[str], str] | None = None,
    *,
    symmetric: bool = False,
) -> tuple[str, ...]:
    """Mark ``event_id`` as a possible repeat of the other open or recorded
    events of this scope that share its read facts. Returns what it named."""

    event = tx.event(event_id)
    key = event_key(event, tx.observations)
    if key is None:
        return ()
    found = _new_repeats(
        tx, event,
        tx.events_dated(OPEN_OR_RECORDED, key[DUPLICATE_FIELDS.index("occurred_on")]),
        source_signature, symmetric=symmetric,
        matches=lambda other: event_key(other, tx.observations) == key,
    )
    if not found:
        return ()
    detail = _repeat_detail()
    flagged = _flagged(event, found, detail, symmetric=symmetric)
    tx.put_event(flagged)
    if symmetric:
        for other_id in found:
            other = tx.event(other_id)
            if other.state != "open":
                continue
            reciprocal = duplicates.flag(
                other, (*other.possible_duplicates, event.id),
                ambiguous=other.attention == "ambiguous_match",
            )
            if reciprocal.attention == "possible_duplicate":
                reciprocal = replace(reciprocal, attention_detail=detail)
            if reciprocal != other:
                tx.put_event(
                    replace(
                        reciprocal,
                        version=other.version + 1,
                        updated_at=datetime.now(timezone.utc),
                    )
                )
    return tuple(flagged.possible_duplicates)


def _new_repeats(
    tx: DuplicateEvidence, event: ImportEvent, candidates: Iterable[ImportEvent],
    source_signature: Callable[[str], str] | None, *, symmetric: bool = False,
    matches: Callable[[ImportEvent], bool] | None = None,
) -> list[str]:
    return [
        other.id for other in candidates if other.id != event.id
        and (symmetric or event.id not in other.possible_duplicates)
        and (matches is None or matches(other))
        and not different_purchase(tx, event, other, source_signature)
    ]


def _repeat_detail() -> dict:
    return {"basis": "read_facts", "fields": list(DUPLICATE_FIELDS)}


def _flagged(event: ImportEvent, found: list[str], detail: dict, *, symmetric: bool) -> ImportEvent:
    ids = set(found) | set(event.possible_duplicates) if symmetric else found
    flagged = duplicates.flag(event, ids)
    if event.attention == "ambiguous_match":
        flagged = replace(flagged, attention="ambiguous_match")
    if not symmetric or flagged.attention == "possible_duplicate":
        flagged = replace(flagged, attention_detail=detail)
    return flagged


def flag_created_duplicates(
    tx: ImportTx,
    event_ids: Sequence[str],
    signatures: Callable[[Sequence[str]], Callable[[str], str]],
) -> None:
    """Use one candidate read for a batch, in the same order as individual flags."""

    snapshot = DuplicateSnapshot.read(tx, tx.events(OPEN_OR_RECORDED))

    @cache
    def sources() -> Callable[[str], str]:
        return signatures(snapshot.decided)

    keys = {event.id: event_key(event, snapshot.observations) for event in snapshot.events.values()}
    matching: dict[tuple, list[str]] = {}
    for draft_id, key in keys.items():
        if key is not None:
            matching.setdefault(key, []).append(draft_id)
    for draft_id in event_ids:
        event = snapshot.event(draft_id)
        found = _new_repeats(
            snapshot, event, (snapshot.event(i) for i in matching.get(keys[draft_id], [])),
            lambda i: sources()(i),
        )
        if found:
            flagged = _flagged(event, found, _repeat_detail(), symmetric=False)
            tx.put_event(flagged)
            snapshot.events[draft_id] = flagged


def events_of_connection(tx: ImportTx, connection_id: str) -> list[ImportEvent]:
    """The open events a document's observations belong to."""

    return [
        event
        for event in tx.events(("open",))
        if any(
            o.live and o.connection_id == connection_id for o in tx.observations(event.id)
        )
    ]
