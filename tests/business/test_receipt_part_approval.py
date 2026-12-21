"""Two joined files have one read. Until it is the record's reading, the
server accepts the record by no path: not alone, not in a Listos list, not
over a gap the accept names."""

from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from argus.domain.business.actions import approval, listos
from argus.domain.business.authority import ActionError
from argus.domain.business.bandeja_group import RULE
from argus.domain.business.contracts.dossier import BandejaStanding, ReceiptPart
from argus.domain.business.contracts.facts import BusinessFacts, Known


def _part(read_state: str) -> ReceiptPart:
    return ReceiptPart(
        receipt_id=uuid4(),
        filename="parte.png",
        media_type="image/png",
        size_bytes=1,
        received_at=datetime.now(timezone.utc),
        channel="web",
        sent_by=None,
        display_fields=(),
        read_state=read_state,
    )


@pytest.fixture
def listed(monkeypatch: pytest.MonkeyPatch):
    """A joined record the Listos rule admits, with the read of its second
    file in the state the test names."""

    def view(second: str) -> None:
        record = SimpleNamespace(
            approval_available=second == "read",
            review_state="open",
            confirmable=(),
            parts=(_part("read"), _part(second)),
            facts=BusinessFacts(
                kind=Known(value="expense", origin="extracted", source_ids=(uuid4(),))
            ),
            bandeja_group=BandejaStanding(group="listo", reason=None, label="ready"),
            listo_gaps=(),
        )
        event = SimpleNamespace(resolution={"business": {"document_type": "recibo"}})
        monkeypatch.setattr(approval.dossier, "dossier", lambda tx, draft_id: record)
        monkeypatch.setattr(approval.mutations, "event_at", lambda tx, draft: event)
        monkeypatch.setattr(approval, "validate_facts", lambda tx, facts: None)
        monkeypatch.setattr(
            approval, "require_distinct_fiscal_document", lambda tx, event, facts: None
        )

    return view


@pytest.mark.parametrize(
    ("second", "gap"),
    [
        ("reading", "reading"),
        ("held_day", "reading"),
        ("held_month", "reading"),
        ("cant_read", "blocked"),
        ("not_read", "blocked"),
    ],
)
def test_no_accept_takes_a_joined_record_before_its_one_read_lands(listed, second, gap):
    listed(second)

    with pytest.raises(ActionError) as refused:
        approval._reviewed_facts(
            None, uuid4(), 1, "expense", accept_gaps=tuple(row.reason for row in RULE)
        )

    result = refused.value.result
    assert (result.code, result.gaps, result.confirmable) == ("not_listo", (gap,), ())


def test_a_joined_record_whose_read_landed_is_accepted(listed):
    listed("read")

    _, facts = approval._reviewed_facts(None, uuid4(), 1, "expense")

    assert facts.kind.value == "expense"


@pytest.mark.parametrize(("landed", "read"), [(False, "unclear"), (True, "finished")])
def test_the_list_holds_a_joined_record_out_of_listos_until_its_read_lands(landed, read):
    own = {"receipt_part": None, "shared": False, "status": "review_ready", "error_code": None}
    second = {**own, "receipt_part": True, "landed": landed}

    assert listos._read_state([own, second]) == read
