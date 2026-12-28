"""One signed delivery in, one durable record per message, at most one capture.

The destination for a capture is read only from the active sender link that
matches the HMAC of the signed ``from`` field. Message text, filenames and
captions never choose an owner, and a phone number typed in text proves
nothing. The Business destination applies the owner's receipt-reading choice.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from time import monotonic
from typing import TYPE_CHECKING, Any, Protocol, TypeVar

from loguru import logger

from argus.domain.ingestion.whatsapp.downloads import (
    MAX_DOWNLOAD_ATTEMPTS,
    DownloadCodec,
    OwedDownload,
    retry_after,
)
from argus.domain.ingestion.whatsapp.identity import (
    WhatsAppKeys,
    code_candidates,
    last4,
    mint_code,
    ref,
)
from argus.domain.ingestion.whatsapp.media import (
    ACCEPTED_MEDIA_TYPES,
    FetchedMedia,
    MediaRejected,
    MediaUnavailable,
    safe_graph_log_value,
)
from argus.domain.ingestion.whatsapp.payload import (
    Delivery,
    InboundMessage,
    MediaMessage,
    TextMessage,
    UnsupportedMessage,
)
from argus.domain.ingestion.whatsapp.reactions import (
    FileReactions,
    saved,
)
from argus.domain.ingestion.whatsapp.replies import (
    ReplyFailed,
    ReplyTransport,
    compose_reply,
    reply_payload,
)
from argus.domain.ingestion.whatsapp.reply_groups import (
    FAILURE_REASONS,
    PendingFailure,
    ReplyGroupCodec,
    suppressed,
)
from argus.domain.ingestion.whatsapp.reply_groups_postgres import (
    CaptureForReply,
    ReplyEnrollment,
)
from argus.domain.ingestion.whatsapp.store import (
    CapturePublisher,
    CaptureSource,
    ReplyLanguage,
    SenderLink,
    Settlement,
    WhatsAppStore,
)
from argus.domain.ingestion.whatsapp.store_postgres import PostgresWhatsAppStore

if TYPE_CHECKING:
    from loguru import Logger

CLAIM_SECONDS = 90
# Processing must end, and settle, while its claim is still held.
PROCESSING_SECONDS = CLAIM_SECONDS - 15
# While work runs, including a capture thread that outlives its cancellation,
# the claim is renewed this often, so it never lapses under a live worker.
RENEW_SECONDS = CLAIM_SECONDS / 3
CODE_TTL = timedelta(minutes=10)
SERVICE_WINDOW = timedelta(hours=24)
_Result = TypeVar("_Result")
_REPLY_REJECTION = re.compile(r"([1-5][0-9]{2})(?::([0-9]{1,10}))?")


class DeliveryInFlight(Exception):
    """Another worker holds a live claim on an unsettled message; ask Meta to retry."""


class CaptureRejected(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Captured:
    connection_id: str
    already_held: bool
    storage_user_id: str
    space_id: str | None
    # The receipt was queued for reading; the destination decides at capture.
    reading: bool = False
    previous_business_copy: bool = False


class IntakeDestination(CapturePublisher, Protocol):
    """Stage and publish receipts for the sender of a signed delivery."""

    def report_arrival(self, settled: Settlement) -> None: ...

    async def capture(
        self,
        *,
        owner_id: str,
        content: bytes,
        filename: str,
        media_type: str,
        source_text: str | None,
    ) -> Captured: ...


class MediaSource(Protocol):
    async def fetch(self, media_id: str) -> FetchedMedia: ...


@dataclass(frozen=True)
class IssuedCode:
    code: str
    expires_at: datetime


@dataclass
class _Lease:
    """The current fenced claim token; the heartbeat moves it forward."""

    held: datetime | None
    done: asyncio.Event = field(default_factory=asyncio.Event)


async def _bounded(task: asyncio.Task, timeout: float) -> Any:
    """``task``'s result within ``timeout`` seconds. On timeout or on the
    caller's cancellation the task is cancelled and awaited to its end, its
    cleanup included, before ``TimeoutError`` or the cancellation is raised.
    ``asyncio.wait_for`` cannot promise that: on Python 3.10 a second
    cancellation escapes it while the cancelled work is still running."""

    cancelled = False
    try:
        await asyncio.wait({task}, timeout=timeout)
    except asyncio.CancelledError:
        cancelled = True
    timed_out = not cancelled and not task.done()
    if not task.done():
        task.cancel()
    while not task.done():
        try:
            await asyncio.wait({task})
        except asyncio.CancelledError:
            cancelled = True
            task.cancel()
    if cancelled:
        raise asyncio.CancelledError
    if timed_out:
        raise asyncio.TimeoutError
    return task.result()


async def _finish(task: asyncio.Task[_Result]) -> _Result:
    """Wait for a started write even if the caller is cancelled."""

    cancelled = False
    while not task.done():
        try:
            await asyncio.wait({task})
        except asyncio.CancelledError:
            cancelled = True
    if cancelled:
        task.exception()
        raise asyncio.CancelledError
    return task.result()


async def _stop(lease: _Lease, task: asyncio.Task | None) -> None:
    """Let an in-flight renewal hand over its updated claim before stopping."""

    lease.done.set()
    if task is not None:
        await _finish(task)


@dataclass(frozen=True)
class _Held:
    """One message whose claim this worker holds."""

    message: InboundMessage
    sender: bytes
    key: bytes
    held: datetime | None
    log: Any


class WhatsAppIntake:
    def __init__(
        self,
        *,
        store: WhatsAppStore,
        keys: WhatsAppKeys,
        media: MediaSource,
        destination: IntakeDestination,
        clock: Callable[[], datetime],
        transport: ReplyTransport | None = None,
        app_origin: str | None = None,
        max_bytes: int,
        send_enabled: Callable[[], bool] = lambda: True,
        reply_codec: ReplyGroupCodec | None = None,
        download_codec: DownloadCodec | None = None,
        intake_enabled: Callable[[], bool] = lambda: True,
    ) -> None:
        self.store, self.keys, self.media = store, keys, media
        self.destination, self.clock = destination, clock
        self.transport = transport
        self.processing_seconds: float = PROCESSING_SECONDS
        self.renew_seconds: float = RENEW_SECONDS
        self.send_enabled = send_enabled
        self.reply_codec = reply_codec
        self.download_codec = download_codec
        self.intake_enabled = intake_enabled

    def issue_code(
        self, *, destination_owner_id: str, reply_language: ReplyLanguage, disclosure: str
    ) -> IssuedCode:
        """A new single-use code; any earlier unused code for this owner stops working.

        ``reply_language`` is the web language the owner is using now. The link
        the code creates keeps it, and every WhatsApp reply uses it.
        """

        code = mint_code()
        now = self.clock()
        expires_at = now + CODE_TTL
        self.store.issue_code(
            destination_owner_id=destination_owner_id,
            code_digest=self.keys.code(code),
            reply_language=reply_language,
            disclosure=disclosure,
            now=now,
            expires_at=expires_at,
        )
        return IssuedCode(code, expires_at)

    @staticmethod
    def _observe_delivery(delivery: Delivery) -> None:
        logger.info(
            "WhatsApp delivery verified",
            messages=len(delivery.messages),
            ignored_messages=delivery.ignored_messages,
            statuses=delivery.statuses,
            other_numbers=delivery.other_numbers,
        )
        for failure in delivery.failures:
            logger.warning(
                f"WhatsApp outbound delivery failed: code={failure.code or 'unknown'} "
                f"reason={failure.reason}",
                event="whatsapp_delivery_failed",
                graph_code=failure.code,
                failure_reason=failure.reason,
            )

    async def accept(self, delivery: Delivery) -> None:
        if not isinstance(self.store, PostgresWhatsAppStore):
            await self.handle(delivery)
            return
        self._observe_delivery(delivery)
        if not delivery.messages:
            return
        for message, settlement in await asyncio.to_thread(
            self._accept_delivery, delivery
        ):
            sender = self.keys.sender(message.sender)
            key = self.keys.message(message.id)
            log = logger.bind(message_ref=ref(key), sender_ref=ref(sender))
            try:
                await self._reply(message, settlement, log)
            except Exception as error:
                log.warning(
                    "WhatsApp acknowledgement not sent", failure_mode=type(error).__name__
                )

    def _accept_delivery(
        self, delivery: Delivery
    ) -> list[tuple[InboundMessage, Settlement]]:
        assert isinstance(self.store, PostgresWhatsAppStore)
        now = self.clock()
        messages = {}
        for message in delivery.messages:
            messages.setdefault(
                self.keys.message(message.id), (message, self.keys.sender(message.sender))
            )
        outcomes = []
        memberships = []
        replies = []
        with self.store.accepting(
            list(messages), [sender for _, sender in messages.values()], now
        ) as (
            db,
            rows,
            links,
            grouped,
        ):
            for key, (message, sender) in messages.items():
                row = rows[key]
                if not row.retryable:
                    continue
                if row.claim_until is not None and row.claim_until > now:
                    raise DeliveryInFlight()
                link = links.get(sender)
                envelope = None
                if link is None:
                    candidates = (
                        code_candidates(message.body)
                        if isinstance(message, TextMessage)
                        else []
                    )
                    for code in candidates:
                        link = self.store.redeem_on(
                            db,
                            code_digest=self.keys.code(code),
                            sender_hash=sender,
                            last4=last4(message.sender),
                            now=now,
                        )
                        if link:
                            links[sender] = link
                            break
                    if link is not None:
                        settlement = Settlement(
                            "linked",
                            link.destination_owner_id,
                            reply_language=link.reply_language,
                            sender_link_id=link.id,
                        )
                        replies.append((message, settlement))
                    else:
                        settlement = Settlement(
                            "rejected",
                            error_code="whatsapp_link_code_invalid"
                            if candidates
                            else "whatsapp_sender_not_linked",
                        )
                        if candidates:
                            replies.append((message, settlement))
                else:
                    owner = link.destination_owner_id
                    media = isinstance(message, MediaMessage)
                    accepted = media and message.mime_type in ACCEPTED_MEDIA_TYPES
                    settlement = (
                        Settlement("received", owner) if accepted else self._reject_linked(message, owner)
                    )
                    if isinstance(message, MediaMessage) and (accepted or self.send_enabled()):
                        if self.download_codec is None:
                            raise RuntimeError("whatsapp_download_codec_unavailable")
                        envelope = self.download_codec.seal(
                            key, message, link.id, include_media=accepted,
                        ).hex()
                    failed_file = (
                        media and settlement.status == "rejected"
                    )
                    codec = self._grouping_codec()
                    group_id = grouped.get(key)
                    if codec is not None and (group_id is None or failed_file):
                        memberships.append(
                            ReplyEnrollment(
                                codec.pending(message, link),
                                link.id,
                                row.received_at,
                                failed_file=failed_file,
                                group_id=group_id,
                            )
                        )
                outcomes.append(
                    dict(
                        key=key.hex(),
                        status=settlement.status,
                        owner=settlement.destination_owner_id,
                        code=settlement.error_code,
                        envelope=envelope,
                    )
                )
            if memberships:
                self.store.reply_groups.enroll_claimed(db, memberships)
            if outcomes:
                self.store.publish_delivery(
                    db, outcomes, now, wake=any(row["envelope"] for row in outcomes)
                )
        return replies

    @staticmethod
    def _reject_linked(message: InboundMessage, owner: str) -> Settlement:
        if isinstance(message, TextMessage):
            code = "whatsapp_receipt_missing"
        elif isinstance(message, UnsupportedMessage):
            code = "whatsapp_message_unsupported"
        else:
            code = "whatsapp_media_unsupported"
        return Settlement("rejected", owner, error_code=code)

    async def download_due(self, *, limit: int, budget_seconds: float = 50) -> int:
        if not isinstance(self.store, PostgresWhatsAppStore) or not self.intake_enabled():
            return 0
        if self.download_codec is None:
            raise RuntimeError("whatsapp_download_codec_unavailable")
        deadline = monotonic() + budget_seconds
        marks: dict[bytes, tuple[MediaMessage, str, str, int]] = {}
        first: dict[bytes, tuple[datetime, int]] = {}

        async def received(
            message: MediaMessage, owed: OwedDownload, link_id: str, reacting: bool,
        ) -> None:
            previous = marks.get(owed.sender)
            stamp = message.sent_at, owed.arrival_sequence
            if previous is None or stamp >= (previous[0].sent_at, previous[3]):
                marks[owed.sender] = message, owed.owner, link_id, owed.arrival_sequence
            if (
                reacting and owed.sender not in first and self.transport is not None
                and self.intake_enabled() and self.send_enabled()
            ):
                current = await asyncio.to_thread(self.store.sender_link, sender_hash=owed.sender)
                if await self._mark_read(message, owed.sender, owed.owner, link_id, current):
                    first[owed.sender] = stamp

        try:
            for count in range(limit):
                if monotonic() >= deadline or not self.intake_enabled():
                    return count
                now = self.clock()
                owed = await asyncio.to_thread(
                    self.store.claim_download,
                    now=now,
                    lease=now + timedelta(seconds=CLAIM_SECONDS),
                )
                if owed is None:
                    return count
                await self._download(
                    owed, timeout=max(1, deadline - monotonic()), received=received
                )
            return limit
        finally:
            marks = {
                sender: row for sender, row in marks.items()
                if sender not in first or (row[0].sent_at, row[3]) > first[sender]
            }
            if marks and self.transport is not None and self.intake_enabled() and self.send_enabled():
                current = await asyncio.to_thread(self.store.sender_links, list(marks))
                await asyncio.gather(*(
                    self._mark_read(message, sender, owner, link_id, current.get(sender))
                    for sender, (message, owner, link_id, _) in marks.items()
                ))

    async def _download(
        self, owed: OwedDownload, *, timeout: float,
        received: Callable[[MediaMessage, OwedDownload, str, bool], Awaitable[None]],
    ) -> None:
        assert self.download_codec is not None
        log = logger.bind(message_ref=ref(owed.key), sender_ref=ref(owed.sender))
        try:
            message, link_id = self.download_codec.open(owed)
        except Exception as error:
            log.warning(
                "WhatsApp download envelope could not be opened",
                failure_mode=type(error).__name__,
            )
            if owed.acknowledgement_only:
                await asyncio.to_thread(self.store.finish_rejected_download, owed.key, owed.lease, self.clock())
            else:
                await self._settle(
                    owed.key,
                    owed.lease,
                    Settlement("failed", error_code="whatsapp_processing_failed"),
                )
            return
        if owed.acknowledgement_only:
            if await asyncio.to_thread(self.store.finish_rejected_download, owed.key, owed.lease, self.clock()):
                await received(message, owed, link_id, False)
            return
        item = _Held(message, owed.sender, owed.key, owed.lease, log)

        async def settled(outcome: Settlement) -> None:
            if outcome.destination_owner_id == owed.owner:
                await received(message, owed, link_id, saved(outcome))

        await self._process(item, owed=owed, link_id=link_id, timeout=timeout, received=settled)

    async def handle(self, delivery: Delivery) -> None:
        self._observe_delivery(delivery)
        in_flight = False
        first_error: Exception | None = None
        arrived_at = self.clock()
        unlinked_files: dict[str, list[MediaMessage]] = {}
        if len(delivery.messages) > 1 and isinstance(self.store, PostgresWhatsAppStore):
            by_sender: dict[str, list[MediaMessage]] = {}
            for message in delivery.messages:
                if isinstance(message, MediaMessage):
                    by_sender.setdefault(message.sender, []).append(message)
            for sender, files in by_sender.items():
                if not await asyncio.to_thread(self._admit_files, files, arrived_at):
                    unlinked_files[sender] = files
        for message in delivery.messages:
            try:
                claimed = await self._claim(message)
                if isinstance(claimed, _Held):
                    in_flight = not await self._process(claimed) or in_flight
                else:
                    in_flight = not claimed or in_flight
                if isinstance(message, TextMessage) and message.sender in unlinked_files:
                    # A link code in this envelope can authorize the remaining files.
                    if await asyncio.to_thread(
                        self._admit_files, unlinked_files[message.sender], arrived_at
                    ):
                        del unlinked_files[message.sender]
            except Exception as error:
                first_error = first_error or error
        if first_error is not None:
            raise first_error
        if in_flight:
            raise DeliveryInFlight()

    def _grouping_codec(self) -> ReplyGroupCodec | None:
        # A linked file can be captured without reply encryption when sending is off.
        if self.reply_codec is None and self.send_enabled():
            raise RuntimeError("whatsapp_reply_grouping_unavailable")
        return self.reply_codec

    def _admit_files(self, files: list[MediaMessage], arrived_at: datetime) -> bool:
        assert isinstance(self.store, PostgresWhatsAppStore)
        link = self.store.sender_link(sender_hash=self.keys.sender(files[0].sender))
        if link is None:
            return False
        codec = self._grouping_codec()
        if codec is not None:
            self.store.reply_groups.start_envelope(
                [codec.pending(file, link) for file in files], arrived_at
            )
        return True

    async def _claim(self, message: InboundMessage) -> _Held | bool:
        """Commit this message's claim. A ``_Held`` means this worker owns it;
        otherwise ``True`` when it is already settled and ``False`` while
        another claim still holds it unsettled."""

        sender = self.keys.sender(message.sender)
        key = self.keys.message(message.id)
        now = self.clock()
        claim = await asyncio.to_thread(
            self.store.claim,
            provider_message_key=key,
            sender_hash=sender,
            now=now,
            claim_until=now + timedelta(seconds=CLAIM_SECONDS),
        )
        log = logger.bind(message_ref=ref(key), sender_ref=ref(sender))
        if not claim.claimed:
            log.info("WhatsApp message replayed", status=claim.record.status)
            return not claim.record.retryable
        return _Held(message, sender, key, claim.record.claim_until, log)

    async def _process(
        self,
        item: _Held,
        *,
        owed: OwedDownload | None = None,
        link_id: str | None = None,
        timeout: float | None = None,
        received: Callable[[Settlement], Awaitable[None]] | None = None,
    ) -> bool:
        """Finish one claimed message; ``False`` when the claim was lost first."""

        message, sender, key, held, log = (
            item.message,
            item.sender,
            item.key,
            item.held,
            item.log,
        )
        lease = _Lease(held)
        if held is not None:
            # Confirm the claim is still ours before starting work.
            try:
                renewed = await self._renew(key, lease)
            except Exception as error:
                # An unproven lease stays silent until redelivery.
                log.warning(
                    "WhatsApp claim renewal failed before work",
                    failure_mode=type(error).__name__,
                )
                return False
            if not renewed:
                log.info("WhatsApp claim taken by another worker; skipped")
                return False
        # The work is a retained task: the documents service ends it only
        # once a cancelled capture thread has ended, and the heartbeat is
        # stopped only after that, even when this coroutine is cancelled, so
        # the claim is renewed for as long as the thread lives.
        heartbeat = (
            asyncio.create_task(self._heartbeat(key, lease)) if held is not None else None
        )
        duration = (
            min(timeout, self.processing_seconds)
            if timeout is not None
            else self.processing_seconds
        )
        deadline = monotonic() + duration
        work = asyncio.create_task(
            self._decide(message, sender)
            if owed is None
            else self._decide_download(message, owed, link_id)
        )
        try:
            settlement, pending = await _bounded(work, duration)
        except Exception as error:
            code = (
                "whatsapp_processing_timeout"
                if isinstance(error, asyncio.TimeoutError)
                else "whatsapp_processing_failed"
            )
            await _stop(lease, heartbeat)
            if owed is not None and await self._retry_owed(owed, lease.held, message):
                log.warning(
                    "WhatsApp download deferred", failure_mode=type(error).__name__
                )
                return True
            if owed is not None:
                settled = await self._settle_download_failure(
                    item, owed, link_id, lease.held, code
                )
            else:
                settled = await self._settle(
                    key, lease.held, Settlement("failed", error_code=code)
                )
            log.warning("WhatsApp message failed", failure_mode=type(error).__name__)
            if settled is None:
                # Another worker owns the claim now; its outcome is the one
                # the sender hears, so this worker stays silent.
                log.warning("WhatsApp message claim lost before settling")
                return False
            if received is not None:
                await received(settled)
            raise
        except BaseException:
            await _stop(lease, heartbeat)
            raise
        await _stop(lease, heartbeat)
        held = lease.held
        if (
            owed is not None
            and settlement.status == "failed"
            and settlement.error_code
            not in {
                "whatsapp_media_expired",
                "sender_link_revoked",
            }
            and await self._retry_owed(owed, held, message)
        ):
            return True
        try:
            settled = await self._settle(
                key, held, settlement, reply_failure=pending, deadline=deadline
            )
        except Exception as error:
            if owed is not None and await self._retry_owed(owed, held, message):
                log.warning(
                    "WhatsApp settlement deferred", failure_mode=type(error).__name__
                )
                return True
            # A rolled-back capture is no longer running. Release only this attempt's
            # lease; a concurrent settlement or redelivery keeps its own outcome.
            if owed is not None or pending is not None:
                try:
                    code = "whatsapp_settlement_failed"
                    if owed is not None:
                        failure = await self._settle_download_failure(item, owed, link_id, held, code)
                        if failure is not None and received is not None:
                            await received(failure)
                    else:
                        await self._settle(
                            key, held, Settlement("failed", error_code=code), deadline=deadline
                        )
                except Exception as error:
                    log.warning(
                        "WhatsApp claim release failed", failure_mode=type(error).__name__
                    )
            raise
        if settled is None:
            log.warning("WhatsApp message claim lost before settling")
            return False
        settlement = settled
        if received is None:
            await self._reply(message, settlement, log)
        else:
            await received(settlement)
        await self._react(message, settlement, log)
        if settlement.report_arrival:
            self.destination.report_arrival(settlement)
        log.info(
            "WhatsApp message settled",
            status=settlement.status,
            error_code=settlement.error_code,
        )
        if settlement.error_code in FAILURE_REASONS:
            log.info(
                "WhatsApp failed file grouped",
                event="whatsapp_file_failure",
                reason=FAILURE_REASONS[settlement.error_code],
            )
        return True

    async def _retry_owed(
        self, owed: OwedDownload, held: datetime | None, message: InboundMessage
    ) -> bool:
        assert isinstance(self.store, PostgresWhatsAppStore) and held is not None
        now = self.clock()
        end = message.sent_at + SERVICE_WINDOW
        if owed.attempts >= MAX_DOWNLOAD_ATTEMPTS or now >= end:
            return False
        await asyncio.to_thread(
            self.store.retry_download,
            owed.key,
            held,
            now,
            min(retry_after(now, owed.attempts), end),
        )
        return True

    async def _owed_link(self, owed: OwedDownload, link_id: str | None) -> SenderLink | None:
        link = await asyncio.to_thread(self.store.sender_link, sender_hash=owed.sender)
        if link and link.id == link_id and link.destination_owner_id == owed.owner:
            return link
        return None

    async def _settle_download_failure(
        self,
        item: _Held,
        owed: OwedDownload,
        link_id: str | None,
        held: datetime | None,
        code: str,
    ) -> Settlement | None:
        link = await self._owed_link(owed, link_id)
        if link is None:
            return await self._settle(
                item.key, held, Settlement("failed", error_code="sender_link_revoked")
            )
        codec = self._grouping_codec()
        return await self._settle(
            item.key,
            held,
            Settlement("failed", owed.owner, error_code=code),
            reply_failure=codec.pending(item.message, link) if codec is not None else None,
        )

    async def _decide_download(
        self, message: MediaMessage, owed: OwedDownload, link_id: str | None
    ) -> tuple[Settlement, PendingFailure | None]:
        link = await self._owed_link(owed, link_id)
        if link is None:
            return Settlement("failed", error_code="sender_link_revoked"), None
        codec = self._grouping_codec()
        pending = codec.pending(message, link) if codec is not None else None
        if owed.exhausted or self.clock() - message.sent_at >= SERVICE_WINDOW:
            settlement = Settlement(
                "failed", owed.owner, error_code="whatsapp_media_expired"
            )
        else:
            settlement = await self._capture(message, owed.owner)
        return replace(
            settlement, reply_language=link.reply_language, sender_link_id=link.id
        ), pending

    async def _renew(self, key: bytes, lease: _Lease) -> bool:
        assert lease.held is not None
        now = self.clock()
        renewed = await asyncio.to_thread(
            self.store.renew,
            provider_message_key=key,
            held=lease.held,
            now=now,
            claim_until=now + timedelta(seconds=CLAIM_SECONDS),
        )
        if renewed is None:
            return False
        lease.held = renewed
        return True

    async def _heartbeat(self, key: bytes, lease: _Lease) -> None:
        """Keep the fenced claim alive until cancelled. Once a renewal loses,
        the stale token makes settlement fail its compare-and-set."""

        while True:
            try:
                await asyncio.wait_for(lease.done.wait(), self.renew_seconds)
                return
            except asyncio.TimeoutError:
                pass
            try:
                if not await self._renew(key, lease):
                    return
            except Exception as error:
                logger.warning(
                    "WhatsApp claim renewal failed", failure_mode=type(error).__name__
                )

    async def _settle(
        self,
        key: bytes,
        held: datetime | None,
        settlement: Settlement,
        *,
        reply_failure: PendingFailure | None = None,
        deadline: float | None = None,
    ) -> Settlement | None:
        return await _finish(
            asyncio.create_task(
                asyncio.to_thread(
                    self.store.settle,
                    provider_message_key=key,
                    claim_until=held,
                    settlement=settlement,
                    now=self.clock,
                    reply_failure=reply_failure,
                    publisher=(
                        CaptureForReply(self.destination)
                        if settlement.status == "captured"
                        else None
                    ),
                    deadline=deadline,
                )
            )
        )

    async def _decide(
        self, message: InboundMessage, sender: bytes
    ) -> tuple[Settlement, PendingFailure | None]:
        link = await asyncio.to_thread(self.store.sender_link, sender_hash=sender)
        if link is None:
            return await self._unlinked(message, sender), None
        owner = link.destination_owner_id
        codec = self._grouping_codec()
        pending = codec.pending(message, link) if codec is not None else None
        if isinstance(message, MediaMessage):
            if pending is not None and isinstance(self.store, PostgresWhatsAppStore):
                await asyncio.to_thread(self.store.reply_groups.start_file, pending)
            settlement = await self._capture(message, owner)
        else:
            settlement = self._reject_linked(message, owner)
        return replace(
            settlement, reply_language=link.reply_language, sender_link_id=link.id
        ), pending

    async def _unlinked(self, message: InboundMessage, sender: bytes) -> Settlement:
        """A sender with no active link can only link: no word is read for
        meaning, a code-shaped token is looked up by digest."""

        tried = False
        if isinstance(message, TextMessage):
            for code in code_candidates(message.body):
                tried = True
                linked = await asyncio.to_thread(
                    self.store.redeem_code,
                    code_digest=self.keys.code(code),
                    sender_hash=sender,
                    last4=last4(message.sender),
                    now=self.clock(),
                )
                if linked is not None:
                    return Settlement(
                        "linked",
                        destination_owner_id=linked.destination_owner_id,
                        reply_language=linked.reply_language,
                        sender_link_id=linked.id,
                    )
        return Settlement(
            "rejected",
            error_code="whatsapp_link_code_invalid"
            if tried
            else "whatsapp_sender_not_linked",
        )

    async def _capture(self, message: MediaMessage, owner: str) -> Settlement:
        if message.mime_type not in ACCEPTED_MEDIA_TYPES:
            return Settlement("rejected", owner, error_code="whatsapp_media_unsupported")
        try:
            fetched = await self.media.fetch(message.media_id)
            captured = await self.destination.capture(
                owner_id=owner,
                content=fetched.content,
                filename=message.filename,
                media_type=fetched.mime_type,
                source_text=message.caption,
            )
        except (MediaRejected, CaptureRejected) as error:
            return Settlement("rejected", owner, error_code=error.code)
        except MediaUnavailable as error:
            return Settlement("failed", owner, error_code=error.code)
        return Settlement(
            "captured",
            owner,
            captured.connection_id,
            duplicate=captured.already_held,
            previous_business_copy=captured.previous_business_copy,
            original=CaptureSource(fetched.content, message.filename, fetched.mime_type, message.caption),
            reading=captured.reading,
            storage_user_id=captured.storage_user_id,
            space_id=captured.space_id,
        )

    async def _reply(
        self,
        message: InboundMessage,
        settlement: Settlement,
        log,  # noqa: ANN001
    ) -> None:
        if self.transport is None or not self.send_enabled():
            return
        if self.clock() - message.sent_at >= SERVICE_WINDOW:
            return
        sender = self.keys.sender(message.sender)
        if saved(settlement):
            if settlement.destination_owner_id and settlement.sender_link_id:
                current = await asyncio.to_thread(self.store.sender_link, sender_hash=sender)
                await self._mark_read(
                    message, sender, settlement.destination_owner_id, settlement.sender_link_id, current
                )
            return
        if settlement.status == "linked":
            resolved_key = "linked"
            current = await asyncio.to_thread(self.store.sender_link, sender_hash=sender)
            name = None
            if current is not None and current.authorizes(settlement):
                name = await asyncio.to_thread(
                    self.store.account_name, current.destination_owner_id
                )
            if not name:
                suppressed("unknown_sender", sender)
                return
            body = compose_reply(
                resolved_key, language=settlement.reply_language, name=name
            )
        elif settlement.error_code == "whatsapp_link_code_invalid":
            resolved_key = settlement.error_code
            body = compose_reply(resolved_key, language=settlement.reply_language)
        else:
            return

        reserved = await asyncio.to_thread(
            self.store.reserve_unlinked_reply,
            sender_hash=sender,
            provider_message_key=self.keys.message(message.id),
            now=self.clock(),
        )
        if not reserved:
            suppressed("unlinked_daily_limit", sender)
            return
        payload = reply_payload(to=message.sender, in_reply_to=message.id, body=body)
        await self._send_receipt(message, payload, resolved_key, log)

    async def _mark_read(
        self, message: InboundMessage, sender: bytes, owner: str, link_id: str,
        current: SenderLink | None,
    ) -> bool:
        if self.transport is None or not self.send_enabled() or not self.intake_enabled():
            return False
        if self.clock() - message.sent_at >= SERVICE_WINDOW:
            return False
        if current is None or current.id != link_id or current.destination_owner_id != owner:
            suppressed("unknown_sender", sender)
            return False
        log = logger.bind(message_ref=ref(self.keys.message(message.id)), sender_ref=ref(sender))
        await self._send_receipt(
            message,
            {"messaging_product": "whatsapp", "status": "read", "message_id": message.id},
            "mark_read",
            log,
        )
        return True

    async def _send_receipt(
        self, message: InboundMessage, payload: dict[str, Any], resolved_key: str, log,
    ) -> None:
        if self.clock() - message.sent_at >= SERVICE_WINDOW:
            return
        assert self.transport is not None
        try:
            await self.transport.send(payload)
        except ReplyFailed as error:
            reason = (
                error.args[0] if error.args and isinstance(error.args[0], str) else ""
            )
            rejection = _REPLY_REJECTION.fullmatch(reason)
            failure_mode = (
                "transport"
                if reason == "transport"
                else "provider_rejection"
                if rejection
                else "unknown"
            )
            outcome = "unknown" if error.outcome_unknown is True else "known"
            diagnostics: dict[str, str | int] = {
                "failure_mode": failure_mode,
                "outcome": outcome,
            }
            if rejection:
                diagnostics["http_status"] = int(rejection.group(1))
                if rejection.group(2):
                    diagnostics["graph_code"] = safe_graph_log_value(
                        "graph_code", rejection.group(2)
                    )
            rendered = " ".join(f"{name}={value}" for name, value in diagnostics.items())
            log.warning(f"WhatsApp acknowledgement not sent: {rendered}", **diagnostics)
        else:
            log.info(
                "WhatsApp acknowledgement sent",
                event="whatsapp_mark_read" if resolved_key == "mark_read" else "whatsapp_reply",
                reply_key=resolved_key,
            )

    async def _react(
        self, message: InboundMessage, settlement: Settlement, log: Logger
    ) -> None:
        if (
            not saved(settlement)
            or self.transport is None
            or self.reply_codec is None
            or not isinstance(self.store, PostgresWhatsAppStore)
            or not self.send_enabled()
            or self.clock() - message.sent_at >= SERVICE_WINDOW
        ):
            return
        try:
            await FileReactions(
                ledger=self.store.reactions,
                codec=self.reply_codec,
                transport=self.transport,
                clock=self.clock,
                enabled=self.send_enabled,
            ).react(self.keys.message(message.id))
        except Exception as error:
            log.warning("WhatsApp reaction not sent now", failure_mode=type(error).__name__)
