"""The small limits of an invoice that have one owner: the server's contract for a
draft, the shared list of the types of income, and the route of a service message."""

from __future__ import annotations

import json
from pathlib import Path

import cuadrao_shared
import pytest
from argus.api.routers import business_invoice_issuance as routes
from argus.domain.business.contracts.invoicing import InvoiceDraft
from fastapi import HTTPException, Request
from pydantic import ValidationError

SHARED = Path(cuadrao_shared.__file__).parent
INCOME_TYPES = json.loads((SHARED / "invoice_income_types.json").read_text("utf-8"))
PIECE = 8 * 1024


def of_a_line(field: str):
    return lambda size: {"items": [{"id": "1", field: "1" * size}]}


LENGTHS = {
    "the id of a line": (80, lambda size: {"items": [{"id": "1" * size}]}),
    **{
        field: (32, of_a_line(field))
        for field in ("quantity", "price", "tax", "discount")
    },
    "issued_on": (10, lambda size: {"issued_on": "1" * size}),
    "due_on": (10, lambda size: {"due_on": "1" * size}),
    "the copies of the email": (
        5,
        lambda size: {"delivery": {"cc": ["copia@example.test"] * size}},
    ),
}


@pytest.mark.parametrize(("limit", "holding"), LENGTHS.values(), ids=LENGTHS)
def test_the_server_refuses_a_draft_over_one_of_its_small_limits(limit, holding):
    InvoiceDraft.model_validate(holding(limit))
    with pytest.raises(ValidationError, match="too_long"):
        InvoiceDraft.model_validate(holding(limit + 1))


def test_a_draft_takes_the_types_of_income_of_the_file_that_the_app_reads():
    exports = json.loads((SHARED.parent / "package.json").read_text("utf-8"))["exports"]
    assert exports["./invoice-income-types.json"] == (
        "./cuadrao_shared/invoice_income_types.json"
    )
    codes = INCOME_TYPES["codes"]
    assert [InvoiceDraft(income_type=code).income_type for code in codes] == codes
    for other in (min(codes) - 1, max(codes) + 1):
        with pytest.raises(ValidationError, match="literal_error"):
            InvoiceDraft(income_type=other)


class Listening:
    """A fiscal service that admits every caller and keeps what it was handed."""

    def __init__(self) -> None:
        self.handed: list[bytes] = []

    def authenticate(self, supplied: str) -> None:
        pass

    async def callback(self, raw: bytes) -> bool:
        self.handed.append(raw)
        return True


def arriving(size: int) -> tuple[Request, list[bytes]]:
    """A message of ``size`` bytes that arrives in pieces, and the pieces not yet taken."""

    left = [b"1" * min(PIECE, size - at) for at in range(0, size, PIECE)]

    async def receive() -> dict[str, object]:
        piece = left.pop(0)
        return {"type": "http.request", "body": piece, "more_body": bool(left)}

    scope = {"type": "http", "method": "POST", "path": "/", "headers": []}
    return Request(scope, receive), left


@pytest.mark.asyncio
@pytest.mark.parametrize("over", [1, 10 * PIECE], ids=["just-over", "far-over"])
async def test_a_service_message_over_its_limit_never_reaches_the_service(over):
    service, size = Listening(), routes.CALLBACK_LIMIT + over
    request, left = arriving(size)

    with pytest.raises(HTTPException) as refused:
        await routes.emission_callback(request, service, "secret")

    assert (refused.value.status_code, refused.value.detail) == (
        413,
        "invoice_callback_size",
    )
    assert service.handed == []
    taken = size - sum(len(piece) for piece in left)
    assert routes.CALLBACK_LIMIT < taken <= routes.CALLBACK_LIMIT + PIECE


@pytest.mark.asyncio
async def test_a_service_message_at_its_limit_reaches_the_service_whole():
    service = Listening()
    request, _ = arriving(routes.CALLBACK_LIMIT)

    answer = await routes.emission_callback(request, service, "secret")

    assert answer.status_code == 202
    assert [len(raw) for raw in service.handed] == [routes.CALLBACK_LIMIT]
