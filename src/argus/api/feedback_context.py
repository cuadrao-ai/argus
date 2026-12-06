"""What POST /feedback accepts. The API is the one owner of the accepted
context: a key or value outside these models is refused, never dropped."""

from __future__ import annotations

import json
from importlib.resources import files
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from argus.domain.business.search import MAX_QUERY_LENGTH

MAX_FEEDBACK_MESSAGE_LENGTH = 5000
MAX_FEEDBACK_CONTEXT_SERIALIZED_LENGTH = 8192
MAX_FEEDBACK_TAGS = 12

_SEARCH_FEEDBACK = json.loads(
    files("cuadrao_shared").joinpath("search_feedback.json").read_text("utf-8")
)
SEARCH_FEEDBACK_TOPICS: tuple[str, ...] = tuple(_SEARCH_FEEDBACK["topics"])
MAX_SEARCH_FEEDBACK_RECORDS: int = _SEARCH_FEEDBACK["max_records"]

Slug = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,31}$")]
SearchFeedbackTopic = Literal[SEARCH_FEEDBACK_TOPICS]  # type: ignore[valid-type]
Message = Annotated[str, Field(min_length=1, max_length=MAX_FEEDBACK_MESSAGE_LENGTH)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class _Context(_Strict):
    @model_validator(mode="before")
    @classmethod
    def _bounded(cls, data: Any) -> Any:
        encoded = json.dumps(data, ensure_ascii=False, separators=(",", ":"), default=str)
        if len(encoded.encode("utf-8")) > MAX_FEEDBACK_CONTEXT_SERIALIZED_LENGTH:
            raise ValueError("feedback_context_too_large")
        return data


class GeneralFeedbackContext(_Context):
    source: Slug | None = None
    surface: Slug | None = None
    rating: Literal["positive", "neutral", "negative"] | None = None
    tags: list[Slug] = Field(default_factory=list, max_length=MAX_FEEDBACK_TAGS)


class AccountDeletionFeedbackContext(_Context):
    source: Slug | None = None
    profile_language: Literal["en", "es-419"] | None = Field(
        default=None,
        description="Ignored: the API stores the profile's language.",
    )


class SearchFeedbackRecord(_Strict):
    """A row the search window showed, by id only: never its title or amount."""

    kind: Slug
    id: UUID


class SearchFeedbackContext(_Context):
    business_id: UUID = Field(description="A Business the caller is a member of.")
    query: str = Field(default="", max_length=MAX_QUERY_LENGTH)
    scope: Slug | None = Field(
        default=None, description="The list the search was scoped to."
    )
    topic: SearchFeedbackTopic
    records: list[SearchFeedbackRecord] = Field(
        default_factory=list, max_length=MAX_SEARCH_FEEDBACK_RECORDS
    )


class GeneralFeedback(_Strict):
    type: Literal["bug", "feature", "general"]
    message: Message
    context: GeneralFeedbackContext = Field(default_factory=GeneralFeedbackContext)


class AccountDeletionFeedback(_Strict):
    """The support-ticket fallback while POST /account/delete is off."""

    type: Literal["account_deletion_request"]
    message: Message
    context: AccountDeletionFeedbackContext = Field(
        default_factory=AccountDeletionFeedbackContext
    )


class SearchFeedback(_Strict):
    type: Literal["search"]
    message: Message
    context: SearchFeedbackContext


FeedbackRequest = Annotated[
    GeneralFeedback | AccountDeletionFeedback | SearchFeedback,
    Field(discriminator="type"),
]
