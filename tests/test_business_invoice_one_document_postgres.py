"""Whatever happens and in whatever order, a sale never gets a second document."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from itertools import permutations

import pytest
from argus.domain.business.invoicing import issue_service, issue_store
from argus.domain.business.invoicing.issuance_policy import CLOSED
from argus.domain.business.invoicing.provider_client import ProviderDocument

from tests import invoice_issuance_support as support
from tests import test_financial_accounts_postgres as shared
from tests.invoice_issuance_support import FakeFiscalService
from tests.test_business_invoice_issuance_postgres import (
    ACCEPTED,
    REFUSED,
    REJECTED,
    TAKEN,
    UNSURE,
    notice,
)

desk = support.desk
users = shared.users
pytestmark = [
    pytest.mark.skipif(not shared.DSN, reason="Disposable database required"),
    pytest.mark.asyncio,
]


class Service(FakeFiscalService):
    """Keeps every document that it makes, and refuses a number that it already has.
    The answer to the first request waits until the test lets it go."""

    def __init__(self, made: dict | None, error: Exception | None) -> None:
        super().__init__()
        self.first = made, error
        self.handled, self.answer = asyncio.Event(), asyncio.Event()

    async def create(self, company, issuer, kind, number, payload):
        if any(document.number == number for document in self.documents.values()):
            raise TAKEN
        again = self.handled.is_set()
        made, error = (ACCEPTED, None) if again else self.first
        self.sent.append((number, payload))
        document = None
        if made is not None:
            ident = self.document(company, issuer, kind, number, **made).document_id
            if made is ACCEPTED:
                self.sign(ident, payload)
            document = self.documents[ident]
        if not again:
            self.handled.set()
            await self.answer.wait()
        if error is not None:
            raise error
        return document

    def decided(self) -> ProviderDocument:
        """The first document once the authority has decided. It accepts an open one."""
        ident = next(iter(self.documents))
        if self.documents[ident].legal == "unreported":
            self.sign(ident, self.sent[0][1])
        return self.documents[ident]

    def that_count(self) -> int:
        """The documents that the authority has accepted or can still accept."""
        return sum(document.legal != "REJECTED" for document in self.documents.values())


#: What the service makes of the first request, what it answers, and the end of the
#: send: when that answer arrives, and when a restart loses it.
CASES = {
    "accepted": (ACCEPTED, None, "accepted", "accepted"),
    "rejected": (REJECTED, None, "unknown", "unknown"),
    "still open": ({}, None, "accepted", "accepted"),
    "refused": (None, REFUSED, "accepted", "unknown"),
    "unsure, with a document": (ACCEPTED, UNSURE, "accepted", "accepted"),
    "unsure, with none": (None, UNSURE, "unknown", "unknown"),
}


async def play(desk, provider: Service, order: tuple[str, ...]) -> str:
    """One send, then these events. At the end a person looks and tries once more."""
    service, saved = desk.service(provider), desk.save()
    body = desk.reviewed(saved)

    async def tap():
        await service.issue(desk.owner, None, saved.id, body)

    first = asyncio.create_task(tap())
    await asyncio.wait_for(provider.handled.wait(), 10)
    for event in (*order, "read", "tap"):
        match event:
            case "answer":
                provider.answer.set()
                await first
            case "restart":
                first.cancel()
                await asyncio.wait([first])
            case "read":
                await service.reconcile(desk.owner, None, saved.id)
            case "callback":
                assert await service.callback(notice(provider.decided()))
            case "tap":
                await tap()
        state = desk.latest(saved)["state"]
        assert provider.that_count() <= 1, (order, event)
        assert state not in CLOSED or provider.that_count() == 0, (order, event)
    return state


@pytest.mark.parametrize("last", ["answer", "restart"])
@pytest.mark.parametrize("case", CASES)
async def test_no_order_of_events_makes_a_second_document(desk, monkeypatch, case, last):
    """Every answer comes late, so each read may look for the document. A process that
    dies at once is an answer that never comes: the checks before it cover that."""
    for module in (issue_service, issue_store):
        monkeypatch.setattr(module, "ANSWER_TIME", timedelta(0))
    made, error, answered, interrupted = CASES[case]
    events = (last, "read", "tap", *(["callback"] if made is not None else []))
    for order in permutations(events):
        end = await play(desk, Service(made, error), order)
        assert end == (answered if last == "answer" else interrupted), order
