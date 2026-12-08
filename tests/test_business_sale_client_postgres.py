"""On real Postgres: a read saves the side that is not the Business as the
record's counterparty. A sale the Business issued saves its client (name and
RNC), a purchase saves its issuer, and a person's own value stays."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from hashlib import sha256
from uuid import UUID, uuid4

import pytest
from argus.domain.business.contracts.actions import ExistingDraft, ReviewDraft
from argus.domain.business.contracts.dgii import FiscalReview
from argus.domain.business.contracts.facts import BusinessFactPatch
from argus.domain.ingestion.contract import Attachment
from argus.domain.ingestion.documents.dgii_qr import parse_dgii_url
from argus.domain.ingestion.documents.extractor import batch_from_result
from argus.domain.ingestion.documents.models import DocumentDraft, ExtractionResult
from faker import Faker
from loguru import logger
from psycopg import Connection
from psycopg.types.json import Jsonb

from tests import test_business_attachment_preparation_postgres as bridge
from tests import test_financial_accounts_postgres as database
from tests.business.receipt_stub import receipt_date
from tests.business.sale_client_support import (
    CLIENT_RNC,
    OTHER_CLIENT_RNC,
    SUPPLIER_RNC,
)
from tests.dgii_qr_support import URL
from tests.tax_id_support import business_rnc
from tests.test_business_document_type_postgres import SALE_607
from tests.test_business_spaces_migration_postgres import connection

actions = bridge.actions
users = bridge.users
pytestmark = bridge.pytestmark
fake = Faker("es")
BUSINESS_RNC = business_rnc()
TOTAL = "2360.00"


@pytest.fixture
def business(actions):  # noqa: ANN001, ANN201
    """The Business with its own RNC and a name no party on a document shares."""

    service, context, _ = actions
    name = fake.unique.company()
    with Connection.connect(database.DSN) as db:
        db.execute(
            "update public.spaces set name=%s, business_rnc=%s,"
            " business_tax_id_type='rnc' where id=%s",
            (name, BUSINESS_RNC, context.actor.space_id),
        )
    return service, context, name


@pytest.fixture
def register():  # noqa: ANN201
    listed: list[str] = []

    def add(rnc: str, status: str) -> None:
        listed.append(rnc)
        with Connection.connect(database.DSN) as db:
            db.execute(
                "insert into public.dgii_rnc (rnc, name, trade_name, status, file_date)"
                " values (%s, %s, null, %s, current_date)",
                (rnc, fake.company().upper(), status),
            )

    yield add
    with Connection.connect(database.DSN) as db:
        db.execute("delete from public.dgii_rnc where rnc=any(%s)", (listed,))


def _read(  # noqa: ANN202
    business,  # noqa: ANN001
    *,
    issuer: tuple[str | None, str | None],
    buyer: tuple[str | None, str | None] = (None, None),
    named: str | None = None,
    qr_buyer: str | None = None,
    target: ExistingDraft | None = None,
    money: tuple[str, str] = ("outflow", "expense"),
    merchant_printed: bool = True,
    receipt_read: bool = True,
    ncf: str = "B0100000002",
    total: str = TOTAL,
):
    """One read of a document that prints ``issuer`` and ``buyer`` as
    (name, RNC), saved as the worker saves it, and handed to the Business.
    With ``merchant_printed`` false the issuer's name is only on the
    purchase row, not in the receipt details. With ``receipt_read`` false the
    read kept the purchase row and the QR but no receipt details. ``ncf`` is
    the printed comprobante and ``total`` its total."""

    service, context, _ = business
    content = uuid4().bytes
    digest = sha256(content).hexdigest()
    now = datetime.now(timezone.utc)
    holder = str(uuid4())
    qr = None
    if qr_buyer is not None:
        qr = parse_dgii_url(URL).model_copy(
            update={
                "rnc_emisor": issuer[1],
                "rnc_comprador": qr_buyer,
                "monto_total": total,
            }
        )
    with service.authority.pool.connection() as db:
        cid = connection(db, context.owner_id, context.actor.space_id)
        draft = DocumentDraft(
            connection_id=cid,
            filename="documento.jpg",
            media_type="image/jpeg",
            sha256=digest,
            size_bytes=len(content),
            consent=True,
            created_at=now,
            updated_at=now,
            document_type=named,
        )
        result = ExtractionResult.model_validate(
            dict(
                complete=True,
                readable=True,
                pages_read=[1],
                observations=[
                    dict(
                        page=1,
                        row=1,
                        evidence="transaction",
                        status="posted",
                        amount=total,
                        currency="DOP",
                        occurred_on=receipt_date(now),
                        direction=money[0],
                        kind_hint=money[1],
                        merchant=issuer[0],
                    )
                ],
                receipt=None
                if not receipt_read
                else dict(
                    payment_status="paid",
                    currency="DOP",
                    total=total,
                    merchant=issuer[0] if merchant_printed else None,
                    rnc=issuer[1],
                    buyer_name=buyer[0],
                    buyer_rnc=buyer[1],
                    ncf=ncf,
                    itbis="360.00",
                ),
            )
        )
        batch = batch_from_result(result, digest, cid, now, 1, dgii_qr=qr)
        attachment = Attachment(
            external_id=digest,
            sha256=digest,
            media_type="image/jpeg",
            size_bytes=len(content),
            filename="documento.jpg",
        )
        batch = batch.model_copy(
            update={
                "metadata": {"sha256": digest, "pages": 1, "media_type": "image/jpeg"},
                "candidates": tuple(
                    c.model_copy(update={"attachments": (attachment,)})
                    for c in batch.candidates
                ),
            }
        )
        db.execute(
            "insert into public.financial_document_extractions"
            " (connection_id,user_id,draft,source_bytes,batch) values (%s,%s,%s,%s,%s)",
            (
                cid,
                context.owner_id,
                Jsonb(draft.model_dump(mode="json")),
                content,
                Jsonb(batch.model_dump(mode="json")),
            ),
        )
        db.execute(
            "update public.financial_source_connections set lease_holder=%s,"
            " lease_until=%s where id=%s",
            (holder, now + timedelta(minutes=3), cid),
        )
    saved = (service, context, None, cid, holder, batch)
    bridge.bind(saved, target)
    return bridge.finish(saved)


def _saved(business, draft_id: UUID) -> tuple:  # noqa: ANN001
    """What the record holds: type, whether the read chose it, the
    counterparty and the fiscal RNC, each as (state, value, origin)."""

    service, context, _ = business
    view = service.dossier(context, draft_id)
    name, rnc = view.facts.counterparty, view.facts.fiscal.rnc
    return (
        view.document_type,
        view.document_type_detected,
        (name.state, getattr(name, "value", None)),
        (rnc.state, getattr(rnc, "value", None), rnc.origin),
    )


def _retype(business, draft_id: UUID, document_type: str) -> None:  # noqa: ANN001
    service, context, _ = business
    view = service.dossier(context, draft_id)
    changed = service.review(
        context,
        draft_id,
        ReviewDraft(version=view.version, document_type=document_type),
        str(uuid4()),
    )
    assert changed.outcome == "applied", changed


@pytest.fixture
def logged():  # noqa: ANN201
    lines: list[str] = []
    sink = logger.add(lines.append, format="{message}")
    yield lines
    logger.remove(sink)


@pytest.mark.parametrize(
    "named", [None, "venta"], ids=["detected", "person picked Venta"]
)
def test_a_sale_saves_its_client_as_the_counterparty(business, logged, named):  # noqa: ANN001
    _, _, own_name = business
    client = fake.company()
    result = _read(
        business,
        issuer=(own_name, BUSINESS_RNC),
        buyer=(client, CLIENT_RNC),
        named=named,
    )
    assert result.outcome == "applied", result
    assert _saved(business, result.draft_id) == (
        "venta",
        named is None,
        ("known", client),
        ("known", CLIENT_RNC, "extracted"),
    )
    assert "business_sale_client_counterparty name=True rnc=True\n" in logged
    assert not any(client in line or CLIENT_RNC in line for line in logged)


def test_a_sale_with_a_client_rnc_and_no_client_name_has_an_unknown_name(business):  # noqa: ANN001
    _, _, own_name = business
    result = _read(business, issuer=(own_name, BUSINESS_RNC), buyer=(None, CLIENT_RNC))
    assert result.outcome == "applied", result
    assert _saved(business, result.draft_id) == (
        "venta",
        True,
        ("unknown", None),
        ("known", CLIENT_RNC, "extracted"),
    )


def test_a_sale_with_no_client_printed_never_saves_the_business_itself(business, logged):  # noqa: ANN001
    _, _, own_name = business
    result = _read(business, issuer=(own_name, BUSINESS_RNC))
    assert result.outcome == "applied", result
    kind, detected, name, rnc = _saved(business, result.draft_id)
    assert (kind, detected) == ("venta", True)
    assert name == ("unknown", None)
    assert rnc[:2] == ("unknown", None)
    assert any(line.startswith("business_sale_client_missing ") for line in logged)


@pytest.mark.parametrize(
    "buyer",
    [(None, BUSINESS_RNC), (None, None)],
    ids=["Business printed as buyer", "no buyer printed"],
)
def test_a_purchase_saves_its_issuer_whether_or_not_the_buyer_is_printed(
    business,
    buyer,  # noqa: ANN001
):
    _, _, own_name = business
    supplier = fake.company()
    printed = (own_name, buyer[1]) if buyer[1] else buyer
    result = _read(business, issuer=(supplier, SUPPLIER_RNC), buyer=printed)
    assert result.outcome == "applied", result
    assert _saved(business, result.draft_id) == (
        "recibo",
        True,
        ("known", supplier),
        ("known", SUPPLIER_RNC, "extracted"),
    )


def test_neither_side_the_business_reads_as_it_did_before(business):  # noqa: ANN001
    """A third party's invoice to another client: a receipt the read chose,
    with the issuer as the counterparty, as before the client rule."""

    supplier = fake.company()
    result = _read(
        business,
        issuer=(supplier, SUPPLIER_RNC),
        buyer=(fake.company(), CLIENT_RNC),
    )
    assert result.outcome == "applied", result
    assert _saved(business, result.draft_id) == (
        "recibo",
        True,
        ("known", supplier),
        ("known", SUPPLIER_RNC, "extracted"),
    )


def test_the_qr_buyer_wins_over_the_printed_buyer(business):  # noqa: ANN001
    _, _, own_name = business
    client = fake.company()
    result = _read(
        business,
        issuer=(own_name, BUSINESS_RNC),
        buyer=(client, OTHER_CLIENT_RNC),
        qr_buyer=CLIENT_RNC,
    )
    assert result.outcome == "applied", result
    assert _saved(business, result.draft_id) == (
        "venta",
        True,
        ("known", client),
        ("known", CLIENT_RNC, "qr_decoded"),
    )
    # The Business as the QR's buyer makes a purchase, whatever is printed.
    supplier = fake.company()
    bought = _read(
        business,
        issuer=(supplier, SUPPLIER_RNC),
        buyer=(None, OTHER_CLIENT_RNC),
        qr_buyer=BUSINESS_RNC,
    )
    assert bought.outcome == "applied", bought
    assert _saved(business, bought.draft_id)[:3] == (
        "recibo",
        True,
        ("known", supplier),
    )


@pytest.mark.parametrize(
    "retyped", [False, True], ids=["named Venta", "retyped to Venta"]
)
def test_a_labeled_business_rnc_as_buyer_falls_back_to_the_supplier(business, retyped):  # noqa: ANN001
    """The read keeps the label printed by the buyer's RNC. With no QR, the
    side rule sees the digits the record saves. The Business printed as buyer
    is never the client, so the Venta names its issuer and that RNC."""

    _, _, own_name = business
    supplier = fake.company()
    result = _read(
        business,
        issuer=(supplier, SUPPLIER_RNC),
        buyer=(own_name, f"RNC Cliente: {BUSINESS_RNC}"),
        named=None if retyped else "venta",
    )
    assert result.outcome == "applied", result
    if retyped:
        _retype(business, result.draft_id, "venta")
    assert _saved(business, result.draft_id) == (
        "venta",
        False,
        ("known", supplier),
        ("known", SUPPLIER_RNC, "extracted"),
    )


def test_a_labeled_business_rnc_as_issuer_reads_as_a_venta(business):  # noqa: ANN001
    _, _, own_name = business
    result = _read(business, issuer=(own_name, f"RNC: {BUSINESS_RNC}"))
    assert result.outcome == "applied", result
    kind, detected, name, rnc = _saved(business, result.draft_id)
    assert (kind, detected, name, rnc[:2]) == (
        "venta",
        True,
        ("unknown", None),
        ("unknown", None),
    )


def test_a_labeled_client_rnc_fills_the_client(business):  # noqa: ANN001
    _, _, own_name = business
    client = fake.company()
    result = _read(
        business,
        issuer=(own_name, f"RNC: {BUSINESS_RNC}"),
        buyer=(client, f"RNC Cliente: {CLIENT_RNC}"),
    )
    assert result.outcome == "applied", result
    assert _saved(business, result.draft_id) == (
        "venta",
        True,
        ("known", client),
        ("known", CLIENT_RNC, "extracted"),
    )


def test_a_persons_client_name_and_rnc_stay_over_a_later_read(business):  # noqa: ANN001
    service, context, own_name = business
    first = _read(business, issuer=(own_name, BUSINESS_RNC), buyer=(None, CLIENT_RNC))
    assert first.outcome == "applied", first
    typed = fake.company()
    view = service.dossier(context, first.draft_id)
    named = service.review(
        context,
        first.draft_id,
        ReviewDraft(
            version=view.version,
            facts=BusinessFactPatch.model_validate(
                {"counterparty": {"state": "known", "value": typed}}
            ),
        ),
        str(uuid4()),
    )
    assert named.outcome == "applied", named
    view = service.dossier(context, first.draft_id)
    numbered = service.review(
        context,
        first.draft_id,
        ReviewDraft(
            version=view.version,
            dgii=FiscalReview.model_validate(
                {
                    **SALE_607,
                    "fiscal": {**SALE_607["fiscal"], "rnc": OTHER_CLIENT_RNC},
                }
            ),
        ),
        str(uuid4()),
    )
    assert numbered.outcome == "applied", numbered
    held = _saved(business, first.draft_id)
    assert held[2:] == (("known", typed), ("known", OTHER_CLIENT_RNC, "member_set"))

    view = service.dossier(context, first.draft_id)
    later = _read(
        business,
        issuer=(own_name, BUSINESS_RNC),
        buyer=(None, OTHER_CLIENT_RNC),
        target=ExistingDraft(draft_id=first.draft_id, version=view.version),
        money=("inflow", "income"),
    )
    assert later.outcome == "applied", later
    assert _saved(business, first.draft_id) == held


@pytest.mark.parametrize(
    ("listed", "status"),
    [("ACTIVO", "verificado"), (None, "not_found")],
    ids=["found active", "not found"],
)
def test_a_sale_dossier_carries_the_registers_answer_for_the_client(
    business,
    register,
    listed,
    status,  # noqa: ANN001
):
    service, context, own_name = business
    # A register with any row answers "not found" for an RNC it does not list.
    register(SUPPLIER_RNC, "ACTIVO")
    if listed:
        register(CLIENT_RNC, listed)
    result = _read(
        business, issuer=(own_name, BUSINESS_RNC), buyer=(fake.company(), CLIENT_RNC)
    )
    assert result.outcome == "applied", result
    view = service.dossier(context, result.draft_id)
    assert view.document_type == "venta"
    assert view.rnc_registry_status == status


@pytest.mark.parametrize("merchant_printed", [True, False], ids=["receipt", "row only"])
def test_a_retype_names_the_supplier_the_read_named(business, merchant_printed):  # noqa: ANN001
    """The issuer's name comes from the same read on a type change as on the
    first read, even when only the purchase row carries it."""

    supplier = fake.company()
    result = _read(
        business,
        issuer=(supplier, SUPPLIER_RNC),
        merchant_printed=merchant_printed,
    )
    assert result.outcome == "applied", result
    read = _saved(business, result.draft_id)
    assert read == ("recibo", True, ("known", supplier), ("known", SUPPLIER_RNC, "extracted"))
    _retype(business, result.draft_id, "venta")
    assert _saved(business, result.draft_id)[2:] == read[2:]
    _retype(business, result.draft_id, "recibo")
    assert _saved(business, result.draft_id)[2:] == read[2:]


def test_a_retype_reads_both_parties_from_the_newest_read(business):  # noqa: ANN001
    """A later document on the draft carries no QR: its client is the one it
    prints, never the earlier document's QR buyer."""

    _, _, own_name = business
    first = _read(
        business,
        issuer=(own_name, BUSINESS_RNC),
        buyer=(fake.company(), CLIENT_RNC),
        qr_buyer=CLIENT_RNC,
        named="recibo",
    )
    assert first.outcome == "applied", first
    service, context, _ = business
    view = service.dossier(context, first.draft_id)
    client = fake.company()
    later = _read(
        business,
        issuer=(own_name, BUSINESS_RNC),
        buyer=(client, OTHER_CLIENT_RNC),
        target=ExistingDraft(draft_id=first.draft_id, version=view.version),
    )
    assert later.outcome == "applied", later
    _retype(business, first.draft_id, "venta")
    assert _saved(business, first.draft_id)[2:] == (
        ("known", client),
        ("known", OTHER_CLIENT_RNC, "extracted"),
    )


def test_a_retype_reads_a_read_that_kept_no_receipt(business):  # noqa: ANN001
    """A read with a purchase row and a QR but no receipt details names its
    parties on a type change as it did on the first read: the row's issuer
    and the QR's RNCs."""

    supplier = fake.company()
    result = _read(
        business,
        issuer=(supplier, SUPPLIER_RNC),
        qr_buyer=CLIENT_RNC,
        receipt_read=False,
    )
    assert result.outcome == "applied", result
    read = _saved(business, result.draft_id)
    assert read == ("recibo", True, ("known", supplier), ("known", SUPPLIER_RNC, "qr_decoded"))
    _retype(business, result.draft_id, "venta")
    assert _saved(business, result.draft_id)[2:] == (
        ("unknown", None),
        ("known", CLIENT_RNC, "qr_decoded"),
    )
    _retype(business, result.draft_id, "recibo")
    assert _saved(business, result.draft_id)[2:] == read[2:]


def test_a_retype_reads_the_newest_read_even_with_no_receipt(business):  # noqa: ANN001
    """The draft's newest read kept no receipt: a type change names its QR
    buyer, never the client an earlier document printed."""

    service, context, _ = business
    supplier = fake.company()
    first = _read(
        business,
        issuer=(supplier, SUPPLIER_RNC),
        buyer=(fake.company(), OTHER_CLIENT_RNC),
    )
    assert first.outcome == "applied", first
    view = service.dossier(context, first.draft_id)
    later = _read(
        business,
        issuer=(supplier, SUPPLIER_RNC),
        qr_buyer=CLIENT_RNC,
        receipt_read=False,
        target=ExistingDraft(draft_id=first.draft_id, version=view.version),
    )
    assert later.outcome == "applied", later
    _retype(business, first.draft_id, "venta")
    assert _saved(business, first.draft_id)[2:] == (
        ("unknown", None),
        ("known", CLIENT_RNC, "qr_decoded"),
    )
