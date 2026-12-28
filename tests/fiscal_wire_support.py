"""The fiscal service as its HTTP answers, in the shapes that it gives, so a test
runs the real client. Every value is made up."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, replace
from functools import cached_property
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import uuid4

from argus.domain.business.invoicing.config import TEST_ORIGIN, TEST_STORAGE
from argus.domain.business.invoicing.provider_client import FiscalProviderError

from tests.invoice_issuance_support import printed_original, signed_original
from tests.tax_id_support import business_rnc

SECTIONS = {"E31": "fiscalInvoice", "E32": "invoice"}
SIGNED = "24-12-2026 10:15:30"
#: What the authority adds to each decision.
DECISIONS = {
    "ACCEPTED": {"code": 1},
    "ACCEPTED_WITH_OBSERVATIONS": {
        "value": [{"valor": "Observación de prueba.", "codigo": 1385}],
        "code": 4,
    },
    "REJECTED": {"value": [{"valor": "Rechazo de prueba.", "codigo": 145}], "code": 2},
}
#: An answer to a request that names a company, when the service has no such company.
NO_COMPANY = 404, {"errors": [{"code": "AP1002", "message": "Empresa de prueba."}]}
#: The authority does not accept this type of certificate.
UNSUPPORTED = 400, {"errors": [{"code": "AEP2018", "message": "Tipo de prueba."}]}


@dataclass
class Document:
    """One document that the service holds. ``legal`` is None until the authority
    decides."""

    company: str
    payload: dict
    status: str = "REGISTERED"
    legal: str | None = None
    ident: str = field(default_factory=lambda: uuid4().hex[:26].upper())
    storage: str = TEST_STORAGE

    @property
    def number(self) -> str:
        return self.payload["idDoc"]["encf"]

    @property
    def issuer(self) -> str:
        return self.payload["sender"]["rnc"]

    @property
    def total(self) -> str:
        return f"{self.payload['totals']['totalAmount']:.2f}"

    @property
    def decided_at_once(self) -> bool:
        """The authority answers a small consumer invoice inside the send."""
        return self.number.startswith("E32") and float(self.total) < 250_000

    @cached_property
    def originals(self) -> dict[str, bytes]:
        return {
            "xml": signed_original(self.issuer, self.payload),
            "pdf": printed_original(self.payload),
        }

    @property
    def security(self) -> str:
        return re.search(rb"<SignatureValue>(.{6})", self.originals["xml"])[1].decode()

    def link(self, kind: str) -> str:
        folder = SECTIONS[self.number[:3]] + ("/pdf" if kind == "pdf" else "")
        return (
            f"https://{self.storage}/users/00000000-0000-4000-8000-000000000000"
            f"/companies/{self.company}/{folder}/{self.ident}.{kind}?signature=synthetic"
        )

    def _proof(self) -> dict:
        stamp = {
            "RncEmisor": self.issuer,
            "ENCF": self.number,
            "MontoTotal": self.total,
            "CodigoSeguridad": self.security,
        }
        page = "https://fc.dgii.gov.do/testecf/ConsultaTimbreFC?"
        if not self.decided_at_once:
            stamp |= {"FechaEmision": SIGNED[:10], "FechaFirma": SIGNED}
            page = "https://ecf.dgii.gov.do/testecf/ConsultaTimbre?"
        return {
            "signatureDate": SIGNED,
            "securityCode": self.security,
            "documentStampUrl": page + urlencode(stamp),
            "xml": self.link("xml"),
        }

    def created(self) -> dict:
        """The answer to the send. The one that already decides names no issuer."""
        answer = {"id": self.ident, "status": "REGISTERED", "pdf": self.link("pdf")}
        if self.decided_at_once:
            return answer | {
                "legalStatus": self.legal,
                "documentNumber": self.number,
                "sequenceConsumed": self.legal != "REJECTED",
                "governmentResponse": {},
                **self._proof(),
            }
        return answer | {
            "stampDate": "2026-12-24",
            "companyIdentification": self.issuer,
            "encf": self.number,
            "sequenceConsumed": False,
            **self._proof(),
        }

    def read(self) -> dict:
        """A later read. Just after a slow send it names no issuer either. It
        reports the number as used before the decision, and as free after a failure."""
        answer = {
            "id": self.ident,
            "status": self.status,
            "legalStatus": self.legal,
            "documentNumber": self.number,
        }
        if self.status == "REGISTERED":
            return answer | {
                "date": "2026-12-24",
                "trackId": None,
                "sequenceConsumed": False,
                "governmentResponse": None,
                "xml": self.link("xml"),
                "pdf": self.link("pdf"),
            }
        if self.status == "FAILED":
            return answer | {
                "stampDate": "2026-12-24T14:15:30.000Z",
                "companyIdentification": self.issuer,
                "trackId": None,
                "sequenceConsumed": False,
                "signatureDate": SIGNED,
                "securityCode": self.security,
                "governmentResponse": {"error": "Certificado de prueba no aceptado."},
            }
        return answer | {
            "stampDate": "2026-12-24T14:15:30.000Z",
            "companyIdentification": self.issuer,
            "trackId": str(uuid4()) if self.legal else None,
            "sequenceConsumed": self.legal != "REJECTED",
            "governmentResponse": DECISIONS.get(self.legal, {}),
            **self._proof(),
            **({"pdf": self.link("pdf")} if self.legal else {}),
        }

    def notice(self, **changes) -> bytes:
        """What the service posts to us when it has finished."""
        facts = {k: v for k, v in self.read().items() if k not in ("xml", "pdf")}
        kind = SECTIONS[self.number[:3]]
        return json.dumps({"type": kind, **facts, **changes}).encode()


class FiscalWire:
    """The service behind the real client. ``down`` names the steps that answer 503.
    ``lost`` keeps the document but loses the answer to its send. ``unsupported``:
    every company signs with a certificate that the authority does not accept."""

    def __init__(
        self,
        *,
        lost: bool = False,
        unsupported: bool = False,
        down: tuple[str, ...] = (),
        hosts: tuple[str, str] = (TEST_ORIGIN, TEST_STORAGE),
    ) -> None:
        self.lost, self.unsupported, self.down = lost, unsupported, set(down)
        self.origin, self.storage = hosts
        self.companies: dict[str, dict] = {}
        #: The company of our own account. A path that names no company means it.
        self.main = self._company(business_rnc(), type="main")["id"]
        self.sent: list[Document] = []
        #: Every document of every company, in the order of a list.
        self.held: list[Document] = []
        self.calls: list[str] = []

    def decide(self, legal: str | None, status: str = "FINISHED") -> None:
        for document in self.sent:
            document.legal, document.status = legal, status

    def another(self, legal: str = "ACCEPTED", company: str = "", **sender) -> Document:
        """One more document with the number that was sent. It comes first."""
        first = self.sent[0]
        made = replace(
            first,
            company=company or first.company,
            payload={**first.payload, "sender": {**first.payload["sender"], **sender}},
            status="FINISHED",
            legal=legal,
            ident=uuid4().hex[:26].upper(),
        )
        self.held.insert(0, made)
        return made

    def strangers(self) -> None:
        """The same number, used by our own account and by another customer."""
        customer = self._company(business_rnc())["id"]
        for company in (self.main, customer):
            self.another(company=company, rnc=self.companies[company]["identification"])

    async def request(self, method, url, *, json_body=None, authenticated=True):
        parts = urlsplit(url)
        assert url.startswith(
            f"{self.origin}/" if authenticated else f"https://{self.storage}/"
        )
        if not authenticated:
            ident, step = parts.path.rsplit("/", 1)[1].split(".")
            (answer,) = (d.originals[step] for d in self.held if d.ident == ident)
            status = 200
        else:
            path = url.removeprefix(f"{self.origin}/").partition("?")[0]
            asked = {name: value for name, (value,) in parse_qs(parts.query).items()}
            step, (status, answer) = self._answer(method, path, asked, json_body)
        self.calls.append(step)
        if step in self.down:
            return 503, "text/html", b"<h1>unavailable</h1>"
        if isinstance(answer, bytes):
            return status, f"application/{step}", answer
        if step == "create" and self.lost:
            raise FiscalProviderError("transport_uncertain")
        return status, "application/json", json.dumps(answer).encode()

    def _answer(self, method, path, asked, body) -> tuple[str, tuple[int, dict]]:
        match method, *path.split("/"):
            case "GET", "companies", "associated":
                rows = [c for c in self.companies.values() if c["type"] == "associated"]
                page = {"from": None, "to": None, "results_count": len(rows)}
                answer = {"metadata": page, "associatedCompanies": rows}
                return "companies", (200, answer)
            case "POST", "company":
                facts = {name: body[name] for name in ("name", "address", "type")}
                return "register", (201, self._company(body["identification"], **facts))
            case "GET", "company", company:
                return "company", self._known(company)
            case "PATCH", "company", company:
                # The one answer that was never seen. A read answers like this.
                return "renew", self._known(company)
            case "POST", _:
                return "create", self._create(body)
            case "GET", _:
                return "find", self._list(self.main, asked)
            case "GET", _, "idCompany", company:
                return "find", self._list(company, asked)
            case "GET", _, ident:
                return "read", self._read(self.main, ident)
            case "GET", _, ident, "idCompany", company:
                return "read", self._read(company, ident)
        raise AssertionError(f"no such route: {method} {path}")

    def _company(self, issuer: str, ident: str = "", **facts) -> dict:
        """A company as every answer shows it. None says anything of its certificate."""
        row = {
            "id": ident or uuid4().hex[:26].upper(),
            "name": "Empresa de prueba",
            "identification": issuer,
            "address": "Calle Uno 1",
            "type": "associated",
            "certificationStep": 0,
            "webhooks": {},
            "companyUrls": {},
            **facts,
        }
        return self.companies.setdefault(row["id"], row)

    def _known(self, company: str) -> tuple[int, dict]:
        return (200, self.companies[company]) if company in self.companies else NO_COMPANY

    def _create(self, body: dict) -> tuple[int, dict]:
        company = body.pop("company")["id"]
        # The Business of a test already has its company here.
        self._company(body["sender"]["rnc"], company)
        made = Document(company, body, storage=self.storage)
        if made.decided_at_once:
            if self.unsupported:
                return UNSUPPORTED
            made.status, made.legal = "FINISHED", "ACCEPTED"
        self.sent.append(made)
        self.held.append(made)
        return 201, made.created()

    def _read(self, company: str, ident: str) -> tuple[int, dict]:
        for document in self.held:
            if (document.company, document.ident) == (company, ident):
                return 200, document.read()
        return 404, {"message": "Invoice with id SYNTHETIC is not registered"}

    def _list(self, company: str, asked: dict) -> tuple[int, dict]:
        """The first page of what this company finished. A failure is in no list."""
        if company not in self.companies:
            return NO_COMPANY
        rows = [
            document.read()
            for document in self.held
            if (document.company, document.status) == (company, "FINISHED")
            and document.number == asked["documentNumber"]
        ]
        limit = int(asked.get("limit", 25))
        shown = rows[:limit]
        page = {"current_page": 1, "limit": limit, "from": 1, "to": len(shown)}
        return 200, {"metadata": page, "documents": shown}
