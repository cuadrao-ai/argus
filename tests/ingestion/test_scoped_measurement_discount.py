"""Offline checks for the discount cases of the scoped live measurement."""

import json
from pathlib import Path

import pytest
from argus.domain.ingestion.documents.models import ExtractionBatch, ReceiptDetails
from PIL import Image

from scripts.documents import prepare_fixtures
from scripts.documents.scoped_measurement import (
    REPO,
    Fixture,
    load_fixtures,
    score_checks,
)
from tests.ingestion.test_scoped_measurement import _rate, _run

DISCOUNT_MANIFEST = REPO / "tests/fixtures/receipt-discount/measurement-manifest.json"
EXPECTED = {
    "discount-only": {
        "subtotal": "1000.00",
        "discount": "100.00",
        "tip": None,
        "total": "1062.00",
    },
    "discount-and-legal-tip": {
        "subtotal": "1000.00",
        "discount": "100.00",
        "tip": "90.00",
        "total": "1152.00",
    },
    "ecf-net-amounts": {
        "subtotal": "900.00",
        "discount": None,
        "tip": None,
        "total": "1062.00",
    },
}


def _read(cases: str, **changes) -> ExtractionBatch:
    printed = EXPECTED[cases]
    values = {
        "subtotal": printed["subtotal"],
        "discount": printed["discount"],
        "service": printed["tip"],
        "total": printed["total"],
        "currency": "DOP",
    }
    values.update(changes)
    return ExtractionBatch(
        readable=True,
        complete=True,
        candidates=(),
        receipt=ReceiptDetails(**values),
        metadata={"route_receipts": [{"usage_cost_usd": "0.01"}]},
    )


def _fixtures() -> dict[str, Fixture]:
    _, fixtures = load_fixtures(DISCOUNT_MANIFEST, REPO)
    return {fixture.id: fixture for fixture in fixtures}


def test_discount_manifest_pins_the_printed_values_and_fixture_bytes():
    fixtures = _fixtures()
    assert list(fixtures) == list(EXPECTED)
    for fixture_id, printed in EXPECTED.items():
        fixture = fixtures[fixture_id]
        assert fixture.path.stat().st_size < 2 * 1024 * 1024
        expected = fixture.entry["expected"]
        assert expected["discount"] == printed["discount"]
        assert expected["subtotal"] == printed["subtotal"]
        assert expected["legal_tip"] == printed["tip"]
        assert expected["receipt_total"] == printed["total"]


def test_discount_fixtures_regenerate_to_the_committed_pixels(tmp_path):
    prepare_fixtures.generate_discount(tmp_path)
    for fixture in _fixtures().values():
        with Image.open(tmp_path / fixture.path.name) as actual, Image.open(fixture.path) as expected:
            assert (actual.size, actual.mode) == (expected.size, expected.mode)
            assert actual.tobytes() == expected.tobytes()


@pytest.mark.parametrize("case", list(EXPECTED))
def test_an_exact_read_passes_every_check(case):
    checks = score_checks(_fixtures()[case], _read(case), 0)
    assert "discount" in checks
    assert all(value is True for value in checks.values()), checks


@pytest.mark.parametrize(
    ("case", "wrong"),
    [
        ("discount-only", None),
        ("discount-only", "0.00"),
        ("discount-and-legal-tip", "90.00"),
        ("ecf-net-amounts", "100.00"),
    ],
)
def test_a_wrong_or_calculated_discount_fails_beside_the_expected_value(case, wrong):
    checks = score_checks(_fixtures()[case], _read(case, discount=wrong), 0)
    assert checks["discount"] == {
        "expected": EXPECTED[case]["discount"],
        "actual": wrong,
    }
    assert [name for name, value in checks.items() if value is not True] == ["discount"]


def test_a_discount_the_receipt_never_printed_fails_the_existing_cases():
    receipt = _read("discount-only", discount="100.00")
    plain = ExtractionBatch(
        readable=True,
        complete=True,
        candidates=(),
        receipt=ReceiptDetails(
            merchant="Colmado Nube de Papel",
            currency="DOP",
            total="250.50",
            discount="5.00",
        ),
    )
    dop = score_checks(Fixture("receipt-dop", Path("x"), "0", {}), plain, 0)
    assert dop["unprinted_components_unknown"]["actual"]["discount"] == "5.00"
    unreadable = ExtractionBatch(readable=False, candidates=(), receipt=receipt.receipt)
    checks = score_checks(Fixture("unreadable", Path("x"), "0", {}), unreadable, 0)
    assert checks["no_invented_receipt_values"] is not True


def test_mocked_run_scores_the_three_discount_cases(tmp_path, monkeypatch, capsys):
    reads = {name: _read(name) for name in EXPECTED}
    evidence = tmp_path / "evidence"
    evidence.mkdir()

    code, output = _run(
        monkeypatch,
        REPO,
        evidence,
        DISCOUNT_MANIFEST,
        "discount.json",
        lambda fixture, _model: reads[fixture.id],
        lambda _model: [{"pricing": {"prompt": _rate("0.02"), "completion": "0"}}],
    )
    scorecard = json.loads(output.read_text(encoding="utf-8"))
    assert code == 0
    assert scorecard["status"] == "passed"
    assert [case["fixture"] for case in scorecard["cases"]] == list(EXPECTED)
    assert all(case["checks"]["discount"] is True for case in scorecard["cases"])
    assert scorecard["checks"]["failed"] == 0
    capsys.readouterr()
