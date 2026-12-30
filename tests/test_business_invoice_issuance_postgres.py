"""Sending an invoice on real Postgres: one contact, one number, no guesses."""

from __future__ import annotations

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import psycopg
import pytest
from argus.domain.business import ledger
from argus.domain.business.authority import ActionError
from argus.domain.business.contracts.invoice_issuance import InvoiceIssue
from argus.domain.business.contracts.invoicing import CustomerWrite
from argus.domain.business.invoicing import issue_service, issue_store
from argus.domain.business.invoicing.provider_client import FiscalProviderError
from argus.domain.business.invoicing.store import InvoiceError

from tests import invoice_issuance_support as support
from tests import test_financial_accounts_postgres as shared
from tests.invoice_issuance_support import FIRST, FakeFiscalService, invoice_draft

desk = support.desk
users = shared.users
pytestmark = [
    pytest.mark.skipif(not shared.DSN, reason="Disposable database required"),
    pytest.mark.asyncio,
]

ACCEPTED = {"processing": "FINISHED", "legal": "ACCEPTED", "sequence_consumed": True}
REJECTED = {"processing": "FINISHED", "legal": "REJECTED", "sequence_consumed": False}
#: The service can still send this document again.
REJECTED_SO_FAR = {**REJECTED, "processing": "WAITING_RESPONSE"}
TEMPORARY = FiscalProviderError("temporary_authority_error", no_document=True)
REFUSED = FiscalProviderError("provider_refused", no_document=True)
UNSURE = FiscalProviderError("transport_uncertain")
TAKEN = FiscalProviderError("number_already_used", no_document=True)


async def send(desk, provider, saved=None):
    saved = saved or desk.save()
    await desk.service(provider).issue(desk.owner, None, saved.id, desk.reviewed(saved))
    return saved, desk.latest(saved)


def numbers(provider) -> list[str]:
    return [number for number, _ in provider.sent]


def units(provider, row) -> tuple[int, int]:
    """The unit of the only line: as it went out, and as it prints."""
    ((_, payload),) = provider.sent
    (sent,), (printed,) = payload["itemDetails"], row["representation"]["lines"]
    return sent["unitMeasure"], printed["unit"]


def after(number: str, steps: int = 1) -> str:
    return f"{number[:3]}{int(number[3:]) + steps:010d}"


def notice(document, **changes) -> bytes:
    return json.dumps(
        {
            "id": document.document_id,
            "type": "invoice" if document.kind == "E32" else "fiscalInvoice",
            "documentNumber": document.number,
            "companyIdentification": document.issuer,
            "legalStatus": "REJECTED",
            **changes,
        }
    ).encode()


async def test_two_confirmations_contact_once_and_keep_what_was_reviewed(desk):
    saved = desk.save()
    review = desk.issues.review(desk.owner, None, saved.id, saved.version)
    assert review.representation.number is None
    body = InvoiceIssue(expected_version=saved.version, digest=review.digest)
    provider = FakeFiscalService()
    service = desk.service(provider)
    await asyncio.gather(
        *(service.issue(desk.owner, None, saved.id, body) for _ in range(5))
    )
    assert numbers(provider) == [FIRST["E32"]]
    row = desk.latest(saved)
    assert (row["state"], row["provider_document_id"]) == (
        "waiting",
        next(iter(provider.documents)),
    )
    printed = row["representation"]
    assert printed["number"] == FIRST["E32"]
    assert printed["totals"] == review.representation.totals.model_dump()


async def test_nothing_is_reserved_until_the_person_confirms_what_they_saw(desk):
    saved = desk.save()
    old = desk.reviewed(saved)
    edited = desk.save(invoice_draft(notes="Otra nota"), saved)
    provider = FakeFiscalService()
    service = desk.service(provider)
    with pytest.raises(InvoiceError, match="invoice_version_conflict"):
        await service.issue(desk.owner, None, saved.id, old)
    wrong = InvoiceIssue(expected_version=edited.version, digest="0" * 64)
    with pytest.raises(InvoiceError, match="invoice_review_changed"):
        await service.issue(desk.owner, None, saved.id, wrong)
    assert provider.sent == [] and desk.latest(saved) is None
    await send(desk, provider, edited)
    assert numbers(provider) == [FIRST["E32"]]


@pytest.mark.parametrize(
    "listed",
    ["Colmado de prueba", None, False],
    ids=["trade name", "no trade name", "not on the list"],
)
async def test_an_invoice_names_the_business_as_the_dgii_list_does(desk, listed):
    with desk.pool.connection() as db:
        db.execute(
            "update public.spaces set name='Nombre en la app' where id=%s",
            (desk.owner.space_id,),
        )
        if listed is not False:
            db.execute(
                "insert into public.dgii_rnc (rnc, name, trade_name, status, file_date)"
                " values (%s, 'RAZON SOCIAL DE PRUEBA SRL', %s, 'ACTIVO', current_date)",
                (desk.issuer, listed),
            )
    provider = FakeFiscalService(ACCEPTED)
    try:
        _, row = await send(desk, provider)
    finally:
        with desk.pool.connection() as db:
            db.execute("delete from public.dgii_rnc where rnc=%s", (desk.issuer,))
    ((_, payload),) = provider.sent
    assert payload["sender"].get("tradename") == (listed or None)
    assert row["representation"]["seller"]["trade_name"] == (listed or "")
    assert (payload["sender"]["rnc"], row["issuer"]) == (desk.issuer, desk.issuer)
    assert "Nombre en la app" not in f"{payload}{row['representation']}"


async def test_an_invoice_goes_out_with_the_unit_that_the_person_saw(desk):
    product = invoice_draft().items[0].model_copy(update={"classification": "goods"})
    saved = desk.save(invoice_draft(items=(product,)))
    seen = desk.reviewed(saved)
    pounds = product.model_copy(update={"unit": 23})
    edited = desk.save(invoice_draft(items=(pounds,)), saved)
    provider = FakeFiscalService()
    body = InvoiceIssue(expected_version=edited.version, digest=seen.digest)
    with pytest.raises(InvoiceError, match="invoice_review_changed"):
        await desk.service(provider).issue(desk.owner, None, saved.id, body)
    assert provider.sent == [] and desk.latest(saved) is None
    _, row = await send(desk, provider, edited)
    assert units(provider, row) == (23, 23)


async def test_a_product_from_before_the_units_is_issued_with_the_default_one(desk):
    product = invoice_draft().items[0].model_copy(update={"classification": "goods"})
    saved = desk.save(invoice_draft(items=(product,)))
    stored = desk.one(
        "select data->'items'->0 from public.business_invoice_revisions"
        " where invoice_id=%s",
        (saved.id,),
    )
    assert "unit" not in stored
    opened = desk.store.invoice(desk.owner, None, saved.id)
    again = desk.save(opened.data, opened)
    provider = FakeFiscalService()
    _, row = await send(desk, provider, again)
    assert units(provider, row) == (43, 43)


async def test_an_unsure_send_keeps_its_number_and_is_never_sent_again(desk):
    provider = FakeFiscalService(UNSURE)
    saved, row = await send(desk, provider)
    assert (row["state"], row["diagnostic"]) == ("unknown", "transport_uncertain")
    body = InvoiceIssue(expected_version=saved.version, digest=row["review_digest"])
    await desk.service(provider).issue(desk.owner, None, saved.id, body)
    assert numbers(provider) == [FIRST["E32"]]
    with pytest.raises(InvoiceError, match="invoice_already_prepared"):
        desk.reviewed(saved)
    _, other = await send(desk, provider)
    assert other["number"] == after(FIRST["E32"])


async def test_a_rejection_after_an_unknown_answer_never_frees_the_number(desk):
    provider = FakeFiscalService()
    saved, row = await send(desk, provider)
    desk.issues.unknown(row, "send_interrupted")
    provider.settle(**REJECTED)
    await desk.service(provider).reconcile(desk.owner, None, saved.id)
    row = desk.latest(saved)
    assert (row["state"], row["ever_unknown"]) == ("unknown", True)
    with (
        pytest.raises(psycopg.errors.CheckViolation),
        desk.pool.connection() as db,
        db.transaction(),
    ):
        db.execute(
            "update public.business_invoice_issues set state='rejected' where id=%s",
            (row["id"],),
        )
    with (
        pytest.raises(psycopg.errors.CheckViolation, match="invoice_issue_immutable"),
        desk.pool.connection() as db,
        db.transaction(),
    ):
        db.execute(
            "update public.business_invoice_issues set ever_unknown=false where id=%s",
            (row["id"],),
        )


@pytest.mark.parametrize("lost", [False, True], ids=["answered", "answer lost first"])
@pytest.mark.parametrize("read", ["reconcile", "callback"])
async def test_a_rejection_that_is_still_open_can_end_as_accepted(desk, lost, read):
    """Nobody can edit or send the invoice again while its document can be accepted."""
    provider = FakeFiscalService({} if lost else REJECTED_SO_FAR)
    service = desk.service(provider)
    saved, row = await send(desk, provider)
    if lost:
        desk.issues.unknown(row, "send_interrupted")

    async def look():
        if read == "callback":
            assert await service.callback(
                notice(provider.documents[row["provider_document_id"]])
            )
        else:
            await service.reconcile(desk.owner, None, saved.id)
        return desk.latest(saved)

    provider.settle(**REJECTED_SO_FAR)
    row = await look()
    assert (row["state"], row["sequence_consumed"]) == ("waiting", None)
    body = InvoiceIssue(expected_version=saved.version, digest=row["review_digest"])
    await service.issue(desk.owner, None, saved.id, body)
    with pytest.raises(InvoiceError, match="invoice_already_prepared"):
        desk.save(invoice_draft(notes="Corregida"), saved)
    _, other = await send(desk, provider)
    assert numbers(provider) == [row["number"], other["number"]]
    assert other["number"] == after(row["number"])
    provider.settle(**ACCEPTED)
    row = await look()
    assert (row["state"], row["sequence_consumed"]) == ("accepted", True)


async def test_a_finished_rejection_ignores_a_later_answer(desk):
    provider = FakeFiscalService(REJECTED_SO_FAR)
    service = desk.service(provider)
    saved, row = await send(desk, provider)
    provider.settle(**REJECTED)
    await service.reconcile(desk.owner, None, saved.id)
    assert desk.latest(saved)["state"] == "rejected"
    provider.settle(**ACCEPTED)
    document = provider.documents[row["provider_document_id"]]
    assert await service.callback(notice(document))
    await service.reconcile(desk.owner, None, saved.id)
    assert desk.latest(saved)["state"] == "rejected"


async def test_a_finished_rejection_after_a_lost_answer_stays_unknown(desk):
    provider = FakeFiscalService()
    service = desk.service(provider)
    saved, row = await send(desk, provider)
    desk.issues.unknown(row, "send_interrupted")
    states = []
    for facts in (REJECTED_SO_FAR, REJECTED, ACCEPTED):
        provider.settle(**facts)
        await service.reconcile(desk.owner, None, saved.id)
        states.append(desk.latest(saved)["state"])
    assert states == ["waiting", "unknown", "accepted"]


async def test_a_late_answer_counts_as_unknown(desk, monkeypatch):
    monkeypatch.setattr(issue_store, "ANSWER_TIME", timedelta(0))
    _, row = await send(desk, FakeFiscalService(REJECTED))
    assert (row["state"], row["ever_unknown"]) == ("unknown", True)


@pytest.fixture
def slow(monkeypatch):
    """Every answer to a send comes too late."""
    for module in (issue_service, issue_store):
        monkeypatch.setattr(module, "ANSWER_TIME", timedelta(0))


async def send_and_read_meanwhile(desk, provider):
    """Before each answer a person looks at the invoice, and the list has nothing yet."""
    saved = desk.save()

    async def look():
        await desk.service(provider).reconcile(desk.owner, None, saved.id)
        assert desk.latest(saved)["state"] == "unknown"

    provider.before_answer = look
    await send(desk, provider, saved)
    provider.before_answer = None
    return saved, desk.latest(saved)


@pytest.mark.parametrize(
    "answer", [REJECTED, TAKEN, UNSURE], ids=["rejected", "number taken", "unsure"]
)
async def test_an_answer_after_a_read_that_found_nothing_leaves_the_send_unknown(
    desk, slow, answer
):
    """So late, a taken number can be the one that this same send took."""
    _, row = await send_and_read_meanwhile(desk, FakeFiscalService(answer))
    assert (row["state"], row["ever_unknown"]) == ("unknown", True)


async def test_a_document_that_came_late_is_never_closed_as_rejected(desk, slow):
    provider = FakeFiscalService()
    saved, row = await send_and_read_meanwhile(desk, provider)
    assert (row["state"], row["ever_unknown"]) == ("waiting", True)
    provider.settle(**REJECTED)
    await desk.service(provider).reconcile(desk.owner, None, saved.id)
    assert desk.latest(saved)["state"] == "unknown"


@pytest.mark.parametrize(
    "answers",
    [(REFUSED,), (TEMPORARY, REFUSED), (TEMPORARY, TEMPORARY)],
    ids=["refused", "refused at the second try", "refused twice for now"],
)
async def test_a_refusal_after_a_read_that_found_nothing_gives_the_number_back(
    desk, slow, answers
):
    provider = FakeFiscalService(*answers, ACCEPTED)
    saved, row = await send_and_read_meanwhile(desk, provider)
    assert (row["state"], row["sequence_consumed"]) == ("not_sent", False)
    assert row["diagnostic"] == answers[-1].code
    _, again = await send(desk, provider, saved)
    assert (again["state"], again["number"]) == ("accepted", row["number"])


async def test_a_refusal_never_undoes_what_a_read_found(desk, slow):
    provider, saved = FakeFiscalService(REFUSED), desk.save()

    async def find():
        number, payload = provider.sent[0]
        made = provider.document(desk.company, desk.issuer, "E32", number)
        provider.sign(made.document_id, payload)
        await desk.service(provider).reconcile(desk.owner, None, saved.id)

    provider.before_answer = find
    _, row = await send(desk, provider, saved)
    assert row["state"] == "accepted" and row["artifacts_ready"]


@pytest.mark.parametrize(
    "facts",
    [
        "state='unknown',ever_unknown=true",
        "state='unknown',provider_document_id='document'",
        "state='not_sent',sequence_consumed=false",
    ],
    ids=["the answer was lost", "a document is known", "closed"],
)
async def test_a_refusal_settles_only_an_open_send_without_a_document(desk, facts):
    saved = desk.save()
    claim = desk.claim(saved)
    with desk.pool.connection() as db:
        db.execute(
            f"update public.business_invoice_issues set {facts} where id=%s",
            (claim["id"],),
        )
    before = desk.latest(saved)
    desk.issues.failed(claim, REFUSED, first=True)
    assert desk.latest(saved) == before


@pytest.mark.parametrize(
    ("answer", "state"), [({}, "waiting"), (REFUSED, "not_sent")], ids=["sent", "refused"]
)
async def test_a_read_that_found_nothing_never_hides_an_answer(desk, slow, answer, state):
    """The answer is saved while the read still looks in the list."""
    provider, saved = FakeFiscalService(answer), desk.save()
    service = desk.service(provider)
    arrived, looks = asyncio.Event(), asyncio.Event()

    async def answer_later():
        arrived.set()
        await looks.wait()

    async def find(*_):
        looks.set()
        await sent
        return ()

    provider.before_answer, provider.find = answer_later, find
    sent = asyncio.create_task(
        service.issue(desk.owner, None, saved.id, desk.reviewed(saved))
    )
    await asyncio.wait_for(arrived.wait(), 10)
    await service.reconcile(desk.owner, None, saved.id)
    assert desk.latest(saved)["state"] == state


async def test_the_temporary_refusal_sends_the_same_bytes_once_more(desk):
    provider = FakeFiscalService(TEMPORARY, ACCEPTED)
    _, row = await send(desk, provider)
    assert row["state"] == "accepted"
    assert numbers(provider) == [FIRST["E32"]] * 2
    assert json.dumps(provider.sent[0][1]) == json.dumps(provider.sent[1][1])


@pytest.mark.parametrize("last", [TEMPORARY, REFUSED])
async def test_a_second_refusal_stops_and_keeps_the_number_for_this_invoice(desk, last):
    provider = FakeFiscalService(TEMPORARY, last, ACCEPTED, ACCEPTED)
    saved, row = await send(desk, provider)
    assert len(provider.sent) == 2
    assert (row["state"], row["sequence_consumed"]) == ("not_sent", False)
    _, other = await send(desk, provider)
    assert other["number"] == after(FIRST["E32"])
    _, again = await send(desk, provider, saved)
    assert (again["state"], again["number"]) == ("accepted", FIRST["E32"])
    assert json.dumps(provider.sent[0][1]) == json.dumps(provider.sent[-1][1])


async def test_only_the_temporary_refusal_is_sent_again(desk):
    provider = FakeFiscalService(REFUSED)
    _, row = await send(desk, provider)
    assert len(provider.sent) == 1 and row["state"] == "not_sent"


async def test_an_uncertain_answer_to_the_second_try_stays_unknown(desk):
    for answer in (UNSURE, TAKEN):
        _, row = await send(desk, FakeFiscalService(TEMPORARY, answer))
        assert (row["state"], row["sequence_consumed"]) == ("unknown", None)


async def test_a_number_used_elsewhere_moves_this_invoice_to_the_next_one(desk):
    provider = FakeFiscalService(TAKEN, ACCEPTED)
    saved, row = await send(desk, provider)
    assert (row["state"], row["sequence_consumed"]) == ("not_sent", True)
    _, again = await send(desk, provider, saved)
    assert again["number"] == after(FIRST["E32"])


async def test_a_number_that_this_invoice_sent_before_never_moves_it_on(desk):
    """The refused send can have left a document, whatever its code said."""
    provider = FakeFiscalService(REFUSED, TAKEN)
    saved, refused = await send(desk, provider)
    _, row = await send(desk, provider, saved)
    assert (row["number"], row["state"]) == (refused["number"], "unknown")
    with pytest.raises(InvoiceError, match="invoice_already_prepared"):
        await send(desk, provider, saved)


@pytest.mark.parametrize("consumed", [False, True, None], ids=str)
async def test_a_rejected_number_is_never_used_again(desk, consumed):
    """What the service says about the number is kept, and does not free it."""
    provider = FakeFiscalService({**REJECTED, "sequence_consumed": consumed}, ACCEPTED)
    saved, row = await send(desk, provider)
    assert (row["state"], row["sequence_consumed"]) == ("rejected", consumed)
    corrected = desk.save(invoice_draft(notes="Corregida"), saved)
    _, again = await send(desk, provider, corrected)
    assert (again["state"], again["number"]) == ("accepted", after(FIRST["E32"]))


async def test_a_later_report_about_a_rejected_number_is_kept(desk):
    provider = FakeFiscalService(REJECTED)
    saved, row = await send(desk, provider)
    document = provider.documents[row["provider_document_id"]]
    provider.settle(sequence_consumed=True)
    assert await desk.service(provider).callback(notice(document))
    assert desk.latest(saved)["sequence_consumed"] is True


async def test_a_freed_number_leaves_with_its_range(desk):
    provider = FakeFiscalService(REFUSED, ACCEPTED)
    saved, _ = await send(desk, provider, desk.save(invoice_draft("E31")))
    with desk.pool.connection() as db:
        db.execute(
            "update argus_private.business_invoice_ranges set last_seq=first_seq"
            " where space_id=%s and kind='E31'",
            (desk.owner.space_id,),
        )
        db.execute(
            "update argus_private.business_invoice_ranges set expires_on=%s"
            " where space_id=%s and kind='E31'",
            (ledger.today() - timedelta(days=1), desk.owner.space_id),
        )
    with pytest.raises(ActionError, match="invoice_range_unavailable"):
        await send(desk, provider, saved)


async def test_twenty_invoices_sent_at_once_take_twenty_numbers_in_a_row(desk):
    saved = [desk.save() for _ in range(20)]
    bodies = [desk.reviewed(invoice) for invoice in saved]
    with ThreadPoolExecutor(max_workers=20) as workers:
        claims = list(
            workers.map(
                lambda pair: desk.issues.claim(desk.owner, None, pair[0].id, pair[1]),
                zip(saved, bodies, strict=True),
            )
        )
    assert sorted(claim["number"] for claim in claims) == [
        after(FIRST["E32"], step) for step in range(20)
    ]


async def test_the_number_lock_is_never_held_during_the_outside_call(desk):
    """While one send waits for its answer, another invoice gets its number."""
    provider = FakeFiscalService()
    second = desk.save()
    body = desk.reviewed(second)

    async def meanwhile():
        provider.before_answer = None
        await asyncio.wait_for(
            desk.service(provider).issue(desk.owner, None, second.id, body), timeout=5
        )

    provider.before_answer = meanwhile
    await send(desk, provider)
    assert numbers(provider) == [FIRST["E32"], after(FIRST["E32"])]


async def test_a_cancelled_request_leaves_an_unknown_send(desk):
    provider = FakeFiscalService(asyncio.CancelledError())
    saved = desk.save()
    body = desk.reviewed(saved)
    with pytest.raises(asyncio.CancelledError):
        await desk.service(provider).issue(desk.owner, None, saved.id, body)
    row = desk.latest(saved)
    assert (row["state"], row["diagnostic"]) == ("unknown", "send_interrupted")


async def test_a_callback_only_triggers_a_read(desk):
    provider = FakeFiscalService()
    saved, row = await send(desk, provider)
    provider.settle(**ACCEPTED)
    document = provider.documents[row["provider_document_id"]]
    service = desk.service(provider)
    for body in (notice(document), notice(document, companyIdentification=None)):
        assert await service.callback(body)
        assert desk.latest(saved)["state"] == "accepted"
    assert not await service.callback(b'{"message":"Test message"}')
    with pytest.raises(PermissionError):
        service.authenticate("wrong")
    with pytest.raises(PermissionError):
        desk.service(provider, secret="").authenticate("")
    service.authenticate("synthetic")
    assert len(provider.sent) == 1
    assert (
        desk.one(
            "select count(*) from public.business_invoice_issue_observations where issue_id=%s",
            (row["id"],),
        )
        == 2
    )


async def test_a_shared_number_never_attaches_a_document_to_an_unknown_send(
    desk, monkeypatch
):
    provider = FakeFiscalService(UNSURE)
    saved, row = await send(desk, provider)
    stranger = provider.document(desk.company, desk.issuer, "E32", row["number"])
    provider.settle(**ACCEPTED)
    assert await desk.service(provider).callback(notice(stranger))
    assert desk.latest(saved)["provider_document_id"] is None
    monkeypatch.setattr(issue_service, "ANSWER_TIME", timedelta(0))
    await desk.service(provider).reconcile(desk.owner, None, saved.id)
    row = desk.latest(saved)
    assert provider.finds == 1
    assert (row["state"], row["diagnostic"]) == ("unknown", "awaiting_confirmation")
    assert row["provider_document_id"] is None


async def test_an_unknown_send_is_settled_by_its_own_signed_original(desk, monkeypatch):
    monkeypatch.setattr(issue_service, "ANSWER_TIME", timedelta(0))
    provider = FakeFiscalService(UNSURE)
    saved, row = await send(desk, provider)
    payload = provider.sent[0][1]
    mine, stranger = (
        provider.document(desk.company, desk.issuer, "E32", row["number"])
        for _ in range(2)
    )
    other = {**payload, "sender": {**payload["sender"], "internalInvoiceNumber": "other"}}
    provider.sign(stranger.document_id, other)
    service = desk.service(provider)
    assert await service.callback(notice(stranger))
    await service.reconcile(desk.owner, None, saved.id)
    assert desk.latest(saved)["provider_document_id"] is None
    provider.documents.pop(stranger.document_id)
    provider.sign(mine.document_id, payload)
    await service.reconcile(desk.owner, None, saved.id)
    row = desk.latest(saved)
    assert (row["state"], row["ever_unknown"]) == ("accepted", True)
    assert row["provider_document_id"] == mine.document_id
    assert row["artifacts_ready"]


@pytest.mark.parametrize("code", ["not_found", "provider_refused"])
async def test_a_callback_without_an_issuer_reaches_the_send_it_is_about(desk, code):
    provider = FakeFiscalService(UNSURE)
    provider.stranger = FiscalProviderError(code, no_document=True)
    saved, row = await send(desk, provider)
    desk.same_number_elsewhere(row, 24)
    mine = provider.document(desk.company, desk.issuer, "E32", row["number"])
    provider.sign(mine.document_id, provider.sent[0][1])
    body = notice(mine, companyIdentification=None)
    assert await desk.service(provider).callback(body)
    row = desk.latest(saved)
    assert (row["state"], row["provider_document_id"]) == ("accepted", mine.document_id)


async def test_a_callback_that_could_not_be_read_is_asked_for_again(desk):
    provider = FakeFiscalService(UNSURE)
    _, row = await send(desk, provider)
    provider.stranger = UNSURE
    elsewhere = provider.document("another", desk.issuer, "E32", row["number"])
    with pytest.raises(FiscalProviderError, match="transport_uncertain"):
        await desk.service(provider).callback(notice(elsewhere))


async def test_the_originals_are_saved_once_and_need_download_permission(desk):
    provider = FakeFiscalService()
    saved, row = await send(desk, provider)
    provider.sign(row["provider_document_id"], provider.sent[0][1])
    service = desk.service(provider)
    await service.reconcile(desk.owner, None, saved.id)
    row = desk.latest(saved)
    assert row["artifacts_ready"]
    verification = row["representation"]["verification"]
    assert verification["qr_data_url"].startswith("data:image/png;base64,")
    kept = provider.originals[row["provider_document_id"]]
    assert desk.issues.originals(desk.owner, None, saved.id) == (kept["pdf"], kept["xml"])
    reads = len(provider.reads)
    await service.reconcile(desk.owner, None, saved.id)
    assert await service.callback(notice(provider.documents[row["provider_document_id"]]))
    assert len(provider.reads) == reads
    with pytest.raises(ActionError, match="business_permission_denied"):
        desk.issues.originals(desk.role("viewer"), None, saved.id)
    assert desk.issues.originals(desk.role("editor"), None, saved.id, to_send=True)


async def test_a_send_from_before_the_units_still_gets_its_answer(desk):
    """The database lets an acceptance add its proof to the printed copy, and
    change nothing else in it."""
    provider = FakeFiscalService()
    saved, row = await send(desk, provider)
    with psycopg.connect(shared.DSN) as db:
        db.execute("set local session_replication_role=replica")
        db.execute(
            "update public.business_invoice_issues"
            " set representation=representation#-'{lines,0,unit}' where id=%s",
            (row["id"],),
        )
    kept = desk.latest(saved)["representation"]
    provider.sign(row["provider_document_id"], provider.sent[0][1])
    await desk.service(provider).reconcile(desk.owner, None, saved.id)
    row = desk.latest(saved)
    assert (row["state"], row["artifacts_ready"]) == ("accepted", True)
    proof = row["representation"]["verification"]
    assert proof and row["representation"] == kept | {"verification": proof}
    printed = desk.store.invoice(desk.owner, None, saved.id).issuance.representation
    assert [line.unit for line in printed.lines] == [None]


async def test_an_original_that_states_something_else_is_not_saved(desk):
    provider = FakeFiscalService()
    saved, row = await send(desk, provider)
    payload = provider.sent[0][1]
    provider.sign(
        row["provider_document_id"],
        {**payload, "totals": {**payload["totals"], "totalAmount": 99}},
    )
    await desk.service(provider).reconcile(desk.owner, None, saved.id)
    row = desk.latest(saved)
    assert (row["state"], row["artifacts_ready"]) == ("accepted", False)
    with pytest.raises(ActionError, match="business_record_not_found"):
        desk.issues.originals(desk.owner, None, saved.id)


async def test_an_early_callback_does_not_disturb_a_send_in_progress(desk):
    provider = FakeFiscalService(REJECTED)

    async def early():
        number, _ = provider.sent[0]
        document = provider.document(desk.company, desk.issuer, "E32", number, **REJECTED)
        assert await desk.service(provider).callback(notice(document))

    provider.before_answer = early
    _, row = await send(desk, provider)
    assert (row["state"], row["ever_unknown"]) == ("rejected", False)


async def test_a_failed_read_changes_nothing(desk, monkeypatch):
    provider = FakeFiscalService()
    saved, before = await send(desk, provider)

    async def down(*_):
        raise UNSURE

    monkeypatch.setattr(provider, "get", down)
    await desk.service(provider).reconcile(desk.owner, None, saved.id)
    assert desk.latest(saved) == before
    document = provider.documents[before["provider_document_id"]]
    with pytest.raises(FiscalProviderError):
        await desk.service(provider).callback(notice(document))


@pytest.mark.parametrize("role", ["owner", "admin", "editor", "viewer"])
async def test_who_may_send(desk, role):
    saved = desk.save()
    body = desk.reviewed(saved)
    person = desk.role(role)
    provider = FakeFiscalService(ACCEPTED)
    service = desk.service(provider)
    if role == "viewer":
        with pytest.raises(ActionError, match="business_permission_denied"):
            desk.issues.review(person, None, saved.id, saved.version)
        for action in (
            service.issue(person, None, saved.id, body),
            service.reconcile(person, None, saved.id),
        ):
            with pytest.raises(ActionError, match="business_permission_denied"):
                await action
        assert provider.sent == []
    else:
        await service.issue(person, None, saved.id, body)
        row = desk.latest(saved)
        assert row["state"] == "accepted"
        assert row["actor"]["actor_id"] == str(person.actor_id)


SETUP = "update public.business_invoice_setup set {} where space_id=%s"
SPACE = "update public.spaces set {} where id=%s"
DETAILS = "business_provided_details=business_provided_details"
#: What a send needs, how it goes away, and how the review and the send say it.
MISSING = {
    "certificate on its last day": (
        SETUP.format(f"certificate_expires_on='{ledger.today()}'"),
        "invoice_certificate_required",
        {},
    ),
    "certificate being replaced": (
        SETUP.format("certificate_claim=gen_random_uuid()"),
        "invoice_certificate_required",
        {},
    ),
    "no certificate": (
        SETUP.format("company_id=null,certificate_rnc=null,certificate_expires_on=null"),
        "invoice_certificate_required",
        {},
    ),
    "certificate of another tax ID": (
        SETUP.format("certificate_rnc='131111222'"),
        "invoice_certificate_required",
        {},
    ),
    "no numbers of the type": (
        "delete from argus_private.business_invoice_ranges where space_id=%s and kind='E32'",
        "invoice_range_unavailable",
        {},
    ),
    "expired numbers": (
        "update argus_private.business_invoice_ranges set expires_on=current_date-2"
        " where space_id=%s",
        "invoice_range_unavailable",
        {},
    ),
    "no email": (
        SPACE.format(DETAILS + "-'email'"),
        "invoice_issuer_incomplete",
        {"email": "required"},
    ),
    "wrong email": (
        SPACE.format(DETAILS + """||'{"email":"negocio"}'"""),
        "invoice_issuer_incomplete",
        {"email": "email"},
    ),
    "legal name too long": (
        SPACE.format("business_legal_name=repeat('N',151)"),
        "invoice_issuer_incomplete",
        {"legal_name": "provider_max_150"},
    ),
    "no legal name": (
        SPACE.format("business_legal_name=null,business_legal_name_confirmed_at=null"),
        "invoice_issuer_incomplete",
        {"legal_name": "required"},
    ),
    "nothing about the Business": (
        SPACE.format(
            "business_legal_name=null,business_legal_name_confirmed_at=null,"
            "business_rnc=null,business_tax_id_type=null,business_provided_details='{}'"
        ),
        "invoice_issuer_incomplete",
        dict.fromkeys(("legal_name", "rnc", "address", "email"), "required"),
    ),
}


@pytest.mark.parametrize("missing", MISSING)
async def test_the_review_and_the_send_name_the_same_missing_thing(desk, missing):
    """The person learns it before the tap, and no number is taken."""
    change, code, fields = MISSING[missing]
    saved = desk.save()
    body = desk.reviewed(saved)
    with desk.pool.connection() as db:
        db.execute(change, (desk.owner.space_id,))
    provider = FakeFiscalService()
    for attempt in (
        lambda: asyncio.to_thread(desk.reviewed, saved),
        lambda: desk.service(provider).issue(desk.owner, None, saved.id, body),
    ):
        with pytest.raises(ActionError) as refusal:
            await attempt()
        assert refusal.value.code == code
        assert getattr(refusal.value, "field_errors", {}) == fields
    assert provider.sent == [] and desk.latest(saved) is None


async def test_an_archived_customer_is_named_before_the_business_facts(desk):
    person = CustomerWrite(data=invoice_draft().customer_input)
    customer = desk.store.save_customer(desk.owner, None, None, person, "new")
    saved = desk.save(invoice_draft(customer_id=customer.id))
    body = desk.reviewed(saved)
    archived = person.model_copy(update={"expected_version": 1, "archived": True})
    desk.store.save_customer(desk.owner, None, customer.id, archived, "archive")
    change, code, _ = MISSING["nothing about the Business"]
    with desk.pool.connection() as db:
        db.execute(change, (desk.owner.space_id,))
    with pytest.raises(ActionError, match=code):
        desk.reviewed(desk.save())
    provider = FakeFiscalService()
    for attempt in (
        lambda: asyncio.to_thread(desk.reviewed, saved),
        lambda: desk.service(provider).issue(desk.owner, None, saved.id, body),
    ):
        with pytest.raises(InvoiceError, match="invoice_not_ready") as refusal:
            await attempt()
        assert refusal.value.field_errors == {"customer_id": "archived"}
    assert provider.sent == []


async def test_a_review_counts_the_number_that_this_invoice_can_use_again(desk):
    """The last number of the range is held by an invoice that was never sent."""
    with desk.pool.connection() as db:
        db.execute(
            "update argus_private.business_invoice_ranges set last_seq=first_seq"
            " where space_id=%s and kind='E32'",
            (desk.owner.space_id,),
        )
    provider = FakeFiscalService(REFUSED, ACCEPTED)
    other = desk.save()
    saved, _ = await send(desk, provider)
    with pytest.raises(ActionError, match="invoice_range_unavailable"):
        desk.reviewed(other)
    _, row = await send(desk, provider, saved)
    assert (row["state"], row["number"]) == ("accepted", FIRST["E32"])


async def test_a_large_consumer_invoice_needs_a_buyer_tax_id_before_anything(desk):
    """A name alone is refused at RD$250,000: no number and no contact."""
    line = (
        invoice_draft()
        .items[0]
        .model_copy(
            update={
                "quantity": "1",
                "price": "250000",
                "discount": "0",
                "tax": "0",
                "tax_treatment": "exempt",
            }
        )
    )
    named = invoice_draft().customer_input.model_copy(update={"tax_id": ""})
    saved = desk.save(invoice_draft(customer_input=named, items=(line,)))
    provider = FakeFiscalService()
    body = InvoiceIssue(expected_version=saved.version, digest="0" * 64)
    for attempt in (
        lambda: asyncio.to_thread(desk.reviewed, saved),
        lambda: desk.service(provider).issue(desk.owner, None, saved.id, body),
    ):
        with pytest.raises(InvoiceError, match="invoice_not_ready") as refusal:
            await attempt()
        assert refusal.value.field_errors == {
            "customer_input.tax_id": "required_from_250000"
        }
    assert provider.sent == [] and desk.latest(saved) is None
    _, other = await send(desk, provider)
    assert other["number"] == FIRST["E32"]


def events(desk) -> list[str]:
    """What the activity of the Business says about its invoices."""
    with desk.pool.connection() as db:
        return [
            row[0]
            for row in db.execute(
                "select command->>'action' from public.business_action_receipts"
                " where space_id=%s and command->>'action' like 'invoice%%' order by created_at",
                (desk.owner.space_id,),
            )
        ]


async def test_the_feed_says_sent_and_accepted_once_and_nothing_for_a_refusal(desk):
    provider = FakeFiscalService(REFUSED, {})
    saved, _ = await send(desk, provider)
    assert events(desk) == []
    await send(desk, provider, saved)
    provider.settle(**ACCEPTED)
    for _ in range(2):
        await desk.service(provider).reconcile(desk.owner, None, saved.id)
    assert events(desk) == ["invoice_sent", "invoice_accepted"]


async def test_one_answer_that_accepts_the_invoice_is_one_line_in_the_feed(desk):
    provider = FakeFiscalService(ACCEPTED)
    saved, _ = await send(desk, provider)
    await desk.service(provider).reconcile(desk.owner, None, saved.id)
    assert events(desk) == ["invoice_accepted"]


async def test_a_sent_invoice_cannot_change_but_a_refused_one_can(desk):
    provider = FakeFiscalService(REFUSED, ACCEPTED)
    saved, _ = await send(desk, provider)
    edited = desk.save(invoice_draft(notes="Corregida"), saved)
    _, row = await send(desk, provider, edited)
    assert numbers(provider) == [FIRST["E32"]] * 2
    notes = [payload["config"]["pdf"]["note"] for _, payload in provider.sent]
    assert notes == ["", "Corregida"]
    for statement in (
        "update public.business_invoices set version=version+1 where id=%s",
        "update public.business_invoice_issues set number='E320000009999' where invoice_id=%s and state='accepted'",
        "update public.business_invoice_issues set payload='{}' where invoice_id=%s and state='accepted'",
        "update public.business_invoice_issues set state='rejected' where invoice_id=%s and state='accepted'",
        "update public.business_invoice_issues set provider_document_id='other' where invoice_id=%s and state='accepted'",
        "update public.business_invoice_issues set sequence_consumed=false where invoice_id=%s and state='accepted'",
    ):
        with (
            pytest.raises(psycopg.errors.CheckViolation, match="invoice_issue_immutable"),
            desk.pool.connection() as db,
            db.transaction(),
        ):
            db.execute(statement, (saved.id,))
    assert desk.latest(saved) == row


async def test_a_corrected_invoice_still_says_what_went_out(desk):
    first = invoice_draft(notes="Enviada", terms="Contado", instructions="Pagar en caja")
    saved, _ = await send(desk, FakeFiscalService(REJECTED), desk.save(first))
    buyer = first.customer_input.model_copy(update={"email": "otro@example.test"})
    desk.save(invoice_draft(notes="Corregida", customer_input=buyer), saved)
    shown = desk.store.invoice(desk.owner, None, saved.id)
    assert (shown.data.notes, shown.data.terms) == ("Corregida", "")
    assert shown.data.customer_input.email == "otro@example.test"
    assert shown.issuance.texts.model_dump() == {
        "customer_email": "cliente@example.test",
        "notes": "Enviada",
        "terms": "Contado",
        "instructions": "Pagar en caja",
    }


def computed(invoice) -> tuple:
    return (
        invoice.line_amounts,
        invoice.taxable,
        invoice.exempt,
        invoice.tax_buckets,
    )


@pytest.mark.parametrize(
    ("answer", "can_change"),
    [
        (REFUSED, True),
        (REJECTED, True),
        (REJECTED_SO_FAR, False),
        (UNSURE, False),
        (ACCEPTED, False),
    ],
    ids=["refused", "rejected", "rejected so far", "unsure", "accepted"],
)
async def test_the_lines_of_a_sent_invoice_are_only_in_its_printed_copy(
    desk, answer, can_change
):
    saved, _ = await send(desk, FakeFiscalService(answer))
    shown = desk.store.invoice(desk.owner, None, saved.id)
    if can_change:
        assert computed(shown) == computed(saved)
    else:
        assert computed(shown) == ((), None, None, ())
    printed = [line.net for line in shown.issuance.representation.lines]
    assert printed == [line.net for line in saved.line_amounts]


@pytest.mark.parametrize("role", ["anon", "authenticated"])
@pytest.mark.parametrize(
    "table",
    [
        "business_invoice_setup",
        "business_invoice_issues",
        "business_invoice_issue_observations",
        "business_invoice_archive",
    ],
)
async def test_no_client_role_reads_or_writes_these_tables(desk, table, role):
    await send(desk, FakeFiscalService(ACCEPTED))
    assert desk.one(
        "select relrowsecurity from pg_class where oid=%s::regclass", ("public." + table,)
    )
    with (
        pytest.raises(psycopg.errors.InsufficientPrivilege),
        desk.pool.connection() as db,
        db.transaction(),
    ):
        db.execute(f"set local role {role}")
        db.execute(f"select * from public.{table}")
    with desk.pool.connection() as db, db.transaction(force_rollback=True):
        db.execute(f"grant select on public.{table} to {role}")
        db.execute(f"set local role {role}")
        assert db.execute(f"select * from public.{table}").fetchall() == []
