"""WhatsApp settings, read from ``CUADRAO_WHATSAPP_*``.

Each WhatsApp setting reads exactly one name for the current environment.
The app origin reads ``CUADRAO_APP_ORIGIN`` then ``ARGUS_APP_ORIGIN``.

Intake is off unless ``CUADRAO_WHATSAPP_INTAKE_ENABLED`` is a true value and
every credential it needs is present. Outbound replies are a second switch,
``CUADRAO_WHATSAPP_OUTBOUND_ENABLED``, so intake can be proven without sending.
"""

from __future__ import annotations

from functools import cached_property
from typing import Annotated

from loguru import logger
from pydantic import AliasChoices, BeforeValidator, Field, SecretStr, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

from argus.api.financial_accounts import TRUE_VALUES
from argus.domain.ingestion.secrets import KEY_ENV, SecretBox, SecretBoxUnavailable


def _flag(value: object) -> bool:
    if isinstance(value, bool):
        return value
    return value is not None and str(value).strip().lower() in TRUE_VALUES


def _blank_to_none(value: object) -> object:
    if isinstance(value, str) and not value.strip():
        return None
    return value.strip() if isinstance(value, str) else value


Flag = Annotated[bool, BeforeValidator(_flag)]
Optional = Annotated[str | None, BeforeValidator(_blank_to_none)]
Secret = Annotated[SecretStr | None, BeforeValidator(_blank_to_none)]


def _names(name: str) -> str:
    return f"CUADRAO_WHATSAPP_{name}"


class WhatsAppSettings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore", populate_by_name=True)

    held_reads_per_day: int = Field(
        default=100, ge=1, validation_alias="CUADRAO_WHATSAPP_HELD_READS_PER_DAY"
    )
    intake_enabled: Flag = Field(default=False, validation_alias=_names("INTAKE_ENABLED"))
    outbound_enabled: Flag = Field(
        default=False, validation_alias=_names("OUTBOUND_ENABLED")
    )
    verify_token: Secret = Field(default=None, validation_alias=_names("VERIFY_TOKEN"))
    app_secret: Secret = Field(default=None, validation_alias=_names("APP_SECRET"))
    access_token: Secret = Field(default=None, validation_alias=_names("ACCESS_TOKEN"))
    sender_key: Secret = Field(default=None, validation_alias=_names("SENDER_KEY"))
    phone_number_id: Optional = Field(
        default=None,
        validation_alias=_names("NUMBER_ID"),
    )
    display_phone_number: Optional = Field(
        default=None, validation_alias=_names("DISPLAY_PHONE_NUMBER")
    )
    graph_api_version: str = Field(
        default="v23.0", validation_alias=_names("GRAPH_API_VERSION")
    )
    app_origin: Optional = Field(
        default=None,
        validation_alias=AliasChoices("CUADRAO_APP_ORIGIN", "ARGUS_APP_ORIGIN"),
    )
    reply_daily_limit: int = Field(
        default=10, ge=1, le=100, validation_alias=_names("REPLY_DAILY_LIMIT")
    )

    @property
    def _has_transport_credentials(self) -> bool:
        return None not in (self.access_token, self.sender_key, self.phone_number_id)

    @cached_property
    def sealing_box(self) -> SecretBox | None:
        if self.intake_enabled:
            try:
                return SecretBox.from_env()
            except SecretBoxUnavailable:
                pass
        return None

    @property
    def intake_ready(self) -> bool:
        return self.intake_enabled and self.sealing_box is not None

    @property
    def webhook_ready(self) -> bool:
        return (
            self.intake_ready
            and self.verify_token is not None
            and self.app_secret is not None
            and self._has_transport_credentials
        )

    @property
    def replies_ready(self) -> bool:
        return self.intake_ready and self.outbound_enabled and self._has_transport_credentials

    @property
    def wa_me_number(self) -> str | None:
        digits = "".join(ch for ch in self.display_phone_number or "" if ch.isdigit())
        return digits or None


def _version_ok(version: str) -> bool:
    major, dot, minor = version.removeprefix("v").partition(".")
    return version.startswith("v") and major.isdigit() and (not dot or minor.isdigit())


_warned: set[str] = set()


def _warn_once(message: str) -> None:
    if message not in _warned:
        _warned.add(message)
        logger.warning(message)


def load_whatsapp_settings() -> WhatsAppSettings:
    """Current settings, or an all-off snapshot when they cannot be read."""

    try:
        settings = WhatsAppSettings()
    except ValidationError:
        _warn_once("WhatsApp settings are invalid; intake stays off")
        return WhatsAppSettings.model_construct(intake_enabled=False)
    if not _version_ok(settings.graph_api_version):
        _warn_once("WhatsApp Graph API version is malformed; intake stays off")
        return WhatsAppSettings.model_construct(intake_enabled=False)
    return settings


def validate_whatsapp_startup(*, webhook: bool) -> None:
    settings = load_whatsapp_settings()
    if not settings.intake_enabled:
        return
    if not settings.intake_ready:
        _warn_once(f"WhatsApp intake requires a valid {KEY_ENV}; intake stays off")
        return
    if webhook and not settings.webhook_ready:
        _warn_once("WhatsApp webhook is missing credentials; intake stays off")
    if settings.outbound_enabled and not settings.replies_ready:
        _warn_once("WhatsApp outbound is missing transport credentials; replies stay off")
