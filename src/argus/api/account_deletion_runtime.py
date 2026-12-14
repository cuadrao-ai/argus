"""Builds the account deletion command from durable dependencies only.

Deletion borrows the process Business pool independently of product flags.
Account erasure still removes references from retained storage. #793's Apple
service is reused when it's up; when it's off, a revoke-only stand-in is built
from the same environment, so a token stored while a feature was on is still
revoked rather than stranded. Saved grants of retired sources are revoked by
deletion's own revoker.
"""

from __future__ import annotations

import threading
from datetime import datetime, timezone
from typing import Any

from loguru import logger

from argus.observability.posthog_deletion import (
    DeletionConfigurationError,
    DeletionSetting,
)

_lock = threading.Lock()
_revokers: dict[str, Any] = {}
_apple: dict[str, Any] = {}


def failure_reason(exc: BaseException) -> str:
    if type(exc) is DeletionConfigurationError and isinstance(
        exc.setting, DeletionSetting
    ):
        return exc.setting.failure_message
    origin = exc.__traceback__
    if origin is None:
        return "origin unavailable"
    while origin.tb_next is not None:
        origin = origin.tb_next
    module = origin.tb_frame.f_globals.get("__name__", "unknown")
    return f"{module}.{origin.tb_frame.f_code.co_name}:{origin.tb_lineno}"


def _clock() -> datetime:
    return datetime.now(timezone.utc)


def deletion_pool(database_url: str) -> Any:
    from argus.api.business_database import business_pool

    return business_pool(database_url)


def standalone_revoker() -> Any:
    """Deletion's own revoker for the saved grants a retired source left behind.

    Deletion revokes from the ciphertext it captured, so it needs only the
    sealing key and the provider's revoke call."""

    from argus.domain.account_deletion.provider_revocation import (
        MailGrantClient,
        ProviderRevocation,
    )
    from argus.domain.ingestion.secrets import SecretBox, SecretBoxUnavailable

    with _lock:
        if "revoker" in _revokers:
            return _revokers["revoker"]
        try:
            box: SecretBox | None = SecretBox.from_env()
        except SecretBoxUnavailable:
            box = None
        _revokers["revoker"] = ProviderRevocation(box, MailGrantClient())
        return _revokers["revoker"]


def standalone_apple(pool: Any) -> Any | None:
    """#793's service over deletion's pool, for revoking a stored token while
    the capture surface is off. None when Apple isn't configured."""

    from argus.domain.apple_sign_in.client import AppleAuthClient
    from argus.domain.apple_sign_in.config import (
        AppleSignInConfig,
        AppleSignInUnconfigured,
    )
    from argus.domain.apple_sign_in.credentials import AppleCredentialService
    from argus.domain.apple_sign_in.credentials_postgres import (
        PostgresAppleCredentialRepository,
    )
    from argus.domain.ingestion.secrets import SecretBox, SecretBoxUnavailable

    with _lock:
        if _apple.get("pool") is pool and "service" in _apple:
            return _apple["service"]
        previous = _apple.pop("service", None)
        if previous is not None:
            previous.close()
        _apple["pool"] = pool
        try:
            config = AppleSignInConfig.from_env()
            box = SecretBox.from_env()
        except (AppleSignInUnconfigured, SecretBoxUnavailable) as exc:
            logger.warning(
                "Apple revoke for deletion unavailable: {} {}",
                type(exc).__name__,
                failure_reason(exc),
            )
            service = None
        else:
            service = AppleCredentialService(
                PostgresAppleCredentialRepository(pool),
                box=box,
                client=AppleAuthClient(config),
                clock=_clock,
            )
        _apple["service"] = service
        return service


def build_service(
    *,
    database_url: str,
    supabase_client: Any,
    apple: Any | None = None,
) -> Any:
    from argus.domain.account_deletion.auth_admin import SupabaseAuthAdmin
    from argus.domain.account_deletion.connections import DeletionConnections
    from argus.domain.account_deletion.service import AccountDeletionService
    from argus.domain.ingestion.documents.objects import SupabaseSourceObjects
    from argus.domain.ingestion.secrets import SecretBox, SecretBoxUnavailable
    from argus.domain.profile_images import ProfileImages
    from argus.domain.profile_images.objects import SupabaseProfileImageObjects
    from argus.domain.profile_images.store import PostgresProfileImageStore
    from argus.observability.analytics_deletion import (
        analytics_deletion_from_env,
        fake_analytics_allowed,
    )

    pool = deletion_pool(database_url)
    try:
        # Only for the key check: with no key, an unreadable token is never
        # treated as unrecoverable; it stays pending and alerts.
        box: SecretBox | None = SecretBox.from_env()
    except SecretBoxUnavailable:
        box = None
    return AccountDeletionService(
        connections=DeletionConnections(pool),
        auth_admin=SupabaseAuthAdmin(supabase_client),
        revoker=standalone_revoker(),
        analytics=analytics_deletion_from_env(),
        apple=apple or standalone_apple(pool),
        secret_box=box,
        # The recording fake finishes a run only in tests and local dev.
        allow_fake_analytics=fake_analytics_allowed(),
        source_objects=SupabaseSourceObjects(supabase_client.storage),
        profile_images=ProfileImages(
            PostgresProfileImageStore(pool),
            SupabaseProfileImageObjects(supabase_client.storage),
        ),
    )
