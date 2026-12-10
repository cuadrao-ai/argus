from typing import Annotated

from pydantic import BeforeValidator, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from argus.domain.ingestion.documents.config import enabled_flag


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")
    enabled: Annotated[bool, BeforeValidator(enabled_flag)] = Field(
        default=False, validation_alias="CUADRAO_BUSINESS_INVOICING_ENABLED"
    )


class LocalProviderSettings(BaseSettings):
    """Only the local sandbox can be wired on this branch."""

    model_config = SettingsConfigDict(
        extra="ignore", env_prefix="CUADRAO_", env_ignore_empty=True
    )
    fiscal_provider_origin: str = ""
    fiscal_provider_token: SecretStr = SecretStr("")
    fiscal_provider_artifact_host: str = ""
    fiscal_callback_secret: SecretStr = SecretStr("")
    invoice_local_smtp_port: int | None = Field(default=None, ge=1024, le=65535)
    environment: str = Field(default="", validation_alias="ENVIRONMENT")
