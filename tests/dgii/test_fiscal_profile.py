import pytest
from argus.domain.business.authority import ActionError
from argus.domain.business.fiscal_profile import (
    FiscalProfileChange,
    FiscalProfileInput,
    LegalNameInput,
    RegistryLookupInput,
    accepted_change,
    accepted_legal_name,
    accepted_query,
)
from pydantic import ValidationError


def profile(kind: str, value: str, *, previous=None):
    return FiscalProfileChange(
        name="Taller Norte",
        previous_name="Mi negocio",
        tax_id={"type": kind, "value": value},
        previous_tax_id=previous,
    )


@pytest.mark.parametrize(
    ("kind", "raw", "digits"),
    [
        ("rnc", "199990013", "199990013"),
        ("rnc", "199-99001-3", "199990013"),
        ("rnc", "199 990013", "199990013"),
        ("cedula", "00100000001", "00100000001"),
        ("cedula", "001-0000000-1", "00100000001"),
    ],
)
def test_valid_rnc_and_cedula_keep_type_and_normalized_digits(kind, raw, digits):
    change = profile(kind, raw)
    assert change.tax_id is not None
    assert change.tax_id.type == kind
    assert change.tax_id.value == digits


@pytest.mark.parametrize(
    ("kind", "raw", "code"),
    [
        ("rnc", "00100000001", "tax_id_length"),
        ("cedula", "199990013", "tax_id_length"),
        ("rnc", "19999001", "tax_id_length"),
        ("cedula", "001000000012", "tax_id_length"),
        ("rnc", "000000000", "tax_id_all_zero"),
        ("cedula", "00000000000", "tax_id_all_zero"),
        ("rnc", "19999001A", "tax_id_not_digits"),
        ("cedula", "001-0000000-X", "tax_id_not_digits"),
        ("passport", "00100000001", "tax_id_type"),
    ],
)
def test_invalid_rnc_and_cedula_name_the_reason(kind, raw, code):
    with pytest.raises(ValidationError, match=code):
        profile(kind, raw)


UNTYPED = [
    ("199990013", "rnc", "199990013"),
    ("199-99001-3", "rnc", "199990013"),
    ("00100000001", "cedula", "00100000001"),
    ("001 0000000 1", "cedula", "00100000001"),
]


def _wire_change(tax_id: dict, previous: dict | None = None) -> FiscalProfileInput:
    return FiscalProfileInput.model_validate(
        {
            "name": "Taller Norte",
            "previous_name": None,
            "tax_id": tax_id,
            "previous_tax_id": previous,
        }
    )


@pytest.mark.parametrize(("raw", "kind", "digits"), UNTYPED)
def test_a_number_sent_without_a_type_is_typed_by_its_length(raw, kind, digits):
    change = accepted_change(_wire_change({"value": raw}, {"value": raw}))
    assert change.tax_id is not None and change.previous_tax_id is not None
    assert (change.tax_id.type, change.tax_id.value) == (kind, digits)
    assert change.previous_tax_id == change.tax_id


@pytest.mark.parametrize(("raw", "kind", "digits"), UNTYPED)
def test_the_registry_question_and_the_legal_name_take_an_untyped_number(
    raw, kind, digits
):
    query = accepted_query(RegistryLookupInput.model_validate({"tax_id": {"value": raw}}))
    assert (query.tax_id.type, query.tax_id.value) == (kind, digits)
    named = accepted_legal_name(
        LegalNameInput.model_validate(
            {"legal_name": None, "previous_legal_name": None, "tax_id": {"value": raw}}
        )
    )
    assert (named.tax_id.type, named.tax_id.value) == (kind, digits)


@pytest.mark.parametrize(
    ("tax_id", "code"),
    [
        ({"value": "1999900134"}, "tax_id_length"),
        ({"value": "19999001"}, "tax_id_length"),
        ({"value": "001000000012"}, "tax_id_length"),
        ({"value": ""}, "tax_id_not_digits"),
        ({"value": "19999001A"}, "tax_id_not_digits"),
        ({"value": "000000000"}, "tax_id_all_zero"),
        ({"value": "00000000000"}, "tax_id_all_zero"),
        ({"type": None, "value": "1999900134"}, "tax_id_length"),
        ({"type": "rnc", "value": "00100000001"}, "tax_id_length"),
        ({"type": "cedula", "value": "199990013"}, "tax_id_length"),
        ({"type": "passport", "value": "199990013"}, "tax_id_type"),
    ],
)
def test_an_untyped_or_mistyped_number_is_refused_with_the_reason(tax_id, code):
    with pytest.raises(ActionError) as refusal:
        accepted_change(_wire_change(tax_id))
    assert refusal.value.result.code == code
    with pytest.raises(ActionError) as lookup:
        accepted_query(RegistryLookupInput.model_validate({"tax_id": tax_id}))
    assert lookup.value.result.code == code


def test_a_stated_type_that_agrees_with_the_length_still_saves():
    change = accepted_change(_wire_change({"type": "cedula", "value": "001-0000000-1"}))
    assert change.tax_id is not None
    assert (change.tax_id.type, change.tax_id.value) == ("cedula", "00100000001")
