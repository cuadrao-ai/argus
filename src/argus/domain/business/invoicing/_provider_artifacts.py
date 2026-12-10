"""Direct artifact transport: never forward the API credential to private storage."""

from __future__ import annotations

import re
from typing import Literal
from urllib.parse import urlsplit

from lxml import etree

from ._provider_records import TYPES, ProviderDocument, scope, valid_id
from ._provider_wire import MAX_BODY, STORAGE_HOST, FiscalProviderError, Transport


def _target(doc: ProviderDocument, kind: Literal["xml", "pdf"]) -> str:
    if kind not in ("xml", "pdf") or doc.legal not in {
        "ACCEPTED",
        "ACCEPTED_WITH_OBSERVATIONS",
    }:
        raise FiscalProviderError("artifact_not_available")
    scope(doc.issuer, doc.kind, doc.number)
    valid_id(doc.document_id)
    url = doc.xml_url if kind == "xml" else doc.pdf_url
    if (
        not url
        or len(url) > 8192
        or not url.isascii()
        or any(ord(c) < 33 or ord(c) == 127 for c in url)
    ):
        raise FiscalProviderError("artifact_destination_denied")
    try:
        p = urlsplit(url)
    except ValueError:
        raise FiscalProviderError("artifact_destination_denied") from None
    # Known sandbox key structure. Do not interpret encoded separators or relative segments.
    section = TYPES[doc.kind][1] + ("/pdf/" if kind == "pdf" else "/")
    path = (
        r"/users/[0-9a-fA-F-]{36}/[A-Za-z0-9_-]+/[A-Za-z0-9_-]+/"
        + section
        + r"[A-Za-z0-9_-]+\."
        + kind
    )
    stem = p.path.rsplit("/", 1)[-1].rsplit(".", 1)[0]
    if (
        p.scheme != "https"
        or p.netloc != STORAGE_HOST
        or p.fragment
        or not re.fullmatch(path, p.path)
        or not re.search(
            r"(?<![A-Za-z0-9])" + re.escape(doc.document_id) + r"(?![A-Za-z0-9])", stem
        )
    ):
        raise FiscalProviderError("artifact_destination_denied")
    return url


async def artifact_bytes(
    transport: Transport, doc: ProviderDocument, kind: Literal["xml", "pdf"]
) -> bytes:
    url = _target(doc, kind)
    status, mime, raw = await transport.request("GET", url, authenticated=False)
    if status != 200 or not raw or len(raw) > MAX_BODY:
        raise FiscalProviderError("artifact_unavailable")
    if kind == "pdf":
        if (
            mime not in {"application/pdf", "application/octet-stream"}
            or not raw.startswith(b"%PDF-")
            or b"%%EOF" not in raw[-1024:]
        ):
            raise FiscalProviderError("artifact_invalid")
    else:
        if mime not in {"application/xml", "text/xml", "application/octet-stream"}:
            raise FiscalProviderError("artifact_invalid")
        parser = etree.XMLParser(
            resolve_entities=False, load_dtd=False, no_network=True, huge_tree=False
        )
        try:
            root = etree.fromstring(raw, parser=parser)
            if (
                root.getroottree().docinfo.doctype
                or etree.QName(root).localname != "ECF"
                or len(root.findall("{http://www.w3.org/2000/09/xmldsig#}Signature")) != 1
            ):
                raise ValueError
            for parent, leaf, wanted in (
                ("IdDoc", "eNCF", doc.number),
                ("Emisor", "RNCEmisor", doc.issuer),
            ):
                nodes = root.xpath(
                    "./*[local-name()='Encabezado']/*[local-name()=$p]/*[local-name()=$l]",
                    p=parent,
                    l=leaf,
                )
                if len(nodes) != 1 or len(nodes[0]) or nodes[0].text != wanted:
                    raise ValueError
        except (etree.LxmlError, ValueError):
            raise FiscalProviderError("artifact_invalid") from None
    return raw
