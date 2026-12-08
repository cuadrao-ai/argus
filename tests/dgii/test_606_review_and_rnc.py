import io
import json
from dataclasses import replace
from datetime import date, datetime, timezone
from uuid import uuid4
from zipfile import ZipFile

import pytest
from argus.domain.business import fiscal_identity
from argus.domain.business.amount_inheritance import inherit_amounts
from argus.domain.business.contracts.actions import ReviewDraft
from argus.domain.business.contracts.dgii import (
    PurchaseDeclaration,
    PurchaseReview,
)
from argus.domain.business.contracts.facts import (
    BusinessFactPatch,
    BusinessFacts,
    Unknown,
)
from argus.domain.business.dgii_line import reason
from argus.domain.business.purchase_review import apply_purchase, side_amounts
from argus.domain.business.review_flags import review_flags
from argus.domain.business.rnc_registry import (
    DGII_RNC_LOOKUP,
    RncRecord,
    postgres_rnc_fetch,
    registry_from_config,
)
from pydantic import ValidationError

from tests.business.split_cases import following, receipt
from tests.dgii.test_packet import packet, practice_records
from tests.tax_id_support import business_cedula, business_rnc

VALID = "138888002"
INVALID = "138888003"


def form_prepared(result):
    return result.manifest["forms"]["606"]["status"] == "prepared_candidate"


class MapRegistry:
    def __init__(self, rows):
        self.rows = rows

    def lookup(self, number):
        return self.rows.get(number)


def listed(number, verification="verificado", status="ACTIVO"):
    return RncRecord(
        number,
        "FARMACIA CAROL",
        "FARMACIA",
        status,
        date(2026, 10, 17),
        verification,
    )


def supplier(record, number, id_type="1"):
    rnc = (
        Unknown()
        if number is None
        else record.facts.fiscal.rnc.model_copy(update={"value": number})
    )
    return replace(
        record,
        facts=record.facts.model_copy(
            update={"fiscal": record.facts.fiscal.model_copy(update={"rnc": rnc})}
        ),
        declaration=record.declaration.model_copy(update={"id_type": id_type}),
    )


def with_ncf(record, number):
    return replace(
        record,
        facts=record.facts.model_copy(
            update={
                "fiscal": record.facts.fiscal.model_copy(
                    update={
                        "ncf": record.facts.fiscal.ncf.model_copy(
                            update={"value": number}
                        )
                    }
                )
            }
        ),
    )


def one(record, registry=None):
    changes = {} if registry is None else {"registry": registry}
    return packet((record,), **changes)


def codes(result):
    return [issue["code"] for issue in result.manifest["issues"]]


def purchase():
    return practice_records()[0]


@pytest.mark.parametrize(("make_number", "id_type"), [(business_rnc, "1"), (business_cedula, "2")])
@pytest.mark.parametrize(("listed_in_register", "bad_digit", "refused"), [
    (True, True, False),
    (False, False, False),
    (False, True, True),
])
def test_review_and_606_agree_on_the_taxpayer_id(make_number, id_type, listed_in_register, bad_digit, refused):
    number = make_number()
    if bad_digit:
        number = number[:-1] + str((int(number[-1]) + 1) % 10)
    record = supplier(purchase(), number, id_type)
    register = MapRegistry({number: listed(number)} if listed_in_register else {})

    flagged = any(flag.code == "rnc_check_digit" for flag in review_flags(record.facts, register))
    rejected = "fiscal_identity_check_digit" in codes(one(record, register))

    assert flagged is rejected is refused


def test_review_and_606_delegate_the_verdict_to_fiscal_identity(monkeypatch):
    record = supplier(purchase(), business_rnc())
    register = MapRegistry({})
    calls = []

    def refuses(digits, registry):
        calls.append((digits, registry))
        return "check_digit"

    monkeypatch.setattr(fiscal_identity, "taxpayer_id_validity", refuses, raising=False)
    assert any(flag.code == "rnc_check_digit" for flag in review_flags(record.facts, register))
    assert "fiscal_identity_check_digit" in codes(one(record, register))
    assert calls == [(record.facts.fiscal.rnc.value, register)] * 2


class TestHardRejects:
    def test_missing_or_wrong_length_id_refuses_the_606_file(self):
        record = supplier(with_ncf(purchase(), "B1100000045"), "1234567", None)
        result = one(record)
        assert "fiscal_identity_length" in codes(result)
        matched = next(
            issue
            for issue in result.manifest["issues"]
            if issue["code"] == "fiscal_identity_length"
        )
        assert matched["reason"] == reason("fiscal_identity_length")
        assert matched["reason_en"] == reason("fiscal_identity_length", "en")
        assert matched["activity_id"] == record.activity_id
        assert not form_prepared(result)

    def test_a_bad_rnc_check_digit_blocks_the_606_when_the_registry_misses(self):
        record = supplier(purchase(), INVALID)
        result = one(record, MapRegistry({}))
        disposition = (
            "fiscal_identity_check_digit" in codes(result),
            any(
                item["code"] == "fiscal_identity_check_digit"
                for item in result.manifest["warnings"]
            ),
            form_prepared(result),
        )
        assert disposition == (True, False, False)
        matched = next(
            issue
            for issue in result.manifest["issues"]
            if issue["code"] == "fiscal_identity_check_digit"
        )
        assert matched["reason"] == "No se puede exportar hasta corregir el RNC."
        assert matched["reason_en"] == "The check digit does not match."
        assert matched["activity_id"] == record.activity_id
        assert matched["field"] == "rnc"
        assert result.manifest["forms"]["606"]["status"] == "needs_review"

    def test_id_type_does_not_match_the_number(self):
        result = one(supplier(purchase(), VALID, "2"))
        assert "fiscal_identity_type_mismatch" in codes(result)
        assert "fiscal_identity_length" not in codes(result)
        assert not form_prepared(result)

    def test_malformed_ncf_refuses_the_file(self):
        result = one(with_ncf(purchase(), "NOT-AN-NCF"))
        assert "fiscal_ncf_malformed" in codes(result)
        assert not form_prepared(result)

    def test_withholding_without_a_payment_date_refuses_the_file(self):
        record = replace(
            purchase(),
            declaration=purchase().declaration.model_copy(
                update={"itbis_withheld": "18.00", "paid_on": None}
            ),
        )
        result = one(record)
        assert "fiscal_withholding_payment_date_required" in codes(result)
        matched = next(
            issue
            for issue in result.manifest["issues"]
            if issue["code"] == "fiscal_withholding_payment_date_required"
        )
        assert (
            matched["reason"] == "Agrega la fecha de pago para registrar una retención."
        )
        assert not form_prepared(result)

    def test_b01_without_an_rnc_refuses_the_file(self):
        result = one(supplier(purchase(), None))
        assert "fiscal_b01_rnc_required" in codes(result)
        assert not form_prepared(result)


class TestRncWarnings:
    def test_unverified_is_listed_and_the_file_is_still_prepared(self):
        result = one(supplier(purchase(), VALID))
        warning = next(
            item
            for item in result.manifest["warnings"]
            if item["code"] == "rnc_unverified"
        )
        assert warning["line"] == purchase().activity_id
        assert warning["reason"] == "Todavía no lo hemos verificado con la DGII."
        assert warning["reason_en"] == "We have not verified it with the DGII yet."
        assert result.manifest["rnc_checks"][0]["status"] == "sin_verificar"
        assert result.manifest["issues"] == []
        assert form_prepared(result)

    def test_verified_keeps_the_registered_name_and_does_not_block(self):
        registry = MapRegistry({VALID: listed(VALID)})
        result = one(supplier(purchase(), VALID), registry)
        assert result.manifest["rnc_checks"][0]["status"] == "verificado"
        assert result.manifest["rnc_checks"][0]["name"] == "FARMACIA CAROL"
        assert result.manifest["rnc_checks"][0]["estado"] == "ACTIVO"
        assert not any(
            item["code"] in {"rnc_unverified", "rnc_inactive"}
            for item in result.manifest["warnings"]
        )
        assert result.manifest["issues"] == []
        assert form_prepared(result)

    def test_inactive_is_warn_only_and_exposes_the_raw_estado(self):
        registry = MapRegistry({VALID: listed(VALID, "no_activo", "SUSPENDIDO")})
        result = one(supplier(purchase(), VALID), registry)
        warning = next(
            item for item in result.manifest["warnings"] if item["code"] == "rnc_inactive"
        )
        assert warning["estado"] == "SUSPENDIDO"
        assert warning["file_date"] == "2026-10-17"
        assert warning["trade_name"] == "FARMACIA"
        assert "SUSPENDIDO" in warning["reason"]
        assert "17/10/2026" in warning["reason"]
        assert "SUSPENDIDO" in warning["reason_en"]
        assert result.manifest["issues"] == []
        assert form_prepared(result)

    def test_missing_from_the_dgii_file_stays_unverified(self):
        registry = registry_from_config("dgii", lambda number: None)
        result = one(supplier(purchase(), VALID), registry)
        assert result.manifest["rnc_checks"][0]["status"] == "sin_verificar"
        assert any(
            item["code"] == "rnc_unverified" for item in result.manifest["warnings"]
        )
        assert result.manifest["issues"] == []
        assert form_prepared(result)


class TestChecksumByRegistry:
    def test_valid_and_found_prepares_the_file(self):
        result = one(supplier(purchase(), VALID), MapRegistry({VALID: listed(VALID)}))
        assert "fiscal_identity_check_digit" not in codes(result)
        assert form_prepared(result)

    def test_valid_and_not_found_prepares_the_file(self):
        result = one(supplier(purchase(), VALID), MapRegistry({}))
        assert "fiscal_identity_check_digit" not in codes(result)
        assert any(
            item["code"] == "rnc_unverified" for item in result.manifest["warnings"]
        )
        assert form_prepared(result)

    def test_invalid_and_not_found_blocks_the_file(self):
        result = one(supplier(purchase(), INVALID), MapRegistry({}))
        assert "fiscal_identity_check_digit" in codes(result)
        assert not any(
            item["code"] == "fiscal_identity_check_digit"
            for item in result.manifest["warnings"]
        )
        assert not form_prepared(result)

    def test_invalid_and_found_stays_in_the_file(self):
        result = one(
            supplier(purchase(), INVALID),
            MapRegistry({INVALID: listed(INVALID)}),
        )
        assert "fiscal_identity_check_digit" not in codes(result)
        assert not any(
            item["code"] == "fiscal_identity_check_digit"
            for item in result.manifest["warnings"]
        )
        assert result.manifest["issues"] == []
        assert form_prepared(result)

    def test_both_lengths_block_a_miss_and_trust_a_listed_bad_digit(self):
        cases = (
            ("138888002", "138888003", "1"),
            ("10000000058", "10000000059", "2"),
        )
        for valid, invalid, id_type in cases:
            prepared = one(
                supplier(purchase(), valid, id_type),
                MapRegistry({}),
            )
            missed = one(
                supplier(purchase(), invalid, id_type),
                MapRegistry({}),
            )
            listed_bad = one(
                supplier(purchase(), invalid, id_type),
                MapRegistry({invalid: listed(invalid)}),
            )
            assert form_prepared(prepared)
            assert "fiscal_identity_check_digit" not in codes(prepared)
            assert "fiscal_identity_check_digit" in codes(missed)
            assert not any(
                item["code"] == "fiscal_identity_check_digit"
                for item in missed.manifest["warnings"]
            )
            assert missed.manifest["forms"]["606"]["status"] == "needs_review"
            assert "fiscal_identity_check_digit" not in codes(listed_bad)
            assert listed_bad.manifest["issues"] == []
            assert form_prepared(listed_bad)

    def test_a_missing_rnc_blocks_the_606_without_a_check_digit_warning(self):
        result = one(supplier(purchase(), None))
        assert result.manifest["forms"]["606"]["status"] == "needs_review"
        assert "fiscal_identity_check_digit" not in codes(result)
        assert not any(
            item["code"] == "fiscal_identity_check_digit"
            for item in result.manifest["warnings"]
        )
        assert "fiscal_b01_rnc_required" in codes(result)


class TestReviewChecklist:
    def test_missing_expense_type_uses_the_approved_copy(self):
        record = replace(
            purchase(),
            declaration=purchase().declaration.model_copy(update={"category": None}),
        )
        result = one(record)
        warning = next(
            item
            for item in result.manifest["warnings"]
            if item["code"] == "expense_type_missing"
        )
        assert warning["reason"] == "Falta el tipo de gasto"
        assert warning["reason_en"] == "Expense type is missing"
        assert warning["line"] == record.activity_id
        assert "fiscal_fact_required" in codes(result)
        assert not form_prepared(result)

    def test_missing_payment_method_uses_the_approved_copy(self):
        record = replace(
            purchase(),
            declaration=purchase().declaration.model_copy(
                update={"payment_method": None}
            ),
        )
        result = one(record)
        warning = next(
            item
            for item in result.manifest["warnings"]
            if item["code"] == "payment_method_missing"
        )
        assert warning["reason"] == "Falta la forma de pago"
        assert warning["reason_en"] == "Payment method is missing"
        assert not form_prepared(result)

    def test_suggested_expense_type_stays_out_of_the_export_column(self):
        record = replace(
            purchase(),
            declaration=purchase().declaration.model_copy(
                update={"category": "09", "category_suggested": True}
            ),
        )
        result = one(record)
        assert any(
            item["reason"] == "Falta el tipo de gasto"
            for item in result.manifest["warnings"]
        )
        assert not form_prepared(result)

    def test_confirmed_expense_type_is_written_in_the_606_column(self):
        record = replace(
            purchase(),
            declaration=purchase().declaration.model_copy(
                update={"category": "11", "category_suggested": False}
            ),
        )
        [detail] = one(record).rows["606"]
        assert detail[2] == "11"

    def test_purchase_review_rides_the_review_body_and_stays_off_the_model_schema(self):
        """The interpreter fills BusinessFactPatch, so a tax field is never there.
        The review route's body carries it, and the published schema says so."""

        assert "purchase" not in BusinessFactPatch.model_json_schema()["properties"]
        assert "purchase" in ReviewDraft.model_json_schema()["properties"]
        body = ReviewDraft.model_validate(
            {
                "version": 1,
                "purchase": {
                    "category": "03",
                    "category_suggested": True,
                    "payment_method": "04",
                },
            }
        )
        assert body.purchase.category == "03"
        with pytest.raises(ValidationError):
            ReviewDraft.model_validate({"version": 1, "purchase": {"category": "99"}})

    def test_a_confirmed_type_fills_the_base_after_taxes_and_keeps_cents(self):
        current = purchase().declaration.model_copy(
            update={
                "category": None,
                "services_amount": None,
                "goods_amount": None,
                "selective_tax": "1.10",
                "other_taxes": "2.20",
                "legal_tip": "0.25",
            }
        )
        declared = inherit_amounts(
            receipt("1180.55", "180.10"),
            apply_purchase(
                current,
                PurchaseReview(
                    category="09",
                    payment_method="04",
                    paid_on=date(2026, 9, 3),
                    itbis_withheld="18.40",
                    income_withholding_type="02",
                    income_withheld="10.15",
                ),
            ),
            ("paid_on", "itbis"),
            following("goods"),
        )
        assert declared.goods_amount == "996.90"
        assert declared.services_amount is None
        assert declared.payment_method == "04"
        assert declared.paid_on == date(2026, 9, 3)
        assert declared.itbis_withheld == "18.40"
        assert declared.income_withholding_type == "02"
        assert declared.income_withheld == "10.15"

    @pytest.mark.parametrize(
        ("side", "net", "split"),
        [
            ("services", "-80.00", (None, None)),
            ("goods", "0.00", (None, "0.00")),
            ("goods", None, (None, None)),
            (None, "100.00", (None, None)),
            ("services", "1000000000.00", (None, None)),
            ("goods", "999999999.995", (None, None)),
        ],
    )
    def test_an_amount_a_606_cannot_hold_stays_empty(self, side, net, split):
        assert side_amounts(side, BusinessFacts(), net) == split

    def test_the_review_names_every_606_field_the_declaration_has(self):
        """One list of 606 fields: a field added to the declaration without its
        review twin, or typed differently, fails here. The suggestion sources
        have none: only an approval writes them."""

        declared = {
            name: field
            for name, field in PurchaseDeclaration.model_fields.items()
            if name not in {"form", "suggestion_sources"}
        }
        assert set(PurchaseReview.model_fields) == set(declared)
        for name, field in declared.items():
            assert PurchaseReview.model_fields[name].annotation == field.annotation, name

    def test_every_written_606_field_lands(self):
        """A restaurant receipt: 1280.00 with 180.00 ITBIS and a 100.00 tip.
        Every annex field a person writes lands, and the base derived for the
        confirmed expense type is the total less ITBIS, taxes and tip."""

        written = {
            "id_type": "1",
            "category": "02",
            "payment_method": "01",
            "paid_on": date(2026, 9, 3),
            "modified_ncf": "B0100000001",
            "legal_tip": "100.00",
            "selective_tax": "10.00",
            "other_taxes": "10.00",
            "itbis_withheld": "18.00",
            "itbis_proportionality": "30.00",
            "itbis_cost": "20.00",
            "itbis_perceived": "1.00",
            "income_withholding_type": "02",
            "income_withheld": "10.00",
            "income_perceived": "2.00",
            "actual_refund": True,
            "purchase_activity_id": uuid4(),
        }
        declared = inherit_amounts(
            receipt("1280.00", "180.00"),
            apply_purchase(None, PurchaseReview(**written)),
            tuple(written),
            following("services"),
        )
        assert {name: getattr(declared, name) for name in written} == written
        assert declared.services_amount == "980.00"
        assert declared.goods_amount is None
        assert declared.category_suggested is False


def test_the_archive_keeps_the_606_for_a_listed_bad_check_digit():
    from argus.domain.business.export import ExportPeriod, ExportSnapshot, build_archive

    record = supplier(purchase(), INVALID)
    snapshot = ExportSnapshot(
        ExportPeriod(date(2026, 9, 1), date(2026, 9, 30)),
        (),
        (),
        (),
        datetime(2026, 10, 18, tzinfo=timezone.utc),
        (record,),
        "199990013",
        "Taller Ensayo",
    )
    blob = build_archive(
        snapshot, lambda _: None, MapRegistry({INVALID: listed(INVALID)})
    )
    with ZipFile(io.BytesIO(blob)) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
    manifest = json.loads(files["manifest.json"])["dgii"]
    assert not any(
        item["code"] == "fiscal_identity_check_digit" for item in manifest["warnings"]
    )
    assert "fiscal_identity_check_digit" not in {
        item["code"] for item in manifest["issues"]
    }
    assert manifest["forms"]["606"]["status"] == "prepared_candidate"


class TestRncRegistry:
    def test_the_default_config_finds_nothing(self):
        assert registry_from_config("unknown").lookup(VALID) is None

    def test_dgii_config_reads_the_fake_lookup(self):
        def fetch(number):
            return {
                "rnc": number,
                "name": "ACME",
                "trade_name": "ACME SRL",
                "status": "SUSPENDIDO",
                "file_date": "2026-10-17",
                "verification": "no_activo",
            }

        found = registry_from_config("dgii", fetch).lookup(VALID)
        assert found.status == "SUSPENDIDO"
        assert found.trade_name == "ACME SRL"
        assert found.file_date == date(2026, 10, 17)
        assert found.verification == "no_activo"

    def test_the_postgres_fetch_calls_dgii_rnc_lookup(self):
        seen = []

        def execute(sql, params):
            seen.append((sql, params))
            return None

        assert postgres_rnc_fetch(execute)(VALID) is None
        assert seen == [(DGII_RNC_LOOKUP, (VALID,))]


def test_check_digit_export_reason_is_not_the_length_rule():
    spanish = reason("fiscal_identity_check_digit", "es")
    assert spanish == "No se puede exportar hasta corregir el RNC."
    assert spanish != reason("fiscal_identity_length", "es")
    assert "9 dígitos" not in spanish
    assert (
        reason("fiscal_identity_check_digit", "en") == "The check digit does not match."
    )
