"""What a record keeps when its two files are read together as one receipt."""

from __future__ import annotations

from argus.domain.business.contracts.facts import BusinessFacts, FiscalFacts

#: The origins of a value a person gave. No reading replaces it.
_PERSON = frozenset({"owner_stated", "member_set"})


def person_set(fact: object) -> bool:
    return getattr(fact, "origin", None) in _PERSON


def keep_person_set(read: BusinessFacts, current: BusinessFacts) -> BusinessFacts:
    """``read``, the facts of the one reading of both files, with every value
    a person set on the record left as it is. Nothing else of ``current``
    stays: no value of an earlier reading is mixed into this one."""

    values: dict[str, object] = {
        name: kept if person_set(kept := getattr(current, name)) else getattr(read, name)
        for name in BusinessFacts.model_fields
        if name != "fiscal"
    }
    typed, fiscal = current.fiscal, read.fiscal
    if typed is not None and any(
        person_set(getattr(typed, name)) for name in FiscalFacts.model_fields
    ):
        fiscal = (fiscal or FiscalFacts()).model_copy(
            update={
                name: getattr(typed, name)
                for name in FiscalFacts.model_fields
                if person_set(getattr(typed, name))
            }
        )
    return BusinessFacts.model_validate({**values, "fiscal": fiscal})
