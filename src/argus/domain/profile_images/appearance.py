"""The saved person appearance and the picture shared with an allowed viewer."""

from typing import Literal, TypedDict

AvatarTheme = Literal["ocean", "plum", "teal", "ember", "gold", "indigo", "slate"]
PersonAppearanceKind = Literal["photo", "color"]
PersonChoice = tuple[PersonAppearanceKind, AvatarTheme]


class PersonPhoto(TypedDict):
    """Both set or both null: the version names the photo the URL downloads."""

    photo_url: str | None
    photo_version: str | None


class PersonAppearance(PersonPhoto):
    avatar_theme: AvatarTheme
