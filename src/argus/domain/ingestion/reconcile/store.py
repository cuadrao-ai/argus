"""Reconciliation storage: one per-person transaction, two backends.

All reconciliation logic runs inside ``ImportStore.transaction(user_id, scope=...)`` so
submit, review and acceptance for one person serialize, while different
people never wait on each other. The in-memory twin restores its snapshot on
error; Postgres uses a transaction-scoped advisory lock.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator, Sequence
from contextlib import AbstractContextManager, contextmanager
from datetime import date
from typing import Protocol

from argus.domain.ingestion.reconcile.model import (
    AccountLink,
    EventNotFound,
    ImportEvent,
    Observation,
)
from argus.domain.owner_scope import OwnerScope, holds, space_id


class ImportTx(Protocol):
    def observation(self, connection_id: str, external_id: str) -> Observation | None: ...
    def observations(self, event_id: str) -> list[Observation]: ...
    def observations_of(self, event_ids: Sequence[str]) -> dict[str, list[Observation]]: ...
    def connection_observations(self, connection_id: str) -> list[Observation]: ...
    def event(self, event_id: str) -> ImportEvent: ...
    def nearby(self, start: date, end: date) -> list[ImportEvent]: ...
    def events(
        self, states: tuple[str, ...], without: Sequence[str] = ()
    ) -> list[ImportEvent]:
        """The listed events in ``states``, oldest first, but those of
        ``without``."""

    def events_dated(self, states: tuple[str, ...], day: str) -> list[ImportEvent]:
        """The events in ``states`` whose Business draft stores ``day`` as its
        date, and the ones with no Business draft, whose date is in their
        observations."""

    def receipt_events(
        self, states: tuple[str, ...], connection_ids: Sequence[str]
    ) -> list[ImportEvent]: ...
    def activity_links(self) -> dict[str, str]: ...
    def links(self) -> dict[tuple[str, str], str]: ...
    def put_event(self, event: ImportEvent) -> None: ...
    def delete_event(self, event_id: str) -> None: ...
    def put_observation(self, observation: Observation) -> None: ...
    def delete_observation(self, observation_id: str) -> None: ...
    def put_link(self, link: AccountLink) -> None: ...
    def delete_links(self, connection_id: str) -> None: ...


class ImportStore(Protocol):
    def transaction(
        self, user_id: str, *, scope: OwnerScope
    ) -> AbstractContextManager[ImportTx]: ...

    def reading(
        self, user_id: str, *, scope: OwnerScope
    ) -> AbstractContextManager[ImportTx]:
        """A transaction that only reads."""


class _MemoryTx:
    def __init__(
        self, store: InMemoryImportStore, user_id: str, scope: OwnerScope
    ) -> None:
        self._s = store
        self._user = user_id
        self._scope = scope

    def _mine(self, event: ImportEvent) -> bool:
        return event.user_id == self._user and holds(
            self._scope, self._s.event_spaces.get(event.id)
        )

    def observation(self, connection_id: str, external_id: str) -> Observation | None:
        return self._s.observations.get((self._user, connection_id, external_id))

    def observations(self, event_id: str) -> list[Observation]:
        return sorted(
            (o for o in self._s.observations.values() if o.event_id == event_id),
            key=lambda o: (o.first_seen_at, o.id),
        )

    def observations_of(self, event_ids: Sequence[str]) -> dict[str, list[Observation]]:
        wanted = set(event_ids)
        found: dict[str, list[Observation]] = {}
        for o in sorted(self._s.observations.values(), key=lambda o: (o.first_seen_at, o.id)):
            if o.event_id in wanted:
                found.setdefault(o.event_id, []).append(o)
        return found

    def connection_observations(self, connection_id: str) -> list[Observation]:
        return [
            o
            for (user, conn, _), o in self._s.observations.items()
            if user == self._user and conn == connection_id
        ]

    def event(self, event_id: str) -> ImportEvent:
        event = self._s.events.get(event_id)
        if event is None or not self._mine(event):
            raise EventNotFound()
        return event

    def nearby(self, start: date, end: date) -> list[ImportEvent]:
        return [
            e
            for e in self._s.events.values()
            if self._mine(e) and e.anchor_on is not None and start <= e.anchor_on <= end
        ]

    def events(
        self, states: tuple[str, ...], without: Sequence[str] = ()
    ) -> list[ImportEvent]:
        found = [
            e
            for e in self._s.events.values()
            if self._mine(e) and e.state in states and e.id not in without
        ]
        return sorted(found, key=lambda e: (e.created_at, e.id))

    def events_dated(self, states: tuple[str, ...], day: str) -> list[ImportEvent]:
        return [
            e
            for e in self.events(states)
            if (draft := e.resolution.get("business")) is None
            or draft.get("facts", {}).get("occurred_on", {}).get("value") == day
        ]

    def receipt_events(
        self, states: tuple[str, ...], connection_ids: Sequence[str]
    ) -> list[ImportEvent]:
        listed = self.events(states)
        connections = set(connection_ids)
        observed = [
            e
            for e in listed
            if any(o.connection_id in connections for o in self.observations(e.id))
        ]
        wanted = {e.id for e in observed} | {
            other for e in observed for other in e.possible_duplicates
        }
        return [e for e in listed if e.id in wanted]

    def activity_links(self) -> dict[str, str]:
        """Recorded activity id to the import event that points at it."""

        return {
            e.activity_id: e.id
            for e in self._s.events.values()
            if self._mine(e) and e.activity_id
        }

    def links(self) -> dict[tuple[str, str], str]:
        return {
            (link.connection_id, link.account_key): link.account_id
            for (user, _, _), link in self._s.links.items()
            if user == self._user
        }

    def put_event(self, event: ImportEvent) -> None:
        if event.activity_id and any(
            e.id != event.id
            and e.user_id == self._user
            and e.activity_id == event.activity_id
            for e in self._s.events.values()
        ):
            # Mirrors the database's one-import-per-activity unique index.
            raise ValueError("activity already has an import event")
        stored = self._s.events.get(event.id)
        if stored is not None and not self._mine(stored):
            return
        self._s.events[event.id] = event
        self._s.event_spaces[event.id] = space_id(self._scope)

    def delete_event(self, event_id: str) -> None:
        stored = self._s.events.get(event_id)
        if stored is not None and self._mine(stored):
            del self._s.events[event_id]
            self._s.event_spaces.pop(event_id, None)

    def put_observation(self, observation: Observation) -> None:
        key = (self._user, observation.connection_id, observation.external_id)
        self._s.observations[key] = observation

    def delete_observation(self, observation_id: str) -> None:
        for key, o in list(self._s.observations.items()):
            if o.id == observation_id:
                del self._s.observations[key]

    def put_link(self, link: AccountLink) -> None:
        self._s.links[(self._user, link.connection_id, link.account_key)] = link

    def delete_links(self, connection_id: str) -> None:
        for key in [
            k for k in self._s.links if k[0] == self._user and k[1] == connection_id
        ]:
            del self._s.links[key]


class InMemoryImportStore:
    def __init__(self) -> None:
        self.events: dict[str, ImportEvent] = {}
        # Event id to its stored ``owner_space_id``, set from the transaction scope.
        self.event_spaces: dict[str, str | None] = {}
        self.observations: dict[tuple[str, str, str], Observation] = {}
        self.links: dict[tuple[str, str, str], AccountLink] = {}
        self._lock = threading.RLock()

    @contextmanager
    def transaction(self, user_id: str, *, scope: OwnerScope) -> Iterator[ImportTx]:
        with self._lock:
            snapshot = (
                dict(self.events),
                dict(self.event_spaces),
                dict(self.observations),
                dict(self.links),
            )
            try:
                yield _MemoryTx(self, user_id, scope)
            except BaseException:
                self.events, self.event_spaces, self.observations, self.links = snapshot
                raise

    reading = transaction
