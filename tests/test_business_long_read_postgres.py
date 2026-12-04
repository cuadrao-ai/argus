"""Over HTTP, on the real app, Auth and Postgres (#2660): a read whose answer
reached the output cap. With no DGII QR it sits in Por resolver as a read that
failed, with its own reason and no other read offered. With a QR it becomes a
draft that holds what the QR stated. An answer that ended for any other reason
keeps the reason and the retry it had before."""

from __future__ import annotations

from decimal import Decimal

import httpx
import pytest
from argus.domain.business import ledger
from argus.domain.ingestion.documents.config import DocumentExtractionSettings
from argus.domain.ingestion.documents.dgii_qr import parse_dgii_url
from argus.domain.ingestion.documents.extractor import DocumentExtractor
from argus.domain.ingestion.documents.failures import ANSWER_CUT_OFF
from argus.llm import openrouter

from tests import test_business_listos_postgres as listos
from tests.dgii_qr_support import blank_png, qr_page_png, timbre_url
from tests.test_business_listos_postgres import _get, _group, _label, _row
from tests.test_business_reading_setting_postgres import _upload
from tests.test_business_scope_switch_routes_postgres import API

pytestmark = listos.pytestmark
people = listos.people
rig = listos.rig


@pytest.fixture
def cut_off(rig, monkeypatch, faker):  # noqa: ANN001, ANN201
    """The real reader. Its provider ends every answer short, at the output
    cap unless ``cut_off.finish`` names another finish reason; the count of
    answers it gave is ``cut_off.answers``."""

    monkeypatch.setenv("ARGUS_VISION_MODEL", "test/vision")
    monkeypatch.setenv("CUADRAO_OPENROUTER_API_KEY_DEV", "offline-test-key")
    monkeypatch.setattr(
        rig.documents,
        "extractor",
        DocumentExtractor(DocumentExtractionSettings(enabled=True)),
    )
    rig.answers, rig.finish = 0, "length"
    network = httpx.AsyncHTTPTransport()

    async def respond(request: httpx.Request) -> httpx.Response:
        if request.url.host != "openrouter.ai":
            return await network.handle_async_request(request)
        rig.answers += 1
        return httpx.Response(
            200,
            json={
                "choices": [
                    {"finish_reason": rig.finish, "message": {"content": '{"complete"'}}
                ],
                "usage": {
                    "prompt_tokens": faker.random_int(5000, 9000),
                    "completion_tokens": 16000,
                    "cost": faker.random_int(1000, 90000) / 1_000_000,
                },
            },
        )

    client_type = httpx.AsyncClient
    monkeypatch.setattr(
        openrouter.httpx,
        "AsyncClient",
        lambda **kwargs: client_type(transport=httpx.MockTransport(respond), **kwargs),
    )
    return rig


def test_a_cut_off_read_with_no_qr_is_a_failed_read_with_its_own_reason(cut_off) -> None:  # noqa: ANN001
    receipt = _upload(cut_off, blank_png()).json()["id"]

    row = _row(cut_off, receipt)
    assert (row["status"], row["attention"], row["error_code"]) == (
        "needs_attention",
        "answer_cut_off",
        ANSWER_CUT_OFF,
    )
    assert _group(cut_off, receipt) == ("attention", "answer_cut_off")
    assert _label(cut_off, receipt) == "cant_read"
    assert row["activity"]["state"] == "read_failed"
    assert row["preparable"] is False, "the same file would be cut off again"
    assert cut_off.answers == 1


def test_a_cut_off_read_refuses_a_request_to_read_the_file_again(cut_off) -> None:  # noqa: ANN001
    receipt = _upload(cut_off, blank_png()).json()["id"]
    row = _row(cut_off, receipt)

    refused = cut_off.client.post(
        f"{API}/business/receipts/{receipt}/prepare",
        headers={**cut_off.alice.headers, "X-Extraction-Consent": "true"},
    )

    assert (refused.status_code, refused.json()["code"]) == (422, ANSWER_CUT_OFF)
    assert _row(cut_off, receipt) == row
    assert row["error_code"] == ANSWER_CUT_OFF
    assert cut_off.answers == 1


def test_a_cut_off_read_with_a_qr_becomes_a_draft_with_what_the_qr_stated(
    cut_off,  # noqa: ANN001
    faker,  # noqa: ANN001
) -> None:
    issued = ledger.today()
    qr = parse_dgii_url(timbre_url(faker, issued=issued))
    receipt = _upload(cut_off, qr_page_png(qr.url)).json()["id"]

    row = _row(cut_off, receipt)
    assert (row["status"], row["attention"]) == ("review_ready", None)
    assert _group(cut_off, receipt) == ("attention", "check_details")
    assert _label(cut_off, receipt) == "needs_attention"
    draft_id = _get(cut_off, f"/business/receipts/{receipt}")["draft_id"]
    dossier = _get(cut_off, f"/business/drafts/{draft_id}/dossier")
    facts, fiscal = dossier["facts"], dossier["facts"]["fiscal"]
    stated = {"rnc": fiscal["rnc"], "ecf": fiscal["ecf"], "issued": facts["occurred_on"]}
    assert {name: (fact["value"], fact["origin"]) for name, fact in stated.items()} == {
        "rnc": (qr.rnc_emisor, "qr_decoded"),
        "ecf": (qr.encf, "qr_decoded"),
        "issued": (issued.isoformat(), "qr_decoded"),
    }
    assert Decimal(facts["amount"]["value"]) == Decimal(qr.monto_total)
    assert facts["amount"]["origin"] == "qr_decoded"
    checks = {c["name"]: (c["state"], c.get("code")) for c in dossier["ecf_checks"]["checks"]}
    assert checks["qr_matches_read"] == ("not_checked", "no_read"), (
        "no answer of the reader was compared with the QR"
    )
    assert facts["counterparty"]["state"] == fiscal["itbis"]["state"] == "unknown"
    assert dossier["listo_gaps"] == ["check_details", "missing_merchant", "missing_itbis"]
    assert cut_off.answers == 1


def test_an_answer_a_filter_ended_is_not_a_cut_off_and_keeps_its_retry(
    cut_off,  # noqa: ANN001
    faker,  # noqa: ANN001
) -> None:
    cut_off.finish = "content_filter"
    qr = parse_dgii_url(timbre_url(faker, issued=ledger.today()))
    receipt = _upload(cut_off, qr_page_png(qr.url)).json()["id"]

    row = _row(cut_off, receipt)
    assert (row["status"], row["attention"], row["error_code"]) == (
        "needs_attention",
        "ai_unavailable",
        "extraction_provider_failed",
    )
    assert _label(cut_off, receipt) == "cant_read"
    assert row["preparable"] is True, "the owner can still ask for the read"
    assert _get(cut_off, f"/business/receipts/{receipt}")["draft_id"] is None, (
        "only a cut-off read keeps its QR as a draft"
    )
    assert cut_off.answers == 1
