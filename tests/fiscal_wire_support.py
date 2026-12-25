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
        """A later read. Just after a slow send it names no issuer either, and
        before the decision it already reports the number as used."""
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
    ``lost`` keeps the document but loses the answer to its send."""

    def __init__(
        self,
        *,
        lost: bool = False,
        down: tuple[str, ...] = (),
        hosts: tuple[str, str] = (TEST_ORIGIN, TEST_STORAGE),
    ) -> None:
        self.lost, self.down = lost, set(down)
        self.origin, self.storage = hosts
        self.sent: list[Document] = []
        #: Every document of the account, in the order of the lookup.
        self.held: list[Document] = []
        self.calls: list[str] = []

    def decide(self, legal: str | None, status: str = "FINISHED") -> None:
        for document in self.sent:
            document.legal, document.status = legal, status

    def another(self, legal: str = "ACCEPTED", **sender) -> Document:
        """One more document with the number that was sent. It comes first."""
        first = self.sent[0]
        made = replace(
            first,
            company=uuid4().hex if "rnc" in sender else first.company,
            payload={**first.payload, "sender": {**first.payload["sender"], **sender}},
            status="FINISHED",
            legal=legal,
            ident=uuid4().hex[:26].upper(),
        )
        self.held.insert(0, made)
        return made

    def strangers(self, count: int) -> None:
        """Other taxpayers of the account that used the same number."""
        for _ in range(count):
            self.another(rnc=business_rnc())

    async def request(self, method, url, *, json_body=None, authenticated=True):
        parts = urlsplit(url)
        assert url.startswith(
            f"{self.origin}/" if authenticated else f"https://{self.storage}/"
        )
        if not authenticated:
            ident, step = parts.path.rsplit("/", 1)[1].split(".")
            (answer,) = (d.originals[step] for d in self.held if d.ident == ident)
        else:
            step, answer = self._answer(method, parts, json_body)
        self.calls.append(step)
        if step in self.down:
            return 503, "text/html", b"<h1>unavailable</h1>"
        if isinstance(answer, bytes):
            return 200, f"application/{step}", answer
        if step == "create" and self.lost:
            raise FiscalProviderError("transport_uncertain")
        status = 404 if answer is None else 201 if step == "create" else 200
        answer = answer or {"message": "Invoice with id SYNTHETIC is not registered"}
        return status, "application/json", json.dumps(answer).encode()

    def _answer(self, method, parts, body) -> tuple[str, dict | None]:
        names = parts.path.split("/")
        if method == "POST":
            company = body.pop("company")["id"]
            made = Document(company, body, storage=self.storage)
            if made.decided_at_once:
                made.status, made.legal = "FINISHED", "ACCEPTED"
            self.sent.append(made)
            self.held.append(made)
            return "create", made.created()
        if "idCompany" in names:
            named = (
                d for d in self.held if (d.ident, d.company) == (names[-3], names[-1])
            )
            return "read", next((document.read() for document in named), None)
        query = {name: value for name, (value,) in parse_qs(parts.query).items()}
        page, limit = int(query["page"]), int(query["limit"])
        rows = [d.read() for d in self.held if d.number == query["documentNumber"]]
        start = (page - 1) * limit
        shown = rows[start : start + limit]
        metadata = {
            "current_page": page,
            "limit": limit,
            "from": start + 1,
            "to": start + len(shown),
        }
        return "find", {"metadata": metadata, "documents": shown}
