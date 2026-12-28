"""Whether a Business has a name its owner gave it."""

from __future__ import annotations

import json
from importlib.resources import files
from typing import Annotated

from pydantic import AfterValidator, StringConstraints, TypeAdapter

from argus.domain.resend_email import prints_as_plain_text

MAX_NAME_LENGTH: int = json.loads(
    files("cuadrao_shared").joinpath("business_name.json").read_text("utf-8")
)["max_length"]

#: A Business name as every door takes it and every write stores it.
BusinessName = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_NAME_LENGTH),
]
_NAME = TypeAdapter(BusinessName)


def business_name(value: str) -> str:
    """``value`` trimmed, or a ``ValueError`` when it is blank or too long."""

    return _NAME.validate_python(value)

# Founder-approved October 8: the name a space starts with until renamed.
DEFAULT_SPACE_NAMES = {"es": "Mi negocio", "en": "My business"}


def default_space_name(language: str | None) -> str:
    """English when the person's language is English, else Spanish."""

    return DEFAULT_SPACE_NAMES["en" if language == "en" else "es"]


def given_name(name: str | None) -> str | None:
    """The name the owner gave the Business; None while it keeps a starting name."""

    return None if name is None or name in DEFAULT_SPACE_NAMES.values() else name


def spanish_name(name: str) -> str:
    """The Business as a Spanish message names it."""

    given = given_name(name)
    return given if given and prints_as_plain_text(given) else DEFAULT_SPACE_NAMES["es"]


def typed_name(stored: str, typed: str | None) -> str | None:
    """A typed confirmation of ``stored``. An unnamed Business answers to its
    starting name in either language, since each reader shows its own."""

    if given_name(stored) is None and typed in DEFAULT_SPACE_NAMES.values():
        return stored
    return typed


#: A Business name on the wire: null until the owner names the Business.
GivenName = Annotated[str | None, AfterValidator(given_name)]
