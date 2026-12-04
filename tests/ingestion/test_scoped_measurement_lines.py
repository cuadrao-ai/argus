"""Offline checks for the goods-and-services cases of the scoped live measurement."""

import json

import pytest
from argus.domain.ingestion.documents.models import ExtractionBatch, ReceiptDetails
from PIL import Image

from scripts.documents import prepare_fixtures
from scripts.documents.scoped_measurement import REPO, load_fixtures, score_checks
from tests.ingestion.test_scoped_measurement import _rate, _run

LINES_MANIFEST = REPO / "tests/fixtures/receipt-lines/measurement-manifest.json"
#: What each synthetic receipt prints: its lines as (kind, amount, rate), then
#: the subtotal, the total and the 606 amounts the lines state.
PRINTED = {
    "mixed-goods-and-services": {
        "lines": [("service", "300.00", "18"), ("good", "600.00", "18")],
        "subtotal": "900.00",
        "total": "1062.00",
        "split": ("300.00", "600.00"),
    },
    "mixed-rates-with-itbis": {
        "lines": [("service", "354.00", "18"), ("good", "600.00", "exento")],
        "subtotal": "900.00",
        "total": "954.00",
        "split": ("300.00", "600.00"),
    },
    "goods-only": {
        "lines": [("good", "650.00", "18"), ("good", "250.00", "18")],
        "subtotal": "900.00",
        "total": "1062.00",
        "split": (None, None),
    },
}


def _read(case: str, lines: list | None = None) -> ExtractionBatch:
    printed = PRINTED[case]
    items = [
        {"id": str(index), "kind": kind, "total": amount, "itbis_rate": rate}
        for index, (kind, amount, rate) in enumerate(lines or printed["lines"], 1)
    ]
    return ExtractionBatch(
        readable=True,
        complete=True,
        candidates=(),
        receipt=ReceiptDetails(
            items=items, subtotal=printed["subtotal"], total=printed["total"], currency="DOP"
        ),
        metadata={"route_receipts": [{"usage_cost_usd": "0.01"}]},
    )


def _fixtures() -> dict:
    _, fixtures = load_fixtures(LINES_MANIFEST, REPO)
    return {fixture.id: fixture for fixture in fixtures}


def test_lines_manifest_pins_the_printed_values_and_fixture_bytes():
    fixtures = _fixtures()
    assert list(fixtures) == list(PRINTED)
    for case, printed in PRINTED.items():
        fixture = fixtures[case]
        assert fixture.path.stat().st_size < 2 * 1024 * 1024
        expected = fixture.entry["expected"]
        assert [tuple(line.values()) for line in expected["lines"]] == printed["lines"]
        assert (expected["subtotal"], expected["receipt_total"]) == (
            printed["subtotal"], printed["total"],
        )
        assert (expected["services_amount"], expected["goods_amount"]) == printed["split"]


def test_lines_fixtures_regenerate_to_the_committed_pixels(tmp_path):
    prepare_fixtures.generate_lines(tmp_path)
    for fixture in _fixtures().values():
        with Image.open(tmp_path / fixture.path.name) as actual, Image.open(fixture.path) as expected:
            assert (actual.size, actual.mode) == (expected.size, expected.mode)
            assert actual.tobytes() == expected.tobytes()


@pytest.mark.parametrize("case", list(PRINTED))
def test_an_exact_read_passes_every_line_and_606_amount(case):
    checks = score_checks(_fixtures()[case], _read(case), 0)
    assert {"line_count", "line_1", "line_2", "services_amount", "goods_amount"} <= set(checks)
    assert all(value is True for value in checks.values()), checks


@pytest.mark.parametrize(
    ("case", "wrong", "failed"),
    [
        (
            "mixed-goods-and-services",
            [("good", "300.00", "18"), ("good", "600.00", "18")],
            ["services_amount", "goods_amount", "line_1"],
        ),
        (
            "mixed-goods-and-services",
            [("service", "300.00", "18"), (None, "600.00", "18")],
            ["services_amount", "goods_amount", "line_2"],
        ),
        (
            "mixed-rates-with-itbis",
            [("service", "354.00", "18"), ("good", "600.00", "18")],
            ["services_amount", "goods_amount", "line_2"],
        ),
        (
            "goods-only",
            [("good", "650.00", "18"), ("service", "250.00", "18")],
            ["services_amount", "goods_amount", "line_2"],
        ),
        ("goods-only", [("good", "650.00", "18")], ["line_count", "line_2"]),
    ],
    ids=[
        "a service read as a good",
        "a line left unlabeled",
        "a guessed rate",
        "a guessed service on the control",
        "a dropped line",
    ],
)
def test_a_wrong_line_fails_itself_and_the_606_amounts_it_moves(case, wrong, failed):
    checks = score_checks(_fixtures()[case], _read(case, wrong), 0)
    assert [name for name, value in checks.items() if value is not True] == failed


def test_mocked_run_scores_the_three_lines_cases(tmp_path, monkeypatch, capsys):
    reads = {name: _read(name) for name in PRINTED}
    evidence = tmp_path / "evidence"
    evidence.mkdir()

    code, output = _run(
        monkeypatch,
        REPO,
        evidence,
        LINES_MANIFEST,
        "lines.json",
        lambda fixture, _model: reads[fixture.id],
        lambda _model: [{"pricing": {"prompt": _rate("0.02"), "completion": "0"}}],
    )
    scorecard = json.loads(output.read_text(encoding="utf-8"))
    assert code == 0
    assert scorecard["status"] == "passed"
    assert [case["fixture"] for case in scorecard["cases"]] == list(PRINTED)
    assert scorecard["checks"]["failed"] == 0
    assert scorecard["checks"]["passed"] == 3 * 10
    capsys.readouterr()
