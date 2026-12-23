"""One task per API process that asks about the WhatsApp key once a day."""

from __future__ import annotations

import asyncio
import os
from datetime import timedelta

import httpx
from loguru import logger

from argus.domain.ingestion.whatsapp.config import (
    WhatsAppSettings,
    load_whatsapp_settings,
)
from argus.domain.ingestion.whatsapp.key_notice import RETRY_AFTER, check_key
from argus.domain.resend_email import SMTP_PASSWORD_ENV
from argus.domain.store import utcnow
from argus.observability.envelope import _default_environment


def start_whatsapp_key_notice(app) -> None:  # noqa: ANN001
    app.state.whatsapp_key_notice_task = None
    settings = load_whatsapp_settings()
    if not settings.webhook_ready:
        return
    if not (os.getenv(SMTP_PASSWORD_ENV) or "").strip():
        logger.warning(f"WhatsApp key notice did not start; missing: {SMTP_PASSWORD_ENV}")
        return
    app.state.whatsapp_key_notice_task = asyncio.create_task(_watch(settings))


async def stop_whatsapp_key_notice(app) -> None:  # noqa: ANN001
    task = getattr(app.state, "whatsapp_key_notice_task", None)
    if task is not None:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        app.state.whatsapp_key_notice_task = None


async def _watch(settings: WhatsAppSettings) -> None:
    last_sent: str | None = None
    while True:
        wait = RETRY_AFTER
        try:
            last_sent, wait = await asyncio.to_thread(_check, settings, last_sent)
        except Exception as exc:
            # The type only: a transport error can quote the header it refused.
            logger.warning(f"WhatsApp key notice failed: {type(exc).__name__}")
        await asyncio.sleep(wait.total_seconds())


def _check(
    settings: WhatsAppSettings, last_sent: str | None
) -> tuple[str | None, timedelta]:
    with httpx.Client() as client:
        return check_key(
            client,
            settings,
            environment=_default_environment(),
            now=utcnow(),
            last_sent=last_sent,
        )
