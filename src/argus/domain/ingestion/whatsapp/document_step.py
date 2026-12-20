"""The WhatsApp passes on the document worker's existing sweep."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import datetime, timedelta

import httpx

from argus.domain.ingestion.whatsapp.config import (
    WhatsAppSettings,
    load_whatsapp_settings,
)
from argus.domain.ingestion.whatsapp.identity import WhatsAppKeys
from argus.domain.ingestion.whatsapp.reactions import FileReactions, PostgresReactions
from argus.domain.ingestion.whatsapp.replies import CloudApiTransport
from argus.domain.ingestion.whatsapp.reply_groups import (
    DUE_EVERY,
    SEND_TIMEOUT,
    ReplyGroupCodec,
)
from argus.domain.ingestion.whatsapp.reply_worker import (
    FailureReplyWorker,
    ReplyGroupStore,
)

CLEANUP_EVERY = timedelta(hours=1)


class FailureReplyUpkeep:
    """Run file reactions, grouped replies and expiry from the document worker's sweep thread."""

    def __init__(
        self,
        store: ReplyGroupStore,
        *,
        clock: Callable[[], datetime],
        reactions: PostgresReactions | None = None,
    ) -> None:
        self.store, self.clock, self.reactions = store, clock, reactions
        self._next_due: datetime | None = None
        self._next_cleanup: datetime | None = None

    def cleanup(self) -> None:
        now = self.clock()
        if self._next_cleanup is not None and now < self._next_cleanup:
            return
        self._next_cleanup = now + CLEANUP_EVERY
        if load_whatsapp_settings().intake_ready:
            self.store.recover(now=now)
            if self.reactions is not None:
                self.reactions.expire(now=now)

    def send_due(self) -> datetime | None:
        now = self.clock()
        if self._next_due is not None and now < self._next_due:
            return self._next_due
        settings = load_whatsapp_settings()
        if not settings.replies_ready:
            return None
        # A new forward can first be due one quiet minute after this check.
        self._next_due = now + DUE_EVERY
        upcoming = asyncio.run(self._send(settings))
        if upcoming is not None:
            self._next_due = min(self._next_due, upcoming)
        return self._next_due

    def react_due(self) -> None:
        settings = load_whatsapp_settings()
        if settings.replies_ready and self.reactions is not None:
            asyncio.run(self._send(settings, replies=False))

    async def _send(self, settings: WhatsAppSettings, *, replies: bool = True) -> datetime | None:
        assert settings.access_token and settings.sender_key and settings.phone_number_id
        assert settings.sealing_box is not None
        codec = ReplyGroupCodec(
            settings.sealing_box, WhatsAppKeys(settings.sender_key.get_secret_value())
        )
        loop = asyncio.get_running_loop()
        # Leave enough time for the final send before yielding the sweep thread.
        stop_claiming_at = loop.time() + DUE_EVERY.total_seconds() - SEND_TIMEOUT
        # Reactions claim for half of it at most, so grouped replies always get a turn.
        stop_reacting_at = (loop.time() + stop_claiming_at) / 2
        async with httpx.AsyncClient() as client:
            transport = CloudApiTransport(
                client=client,
                access_token=settings.access_token.get_secret_value(),
                phone_number_id=settings.phone_number_id,
                graph_api_version=settings.graph_api_version,
            )
            if self.reactions is not None:
                await FileReactions(
                    ledger=self.reactions,
                    codec=codec,
                    transport=transport,
                    clock=self.clock,
                    enabled=lambda: load_whatsapp_settings().replies_ready,
                ).run_due(until=stop_reacting_at)
            if not replies:
                return None
            worker = FailureReplyWorker(
                store=self.store,
                codec=codec,
                transport=transport,
                clock=self.clock,
                enabled=lambda: load_whatsapp_settings().replies_ready,
                limit=settings.reply_daily_limit,
            )
            while loop.time() < stop_claiming_at:
                if not await worker.run_once():
                    return worker.next_due
            return self.clock()
