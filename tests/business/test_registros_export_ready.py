from dataclasses import replace
from datetime import date

from argus.domain.business.contracts.facts import Unknown
from argus.domain.business.dgii_export import fiscal_manifest, line_assessments
from argus.domain.business.dgii_line import missing_items
from argus.domain.business.missing_reasons import words
from argus.domain.business.reporting_projection import with_export_verdicts
from argus.domain.business.reporting_query import ReportFilters
from loguru import logger

from tests.business.test_business_reporting_query import record, run
from tests.dgii.test_606_review_and_rnc import (
    INVALID,
    VALID,
    MapRegistry,
    purchase,
    supplier,
    with_ncf,
)

CAPTURED = date(2026, 10, 18)
SEPTEMBER = {"kind": "custom", "from_date": "2026-09-01", "to_date": "2026-09-30"}


def named(subject, index):
    return replace(subject, activity_id=f"activity-{index}")


def fiscal(subject, **changes):
    return replace(
        subject,
        facts=subject.facts.model_copy(
            update={
                "fiscal": subject.facts.fiscal.model_copy(
                    update={
                        name: getattr(subject.facts.fiscal, name).model_copy(
                            update={"value": value}
                        )
                        for name, value in changes.items()
                    }
                )
            }
        ),
    )


def mix():
    base = supplier(purchase(), VALID)
    numbered = [fiscal(base, ncf=f"B01000000{index:02}") for index in range(1, 8)]
    no_type = replace(
        numbered[1],
        declaration=numbered[1].declaration.model_copy(update={"category": None}),
    )
    no_date = replace(
        numbered[5],
        facts=numbered[5].facts.model_copy(update={"occurred_on": Unknown()}),
    )
    dollars = replace(numbered[6], currency="USD")
    return tuple(
        named(subject, index)
        for index, subject in enumerate(
            (
                numbered[0],
                no_type,
                supplier(numbered[2], None),
                supplier(numbered[3], INVALID),
                with_ncf(numbered[4], "B01000008"),
                no_date,
                dollars,
            )
        )
    )


def rows(records):
    approved = [
        record(
            f"activity:{subject.activity_id}",
            report_date=subject.occurred_on,
            stage="ready_for_export",
            linked_activity_ids=(subject.activity_id,),
        )
        for subject in records
    ]
    return tuple(approved)


def verdicts(records):
    return line_assessments(
        records, rnc="199990013", captured_on=CAPTURED, registry=MapRegistry({})
    )


class TestRegistrosReadyMatchesTheExport:
    def test_ready_count_equals_the_export_line_count_for_the_month(self):
        records = mix()
        registry = MapRegistry({})
        manifest, lines = fiscal_manifest(
            records,
            rnc="199990013",
            business_name="Taller Ensayo",
            start=date(2026, 9, 1),
            end=date(2026, 9, 30),
            captured_on=CAPTURED,
            registry=registry,
        )
        overview = run(
            with_export_verdicts(rows(records), verdicts(records)),
            ReportFilters(period=SEPTEMBER),
        ).overview
        assert overview.export_lines == len(lines["606"]) + len(lines["607"]) == 1
        assert overview.needs_fiscal_data == 6
        assert overview.ready_for_export == 1

    def test_each_row_names_the_first_thing_missing(self):
        records = mix()
        judged = with_export_verdicts(rows(records), verdicts(records))
        assert [(row.stage, row.export_missing, row.export_line) for row in judged] == [
            ("ready_for_export", None, True),
            ("needs_fiscal_data", "expense_type_missing", False),
            ("needs_fiscal_data", "missing_rnc", False),
            ("needs_fiscal_data", "invalid_rnc", False),
            ("needs_fiscal_data", "invalid_ncf", False),
            ("needs_fiscal_data", "missing_date", False),
            ("needs_fiscal_data", "detail_missing", False),
        ]

    def test_each_card_filters_its_own_rows(self):
        records = mix()
        judged = with_export_verdicts(rows(records), verdicts(records))
        answer = run(judged, ReportFilters(period=SEPTEMBER))
        assert (
            answer.overview.needs_fiscal_data,
            answer.overview.ready_for_export,
        ) == (6, 1)
        for stage, count in (("needs_fiscal_data", 6), ("ready_for_export", 1)):
            matched = run(judged, ReportFilters(period=SEPTEMBER, review_stages=[stage]))
            assert matched.matching_count == count, stage
            assert all(row.stage == stage for row in matched.items)
            assert matched.overview.needs_fiscal_data == (
                count if stage == "needs_fiscal_data" else 0
            )
            assert matched.overview.ready_for_export == answer.overview.ready_for_export
            assert matched.overview.export_lines == answer.overview.export_lines

    def test_missing_items_read_in_spanish(self):
        assert [
            words(code, "es-419")
            for code in (
                "expense_type_missing",
                "missing_rnc",
                "invalid_rnc",
                "invalid_ncf",
                "missing_date",
                "missing_ncf",
                "payment_method_missing",
                "fiscal_split_over_net",
                "detail_missing",
            )
        ] == [
            "Falta el tipo de gasto",
            "Falta el RNC",
            "RNC con error",
            "NCF con error",
            "Falta la fecha",
            "Falta el NCF",
            "Falta la forma de pago",
            "Servicios + Bienes supera el subtotal",
            "Falta un dato",
        ]
        assert [words(c, "en") for c in ("missing_ncf", "fiscal_split_over_net", "detail_missing")] == [
            "NCF is missing",
            "Services + Goods is more than the subtotal",
            "A detail is missing",
        ]


def first_missing(subject, issues):
    return missing_items(subject, issues)[0]


def required(field):
    return {"code": "fiscal_fact_required", "activity_id": "a", "field": field}


class TestFirstMissingNamesNcfAndPayment:
    subject = supplier(purchase(), VALID)

    def test_only_ncf_missing(self):
        assert first_missing(self.subject, [required("ncf")]) == "missing_ncf"

    def test_only_payment_method_missing(self):
        assert (
            first_missing(self.subject, [required("payment_method")])
            == "payment_method_missing"
        )

    def test_both_missing_names_ncf_first(self):
        issues = [required("payment_method"), required("ncf")]
        assert first_missing(self.subject, issues) == "missing_ncf"

    def test_unmapped_code_reads_as_a_missing_detail(self):
        issues = [{"code": "fiscal_unheard_of", "activity_id": "a", "field": "x"}]
        warnings = []
        sink = logger.add(warnings.append, level="WARNING", format="{message}")
        try:
            assert first_missing(self.subject, issues) == "detail_missing"
            assert words(first_missing(self.subject, issues), "es-419") == "Falta un dato"
            assert missing_items(self.subject, [*issues, required("ncf")]) == ("missing_ncf",)
        finally:
            logger.remove(sink)
        assert [line.strip() for line in warnings] == [
            "Unmapped fiscal issue fiscal_unheard_of on x: detail_missing"
        ]


def revised_date():
    return {
        "code": "fiscal_activity_revision_changed",
        "activity_id": "a",
        "field": "occurred_on",
    }


class TestFixOrder:
    def test_missing_date_and_ncf_names_the_date_first(self):
        subject = supplier(purchase(), VALID)
        issues = [required("ncf"), revised_date()]
        assert missing_items(subject, issues) == ("missing_date", "missing_ncf")
        assert first_missing(subject, issues) == "missing_date"

    def test_a_b01_without_rnc_reads_as_rnc_missing(self):
        subject = supplier(purchase(), VALID)
        issue = {"code": "fiscal_b01_rnc_required", "activity_id": "a", "field": "rnc"}
        assert first_missing(subject, [issue]) == "missing_rnc"

    def test_a_bad_rnc_with_no_rnc_digits_reads_as_rnc_missing(self):
        subject = fiscal(supplier(purchase(), VALID), rnc=None)
        issue = {
            "code": "fiscal_identity_check_digit",
            "activity_id": "a",
            "field": "rnc",
        }
        assert first_missing(subject, [issue]) == "missing_rnc"
        present = supplier(purchase(), VALID)
        assert first_missing(present, [issue]) == "invalid_rnc"

    def test_one_missing_item_is_not_several(self):
        subject = supplier(purchase(), VALID)
        assert missing_items(subject, [required("ncf")]) == ("missing_ncf",)

    def test_a_row_missing_two_things_says_several(self):
        base = fiscal(supplier(purchase(), VALID), ncf="B0100000001")
        typeless = base.declaration.model_copy(update={"category": None})
        records = (
            named(replace(supplier(base, INVALID), declaration=typeless), 1),
            named(fiscal(base, ncf=None), 2),
        )
        judged = with_export_verdicts(rows(records), verdicts(records))
        assert [(r.export_missing, r.export_missing_several) for r in judged] == [
            ("expense_type_missing", True),
            ("missing_ncf", False),
        ]
