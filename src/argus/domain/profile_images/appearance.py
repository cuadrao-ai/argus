"""The saved person appearance and the picture shared with an allowed viewer."""

from typing import Literal, TypedDict

AvatarTheme = Literal["ocean", "plum", "teal", "ember", "gold", "indigo", "slate"]
PersonAppearanceKind = Literal["photo", "color"]
PersonChoice = tuple[PersonAppearanceKind, AvatarTheme]


class PersonAppearance(TypedDict):
    avatar_theme: AvatarTheme
    photo_url: str | None
