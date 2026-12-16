"""Independent Business feature settings."""

from __future__ import annotations

from typing import Annotated

from pydantic import BeforeValidator, Field, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

from argus.domain.ingestion.documents.config import enabled_flag
from argus.settings_names import setting_aliases


class BusinessBankMatchingSettings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore", populate_by_name=True)
    enabled: Annotated[bool, BeforeValidator(enabled_flag)] = Field(
        default=False, validation_alias=setting_aliases("BUSINESS_BANK_MATCHING_ENABLED")
    )


def business_bank_matching_enabled() -> bool:
    """Off hides the statement import routes."""

    try:
        return BusinessBankMatchingSettings().enabled
    except ValidationError:
        return False


class BusinessSettlementSettings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore", populate_by_name=True)
    enabled: Annotated[bool, BeforeValidator(enabled_flag)] = Field(
        default=False, validation_alias="CUADRAO_BUSINESS_SETTLEMENT_ENABLED"
    )


def business_settlement_enabled() -> bool:
    """Por cobrar and Por pagar: marking a document cobrado or pagado and the
    lists of what is still open. Off, the default: the month close carries no
    settlement state, an open document never holds the month, and the routes
    that only serve settlement refuse. Stored settlements stay as they are."""

    try:
        return BusinessSettlementSettings().enabled
    except ValidationError:
        return False


class BusinessPurchaseDocumentsSettings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore", populate_by_name=True)
    enabled: Annotated[bool, BeforeValidator(enabled_flag)] = Field(
        default=False, validation_alias="CUADRAO_BUSINESS_PURCHASE_DOCUMENTS_ENABLED"
    )


def business_purchase_documents_enabled() -> bool:
    """Several purchases on one file become ordinary drafts only when enabled."""

    try:
        return BusinessPurchaseDocumentsSettings().enabled
    except ValidationError:
        return False


class BusinessReceiptPartsSettings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore", populate_by_name=True)
    enabled: Annotated[bool, BeforeValidator(enabled_flag)] = Field(
        default=False, validation_alias="CUADRAO_BUSINESS_RECEIPT_PARTS_ENABLED"
    )


def business_receipt_parts_enabled() -> bool:
    """Unificar: two files joined as one receipt and read together. Off, the
    default: no record offers Unir, «Agregar otra parte» or Separar, and their
    routes refuse. Records joined before stay as they are."""

    try:
        return BusinessReceiptPartsSettings().enabled
    except ValidationError:
        return False


class BusinessTypedNotesSettings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore", populate_by_name=True)
    enabled: Annotated[bool, BeforeValidator(enabled_flag)] = Field(
        default=False, validation_alias="CUADRAO_BUSINESS_TYPED_NOTES_ENABLED"
    )


def business_typed_notes_enabled() -> bool:
    """Nota escrita: a document typed in Agregar, with no file. Off, the
    default: the capture route refuses a note that starts a draft. Notes
    already saved stay as they are, and a note added to an existing draft
    still saves."""

    try:
        return BusinessTypedNotesSettings().enabled
    except ValidationError:
        return False


class BusinessExtraCountriesSettings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore", populate_by_name=True)
    enabled: Annotated[bool, BeforeValidator(enabled_flag)] = Field(
        default=False, validation_alias="CUADRAO_BUSINESS_EXTRA_COUNTRIES_ENABLED"
    )


def business_extra_countries_enabled() -> bool:
    """Countries other than the Dominican Republic for a new Business. Off,
    the default: the server offers the Dominican Republic alone and the
    creation routes refuse any other country. A Business already saved in
    another country keeps it."""

    try:
        return BusinessExtraCountriesSettings().enabled
    except ValidationError:
        return False


class BusinessInviteAdmissionSettings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore", populate_by_name=True)
    enabled: Annotated[bool, BeforeValidator(enabled_flag)] = Field(
        default=False, validation_alias="CUADRAO_BUSINESS_INVITE_ADMISSION_ENABLED"
    )


def business_invite_admission_enabled() -> bool:
    """Off, the default: only the allowlist and open sign-up admit an email,
    and the standing check on Business routes is inert. On: a Business admits
    an email too, by the rule in ``admits_email``, and an account admitted
    only that way cannot start a Business."""

    try:
        return BusinessInviteAdmissionSettings().enabled
    except ValidationError:
        return False


class EcfChecksPanelSettings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore", populate_by_name=True)
    enabled: Annotated[bool, BeforeValidator(enabled_flag)] = Field(
        default=False, validation_alias="CUADRAO_ECF_CHECKS_PANEL_ENABLED"
    )


def ecf_checks_panel_enabled() -> bool:
    """The e-CF checks card in review. Off, the default: the dossier says
    review does not show it. The checks still run, the QR still corrects the
    read, and a field the XML disputes is still marked."""

    try:
        return EcfChecksPanelSettings().enabled
    except ValidationError:
        return False
