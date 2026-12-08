"""On real Postgres: a sale's missing data follows the purchase rules. A sale
to a final consumer is read with no client and is not held for a client or an
RNC, and it is accepted. From the DGII limit up it is held for both, and once
accepted Registros shows its RNC missing. Any other sale with no client is held
for its client, in the sale's own words. A purchase is held as it was."""

from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

import pytest
from argus.domain.business.contracts.actions import ApproveIncome
from argus.domain.business.reporting_query import ReportFilters, ReportRequest
from argus.domain.business.reporting_store import read_report
from faker import Faker

from tests.business.sale_client_support import SUPPLIER_RNC
from tests.business_accept_support import seen_gaps
from tests.test_business_sale_client_postgres import (
    BUSINESS_RNC,
    _read,
    actions,
    business,
    pytestmark,
    users,
)

__all__ = ["actions", "business", "pytestmark", "users"]
fake = Faker("es")
PARTY_GAPS = {"missing_merchant", "missing_client", "missing_rnc"}


def _gaps(business, draft_id) -> tuple[str, ...]:  # noqa: ANN001
    service, context, _ = business
    return seen_gaps(service, context, draft_id)


@pytest.mark.owner_acts
def test_a_consumer_sale_with_no_client_is_not_held_and_is_accepted(business) -> None:  # noqa: ANN001
    service, context, own_name = business
    result = _read(business, issuer=(own_name, BUSINESS_RNC), ncf="B0200000002")
    assert result.outcome == "applied", result
    view = service.dossier(context, result.draft_id)
    assert (view.document_type, view.facts.counterparty.state) == ("venta", "unknown")
    assert view.facts.fiscal.rnc.state == "unknown"

    gaps = _gaps(business, result.draft_id)
    assert PARTY_GAPS.isdisjoint(gaps)
    assert "missing_client" not in view.reasons

    accepted = service.approve_income(
        context,
        result.draft_id,
        ApproveIncome(version=view.version, action="record_income", accept_gaps=gaps),
        str(uuid4()),
    )
    assert accepted.outcome == "applied", accepted
    assert service.dossier(context, result.draft_id).review_state == "accepted"


@pytest.mark.owner_acts
@pytest.mark.parametrize("total", ["250000.00", "250000.01"])
def test_a_large_consumer_sale_is_held_for_its_client_and_registros_shows_it(
    business,  # noqa: ANN001
    total: str,
) -> None:
    service, context, own_name = business
    result = _read(
        business, issuer=(own_name, BUSINESS_RNC), ncf="B0200000003", total=total
    )
    assert result.outcome == "applied", result
    view = service.dossier(context, result.draft_id)
    assert Decimal(view.facts.amount.value) == Decimal(total)

    gaps = _gaps(business, result.draft_id)
    assert PARTY_GAPS & set(gaps) == {"missing_client", "missing_rnc"}
    accepted = service.approve_income(
        context,
        result.draft_id,
        ApproveIncome(version=view.version, action="record_income", accept_gaps=gaps),
        str(uuid4()),
    )
    assert accepted.outcome == "applied", accepted

    [row] = read_report(
        service.authority,
        context,
        ReportRequest(filters=ReportFilters(record_families=("sale",))),
    ).items
    assert row.ready is False
    assert "missing_rnc" in row.missing


def test_a_sale_on_a_client_comprobante_is_held_for_its_client(business) -> None:  # noqa: ANN001
    service, context, own_name = business
    result = _read(business, issuer=(own_name, BUSINESS_RNC), ncf="B0100000002")
    assert result.outcome == "applied", result

    gaps = _gaps(business, result.draft_id)
    assert "missing_client" in gaps
    assert "missing_rnc" in gaps
    assert "missing_merchant" not in gaps
    reason = service.dossier(context, result.draft_id).reasons["missing_client"]
    assert (reason.field, reason.words) == (
        "counterparty",
        "business.dossier.placeholder.gap.missing_client.title",
    )


def test_a_consumer_purchase_with_no_supplier_is_held_as_before(business) -> None:  # noqa: ANN001
    _, _, own_name = business
    result = _read(
        business,
        issuer=(None, None),
        buyer=(own_name, BUSINESS_RNC),
        ncf="B0200000002",
    )
    assert result.outcome == "applied", result

    gaps = _gaps(business, result.draft_id)
    assert PARTY_GAPS & set(gaps) == {"missing_merchant", "missing_rnc"}


def test_a_consumer_purchase_with_its_supplier_is_not_held_for_it(business) -> None:  # noqa: ANN001
    _, _, own_name = business
    result = _read(
        business,
        issuer=(fake.company(), SUPPLIER_RNC),
        buyer=(own_name, BUSINESS_RNC),
        ncf="B0200000002",
    )
    assert result.outcome == "applied", result
    assert PARTY_GAPS.isdisjoint(_gaps(business, result.draft_id))
