"""Whether Facturación is on, and the one fiscal service this process may reach."""

import re
from dataclasses import dataclass
from typing import Annotated

from loguru import logger
from pydantic import BeforeValidator, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from argus.domain.ingestion.documents.config import enabled_flag

_ORIGIN = "https://{}.alanube.co/dom/v1"
TEST_ORIGIN = _ORIGIN.format("sandbox")
LIVE_ORIGIN = _ORIGIN.format("api")
TEST_STORAGE = "api-alanube-e-provider-dom-sand.s3.us-east-1.amazonaws.com"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")
    enabled: Annotated[bool, BeforeValidator(enabled_flag)] = Field(
        default=False, validation_alias="CUADRAO_BUSINESS_INVOICING_ENABLED"
    )


@dataclass(frozen=True)
class ProviderAccess:
    origin: str
    storage: str
    token: SecretStr


class ProviderSettings(BaseSettings):
    """Production reaches only the live service. Every other environment reaches
    only the test one."""

    model_config = SettingsConfigDict(
        extra="ignore", env_prefix="CUADRAO_", env_ignore_empty=True
    )
    fiscal_provider_origin: str = ""
    fiscal_provider_artifact_host: str = ""
    fiscal_provider_token: SecretStr = SecretStr("")
    fiscal_callback_secret: SecretStr = SecretStr("")
    invoice_local_smtp_port: int | None = Field(default=None, ge=1024, le=65535)
    app_env: str = Field(default="", validation_alias="APP_ENV")

    def access(self) -> ProviderAccess | None:
        """None while a setting is missing. A setting of the other service stops the
        start, and only its name is said."""
        live = self.app_env.strip().lower() == "production"
        origin = LIVE_ORIGIN if live else TEST_ORIGIN
        storage = self.fiscal_provider_artifact_host
        token = self.fiscal_provider_token.get_secret_value()
        # The name of the live storage is only known to its operator.
        storage_fits = (storage == TEST_STORAGE) is not live
        checks = {
            "CUADRAO_FISCAL_PROVIDER_ORIGIN": (
                self.fiscal_provider_origin,
                self.fiscal_provider_origin.rstrip("/") == origin,
            ),
            "CUADRAO_FISCAL_PROVIDER_ARTIFACT_HOST": (
                storage,
                storage_fits and re.fullmatch(r"[a-z0-9.-]+", storage),
            ),
            "CUADRAO_FISCAL_PROVIDER_TOKEN": (
                token,
                token.isascii() and token.isprintable() and " " not in token,
            ),
            "CUADRAO_FISCAL_CALLBACK_SECRET": (self.fiscal_callback_secret, True),
        }
        if missing := [name for name, (value, _) in checks.items() if not value]:
            logger.warning("Facturación is not offered. Missing: " + ", ".join(missing))
            return None
        if wrong := [name for name, (_, right) in checks.items() if not right]:
            raise RuntimeError("Wrong for this environment: " + ", ".join(wrong))
        return ProviderAccess(origin, storage, self.fiscal_provider_token)
