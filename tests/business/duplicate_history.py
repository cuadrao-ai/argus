"""A generated history of receipts for the duplicate rule: the ones that
arrive, and the ones that are read again, leave and come back, in one order.
``told`` runs it on a store and answers with what each step named and what
every receipt held after it."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from typing import Any, Literal
from uuid import uuid4

from argus.domain.business.contracts.facts import BusinessResolution
from argus.domain.business.document_type import Party, with_parties
from argus.domain.business.duplicates import (
    event_key,
    flag_receipt_duplicates,
    pending_duplicates,
)
from argus.domain.ingestion.documents.dgii_qr import parse_dgii_url
from argus.domain.ingestion.reconcile.model import EventNotFound, ImportEvent, Observation
from argus.domain.ingestion.reconcile.store import ImportTx
from faker import Faker

from tests.dgii_qr_support import URL
from tests.tax_id_support import business_rnc

EVERY_STATE = ("open", "accepting", "accepted", "dismissed")
SEEDS = (1, 2, 3)
DAY = date(2026, 11, 9)
STARTED = datetime(2026, 11, 20, 12, tzinfo=timezone.utc)
Does = Literal["arrives", "is read again", "leaves", "comes back"]
Read = dict[str, str]


@dataclass(frozen=True)
class Step:
    does: Does
    event_id: str
    #: The receipt that arrives, and what its file showed.
    event: ImportEvent | None = None
    observations: tuple[Observation, ...] = ()
    #: The draft a new read leaves.
    draft: dict[str, Any] | None = None


@dataclass(frozen=True)
class After:
    """What a step named, and what every receipt held once it ran: its state,
    its warning, the receipts it names and the ones a reader still sees."""

    named: tuple[str, ...]
    held: dict[str, tuple]


def every(tx: ImportTx, states: tuple[str, ...], day: str) -> list[ImportEvent]:
    """The read the dated one replaces: every receipt in ``states``."""

    return tx.events(states)


def repeated(shops: Sequence[str]) -> Read:
    """The read every history repeats."""

    return {
        "counterparty": shops[0],
        "occurred_on": DAY.isoformat(),
        "amount": "250.50",
        "currency": "DOP",
    }


def _read(faker: Faker, shops: Sequence[str]) -> Read:
    """The four values a read gives, from pools small enough to repeat."""

    random = faker.random
    shop = random.choice(shops)
    return {
        "counterparty": random.choice((shop, shop.upper(), f" {shop} ")),
        "occurred_on": (DAY + timedelta(days=random.choice((0, 0, 0, 1, 2)))).isoformat(),
        "amount": random.choice(("250.50", "250.5", "99")),
        "currency": random.choice(("DOP", "DOP", "DOP", "USD")),
    }


def _draft(faker: Faker, read: Read, number: int) -> dict[str, Any]:
    """A Business draft of ``read`` as a writer stores it. Some carry fiscal
    facts, a type the read chose and a QR."""

    random, source = faker.random, [str(uuid4())]

    def known(value: object) -> dict[str, Any]:
        return {"state": "known", "value": value, "origin": "extracted", "source_ids": source}

    facts = {name: known(value) for name, value in read.items()}
    if random.random() < 0.4:
        facts["fiscal"] = {"rnc": known(business_rnc()), "ncf": known(f"B01{number:08d}")}
    return BusinessResolution.model_validate(
        {
            "facts": {"kind": known("expense"), **facts},
            "document_type": random.choice(("recibo", "recibo", "venta")),
            "document_type_detected": random.random() < 0.5,
            "dgii_qr": parse_dgii_url(URL) if random.random() < 0.2 else None,
        }
    ).model_dump(mode="json")


def _showed(read: Read) -> dict[str, Any]:
    """``read`` as a file's observation names its values."""

    return {("merchant" if name == "counterparty" else name): value for name, value in read.items()}


def _loosely(faker: Faker, read: Read) -> dict[str, Any]:
    """``read`` as a source wrote it: loose in case, sometimes with a date in
    another form."""

    random, showed = faker.random, _showed(read)
    if "currency" in showed and random.random() < 0.5:
        showed["currency"] = showed["currency"].lower()
    if "occurred_on" in showed and random.random() < 0.1:
        showed["occurred_on"] = date.fromisoformat(showed["occurred_on"]).strftime("%d/%m/%Y")
    return showed


def _short(faker: Faker, read: Read) -> Read:
    """``read``, one time in twelve without one of its values."""

    if faker.random.random() > 0.08:
        return read
    lost = faker.random.choice(sorted(read))
    return {name: value for name, value in read.items() if name != lost}


def _event(
    owner: str,
    event_id: str,
    state: str,
    resolution: dict[str, Any],
    number: int,
    anchor: date | None,
) -> ImportEvent:
    at = STARTED + timedelta(minutes=number)
    return ImportEvent(
        id=event_id,
        user_id=owner,
        state=state,  # type: ignore[arg-type]
        evidence="transaction",
        anchor_on=anchor,
        attention=None,
        attention_detail=None,
        possible_duplicates=(),
        resolution=resolution,
        activity_id=str(uuid4()) if state == "accepted" else None,
        accept_key=None,
        created_at=at,
        updated_at=at,
        version=1,
    )


class _Receipts:
    """The receipts of one person through one source connection, numbered in
    the order they arrive."""

    def __init__(self, faker: Faker, owner: str, connection_id: str) -> None:
        self.faker, self.owner, self.connection_id = faker, owner, connection_id
        self.arrived = 0

    def drafted(
        self,
        read: Read,
        *,
        state: str = "open",
        anchor: date | None = DAY,
        also_showed: Sequence[dict[str, Any]] = (),
        beside: dict[str, Any] | None = None,
    ) -> Step:
        resolution = {"business": _draft(self.faker, read, self.arrived), **(beside or {})}
        return self._arrives(state, resolution, anchor, also_showed)

    def observed(
        self, *showed: dict[str, Any], state: str = "open", live: bool = True
    ) -> Step:
        return self._arrives(state, {}, DAY, showed, live=live)

    def _arrives(
        self,
        state: str,
        resolution: dict[str, Any],
        anchor: date | None,
        showed: Sequence[dict[str, Any]],
        *,
        live: bool = True,
    ) -> Step:
        event_id, number = str(uuid4()), self.arrived
        self.arrived += 1
        return Step(
            "arrives",
            event_id,
            _event(self.owner, event_id, state, resolution, number, anchor),
            tuple(self._observation(event_id, candidate, live) for candidate in showed),
        )

    def _observation(self, event_id: str, candidate: dict[str, Any], live: bool) -> Observation:
        external = uuid4().hex
        return Observation(
            id=str(uuid4()),
            user_id=self.owner,
            event_id=event_id,
            connection_id=self.connection_id,
            source="statement",
            external_id=external,
            fingerprint=sha256(external.encode()).hexdigest(),
            candidate=candidate,
            live=live,
            revisions=1,
            first_seen_at=STARTED,
            updated_at=STARTED,
        )


def _opening(faker: Faker, receipts: _Receipts, read: Read) -> list[Step]:
    """What every history holds whatever its seed: two receipts with a draft
    and two without one that repeat ``read``, the first without an anchor
    date, beside a recorded one, a dismissed one and one joined into another.
    One a day off is read again as the same. One leaves and comes back. One
    of each kind has nothing the rule can compare."""

    first = receipts.drafted(read, anchor=None)
    second = receipts.drafted(read)
    late = receipts.drafted({**read, "occurred_on": (DAY + timedelta(days=1)).isoformat()})
    return [
        first,
        receipts.observed(_showed(read)),
        receipts.drafted(read, state="accepted"),
        receipts.drafted(read, state="dismissed"),
        receipts.drafted(read, beside={"joined_into": str(uuid4())}),
        second,
        receipts.observed(_showed(read)),
        late,
        Step("is read again", late.event_id, draft=_draft(faker, read, receipts.arrived)),
        Step("leaves", second.event_id),
        Step("comes back", second.event_id),
        receipts.drafted({name: value for name, value in read.items() if name != "amount"}),
        receipts.observed(_showed(read), _showed(read)),
    ]


def _arrival(faker: Faker, receipts: _Receipts, shops: Sequence[str]) -> Step:
    """A receipt of the Business: three in five with a draft, the others with
    what their file showed, or with nothing the rule can read."""

    random = faker.random
    state = random.choice(
        ("open",) * 14 + ("accepting", "accepted", "accepted", "dismissed", "dismissed")
    )
    if random.random() > 0.6:
        lives = random.choice(((True,), (True,), (True,), (True, True), (False,), ()))
        return receipts.observed(
            *(_loosely(faker, _short(faker, _read(faker, shops))) for _ in lives),
            state=state,
            live=lives != (False,),
        )
    beside: dict[str, Any] = {}
    if random.random() < 0.3:
        beside = with_parties(
            beside, (Party(faker.company(), business_rnc()), Party(faker.company(), None))
        )
    if state == "open" and random.random() < 0.05:
        beside["joined_into"] = str(uuid4())
    return receipts.drafted(
        _short(faker, _read(faker, shops)),
        state=state,
        anchor=None if random.random() < 0.3 else DAY,
        also_showed=[_loosely(faker, _read(faker, shops))] if random.random() < 0.3 else (),
        beside=beside,
    )


def history(
    faker: Faker, shops: Sequence[str], owner: str, connection_id: str, arrivals: int
) -> list[Step]:
    """``arrivals`` receipts of one Business, and between them receipts that
    are read again, leave and come back."""

    random, receipts = faker.random, _Receipts(faker, owner, connection_id)
    steps = _opening(faker, receipts, repeated(shops))
    state: dict[str, str] = {}
    drafted: set[str] = set()

    def arrived(step: Step) -> None:
        if "joined_into" not in step.event.resolution:
            state[step.event_id] = step.event.state
        if "business" in step.event.resolution:
            drafted.add(step.event_id)

    for step in steps:
        if step.does == "arrives":
            arrived(step)
    while receipts.arrived < arrivals:
        step = _arrival(faker, receipts, shops)
        steps.append(step)
        arrived(step)
        if random.random() > 0.35:
            continue
        does: Does = random.choice(("leaves", "leaves", "comes back", "is read again"))
        among = [
            event_id
            for event_id, held in state.items()
            if held == ("dismissed" if does == "comes back" else "open")
            and (does != "is read again" or event_id in drafted)
        ]
        if not among:
            continue
        event_id = random.choice(among)
        state[event_id] = "dismissed" if does == "leaves" else "open"
        again = does == "is read again"
        steps.append(
            Step(
                does,
                event_id,
                draft=_draft(faker, _read(faker, shops), receipts.arrived) if again else None,
            )
        )
    return steps


def strangers(
    faker: Faker, shops: Sequence[str], owner: str, connection_id: str, count: int = 6
) -> list[Step]:
    """Receipts of the same person outside the Business, each with one read
    from the same pools. The first repeats the read every history repeats."""

    receipts = _Receipts(faker, owner, connection_id)
    reads = [repeated(shops), *(_read(faker, shops) for _ in range(count - 1))]
    return [receipts.observed(_showed(read)) for read in reads]


def seeded(
    faker: Faker, seed: int, owner: str, here: str, elsewhere: str, arrivals: int = 48
) -> tuple[list[Step], list[Step]]:
    """One Business's history through the connection ``here`` and the
    strangers beside it through ``elsewhere``, the same for a seed but for
    their ids."""

    faker.seed_instance(seed)
    shops = [faker.company() for _ in range(2)]
    return (
        history(faker, shops, owner, here, arrivals),
        strangers(faker, shops, owner, elsewhere),
    )


def month(faker: Faker, owner: str, connection_id: str, arrivals: int) -> list[Step]:
    """``arrivals`` open receipts with a draft, their dates spread over 27
    days, and last a receipt of the first day that repeats none of them."""

    receipts = _Receipts(faker, owner, connection_id)

    def read(day: int) -> Read:
        return {
            "counterparty": f"{faker.company()} {receipts.arrived}",
            "occurred_on": (DAY + timedelta(days=day)).isoformat(),
            "amount": f"{faker.random_int(1, 9999)}.{faker.random_int(0, 99):02d}",
            "currency": "DOP",
        }

    return [
        *(receipts.drafted(read(number % 27)) for number in range(arrivals)),
        receipts.drafted(read(0)),
    ]


def arrive(tx: ImportTx, step: Step) -> None:
    tx.put_event(step.event)
    for observation in step.observations:
        tx.put_observation(observation)


class _Listed:
    """The receipts one read of the store listed, for the rule to ask after."""

    def __init__(self, tx: ImportTx) -> None:
        self.observations = tx.observations
        self.events = {event.id: event for event in tx.events(EVERY_STATE)}

    def event(self, event_id: str) -> ImportEvent:
        if event_id not in self.events:
            raise EventNotFound()
        return self.events[event_id]


def told(tx: ImportTx, steps: Sequence[Step]) -> list[After]:
    """Runs ``steps`` as the app does: a receipt that arrives open or is read
    again is checked against the others, one that comes back is checked both
    ways, and one that leaves is only put away."""

    after = []
    for step in steps:
        if step.does == "arrives":
            arrive(tx, step)
            checked = step.event.state == "open" and "joined_into" not in step.event.resolution
        else:
            event = tx.event(step.event_id)
            changed: dict[str, Any] = {
                "leaves": {"state": "dismissed"},
                "comes back": {"state": "open"},
                "is read again": {"resolution": {**event.resolution, "business": step.draft}},
            }[step.does]
            tx.put_event(replace(event, version=event.version + 1, **changed))
            checked = step.does != "leaves"
        named = (
            flag_receipt_duplicates(tx, step.event_id, symmetric=step.does == "comes back")
            if checked
            else ()
        )
        listed = _Listed(tx)
        after.append(
            After(
                named,
                {
                    event.id: (
                        event.state,
                        event.attention,
                        event.attention_detail,
                        event.possible_duplicates,
                        event.version,
                        pending_duplicates(listed, event),
                    )
                    for event in listed.events.values()
                },
            )
        )
    return after


def shows_every_case(steps: Sequence[Step], told: Sequence[After]) -> None:
    """The history is no empty proof. Receipts with a draft and without one
    lack a value, and two are a day apart. Each kind named each kind. A
    receipt that was read again or came back named another, and a receipt's
    warning changed because another one left or came back."""

    arrived = {step.event_id: step for step in steps if step.does == "arrives"}
    drafted = {
        event_id: "business" in step.event.resolution for event_id, step in arrived.items()
    }
    keys = {
        event_id: event_key(step.event, lambda _, step=step: list(step.observations))
        for event_id, step in arrived.items()
    }
    assert {drafted[event_id] for event_id, key in keys.items() if key is None} == {True, False}
    assert any(
        one[0] == other[0] and one[2:] == other[2:] and one[1] != other[1]
        for one in filter(None, keys.values())
        for other in filter(None, keys.values())
    )
    assert {
        (drafted[step.event_id], drafted[other])
        for step, after in zip(steps, told, strict=True)
        for other in after.named
    } == {(True, True), (True, False), (False, True), (False, False)}
    assert {step.does for step, after in zip(steps, told, strict=True) if after.named} == {
        "arrives",
        "is read again",
        "comes back",
    }
    changed_another = {
        step.does
        for step, earlier, after in zip(steps[1:], told[:-1], told[1:], strict=True)
        if any(
            earlier.held[event_id] != held
            for event_id, held in after.held.items()
            if event_id != step.event_id and event_id in earlier.held
        )
    }
    assert changed_another >= {"leaves", "comes back"}
