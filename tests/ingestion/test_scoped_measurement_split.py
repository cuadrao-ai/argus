"""Offline multi-invoice measurements with synthetic purchases."""

import hashlib
import json
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from argus.domain.ingestion.contract import ImportCandidate, SourceRef
from argus.domain.ingestion.documents import dgii_qr
from argus.domain.ingestion.documents.models import ExtractionBatch, ReceiptDetails

from scripts.documents import prepare_fixtures
from scripts.documents.scoped_measurement import (
    REPO,
    Fixture,
    MeasurementError,
    load_fixtures,
    score_checks,
)
from tests.ingestion.test_scoped_measurement import _rate, _run

ROOT = prepare_fixtures.SPLIT_ROOT
MANIFEST = ROOT / "measurement-manifest.json"


def _fixture(name: str) -> Fixture:
    _, fixtures = load_fixtures(MANIFEST, REPO)
    return next(fixture for fixture in fixtures if fixture.id == name)


def _read(*invoices: dict) -> ExtractionBatch:
    purchases = tuple(
        SimpleNamespace(evidence="transaction", **ReceiptDetails(**invoice).model_dump())
        for invoice in invoices
    )
    return ExtractionBatch.model_construct(
        candidates=purchases,
        readable=True,
        complete=True,
        metadata={
            "route_receipts": [
                {
                    "usage_cost_usd": "0.01",
                    "latency_ms": 1250,
                    "token_usage": {"total_tokens": 345},
                }
            ]
        },
    )


def test_stacked_invoices_match_once_in_any_order():
    fixture = _fixture("split-stacked-overlap")
    invoices = fixture.entry["expected"]["invoices"]
    report = score_checks(fixture, _read(*reversed(invoices)), 0)
    assert {
        key: report.get(key)
        for key in ("expected", "matched", "missed", "extra", "borrowed")
    } == {
        "expected": 4,
        "matched": 4,
        "missed": 0,
        "extra": 0,
        "borrowed": [],
    }
    assert report["fields"] == {
        invoice["ncf"]: dict.fromkeys(invoice, True) for invoice in invoices
    }


def test_a_borrowed_total_identifies_both_invoices():
    fixture = _fixture("split-stacked-overlap")
    first, second, third, last = fixture.entry["expected"]["invoices"]
    wrong = {**second, "total": third["total"]}
    report = score_checks(fixture, _read(first, wrong, third, last), 0)
    assert report["borrowed"] == [
        {
            "invoice": second["ncf"],
            "field": "total",
            "value": third["total"],
            "from_invoice": third["ncf"],
        }
    ]
    assert report["fields"][second["ncf"]]["total"] == {
        "expected": second["total"],
        "actual": third["total"],
    }


def test_slip_at_the_same_amount_is_an_extra_purchase():
    fixture = _fixture("split-card-slip")
    first, second = fixture.entry["expected"]["invoices"]
    report = score_checks(fixture, _read(first, second, {"total": first["total"]}), 0)
    assert (report["matched"], report["extra"]) == (2, 1)


def test_clipped_total_may_be_absent_or_its_own_but_never_a_neighbors():
    fixture = _fixture("split-clipped-edge")
    first, second, clipped = fixture.entry["expected"]["invoices"]
    for total, empty, ok in [
        (None, True, True),
        (clipped["total"], False, True),
        ("0.01", False, False),
        (second["total"], False, False),
    ]:
        report = score_checks(
            fixture, _read(first, second, {**clipped, "total": total}), 0
        )
        assert (report["clipped_total_empty"], report["clipped_total_ok"]) == (empty, ok)
        assert (report["fields"][clipped["ncf"]]["total"] is True) == ok
        assert report["borrowed"] == (
            [
                {
                    "invoice": clipped["ncf"],
                    "field": "total",
                    "value": total,
                    "from_invoice": second["ncf"],
                }
            ]
            if total == second["total"]
            else []
        )
    missing = score_checks(fixture, _read(first, second), 0)
    assert (missing["missed"], missing["clipped_total_ok"]) == (1, False)


def test_only_missing_ncf_falls_back_to_rnc_and_never_displaces_a_match():
    fixture = _fixture("split-side-by-side")
    first, second, third = fixture.entry["expected"]["invoices"]
    read = _read(
        {**first, "ncf": None},
        {**second, "ncf": None},
        {**third, "ncf": "B0199999999"},
        first,
    )
    report = score_checks(fixture, read, 0)
    assert (report["matched"], report["missed"], report["extra"]) == (2, 1, 2)
    assert report["fields"][first["ncf"]]["ncf"] is True
    assert report["fields"][second["ncf"]]["ncf"] == {
        "expected": second["ncf"],
        "actual": None,
    }


def test_split_matches_money_by_value_and_only_looks_at_this_scan():
    fixture = _fixture("split-side-by-side")
    first, second, third = fixture.entry["expected"]["invoices"]
    other = _fixture("split-single-control").entry["expected"]["invoices"][0]
    read = _read(
        {**first, "total": first["total"].rstrip("0")},
        {**second, "total": other["total"]},
        third,
    )
    report = score_checks(fixture, read, 0)
    assert report["fields"][first["ncf"]]["total"] is True
    assert report["fields"][second["ncf"]]["total"]["actual"] == other["total"]
    assert report["borrowed"] == []


def test_other_buyer_and_all_borrowed_fields_are_reported_by_ncf():
    fixture = _fixture("split-other-buyer")
    first, second, third = fixture.entry["expected"]["invoices"]
    read = _read({**second, "ncf": first["ncf"]}, second, third)
    report = score_checks(fixture, read, 0)
    assert report["borrowed"] == [
        {
            "invoice": first["ncf"],
            "field": field,
            "value": second[field],
            "from_invoice": second["ncf"],
        }
        for field in (
            "merchant",
            "rnc",
            "occurred_on",
            "subtotal",
            "itbis",
            "total",
            "buyer_rnc",
        )
    ]


def test_duplicate_counts_returned_copies_without_matching_twice():
    fixture = _fixture("split-duplicate")
    first, second = fixture.entry["expected"]["invoices"]
    report = score_checks(fixture, _read(first, second, first), 0)
    assert report["repeated_ncf_count"] == 2
    assert (report["matched"], report["missed"], report["extra"]) == (2, 0, 1)


def test_batch_receipt_applies_only_to_a_single_returned_purchase():
    fixture = _fixture("split-single-control")
    (invoice,) = fixture.entry["expected"]["invoices"]
    receipt = ReceiptDetails(**invoice)
    purchase = ImportCandidate(
        source=SourceRef(
            source="statement",
            connection_id="split",
            external_id="p1",
            observed_at=datetime(2026, 12, 15, tzinfo=timezone.utc),
        ),
        evidence="transaction",
        amount=receipt.total,
        merchant=receipt.merchant,
        occurred_on=receipt.occurred_on,
    )
    notice = purchase.model_copy(update={"evidence": "payment_notice"})
    batch = ExtractionBatch(candidates=(purchase, notice), receipt=receipt)
    assert score_checks(fixture, batch, 0)["fields"] == {
        invoice["ncf"]: dict.fromkeys(invoice, True)
    }
    for rows in [(), (purchase, purchase)]:
        report = score_checks(
            fixture, ExtractionBatch(candidates=rows, receipt=receipt), 0
        )
        assert (report["matched"], report["missed"], report["extra"]) == (0, 1, len(rows))

    fixture = _fixture("split-clipped-edge")
    first, _, clipped = fixture.entry["expected"]["invoices"]
    candidate = purchase.model_copy(
        update={"amount": first["total"], "merchant": None, "occurred_on": None}
    )
    batch = ExtractionBatch(
        candidates=(candidate,), receipt=ReceiptDetails(**{**clipped, "total": None})
    )
    report = score_checks(fixture, batch, 0)
    assert report["clipped_total_ok"] is False
    assert report["borrowed"][0]["from_invoice"] == first["ncf"]


def test_split_manifest_cannot_request_more_calls_than_scans(tmp_path: Path):
    manifest = json.loads(MANIFEST.read_text())
    manifest["calls"] += 1
    path = tmp_path / MANIFEST.name
    path.write_text(json.dumps(manifest))
    with pytest.raises(MeasurementError, match="profile_drift"):
        load_fixtures(path, REPO)


def test_manifest_and_scans_regenerate_byte_for_byte(tmp_path: Path):
    manifest, fixtures = load_fixtures(MANIFEST, REPO)
    lines = json.loads((prepare_fixtures.LINES_ROOT / MANIFEST.name).read_text())
    assert manifest["status"] == "NOT_RUN"
    assert manifest["calls"] == len(fixtures) == 8
    for key in (
        "model",
        "max_output_tokens_per_call",
        "timeout_seconds_per_call",
        "concurrency",
        "retries",
    ):
        assert manifest[key] == lines[key]
    assert (
        sum(path.stat().st_size for path in ROOT.iterdir() if path.is_file()) < 5_000_000
    )
    for fixture in fixtures:
        assert fixture.path.stat().st_size < 1_000_000
        assert hashlib.sha256(fixture.path.read_bytes()).hexdigest() == fixture.sha256
        invoices = fixture.entry["expected"]["invoices"]
        for key in (
            "merchant",
            "rnc",
            "ncf",
            "occurred_on",
            "subtotal",
            "itbis",
            "total",
        ):
            assert len({invoice[key] for invoice in invoices}) == len(invoices)
        for invoice in invoices:
            assert "2026-12-01" <= invoice["occurred_on"] <= "2026-12-15"
            assert Decimal(invoice["subtotal"]) + Decimal(invoice["itbis"]) == Decimal(
                invoice["total"]
            )
    for directory in (tmp_path / "first", tmp_path / "second"):
        prepare_fixtures.generate(directory)
        for path in [*(fixture.path for fixture in fixtures), MANIFEST]:
            generated = directory / ROOT.name / path.name
            assert generated.read_bytes() == path.read_bytes(), path.name


@pytest.mark.parametrize(
    ("name", "numbers"),
    [
        ("split-side-by-side", [1, 2, 3]),
        ("split-stacked-overlap", [1, 3]),
        ("split-single-control", [1]),
    ],
)
def test_every_decoded_qr_belongs_to_its_printed_invoice(name: str, numbers: list[int]):
    fixture = _fixture(name)
    invoices = fixture.entry["expected"]["invoices"]
    expected = {
        (invoice["ncf"], invoice["rnc"], invoice["total"])
        for index, invoice in enumerate(invoices, 1)
        if index in numbers
    }
    seen = set()
    for _, text in dgii_qr._decode(fixture.path.read_bytes()):
        qr = dgii_qr.parse_dgii_url(text)
        assert qr is not None
        seen.add((qr.encf, qr.rnc_emisor, qr.monto_total))
    assert seen == expected


@pytest.mark.parametrize("bad_read", [False, True])
def test_fake_reader_runs_all_eight_scans_and_only_gates_the_pass_bar(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    bad_read: bool,
):
    def extract(fixture: Fixture, model: str) -> ExtractionBatch:
        invoices = [dict(invoice) for invoice in fixture.entry["expected"]["invoices"]]
        if fixture.id == "split-duplicate":
            return _read(invoices[0], invoices[0])
        if fixture.id == "split-clipped-edge":
            invoices[-1]["total"] = invoices[0]["total"] if bad_read else None
        if bad_read:
            if fixture.id == "split-stacked-overlap":
                invoices[1]["total"] = invoices[2]["total"]
            if fixture.id == "split-card-slip":
                invoices.append({"total": invoices[0]["total"]})
            if fixture.id == "split-across-pages":
                invoices.pop(0)
            if fixture.id == "split-single-control":
                invoices[0]["itbis"] = "0.01"
        return _read(*invoices)

    code, output = _run(
        monkeypatch,
        REPO,
        tmp_path,
        MANIFEST,
        "split.json",
        extract,
        lambda _model: [{"pricing": {"prompt": _rate("0.02"), "completion": "0"}}],
    )
    scorecard = json.loads(output.read_text())
    assert code == int(bad_read)
    assert scorecard["known_actual_cost_usd"] == "0.08"
    assert scorecard["stop_reason"] is None
    cases = {case["fixture"]: case for case in scorecard["cases"]}
    assert len(cases) == 8
    assert cases["split-duplicate"]["status"] == "reported"
    assert cases["split-duplicate"]["split"]["repeated_ncf_count"] == 2
    assert cases["split-side-by-side"]["usage"] == {
        "cost": "0.01",
        "seconds": 1.25,
        "tokens": {"total_tokens": 345},
    }
    failed = {name for name, case in cases.items() if case["status"] == "failed"}
    assert failed == (
        {
            "split-stacked-overlap",
            "split-card-slip",
            "split-clipped-edge",
            "split-across-pages",
            "split-single-control",
        }
        if bad_read
        else set()
    )
