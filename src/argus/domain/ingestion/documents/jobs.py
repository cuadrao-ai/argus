"""Durable document preparation: bounded attempts that recover a dead worker.

The API records one attempt per accepted preparation and leaves it on its row,
where a puller (``worker.DocumentWorker``) takes it. An attempt no process has
taken is waiting, however old, and costs nothing. A reconciler sweep requeues
an attempt whose worker died when the attempt provably never reached the
provider (no ``provider_call_started_at``), up to ``MAX_ATTEMPTS``.
An attempt that died past its provider marker with no saved result (a deploy,
a restart or a crash mid-read) is run again once, ``MAX_RERUNS``, as a new paid
attempt through the same admission; a rerun that dies the same way settles to
``needs_attention`` and only the owner's consented prepare or resume starts a
new paid attempt. The extractor's own second call when the provider times out
is made inside the same attempt under its lease. A superseded attempt cannot
claim the draft, and its late result is refused by the connection lease, so a
receipt is saved once however many attempts complete.

A take that failed for now (the provider timed out, broke off, answered 5xx or
429, or the breaker held the read back) goes back to ``queued`` with a
``not_before``, so no worker sleeps on it and the person keeps seeing it being
read. The provider calls of one read are counted on its job across every take,
reruns included, and stop at ``MAX_PROVIDER_CALLS``.

A read does not wait for ever. The sweep moves a read still waiting in the
queue ``READ_DEADLINE_SECONDS`` after it was asked for to ``needs_attention``
with ``READ_DEADLINE_PASSED``, whether a retry's wait, the open breaker or a
stopped worker held it there.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from contextvars import copy_context
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from functools import partial
from typing import TypeVar, overload

from loguru import logger

from argus.domain.ingestion.connections import (
    DEFAULT_LEASE,
    ConnectionNotFound,
    SourceConnection,
)
from argus.domain.ingestion.documents.config import (
    READ_DEADLINE_SECONDS,
    load_document_extraction_settings,
)
from argus.domain.ingestion.documents.failures import READ_DEADLINE_PASSED, Requeue
from argus.domain.ingestion.documents.models import (
    DocumentDraft,
    DocumentExtractionError,
    PreparationJob,
)
from argus.domain.ingestion.documents.read_log import ReadTimes, log_ready
from argus.domain.ingestion.documents.read_scope import read_refusal
from argus.domain.ingestion.documents.service import (
    DocumentServiceError,
    DocumentsService,
    lease_live,
)
from argus.domain.ingestion.documents.store import DocumentStore
from argus.domain.ingestion.whatsapp.held import finish_failed_write
from argus.domain.ingestion.whatsapp.landing import land_owed
from argus.domain.owner_scope import OwnerScope
from argus.observability.envelope import capture_exception
from argus.observability.product_events import actor_hash_for_user

MAX_ATTEMPTS = 3
MAX_RERUNS = 1
OUTCOME_UNKNOWN = "document_preparation_outcome_unknown"
# A pulled attempt that never claimed is presumed lost after the same window a
# lease lasts.
DISPATCH_WINDOW = DEFAULT_LEASE
READ_DEADLINE = timedelta(seconds=READ_DEADLINE_SECONDS)


def in_flight(
    draft: DocumentDraft,
    job: PreparationJob | None,
    connection: SourceConnection,
    now: datetime,
) -> bool:
    """The one liveness oracle: a held lease, an attempt no puller has taken
    yet however old, or a queued draft whose take (or, before any attempt,
    whose queueing) is younger than the window. An attempt recorded for an
    older draft version can never claim, so it is not in flight."""
    if lease_live(connection, now):
        return True
    if draft.status != "queued" or (job is not None and not dispatched(draft, job)):
        return False
    anchor = job.dispatched_at if job is not None else draft.updated_at
    return anchor is None or anchor + DISPATCH_WINDOW > now


def dispatched(draft: DocumentDraft, job: PreparationJob | None) -> bool:
    return job is not None and job.draft_version == draft.version


def read_expired(
    draft: DocumentDraft,
    job: PreparationJob | None,
    connection: SourceConnection,
    now: datetime,
) -> bool:
    """A read still waiting in the queue past its deadline. The deadline counts
    from when the read was asked for; a read with no attempt yet was asked for
    when its draft was queued. A read a worker has taken is left to end."""
    if draft.status != "queued" or lease_live(connection, now):
        return False
    waiting = dispatched(draft, job)
    if waiting and job.dispatched_at is not None:
        return False
    asked = (job.asked_at if waiting else None) or draft.updated_at
    return now >= asked + READ_DEADLINE


@dataclass
class SweepReport:
    redispatched: list[str] = field(default_factory=list)
    rerun: list[str] = field(default_factory=list)
    exhausted: list[str] = field(default_factory=list)
    outcome_unknown: list[str] = field(default_factory=list)
    expired: list[str] = field(default_factory=list)
    errors: int = 0


def own_claim(draft: DocumentDraft, job: PreparationJob | None) -> bool:
    """The current attempt wrote this ``preparing`` draft: it claimed the draft,
    and the draft moved exactly once since the version it was dispatched for."""
    return job is not None and job.claimed and draft.version == job.draft_version + 1


class OwedLandings:
    """The assigned WhatsApp files one sweep found waiting to land."""

    def __init__(self, service: DocumentsService) -> None:
        self.service = service
        self.found: set[str] = set()
        self.passed = False
        self.unknown = False

    def owes(self, connection_id: str) -> bool:
        """Whether the sweep leaves this staged file to its landing. Makes the
        sweep's one landing pass first; a pass that failed leaves every staged
        file to the next sweep."""
        if not self.passed:
            self.passed = True
            try:
                self.found = land_owed(self.service)
            except Exception as error:
                self.unknown = True
                capture_exception(error, job="whatsapp_landing")
                logger.warning(
                    "whatsapp_landing_pass_failed failure_mode={}", type(error).__name__
                )
        return self.unknown or connection_id in self.found


@dataclass
class LandingPasses:
    """The landing passes asked of the sweep."""

    land: Callable[[], object]
    download: Callable[[], Awaitable[bool]] | None = None
    download_wanted: asyncio.Event = field(default_factory=asyncio.Event)
    wanted: asyncio.Event = field(default_factory=asyncio.Event)


class PreparationJobs:
    """The row is the queue: every waiting attempt keeps its draft ``queued``
    until a puller takes it."""

    def __init__(self, service: DocumentsService) -> None:
        self.service = service

    def start(self, *, user_id: str, connection_id: str) -> None:
        """Record a fresh preparation unless an attempt is already in flight."""
        store, now = self.service.store, self.service.hub.clock()
        draft = store.draft(user_id=user_id, connection_id=connection_id)
        if draft is None:
            return
        connection = self.service.hub.connections.get_any_scope(
            user_id=user_id, connection_id=connection_id
        )
        job = store.job(user_id=user_id, connection_id=connection_id)
        if lease_live(connection, now) or (
            dispatched(draft, job) and in_flight(draft, job, connection, now)
        ):
            return
        if (
            draft.status != "queued"
            and store.get(user_id=user_id, connection_id=connection_id) is None
        ):
            return
        # A saved read with no source is never pulled, so it keeps its status.
        self._advance(
            user_id, connection_id, now, job, draft, attempt=1, requeue=draft.source_available
        )

    def sweep(self, *, limit: int = 50) -> SweepReport:
        report, now = SweepReport(), self.service.hub.clock()
        store, owed = self.service.store, OwedLandings(self.service)
        listed = store.pending(now=now, limit=limit)
        self._reconcile_each(listed, now, report, owed)
        if owed.found and len(listed) == limit:
            self._reconcile_each(
                self._listed_past(owed, listed, now, limit), now, report, owed
            )
        return report

    def _listed_past(
        self,
        owed: OwedLandings,
        listed: list[tuple[str, str]],
        now: datetime,
        limit: int,
    ) -> list[tuple[str, str]]:
        """The files a full list left out because files that wait to land, which
        the sweep leaves to their landing, took their places in it."""
        further = self.service.store.pending(now=now, limit=limit + len(owed.found))
        seen = set(listed)
        return [row for row in further if row not in seen]

    def _reconcile_each(
        self,
        listed: list[tuple[str, str]],
        now: datetime,
        report: SweepReport,
        owed: OwedLandings,
    ) -> None:
        for user_id, connection_id in listed:
            if connection_id in owed.found:
                continue
            try:
                self._reconcile(user_id, connection_id, now, report, owed)
            except ConnectionNotFound:
                continue
            except Exception as error:
                report.errors += 1
                logger.warning(
                    "Document preparation reconcile failed",
                    connection_id=connection_id,
                    failure_mode=type(error).__name__,
                )

    def _reconcile(
        self,
        user_id: str,
        connection_id: str,
        now: datetime,
        report: SweepReport,
        owed: OwedLandings | None = None,
    ) -> None:
        store = self.service.store
        draft = store.draft(user_id=user_id, connection_id=connection_id)
        job = store.job(user_id=user_id, connection_id=connection_id)
        connection = self.service.hub.connections.get_any_scope(
            user_id=user_id, connection_id=connection_id
        )
        if draft is None:
            return
        if draft.status == "queued" and not draft.source_available:
            if job is None and (owed or OwedLandings(self.service)).owes(connection_id):
                return
            if (
                draft.updated_at + DISPATCH_WINDOW <= now
                and not lease_live(connection, now)
                and self._settle(
                    user_id, connection_id, now, job, draft, "document_source_unavailable"
                )
            ):
                logger.warning(
                    "document_read_failed connection_id={} code=document_source_unavailable",
                    connection_id,
                )
            return
        if draft.status in {"queued", "preparing"}:
            if read_expired(draft, job, connection, now):
                if self._settle(
                    user_id, connection_id, now, job, draft, READ_DEADLINE_PASSED
                ):
                    report.expired.append(connection_id)
                    logger.warning(
                        "document_read_failed connection_id={} code={} kind=expired",
                        *(connection_id, READ_DEADLINE_PASSED),
                    )
                return
            if in_flight(draft, job, connection, now):
                return
            reason = "unclaimed" if draft.status == "queued" else "interrupted"
        elif draft.status == "needs_attention" and job is not None and job.retry:
            reason = "retryable_failure"
        else:
            return
        saved = store.get(user_id=user_id, connection_id=connection_id) is not None
        mine = own_claim(draft, job)
        if draft.status == "preparing" and not saved and not (
            mine and job.provider_call_started_at is None
        ):
            # The provider may have been reached. The current attempt's own
            # read is run again once, paid again; any other writer's is not.
            if mine and job.reruns < MAX_RERUNS:
                if self._advance(
                    user_id,
                    connection_id,
                    now,
                    job,
                    draft,
                    attempt=job.attempt + 1,
                    requeue=True,
                    reruns=job.reruns + 1,
                    carried=job,
                ):
                    report.rerun.append(connection_id)
                    logger.warning(
                        "Document preparation rerun after an interrupted provider call",
                        connection_id=connection_id,
                        attempt=job.attempt + 1,
                        reason=reason,
                    )
                return
            if self._settle(user_id, connection_id, now, job, draft, OUTCOME_UNKNOWN):
                report.outcome_unknown.append(connection_id)
                logger.warning(
                    "Document preparation outcome unknown; waiting for the owner",
                    connection_id=connection_id,
                    attempt=job.attempt if job is not None else None,
                    reason=reason,
                )
            return
        # A waiting attempt is in flight, so a queued draft here has no attempt
        # for its version and never ran.
        fresh = job is None or (draft.status == "queued" and not dispatched(draft, job))
        attempt = 1 if fresh or job is None else job.attempt + 1
        refused = read_refusal(connection.scope, draft) if fresh else None
        if refused and draft.status == "queued":
            # No attempt stands for this version, so no dispatch admitted this read.
            self.service.release_queued(
                user_id=user_id, connection_id=connection_id, scope=connection.scope, code=refused
            )
            return
        if attempt <= MAX_ATTEMPTS:
            if self._advance(
                user_id,
                connection_id,
                now,
                job,
                draft,
                attempt=attempt,
                requeue=True,
                # A saved preparation replays without a provider call.
                unmarked=not fresh and not saved,
                reruns=0 if fresh or job is None else job.reruns,
                carried=None if fresh else job,
            ):
                report.redispatched.append(connection_id)
                logger.info(
                    "Document preparation redispatched",
                    connection_id=connection_id,
                    attempt=attempt,
                    reason=reason,
                )
            return
        assert job is not None
        if self._settle(
            user_id,
            connection_id,
            now,
            job,
            draft,
            "document_preparation_interrupted",
        ):
            report.exhausted.append(connection_id)
            logger.warning(
                "Document preparation attempts exhausted",
                connection_id=connection_id,
                attempt=job.attempt,
                reason=reason,
            )

    def _settle(
        self,
        user_id: str,
        connection_id: str,
        now: datetime,
        job: PreparationJob | None,
        draft: DocumentDraft,
        code: str,
    ) -> bool:
        """End automatic work on this attempt; the owner decides what is next."""
        settled = (
            None
            if draft.status == "needs_attention"
            else self.service.revise(draft, status="needs_attention", error_code=code)
        )
        def write(store: DocumentStore) -> bool:
            if job is None:
                return settled is not None and store.update(
                    user_id=user_id, draft=settled, expected_version=draft.version
                )
            return store.advance(
                user_id=user_id,
                connection_id=connection_id,
                now=now,
                expected_attempt_id=job.attempt_id,
                job=job.model_copy(update={"retry": False}),
                draft=settled,
            )

        ended = finish_failed_write(self.service.store, user_id, draft, now, write)
        if ended:
            asked = (job.asked_at if job else None) or draft.created_at
            log_ready(
                connection_id,
                ReadTimes(asked, job.dispatched_at if job else None),
                now,
                attempt=job.attempt if job else 0,
                # A read retried after a failure still shows that failure.
                code=(settled or draft).error_code or code,
            )
        return ended

    def _advance(
        self,
        user_id: str,
        connection_id: str,
        now: datetime,
        job: PreparationJob | None,
        draft: DocumentDraft,
        *,
        attempt: int,
        requeue: bool,
        unmarked: bool = False,
        reruns: int = 0,
        carried: PreparationJob | None = None,
    ) -> bool:
        """Make a new attempt current and leave it for a puller. A sweep also
        returns an interrupted or failed draft to ``queued``. ``carried`` is
        the earlier attempt of the same read: its provider calls and waits
        still count, and so does the moment it was asked for."""
        requeued = (
            self.service.revise(draft, status="queued", error_code=None)
            if requeue and draft.status != "queued"
            else None
        )
        nxt = PreparationJob(
            attempt=attempt,
            attempt_id=str(uuid.uuid4()),
            draft_version=(requeued or draft).version,
            reruns=reruns,
            provider_calls=carried.provider_calls if carried else 0,
            retry_waited=carried.retry_waited if carried else 0,
            asked_at=(carried.asked_at if carried else None)
            or (requeued or draft).updated_at,
        )
        return self.service.store.advance(
            user_id=user_id,
            connection_id=connection_id,
            now=now,
            expected_attempt_id=job.attempt_id if job is not None else None,
            job=nxt,
            draft=requeued,
            unmarked=unmarked,
        )


async def sweep_forever(
    jobs: PreparationJobs,
    interval: float,
    upkeep: Callable[[], object] | None = None,
    scheduled_upkeep: Callable[[], datetime | None] | None = None,
    landings: LandingPasses | None = None,
) -> None:
    """Run maintenance at its usual pace and wake this same sweep for known
    deadlines. A landing pass that is asked for runs between two sweeps."""
    loop = asyncio.get_running_loop()
    next_regular = loop.time()
    await _rest(0.0, landings)
    while True:
        wake_at = None
        if scheduled_upkeep is not None:
            wake_at = await _to_end(scheduled_upkeep, "Scheduled document upkeep")
        if loop.time() >= next_regular:
            if upkeep is not None:
                await _to_end(upkeep, "Document upkeep")
            if load_document_extraction_settings().enabled:
                await _to_end(jobs.sweep, "Document preparation sweep")
            next_regular = loop.time() + interval
        delay = next_regular - loop.time()
        if wake_at is not None:
            # Subtract work already done on this pass from the absolute deadline.
            delay = min(delay, (wake_at - jobs.service.hub.clock()).total_seconds())
        await _rest(max(0.0, delay), landings)


async def _rest(seconds: float, landings: LandingPasses | None) -> None:
    """Wait ``seconds``, making each landing pass that is asked for meanwhile."""
    if landings is None:
        await asyncio.sleep(seconds)
        return
    loop = asyncio.get_running_loop()
    until = loop.time() + seconds
    while True:
        if landings.wanted.is_set():
            landings.wanted.clear()
            await _to_end(landings.land, "WhatsApp landing pass")
        if landings.download is not None and landings.download_wanted.is_set():
            landings.download_wanted.clear()
            try:
                if await landings.download():
                    landings.wanted.set()
            except Exception as error:
                logger.warning(
                    "WhatsApp download pass failed", failure_mode=type(error).__name__
                )
            return
        left = until - loop.time()
        if left <= 0:
            return
        try:
            await asyncio.wait_for(landings.wanted.wait(), left)
        except asyncio.TimeoutError:
            return


_Result = TypeVar("_Result")


@overload
async def _to_end(work: Callable[[], _Result]) -> _Result: ...


@overload
async def _to_end(work: Callable[[], _Result], name: str) -> _Result | None: ...


async def _to_end(work: Callable[[], _Result], name: str | None = None) -> _Result | None:
    """A cancel cannot stop a thread. Wait for its work before propagating the
    cancellation. A named maintenance pass logs failures; a read receives them."""
    # A thread future is not a Task that asyncio.run cancels at loop shutdown.
    running = asyncio.get_running_loop().run_in_executor(None, copy_context().run, work)
    try:
        return await asyncio.shield(running)
    except asyncio.CancelledError:
        while not running.done():
            try:
                await asyncio.wait({running})
            except asyncio.CancelledError:
                continue
        if not running.cancelled() and running.exception() is not None:
            logger.warning(
                f"{name or 'Document read'} failed while stopping",
                failure_mode=type(running.exception()).__name__,
            )
        raise
    except Exception as error:
        if name is None:
            raise
        logger.warning(f"{name} failed", failure_mode=type(error).__name__)


async def run_attempt(
    service: DocumentsService, connection_id: str, attempt_id: str
) -> str:
    """A puller's entry point for the attempt it took."""

    def open_attempt() -> tuple[str, OwnerScope] | None:
        user_id = service.store.owner(connection_id=connection_id)
        if user_id is None:
            return None
        try:
            # The job is keyed by its connection, so the draft keeps that scope.
            scope = service.hub.connections.get_any_scope(
                user_id=user_id, connection_id=connection_id
            ).scope
        except ConnectionNotFound:
            return None
        return user_id, scope

    opened = await _to_end(open_attempt)
    if opened is None:
        return "gone"
    user_id, scope = opened
    try:
        await service.resume(
            user_id=user_id,
            connection_id=connection_id,
            queued_only=True,
            attempt_id=attempt_id,
            scope=scope,
        )
        return "prepared"
    except (DocumentServiceError, DocumentExtractionError) as error:
        requeue = getattr(error, "requeue", None)
        if isinstance(requeue, Requeue):
            await _to_end(
                partial(_take_again, service, user_id, connection_id, attempt_id, requeue)
            )
        elif not (
            error.retryable
            and await _to_end(partial(_retry_later, service, user_id, connection_id, attempt_id))
        ):
            _ended(error)
        return error.code
    except Exception as error:
        from argus.domain.business.authority import ActionError

        _ended(error)
        if not isinstance(error, ActionError):
            capture_exception(
                error, job="document_preparation", actor_hash=actor_hash_for_user(user_id)
            )
        logger.warning(
            "Document preparation attempt failed",
            connection_id=connection_id,
            failure_mode=type(error).__name__,
        )
        return "document_extraction_failed"


def _retry_later(
    service: DocumentsService, user_id: str, connection_id: str, attempt_id: str
) -> bool:
    """Leave a read whose take failed before the provider was reached for
    the sweep to take again. False when the read ends here instead."""
    job = service.store.job(user_id=user_id, connection_id=connection_id)
    return (
        job is not None
        and job.attempt_id == attempt_id
        and job.provider_call_started_at is None
        and service.store.advance(
            user_id=user_id,
            connection_id=connection_id,
            now=service.hub.clock(),
            expected_attempt_id=attempt_id,
            job=job.model_copy(update={"retry": True}),
        )
    )


def _ended(error: BaseException) -> None:
    """Log the ready line of a read its take settled and nothing takes again."""
    ready = getattr(error, "ready", None)
    if ready is not None:
        ready()


def _take_again(
    service: DocumentsService,
    user_id: str,
    connection_id: str,
    attempt_id: str,
    requeue: Requeue,
) -> None:
    """Put the read this take left claimed back in the queue for its next
    take, in one write. The same read continues: its attempt number, reruns
    and provider calls stay. A take that lost its claim writes nothing, and
    the sweep recovers a read whose worker died before this write."""
    store, now = service.store, service.hub.clock()
    draft = store.draft(user_id=user_id, connection_id=connection_id)
    job = store.job(user_id=user_id, connection_id=connection_id)
    if (
        draft is None
        or job is None
        or job.attempt_id != attempt_id
        or draft.status != "preparing"
        or not own_claim(draft, job)
    ):
        return
    queued = service.revise(draft, status="queued", error_code=None)
    again = PreparationJob(
        attempt=job.attempt,
        attempt_id=str(uuid.uuid4()),
        draft_version=queued.version,
        reruns=job.reruns,
        provider_calls=job.provider_calls,
        not_before=now + timedelta(seconds=requeue.wait_seconds),
        asked_at=job.asked_at or now,
        retry_waited=job.retry_waited
        + (requeue.wait_seconds if requeue.charged else 0.0),
    )
    if store.advance(
        user_id=user_id,
        connection_id=connection_id,
        now=now,
        expected_attempt_id=attempt_id,
        job=again,
        draft=queued,
    ):
        logger.warning(
            "document_read_waits connection_id={} provider_calls={} "
            "wait_seconds={:.0f} charged={}",
            connection_id,
            job.provider_calls,
            requeue.wait_seconds,
            requeue.charged,
        )


def hold_back(
    service: DocumentsService, connection_id: str, attempt_id: str, until: datetime
) -> bool:
    """Return a read the breaker holds back to the queue until ``until``,
    before anything claimed it. The same attempt waits again, charged nothing.
    False when the read could not be put back; the caller then runs it and
    the breaker refuses it at the provider's door instead."""
    store = service.store
    user_id = store.owner(connection_id=connection_id)
    job = (
        store.job(user_id=user_id, connection_id=connection_id) if user_id else None
    )
    if user_id is None or job is None or job.attempt_id != attempt_id:
        return False
    return store.advance(
        user_id=user_id,
        connection_id=connection_id,
        now=service.hub.clock(),
        expected_attempt_id=attempt_id,
        job=job.model_copy(update={"dispatched_at": None, "not_before": until}),
    )
