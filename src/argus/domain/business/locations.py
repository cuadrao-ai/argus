"""One directory for Dominican Business location options and membership checks."""

from __future__ import annotations

from collections.abc import Iterable
from functools import lru_cache
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from argus.domain.business.workspace import BusinessDetails, SaveWorkspace, WorkspaceError


class Municipality(BaseModel):
    model_config = ConfigDict(frozen=True)

    code: str
    name: str


class Province(Municipality):
    municipalities: tuple[Municipality, ...]


class LocationDirectory(BaseModel):
    model_config = ConfigDict(frozen=True)

    version: str | None = None
    provinces: tuple[Province, ...] = ()


LocationRow = tuple[str, str | None, str, str]


@lru_cache(maxsize=1)
def bundled_locations() -> LocationDirectory:
    """Read the versioned snapshot used to generate the migration rows."""
    return LocationDirectory.model_validate_json(
        Path(__file__).with_name("dominican_locations.json").read_bytes()
    )


def directory_from_rows(rows: Iterable[LocationRow]) -> LocationDirectory:
    names: dict[str, str] = {}
    children: dict[str, list[Municipality]] = {}
    versions = set()
    for code, parent, name, version in rows:
        versions.add(version)
        if parent is None:
            names[code] = name
        else:
            children.setdefault(parent, []).append(Municipality(code=code, name=name))
    if len(versions) > 1:
        raise ValueError("Mixed Dominican directory versions")
    return LocationDirectory(
        version=next(iter(versions), None),
        provinces=tuple(
            Province(code=code, name=name, municipalities=tuple(children.get(code, ())))
            for code, name in names.items()
        ),
    )


def merge_workspace_details(
    current: BusinessDetails,
    command: SaveWorkspace,
    directory: LocationDirectory | None,
) -> BusinessDetails:
    if "details" not in command.model_fields_set:
        return current
    if command.details is None:
        return BusinessDetails()
    changes = command.details.model_dump(exclude_unset=True)
    province = changes.get("province", current.province)
    municipality = changes.get("municipality", current.municipality)
    province_changed = province != current.province
    municipality_changed = municipality != current.municipality
    if directory is not None and (province_changed or municipality_changed):
        selected = next(
            (item for item in directory.provinces if item.code == province), None
        )
        if province_changed and province and selected is None:
            raise WorkspaceError(
                "invalid_business_details", {"province": "invalid_business_location"}
            )
        fits = selected is not None and any(
            item.code == municipality for item in selected.municipalities
        )
        if municipality and not fits:
            if municipality_changed:
                raise WorkspaceError(
                    "invalid_business_details",
                    {"municipality": "invalid_business_location"},
                )
            changes["municipality"] = ""
    return BusinessDetails.model_validate({**current.model_dump(), **changes})
