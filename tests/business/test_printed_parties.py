"""The issuer and the buyer a read printed stay on its draft: which read's pair
is kept, where, and who reads it. Real mutations over one draft in memory;
``test_business_document_reasons_postgres`` proves the same over HTTP."""

from __future__ import annotations

from contextlib import nullcontext
from dataclasses import replace
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from argus.domain.business.actions import mutations, part_upload, sources, type_recheck
from argus.domain.business.contracts.actions import ExistingDraft
from argus.domain.business.contracts.facts import BusinessResolution
from argus.domain.business.document_type import Party, saved_parties, side_problem
from argus.domain.ingestion.contract import ImportCandidate, SourceRef
from argus.domain.ingestion.documents.dgii_qr import parse_dgii_url
from argus.domain.ingestion.documents.models import ExtractionBatch, ReceiptDetails

from tests.business import open_drafts
from tests.business.test_venta import _actor, _draft
from tests.dgii_qr_support import URL
from tests.tax_id_support import business_rnc

OWN, SUPPLIER, CLIENT, SELLER = (business_rnc() for _ in range(4))


#: The one stored file every read here is of.
FILE = _draft()


def _read(issuer: Party, buyer: Party, *, qr=None) -> ExtractionBatch:  # noqa: ANN001
    purchase = ImportCandidate(
        source=SourceRef(
            source="statement",
            connection_id=FILE.connection_id,
            external_id=uuid4().hex,
            observed_at=datetime.now(timezone.utc),
        ),
        evidence="transaction",
        direction="outflow",
        amount="118.00",
        currency="DOP",
        kind_hint="expense",
        merchant=issuer.name,
    )
    return ExtractionBatch(
        complete=True,
        readable=True,
        candidates=(purchase,),
        receipt=ReceiptDetails(
            total="118.00",
            currency="DOP",
            merchant=issuer.name,
            rnc=issuer.tax_id,
            buyer_name=buyer.name,
            buyer_rnc=buyer.tax_id,
            ncf="B0100000001",
        ),
        dgii_qr=qr,
    )


BOUGHT = (Party("Proveedor Ejemplo", SUPPLIER), Party("Negocio Ejemplo", CLIENT))
AGAIN = (BOUGHT[0], Party())
NOTHING = (Party(), Party())


class Draft:
    """One draft, its reads and its edits."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, own: str | None = OWN) -> None:
        self.event = None
        self.newest: ExtractionBatch | None = None
        self.source = uuid4()
        self.own = own
        self.actor = _actor()
        store = SimpleNamespace(put_event=self._put, event=lambda draft_id: self.event)
        self.tx = SimpleNamespace(
            context=SimpleNamespace(
                owner_id=str(uuid4()), actor=SimpleNamespace(space_id=uuid4())
            ),
            authorization=SimpleNamespace(provenance=self.actor),
            connection=SimpleNamespace(transaction=nullcontext),
            imports=store,
            rows=self._rows,
        )
        for owner, name, answer in (
            (sources, "record_source", self.source),
            (sources, "attach", None),
            (sources, "require_sources", None),
            (mutations, "validate_facts", None),
        ):
            monkeypatch.setattr(owner, name, Mock(return_value=answer))
        monkeypatch.setattr(mutations.dossier, "newest_read", self._newest)

    def _put(self, event) -> None:  # noqa: ANN001
        self.event = event

    def _rows(self, sql: str, *args) -> list[dict]:  # noqa: ANN002
        if "select business_rnc from public.spaces" in sql:
            return [{"business_rnc": self.own}]
        if "select source_id from public.business_draft_sources" in sql:
            return [{"source_id": self.source}]
        if "from public.financial_import_events" in sql:
            return open_drafts.sent([self.event])
        return []

    def _newest(self, *args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        return self.newest and (self.source, self.newest.model_dump(mode="json"))

    @property
    def _at(self) -> ExistingDraft | None:
        return self.event and ExistingDraft(
            draft_id=self.event.id, version=self.event.version
        )

    def read(self, parties: tuple[Party, Party], **said) -> None:  # noqa: ANN003
        self.newest = _read(*parties, **said)
        mutations.prepare_attachment(
            self.tx, self._at, self.newest, FILE, self.actor
        )

    def read_together(self, parties, monkeypatch) -> None:  # noqa: ANN001
        monkeypatch.setattr(part_upload, "current_target", lambda *args: self._at)
        self.newest = _read(*parties)
        part_upload.land(
            self.tx,
            SimpleNamespace(connection_id=uuid4(), actor=self.actor),
            self.newest,
            FILE,
        )

    def retype(self, document_type: str) -> None:
        member = self.actor.model_copy(update={"actor_kind": "member"})
        mutations.revise(
            self.tx, self._at, None, (self.source,), member, document_type=document_type
        )

    def forget(self) -> None:
        """The draft as code before the pair was kept left it."""

        kept = {k: v for k, v in self.event.resolution.items() if k != "printed_parties"}
        self.event = replace(self.event, resolution=kept)

    def correct_rnc(self, value: str) -> None:
        business = self.event.resolution["business"]
        business["facts"]["fiscal"]["rnc"] = {
            **business["facts"]["fiscal"]["rnc"],
            "state": "known",
            "value": value,
            "origin": "member_set",
        }

    @property
    def parties(self) -> tuple[Party, Party] | None:
        return saved_parties(self.event.resolution)

    @property
    def reason(self) -> str | None:
        saved = BusinessResolution.model_validate(self.event.resolution["business"])
        found = side_problem(
            saved.document_type,
            number=mutations.saved_number(saved.facts),
            printed=self.parties,
            qr=saved.dgii_qr,
            business_tax_id=self.own,
        )
        return found and found.reason


@pytest.fixture
def draft(monkeypatch: pytest.MonkeyPatch) -> Draft:
    return Draft(monkeypatch)


def test_a_read_keeps_what_it_printed_beside_the_business_contract(draft):
    """The pair holds the print; the QR's numbers stay in ``dgii_qr`` alone."""

    qr = parse_dgii_url(URL).model_copy(
        update={"rnc_emisor": SELLER, "rnc_comprador": OWN}
    )
    draft.read(BOUGHT, qr=qr)

    assert draft.event.resolution["printed_parties"] == {
        "issuer": {"name": "Proveedor Ejemplo", "tax_id": SUPPLIER},
        "buyer": {"name": "Negocio Ejemplo", "tax_id": CLIENT},
    }
    assert set(draft.event.resolution) == {"business", "printed_parties"}
    assert "printed_parties" not in draft.event.resolution["business"]
    assert draft.event.resolution["business"]["dgii_qr"]["rnc_emisor"] == SELLER


def test_a_second_read_replaces_the_pair_whole_and_an_empty_one_keeps_it(draft):
    draft.read(BOUGHT)
    draft.read(AGAIN)
    assert draft.parties == AGAIN

    draft.read(NOTHING)
    assert draft.parties == AGAIN


def test_the_reading_of_two_files_keeps_no_party_of_an_earlier_read(draft, monkeypatch):
    draft.read(BOUGHT)
    draft.read_together(AGAIN, monkeypatch)
    assert draft.parties == AGAIN

    draft.read_together(NOTHING, monkeypatch)
    assert draft.parties == NOTHING


def test_a_type_change_settles_the_reason_and_keeps_the_pair(draft):
    draft.read((Party("Negocio Ejemplo", OWN), Party("Cliente Ejemplo", CLIENT)))
    assert (draft.event.resolution["business"]["document_type"], draft.reason) == (
        "venta",
        None,
    )
    kept = draft.parties

    draft.retype("recibo")
    assert (draft.reason, draft.parties) == ("looks_like_sale", kept)

    draft.retype("venta")
    assert (draft.reason, draft.parties) == (None, kept)


def test_an_older_draft_has_no_reason_until_a_type_change_finds_its_pair(draft):
    draft.read(BOUGHT)
    draft.forget()
    assert (draft.parties, draft.reason) == (None, None)

    draft.retype("venta")
    assert (draft.parties, draft.reason) == (BOUGHT, "issued_by_other")


def test_a_draft_no_read_reaches_keeps_no_pair(draft):
    draft.read(BOUGHT)
    draft.forget()
    draft.newest = None

    draft.retype("venta")
    assert "printed_parties" not in draft.event.resolution


@pytest.mark.parametrize("kept", [True, False], ids=["saved", "from_its_stored_read"])
@pytest.mark.parametrize(
    "printed,typed,document_type",
    [
        # The person wrote the client over the Business's own number.
        (OWN, CLIENT, "venta"),
        # The person wrote the Business's number over the supplier's.
        (SUPPLIER, OWN, "recibo"),
    ],
    ids=["prints_the_business", "prints_a_supplier"],
)
def test_the_first_business_number_reads_the_printed_issuer_not_an_edited_rnc(
    monkeypatch, printed, typed, document_type, kept
):
    draft = Draft(monkeypatch, own=None)
    draft.read((Party("Emisor Ejemplo", printed), Party("Cliente Ejemplo", CLIENT)))
    draft.correct_rnc(typed)
    if not kept:
        draft.forget()

    draft.own = OWN
    moved = type_recheck.recheck_open_drafts(draft.tx)

    assert draft.event.resolution["business"]["document_type"] == document_type
    assert moved == (document_type == "venta")


def test_the_first_business_number_reads_the_saved_pair_not_a_newer_read(monkeypatch):
    draft = Draft(monkeypatch, own=None)
    draft.read((Party("Emisor Ejemplo", OWN), Party("Cliente Ejemplo", CLIENT)))
    draft.newest = _read(*BOUGHT)

    draft.own = OWN
    assert type_recheck.recheck_open_drafts(draft.tx) == 1
    assert draft.event.resolution["business"]["document_type"] == "venta"


def test_the_first_business_number_reads_the_issuer_the_qr_names(monkeypatch):
    qr = parse_dgii_url(URL).model_copy(
        update={"rnc_emisor": OWN, "rnc_comprador": CLIENT, "encf": "E310000000001"}
    )
    draft = Draft(monkeypatch, own=None)
    draft.read((Party("Emisor Ejemplo", SUPPLIER), Party("Cliente Ejemplo", CLIENT)), qr=qr)

    draft.own = OWN
    assert type_recheck.recheck_open_drafts(draft.tx) == 1
    assert draft.event.resolution["business"]["document_type"] == "venta"


#: Another number one digit from the Business's, as an exact QR states it.
NEAR = OWN[:4] + str((int(OWN[4]) + 1) % 10) + OWN[5:]


@pytest.mark.parametrize(
    "issuer,number",
    [(SUPPLIER, None), (NEAR, "E410000000001")],
    ids=["a_supplier", "a_seller_the_qr_names"],
)
def test_a_recheck_whose_only_news_is_the_pair_writes_nothing(
    monkeypatch, issuer, number
):
    qr = number and parse_dgii_url(URL).model_copy(
        update={"rnc_emisor": issuer, "rnc_comprador": CLIENT, "encf": number}
    )
    draft = Draft(monkeypatch, own=None)
    draft.read((Party("Emisor Ejemplo", issuer), Party("Cliente", CLIENT)), qr=qr)
    draft.forget()
    before = draft.event

    draft.own = OWN
    assert type_recheck.recheck_open_drafts(draft.tx) == 0
    assert draft.event is before


def test_the_first_business_number_keeps_todays_rule_for_a_draft_no_read_reaches(
    monkeypatch,
):
    draft = Draft(monkeypatch, own=None)
    draft.read((Party("Emisor Ejemplo", OWN), Party()))
    draft.forget()
    draft.newest = None

    draft.own = OWN
    assert type_recheck.recheck_open_drafts(draft.tx) == 1
    assert draft.event.resolution["business"]["document_type"] == "venta"
