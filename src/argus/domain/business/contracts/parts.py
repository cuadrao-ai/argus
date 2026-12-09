"""Human commands for one receipt made of two files."""

import json
from importlib.resources import files
from typing import Literal
from uuid import UUID

from argus.domain.business.contracts.facts import Contract

PART_MEDIA_TYPES: tuple[str, ...] = tuple(json.loads(
    files("cuadrao_shared").joinpath("receipt_part_media_types.json").read_text("utf-8")
))


class JoinParts(Contract):
    draft_ids: tuple[UUID, ...]


class JoinPartsCommand(JoinParts):
    action: Literal["join_parts"] = "join_parts"


class SeparatePartsCommand(Contract):
    action: Literal["separate_parts"] = "separate_parts"
    draft_id: UUID


class PartChange(Contract):
    action: Literal["added", "joined", "filled", "separated"]
    other_receipt_id: UUID
    filled: tuple[str, ...] = ()
    mismatched: tuple[str, ...] = ()
    hand_edits_lost: bool = False


class AddPartCommand(Contract):
    action: Literal["add_part"] = "add_part"
    draft_id: UUID
    sha256: str
    filename: str
    media_type: str


class AddedPart(Contract):
    draft_id: UUID
    version: int
    receipt_id: UUID
