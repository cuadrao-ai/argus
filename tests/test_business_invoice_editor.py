from decimal import Decimal

import pytest
from argus.domain.business.contracts.invoicing import (
    CustomerInput,
    InvoiceDraft,
    InvoiceItem,
)
from argus.domain.business.invoicing.calculation import invoice_amounts
from argus.domain.business.invoicing.issue_payload import checked_calculation, number
from argus.domain.business.invoicing.store import InvoiceError
from argus.domain.business.invoicing.validation import draft_errors


@pytest.fixture
def draft():
    return InvoiceDraft(
        customer_input=CustomerInput(name="Cliente de prueba", tax_id="131111222"),
        issued_on="2026-10-26",
        due_on="2026-11-25",
        payment_type="credit",
        income_type=1,
        tax_inclusion="excluded",
        terms="30 días",
        items=(
            InvoiceItem(
                id="stable-line",
                description="Servicio de prueba",
                quantity="3",
                price="10.01",
                tax="18",
                discount="0.03",
                classification="services",
                tax_treatment="taxable",
            ),
        ),
    )


def test_partial_input_is_preserved_and_exact_discount_precedes_tax(draft):
    assert invoice_amounts(draft).model_dump() == {
        "subtotal": "30.03",
        "discount": "0.03",
        "tax": "5.40",
        "total": "35.40",
    }
    partial = InvoiceDraft(items=(InvoiceItem(id="line", price="unfinished"),))
    assert partial.items[0].price == "unfinished"
    assert invoice_amounts(partial) is None
    assert draft_errors(partial)["items.line.price"] == "decimal"


def test_wire_numbers_preserve_decimal_value():
    for value in ("0.01", "9999999.99", "9999999990.01", "35.40"):
        assert Decimal(str(number(value))) == Decimal(value)


def test_unknown_and_included_tax_basis_do_not_invent_excluded_totals(draft):
    assert invoice_amounts(draft.model_copy(update={"tax_inclusion": None})) is None
    assert invoice_amounts(draft.model_copy(update={"tax_inclusion": "included"})) is None


def test_editor_flag_is_default_off_and_only_declared_for_staging(monkeypatch):
    import json
    from pathlib import Path

    import yaml
    from argus.domain.business.invoicing.config import Settings

    name = "CUADRAO_BUSINESS_INVOICING_ENABLED"
    monkeypatch.delenv(name, raising=False)
    assert not Settings().enabled
    root = Path(__file__).resolve().parents[1]
    services = {
        s["name"]: s
        for s in yaml.safe_load((root / "render.yaml").read_text())["services"]
    }
    for service in ("cuadrao-api", "cuadrao-api-staging"):
        assert {e["key"]: e.get("value") for e in services[service]["envVars"]}[
            name
        ] == "false"
    manifest = json.loads((root / "scripts/ops/staging_env_manifest.json").read_text())
    entry = next(e for e in manifest["services"]["api"]["entries"] if e["name"] == name)
    assert (entry["value"], entry["production"]) == ("false", {"value": "false"})


@pytest.mark.parametrize("currency", ["USD", "EUR"])
def test_non_dop_invoice_issue_is_refused_until_exchange_rate_exists(draft, currency):
    with pytest.raises(InvoiceError) as caught:
        checked_calculation(draft.model_copy(update={"currency": currency}))
    assert caught.value.field_errors["currency"] == "foreign_currency_pending_rate"
