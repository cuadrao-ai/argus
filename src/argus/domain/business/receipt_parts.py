"""Project one receipt's facts from its original document readings."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TypeVar

from argus.domain.business.contracts.facts import (
    PART_FIELDS,
    BusinessFacts,
    FiscalFacts,
    Known,
    Unknown,
)
from argus.domain.business.document_type import DocumentType, money_document_type

_T = TypeVar("_T")
_PERSON = frozenset({"owner_stated", "member_set"})


@dataclass(frozen=True)
class PartRead:
    facts: BusinessFacts
    document_type: DocumentType | None


@dataclass(frozen=True)
class FilledParts:
    facts: BusinessFacts
    document_type: DocumentType | None
    mismatched_fields: tuple[str, ...]


def agreed(values: tuple[_T, ...]) -> tuple[_T | None, bool]:
    if not values:
        return None, False
    return (
        (values[0], False)
        if all(value == values[0] for value in values)
        else (None, True)
    )


def _person_set(fact: object) -> bool:
    return getattr(fact, "origin", None) in _PERSON


def fill_parts(
    reads: tuple[PartRead, ...], *, person: BusinessFacts | None = None
) -> FilledParts:
    if not 1 <= len(reads) <= 2:
        raise ValueError("a receipt has one or two parts")
    mismatches: list[str] = []

    def fill(name: str, facts: tuple, manual=None):
        if _person_set(manual):
            return manual
        known = tuple(fact for fact in facts if isinstance(fact, Known))
        evidence = tuple(fact for fact in known if fact.origin != "default") or known
        _, mismatch = agreed(tuple(fact.value for fact in evidence))
        ids = tuple(
            dict.fromkeys(source_id for fact in evidence for source_id in fact.source_ids)
        )
        if mismatch:
            if name in PART_FIELDS:
                mismatches.append(name)
            return Unknown(origin="extracted", source_ids=ids)
        if evidence:
            return evidence[0].model_copy(update={"source_ids": ids})
        return next((fact for fact in facts if fact is not None), Unknown())

    manual_kind = person.kind if person is not None else None
    manual_type = (
        money_document_type(manual_kind.value)
        if isinstance(manual_kind, Known) and _person_set(manual_kind)
        else None
    )
    document_type, direction_mismatch = agreed(
        (manual_type,)
        if manual_type is not None
        else tuple(read.document_type for read in reads if read.document_type is not None)
    )
    values = {
        name: fill(
            name,
            tuple(getattr(read.facts, name) for read in reads),
            getattr(person, name, None),
        )
        for name in BusinessFacts.model_fields
        if name != "fiscal"
    }
    fiscals = tuple(read.facts.fiscal for read in reads if read.facts.fiscal is not None)
    person_fiscal = person.fiscal if person is not None else None
    if fiscals or person_fiscal is not None:
        values["fiscal"] = {
            name: fill(
                name,
                tuple(getattr(fiscal, name) for fiscal in fiscals),
                getattr(person_fiscal, name, None),
            )
            for name in FiscalFacts.model_fields
        }
    if direction_mismatch:
        values["kind"] = Unknown(origin="extracted")
        if "kind" in mismatches:
            mismatches.remove("kind")
        mismatches.append("document_type")
    return FilledParts(
        BusinessFacts.model_validate(values), document_type, tuple(mismatches)
    )
