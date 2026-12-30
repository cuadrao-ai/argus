"""A Business that can send invoices, and a fiscal service that never leaves the test."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from argus.domain.business.contracts.authority import TrustedActor
from argus.domain.business.contracts.invoice_issuance import InvoiceIssue
from argus.domain.business.contracts.invoicing import (
    CustomerInput,
    Invoice,
    InvoiceDraft,
    InvoiceItem,
    InvoiceWrite,
)
from argus.domain.business.fiscal_identity import filer_tax_id
from argus.domain.business.invoicing.issue_service import IssueService
from argus.domain.business.invoicing.issue_store import IssueStore
from argus.domain.business.invoicing.numbering import RangeInput, add_range
from argus.domain.business.invoicing.provider_client import (
    FiscalProviderError,
    ProviderDocument,
)
from argus.domain.business.invoicing.store import Store
from argus.domain.business.ledger import today
from argus.domain.ingestion.documents.ecf_checks import read_ecf
from cryptography.hazmat.primitives.serialization import (
    BestAvailableEncryption,
    pkcs12,
)
from faker import Faker
from loguru import logger
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from pydantic import SecretStr

from tests import test_financial_accounts_postgres as shared
from tests.ecf_signing_support import fake_certificate, fake_key, hand_signed_ecf
from tests.tax_id_support import business_cedula, business_rnc
from tests.test_business_spaces_migration_postgres import owned_space

fake = Faker()
FIRST = {"E31": "E310000000001", "E32": "E320000008001"}
TAX_IDS = {"rnc": business_rnc, "cedula": business_cedula}
KEY = fake_key()
#: A real original is signed with the certificate of a person.
SIGNER = fake_certificate(KEY, rnc="IDCDO-99999999999")
#: The password of a certificate file.
PASSWORD = SecretStr("synthetic-pass")


def invoice_draft(kind: str = "E32", **changes) -> InvoiceDraft:
    return InvoiceDraft(
        **{
            "document_type": kind,
            "customer_input": CustomerInput(
                name="Cliente de prueba",
                tax_id="131111222",
                email="cliente@example.test",
            ),
            "issued_on": today().isoformat(),
            "due_on": today().isoformat(),
            "payment_type": "cash",
            "income_type": 1,
            "tax_inclusion": "excluded",
            "items": (
                InvoiceItem(
                    id="line",
                    description="Servicio de prueba",
                    quantity="3",
                    price="10.01",
                    tax="18",
                    discount="0.03",
                    classification="services",
                    tax_treatment="taxable",
                ),
            ),
        }
        | changes
    )


def large_draft(**changes) -> InvoiceDraft:
    """A consumer invoice so large that the authority decides later."""
    (line,) = invoice_draft().items
    amount = {"quantity": "1", "price": "250000", "discount": "0"}
    exempt = {"tax": "0", "tax_treatment": "exempt"}
    items = (line.model_copy(update=amount | exempt),)
    return invoice_draft(items=items, **changes)


@pytest.fixture
def traces() -> Iterator[list[str]]:
    """The warnings of the service log."""
    lines: list[str] = []
    sink = logger.add(lambda line: lines.append(line.record["message"]), level="WARNING")
    yield lines
    logger.remove(sink)


class Untouched:
    """Fails the test when anything reads it."""

    def __getattr__(self, name):
        raise AssertionError(f"read {name}")


class FakeFiscalService:
    """Answers each send from a script: a document state, or an error to raise."""

    def __init__(self, *script) -> None:
        self.script = list(script)
        self.sent: list[tuple[str, dict]] = []
        self.reads: list[tuple[str, str]] = []
        self.finds = 0
        self.documents: dict[str, ProviderDocument] = {}
        self.originals: dict[str, dict[str, bytes]] = {}
        self.before_answer = None
        #: The answer when a company reads a document that is not its own.
        self.stranger = FiscalProviderError("not_found", no_document=True)

    def document(self, company, issuer, kind, number, **facts) -> ProviderDocument:
        made = ProviderDocument(
            issuer=issuer,
            number=number,
            document_id=uuid4().hex,
            kind=kind,
            company_id=company,
            **{"processing": "REGISTERED", "legal": "unreported", **facts},
        )
        self.documents[made.document_id] = made
        return made

    def settle(self, **facts) -> None:
        self.documents = {
            key: replace(doc, **facts) for key, doc in self.documents.items()
        }

    async def create(self, company, issuer, kind, number, payload):
        self.sent.append((number, json.loads(json.dumps(payload))))
        answer = self.script.pop(0) if self.script else {}
        if self.before_answer is not None:
            await self.before_answer()
        if isinstance(answer, BaseException):
            raise answer
        return self.document(company, issuer, kind, number, **answer)

    async def get(self, company, issuer, kind, number, document_id):
        self.reads.append((number, document_id))
        document = self.documents[document_id]
        if document.company_id != company:
            raise self.stranger
        return document

    async def find(self, company, issuer, kind, number):
        self.finds += 1
        return tuple(doc for doc in self.documents.values() if doc.number == number)

    def sign(self, document_id: str, payload: dict) -> None:
        """Accept this document with originals that state what was sent."""
        doc = self.documents[document_id]
        xml = signed_original(doc.issuer, payload)
        self.originals[document_id] = {"xml": xml, "pdf": printed_original(payload)}
        self.documents[document_id] = replace(
            doc,
            processing="FINISHED",
            legal="ACCEPTED",
            sequence_consumed=True,
            security_code=read_ecf(xml).signature.security_code,
            signed_at=datetime.now(timezone.utc),
            qr_url="https://ecf.dgii.gov.do/ecf/ConsultaTimbre?encf=" + doc.number,
            xml_url="xml",
            pdf_url="pdf",
        )

    async def artifact(self, doc, kind):
        if doc.document_id not in self.originals:
            raise FiscalProviderError("artifact_not_available")
        return self.originals[doc.document_id][kind]


class FakeCertificateService:
    """Lists the ``known`` companies, and answers each upload with ``answer``, the
    company that got the certificate or an error to raise."""

    def __init__(self, answer, known: tuple[str, ...] | Exception = ()) -> None:
        self.answer, self.known = answer, known
        self.lookups: list[str] = []
        self.received: list[tuple] = []
        self.before_answer = None

    async def associated_companies(self, issuer):
        self.lookups.append(issuer)
        if isinstance(self.known, Exception):
            raise self.known
        return self.known

    async def certificate(self, company_id, issuer, company, content, password):
        self.received.append((company_id, issuer, company, content))
        assert password == PASSWORD
        if self.before_answer is not None:
            await self.before_answer()
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def certificate_file(last_day: date) -> bytes:
    """What a person uploads: a key and its certificate, usable since yesterday."""
    signer = fake_certificate(
        KEY,
        not_before=datetime.now(timezone.utc) - timedelta(days=1),
        not_after=datetime.combine(last_day, time(12), timezone.utc),
    )
    locked = BestAvailableEncryption(PASSWORD.get_secret_value().encode())
    return pkcs12.serialize_key_and_certificates(None, KEY, signer, None, locked)


def signed_original(issuer: str, payload: dict) -> bytes:
    sender, number = payload["sender"], payload["idDoc"]["encf"]
    buyer = payload.get("buyer", {}).get("rnc")
    body = (
        f"<Encabezado><IdDoc><TipoeCF>{number[1:3]}</TipoeCF><eNCF>{number}</eNCF></IdDoc>"
        f"<Emisor><RNCEmisor>{issuer}</RNCEmisor>"
        f"<NumeroFacturaInterna>{sender['internalInvoiceNumber']}</NumeroFacturaInterna></Emisor>"
        + (
            f"<Comprador><RNCComprador>{buyer}</RNCComprador></Comprador>"
            if buyer
            else ""
        )
        + f"<Totales><MontoTotal>{payload['totals']['totalAmount']:.2f}</MontoTotal></Totales>"
        "</Encabezado><FechaHoraFirma>24-12-2026 10:15:30</FechaHoraFirma>"
    )
    return hand_signed_ecf(body, key=KEY, certificate=SIGNER)


def printed_lines(payload: dict) -> tuple[str, ...]:
    """The lines of the service's own PDF that say what was issued."""
    sender, totals = payload["sender"], payload["totals"]
    return (
        f"RNC {sender['rnc']}",
        f"Factura No. {sender['internalInvoiceNumber']}",
        f"e-NCF {payload['idDoc']['encf']}",
        *payload["config"]["pdf"]["note"].splitlines(),
        f"Subtotal   RD${totals.get('totalTaxedAmount', 0):,.2f}",
        f"ITBIS   RD${totals.get('itbisTotal', 0):,.2f}",
        f"Total factura   RD${totals['totalAmount']:,.2f}",
    )


def printed_original(payload: dict) -> bytes:
    return text_pdf(printed_lines(payload))


def text_pdf(lines: tuple[str, ...]) -> bytes:
    shown = b"".join(b"0 -20 Td (" + line.encode() + b") Tj " for line in lines)
    stream = b"BT /F1 12 Tf 20 180 Td " + shown + b"ET"
    objects = (
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 200]"
        b" /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
    )
    body, offsets = b"%PDF-1.4\n", []
    for index, content in enumerate(objects, 1):
        offsets.append(len(body))
        body += b"%d 0 obj\n%s\nendobj\n" % (index, content)
    table = b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    return body + (
        b"xref\n0 6\n0000000000 65535 f \n%strailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n"
        % (table, len(body))
    )


@dataclass
class Desk:
    pool: ConnectionPool
    issuer: str
    company: str
    owner: TrustedActor
    other: TrustedActor

    @property
    def store(self) -> Store:
        return Store(self.pool)

    @property
    def issues(self) -> IssueStore:
        return IssueStore(self.pool)

    def service(self, provider, secret: str = "synthetic") -> IssueService:
        return IssueService(self.issues, provider, secret)

    def save(self, data: InvoiceDraft | None = None, saved: Invoice | None = None):
        return self.store.save_invoice(
            self.owner,
            None,
            saved.id if saved else None,
            InvoiceWrite(
                data=data or invoice_draft(),
                expected_version=saved.version if saved else None,
            ),
            uuid4().hex,
        )

    def claim(self, saved: Invoice, person: TrustedActor | None = None) -> dict:
        """A send that has not left yet."""
        return self.issues.claim(
            person or self.owner, None, saved.id, self.reviewed(saved)
        )

    def reviewed(self, saved: Invoice) -> InvoiceIssue:
        review = self.issues.review(self.owner, None, saved.id, saved.version)
        return InvoiceIssue(expected_version=saved.version, digest=review.digest)

    def latest(self, saved: Invoice) -> dict:
        return self.issues.latest(self.owner, None, saved.id)

    def role(self, role: str) -> TrustedActor:
        """The other person, holding this role from now on."""
        with self.pool.connection() as db:
            db.execute(
                "delete from public.business_client_grants where space_id=%s and grantee_id=%s",
                (self.owner.space_id, self.other.actor_id),
            )
            db.execute(
                "insert into public.business_client_grants(space_id,grantee_id,issuer_id,business_role)"
                " values(%s,%s,%s,%s)",
                (self.owner.space_id, self.other.actor_id, self.owner.actor_id, role),
            )
        return self.other

    def same_number_elsewhere(self, row: dict, count: int) -> None:
        """Unanswered sends of the same number, each by another taxpayer: half
        before this one and half after it."""
        for index in range(count):
            other = self.save()
            with self.pool.connection() as db:
                db.execute(
                    "insert into public.business_invoice_issues(space_id,invoice_id,"
                    "revision_id,company_id,issuer,kind,number,review_digest,payload,"
                    "representation,actor,state,ever_unknown,created_at)"
                    " select space_id,%s,%s,%s,%s,kind,number,review_digest,payload,"
                    "representation,actor,'unknown',true,"
                    "created_at+make_interval(secs=>%s)"
                    " from public.business_invoice_issues where id=%s",
                    (
                        other.id,
                        other.revision_id,
                        uuid4().hex,
                        f"{index:09d}",
                        (index + 1) * (-1 if index % 2 else 1),
                        row["id"],
                    ),
                )

    def without_certificate(self) -> None:
        with self.pool.connection() as db:
            db.execute(
                "delete from public.business_invoice_setup where space_id=%s",
                (self.owner.space_id,),
            )

    def hold_certificate(self, seconds: int, created_for: str | None = None) -> None:
        """An earlier upload that was cut off, and can still be running for this
        many seconds. ``created_for`` is the tax ID of the create it had sent."""
        with self.pool.connection() as db:
            db.execute(
                "insert into public.business_invoice_setup"
                "(space_id,certificate_claim,certificate_busy_until,certificate_create_rnc)"
                " values(%s,gen_random_uuid(),clock_timestamp()+make_interval(secs=>%s),%s)"
                " on conflict(space_id) do update set"
                " certificate_claim=excluded.certificate_claim,"
                " certificate_busy_until=excluded.certificate_busy_until,"
                " certificate_create_rnc=excluded.certificate_create_rnc",
                (self.owner.space_id, seconds, created_for),
            )

    def change_tax_id(self) -> str:
        kind, _ = filer_tax_id(self.issuer)
        self.issuer = TAX_IDS[kind]()
        with self.pool.connection() as conn, conn.cursor(row_factory=dict_row) as db:
            db.execute(
                "update public.spaces set business_rnc=%s where id=%s",
                (self.issuer, self.owner.space_id),
            )
            first_ranges(db, self.owner.space_id, self.issuer)
        return self.issuer

    def one(self, sql: str, params: tuple = ()):
        with self.pool.connection() as db:
            row = db.execute(sql, params).fetchone()
        return row[0] if row else None


def set_up_issuer(db, space_id, issuer: str, company: str) -> None:
    """The confirmed profile, certificate and one range of each type."""
    kind, _ = filer_tax_id(issuer)
    db.execute(
        "update public.spaces set business_rnc=%s,business_tax_id_type=%s,"
        " business_legal_name=%s,business_legal_name_confirmed_at=clock_timestamp(),"
        " business_provided_details=jsonb_build_object('address','Calle Uno 1','email','negocio@example.test')"
        " where id=%s",
        (issuer, kind, fake.company(), space_id),
    )
    db.execute(
        "insert into public.business_invoice_setup"
        "(space_id,branch,company_id,certificate_rnc,certificate_expires_on)"
        " values(%s,'Principal',%s,%s,%s)",
        (space_id, company, issuer, date(today().year + 1, 12, 31)),
    )
    first_ranges(db, space_id, issuer)


def first_ranges(db, space_id, issuer: str) -> None:
    for kind, first in FIRST.items():
        add_range(
            db,
            space_id,
            issuer,
            RangeInput(
                kind=kind,
                authorization_number=fake.bothify("AUT-#####"),
                first_number=first,
                last_number=f"{kind}{int(first[3:]) + 49:010d}",
                expires_on=date(today().year + 1, 12, 31) if kind == "E31" else None,
            ),
        )


@contextmanager
def set_up_desk(
    pool, space_id: UUID, owner: str, other: str, kind: str = "rnc"
) -> Iterator[Desk]:
    issuer, company = TAX_IDS[kind](), uuid4().hex
    with pool.connection() as conn, conn.cursor(row_factory=dict_row) as db:
        set_up_issuer(db, space_id, issuer, company)
    desk = Desk(
        pool,
        issuer,
        company,
        *(
            TrustedActor(actor_id=person, space_id=space_id, actor_kind="member")
            for person in (owner, other)
        ),
    )
    yield desk
    with pool.connection() as conn:
        # The product keeps an issuer's last number for good. A test does not.
        conn.execute(
            "delete from argus_private.business_invoice_ranges where space_id=%s",
            (space_id,),
        )
        conn.execute(
            "delete from argus_private.business_invoice_series"
            " where issuer_key in (sha256(%s),sha256(%s))",
            (issuer.encode(), desk.issuer.encode()),
        )


@pytest.fixture(params=tuple(TAX_IDS))
def desk(request):
    if not shared.DSN:
        pytest.skip("Disposable PostgreSQL required")
    users = request.getfixturevalue("users")
    if not shared.DSN:
        pytest.skip("Disposable database required")
    with ConnectionPool(shared.DSN, min_size=0, max_size=24) as pool:
        with pool.connection() as conn:
            space_id = UUID(owned_space(conn, users["owner"]))
        with set_up_desk(
            pool, space_id, users["owner"], users["other"], request.param
        ) as desk:
            yield desk
