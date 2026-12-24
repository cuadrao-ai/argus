from __future__ import annotations

import json
from datetime import datetime
from importlib.resources import files
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    computed_field,
    field_validator,
)

from argus.api.age_confirmation import AgeConfirmation
from argus.domain.email_address import MAX_EMAIL_LENGTH
from argus.domain.home_country import (
    AssignedCountryCode,
    CountryCode,
    CurrencyCode,
    TenderCurrencyCode,
    resolved_currency,
)
from argus.domain.profile_images.appearance import AvatarTheme, PersonAppearanceKind
from argus.domain.profile_images.images import PictureTransport

Language = Literal["en", "es-419"]
Locale = Literal["en-US", "es-419"]


class OnboardingState(BaseModel):
    """Legacy compatibility state from the removed onboarding flow.

    `language_confirmed` is the one live field: `PATCH /me` sets it when a
    language is saved, and the Business web shows an account language only once
    it is set. The other fields survive because old profile rows carry them and
    deployed clients may still read the `/me` shape.
    """

    completed: bool = False
    stage: Literal[
        "language_selection", "primary_goal_selection", "ready", "completed"
    ] = "language_selection"
    language_confirmed: bool = False
    primary_goal: (
        Literal[
            "learn_basics",
            "build_passive_strategy",
            "test_stock_idea",
            "explore_crypto",
            "surprise_me",
        ]
        | None
    ) = None


_PERSON_NAME_LIMITS = json.loads(
    files("cuadrao_shared").joinpath("person_name.json").read_text("utf-8")
)
PREFERRED_NAME_MAX_LENGTH: int = _PERSON_NAME_LIMITS["preferred_name"]
DISPLAY_NAME_MAX_LENGTH: int = _PERSON_NAME_LIMITS["display_name"]


def _blank_name_is_no_name(value: Any) -> Any:
    """Whitespace is not a name, and clearing the field is the way to opt out."""

    if not isinstance(value, str):
        return value
    return value.strip() or None


# Normalize first, then enforce the bound: `max_length` measures the trimmed
# value. One annotation serves the read model and the patch, so it cannot drift.
PreferredName = Annotated[
    Annotated[str, Field(max_length=PREFERRED_NAME_MAX_LENGTH)] | None,
    BeforeValidator(_blank_name_is_no_name),
]


DisplayName = Annotated[
    Annotated[str, Field(max_length=DISPLAY_NAME_MAX_LENGTH)] | None,
    BeforeValidator(_blank_name_is_no_name),
]


def shorten_display_name(value: object) -> str | None:
    """New-account names are trimmed and shortened, never refused for length."""
    normalized = _blank_name_is_no_name(value)
    if not isinstance(normalized, str):
        return None
    return normalized[:DISPLAY_NAME_MAX_LENGTH].rstrip() or None


TableDensity = Literal["compacto", "normal", "amplio"]


class User(BaseModel):
    id: str
    email: str | None
    username: str | None = None
    display_name: str | None = None
    #: What the user asked Argus to call them, distinct from `display_name`,
    #: which is an identity field. Null means greetings use no name.
    preferred_name: PreferredName = None
    language: Language = "en"
    locale: Locale = "en-US"
    appearance_kind: PersonAppearanceKind = "color"
    avatar_theme: AvatarTheme = "ocean"
    #: ISO 3166-1 alpha-2, declared in Settings and never inferred. Research
    #: sends it as the reader's location; null sends none.
    country: CountryCode = None
    #: ISO 4217 the user chose over the currency their country implies.
    currency_override: CurrencyCode = None
    #: Row height for dense tables. Phones ignore it.
    table_density: TableDensity = "normal"
    is_admin: bool = False
    onboarding: OnboardingState = Field(default_factory=OnboardingState)
    created_at: datetime
    updated_at: datetime

    @computed_field
    @property
    def currency(self) -> str | None:
        """ISO 4217: the override when set, otherwise the country's currency."""
        return resolved_currency(self.country, self.currency_override)


class AccountCapabilities(BaseModel):
    model_config = ConfigDict(frozen=True)

    can_create_additional_conversation: bool
    can_manage_conversation: bool
    can_save_decision: bool
    can_manage_account: bool
    can_use_omnisearch: bool
    can_search_current_workspace: bool
    can_use_grounded_discovery: bool
    can_submit_feedback: bool


class AppleIdentity(BaseModel):
    subject: str = Field(min_length=1, max_length=512, repr=False)


GuideCardId = Literal[
    "actividad-intro", "bandeja-intro", "exportar-guardar", "registros-intro"
]


class UserResponse(BaseModel):
    picture_transport: PictureTransport = Field(description="Recommended short edge for preparing a person photo before upload.")
    user: User
    apple_identity: AppleIdentity | None = None
    account_kind: Literal["registered"]
    capabilities: AccountCapabilities
    public_account_access_enabled: bool = Field(
        description="Server-authoritative permission to expose ordinary account creation."
    )
    personal_invitations_enabled: bool = Field(
        description="Whether personal invitations are available for this account."
    )
    photo_url: str | None = Field(
        default=None,
        description="A signed URL to the stored 256 px profile photo, even when color is selected; valid for about an hour and null without one.",
    )
    photo_version: str | None = Field(
        default=None,
        description="Names the photo `photo_url` downloads: it changes only when the photo does, never with the signature. Null exactly when `photo_url` is.",
    )
    dismissed_guide_cards: list[GuideCardId] | None = Field(
        default=None,
        description="The Business guide cards this person dismissed; null when they could not be read.",
    )
    whatsapp_settings: bool = Field(
        description="Whether Ajustes lists WhatsApp for this person: receiving is on and they have a linked number, a held file waiting, or `prepare` in a Business.",
    )


class ProfilePatch(BaseModel):
    display_name: DisplayName = None
    preferred_name: PreferredName = None
    language: Language | None = None
    locale: Locale | None = None
    appearance_kind: PersonAppearanceKind = "color"
    avatar_theme: AvatarTheme = "ocean"
    country: AssignedCountryCode = None
    currency_override: TenderCurrencyCode = None
    table_density: TableDensity | None = None



class SignupRequest(BaseModel):
    age_confirmed_at: AgeConfirmation = None
    email: str = Field(max_length=MAX_EMAIL_LENGTH)
    password: str
    captcha_token: str = Field(min_length=1, max_length=4096)
    language: Language = "en"
    display_name: str | None = None

    @field_validator("display_name")
    @classmethod
    def shorten_name(cls, value: str | None) -> str | None:
        return shorten_display_name(value)


class SignupConfirmationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(max_length=MAX_EMAIL_LENGTH)
    code: str
    password: str = Field(min_length=1)

    @field_validator("password")
    @classmethod
    def limit_password_bytes(cls, password: str) -> str:
        try:
            size = len(password.encode("utf-8"))
        except UnicodeError:
            raise ValueError("Invalid password encoding.") from None
        if size > 72:
            raise ValueError("Password exceeds 72 UTF-8 bytes.")
        return password


class LoginRequest(BaseModel):
    email: str = Field(max_length=MAX_EMAIL_LENGTH)
    password: str
    captcha_token: str = Field(min_length=1, max_length=4096)

    @field_validator("password")
    @classmethod
    def refuse_text_that_cannot_be_sent(cls, password: str) -> str:
        # The length limits on the other two fields already refuse it.
        try:
            password.encode("utf-8")
        except UnicodeError:
            raise ValueError("Invalid password encoding.") from None
        return password


class AccessRequestCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    email: str = Field(min_length=3, max_length=MAX_EMAIL_LENGTH)
    language: Language
    invitation_code: str | None = None

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        normalized = value.strip().lower()
        if (
            "@" not in normalized
            or normalized.startswith("@")
            or normalized.endswith("@")
            or any(character.isspace() for character in normalized)
        ):
            raise ValueError("invalid_email")
        return normalized


class AccessRequestAccepted(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    accepted: Literal[True]


class RequestedSignupDenialRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    email: str = Field(min_length=3, max_length=MAX_EMAIL_LENGTH)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        normalized = value.strip().lower()
        if (
            "@" not in normalized
            or normalized.startswith("@")
            or normalized.endswith("@")
            or any(character.isspace() for character in normalized)
        ):
            raise ValueError("invalid_email")
        return normalized


class SuccessResponse(BaseModel):
    success: bool

