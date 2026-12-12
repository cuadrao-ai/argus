"""Stored Personal document candidate reference."""

from typing import Literal
from uuid import UUID

from argus.domain.planning.schemas import Input

PlanKind = Literal["budget", "bill", "goal", "debt"]


class PlanRef(Input):
    kind: PlanKind
    id: UUID
