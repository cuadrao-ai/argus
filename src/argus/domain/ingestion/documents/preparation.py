"""Bounded local decoding. Rendered pages and OCR intermediates are transient."""

from __future__ import annotations

import re
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass
from io import BytesIO
from math import ceil, floor
from pathlib import Path

from PIL import Image

from argus.domain.business.contracts.checks import DgiiQr
from argus.domain.document_geometry import ReceiptArea, ReceiptDocumentCrop
from argus.domain.ingestion.documents.config import (
    DocumentExtractionSettings,
    load_document_extraction_settings,
)
from argus.domain.ingestion.documents.dgii_qr import read_dgii_qr
from argus.domain.ingestion.documents.ecf_checks import EcfDocument, read_ecf
from argus.domain.ingestion.documents.models import DocumentExtractionError
from argus.domain.ingestion.documents.rebuilt import (
    MAX_PIXELS,
    MAX_TEXT_BYTES,
    image_pixels,
)
from argus.domain.ingestion.documents.rebuilt import (
    rebuild_image as _image,
)
from argus.domain.ingestion.documents.rebuilt import (
    run_capped as _run,
)
from argus.domain.ingestion.documents.tabular import (
    FLAT_MEDIA_TYPES,
    XML_MEDIA_TYPES,
    document_currency,
    flat_text,
    is_ecf,
)


@dataclass(frozen=True)
class PreparedDocument:
    pages: int
    images: tuple[bytes, ...]
    text: str | None = None
    #: The currency the source names for itself (a DGII e-CF: DOP), else None.
    document_currency: str | None = None
    #: The e-CF the source is, read once for the local checks; None otherwise.
    ecf: EcfDocument | None = None
    #: The DGII QR decoded from the page images; None when there is none.
    dgii_qr: DgiiQr | None = None


def email_image_budget(parts: Iterable[tuple[bytes, str]]) -> None:
    """All image attachments together share the existing single-image cap."""
    total = 0
    for content, media_type in parts:
        if media_type in ("image/png", "image/jpeg"):
            total += image_pixels(content, media_type)
            if total > MAX_PIXELS:
                raise DocumentExtractionError("document_email_limit")


def prepare_document(
    content: bytes,
    media_type: str,
    settings: DocumentExtractionSettings | None = None,
    *,
    rebuilt_image: bytes | None = None,
    crop: ReceiptDocumentCrop | None = None,
) -> PreparedDocument:
    return _prepare(
        content,
        media_type,
        settings or load_document_extraction_settings(),
        rebuilt_image=rebuilt_image,
        crop=crop,
    )


def source_pages(
    content: bytes, media_type: str, settings: DocumentExtractionSettings
) -> int:
    """Count using the reader's parser without rendering, OCR or a provider call."""
    return _prepare(content, media_type, settings, count_only=True).pages


def require_page_limit(pages: int, settings: DocumentExtractionSettings) -> None:
    if not 1 <= pages <= settings.max_pages:
        raise DocumentExtractionError("document_page_limit")


def _prepare(
    content: bytes,
    media_type: str,
    settings: DocumentExtractionSettings,
    *,
    count_only: bool = False,
    rebuilt_image: bytes | None = None,
    crop: ReceiptDocumentCrop | None = None,
) -> PreparedDocument:
    if not content:
        raise DocumentExtractionError("empty_document")
    if len(content) > settings.max_bytes:
        raise DocumentExtractionError("document_too_large")
    if crop is not None and media_type not in ("image/png", "image/jpeg", "application/pdf"):
        raise DocumentExtractionError("unsupported_media_type")
    if media_type == "message/rfc822":
        return _email(content, settings, count_only=count_only)
    if media_type in FLAT_MEDIA_TYPES:
        pages, text = flat_text(content, media_type)
        require_page_limit(pages, settings)
        if count_only:
            return PreparedDocument(pages, ())
        currency = document_currency(content, media_type)
        is_invoice = media_type in XML_MEDIA_TYPES and is_ecf(content)
        ecf = read_ecf(content) if is_invoice else None
        return PreparedDocument(pages, (), text, currency, ecf)
    if media_type in ("image/png", "image/jpeg"):
        if count_only:
            image_pixels(content, media_type)
            return PreparedDocument(1, ())
        image = (
            rebuilt_image if rebuilt_image is not None else _image(content, media_type)
        )
        if crop is not None:
            if crop.page != 1:
                raise DocumentExtractionError("invalid_document")
            image = crop_image(image, crop.area)
        return PreparedDocument(1, (image,), dgii_qr=read_dgii_qr((image,)))
    if media_type != "application/pdf":
        raise DocumentExtractionError("unsupported_media_type")
    if not content.startswith(b"%PDF-"):
        raise DocumentExtractionError("invalid_document")
    with tempfile.TemporaryDirectory(prefix="argus-document-") as temporary:
        root = Path(temporary)
        source = root / "source.pdf"
        source.write_bytes(content)
        info = root / "info.txt"
        _run(["pdfinfo", str(source)], info)
        if info.stat().st_size > MAX_TEXT_BYTES:
            raise DocumentExtractionError("invalid_document")
        metadata = info.read_text(errors="replace")
        if re.search(r"^Encrypted:\s+yes", metadata, re.MULTILINE):
            raise DocumentExtractionError("encrypted_document")
        match = re.search(r"^Pages:\s+(\d+)", metadata, re.MULTILINE)
        if not match:
            raise DocumentExtractionError("invalid_document")
        pages = int(match[1])
        require_page_limit(pages, settings)
        if count_only:
            return PreparedDocument(pages, ())
        if crop is not None and crop.page > pages:
            raise DocumentExtractionError("invalid_document")
        text = None
        if crop is None:
            text_path = root / "text.txt"
            _run(["pdftotext", "-layout", str(source), "-"], text_path)
            if text_path.stat().st_size > MAX_TEXT_BYTES:
                raise DocumentExtractionError("document_text_limit")
            text = text_path.read_text(errors="replace")
        images = []
        for page in (crop.page,) if crop is not None else range(1, pages + 1):
            prefix = root / f"page-{page}"
            _run(
                [
                    "pdftoppm",
                    "-f",
                    str(page),
                    "-l",
                    str(page),
                    "-singlefile",
                    "-scale-to",
                    "1600",
                    "-jpeg",
                    str(source),
                    str(prefix),
                ],
                root / "render.log",
            )
            rendered = prefix.with_suffix(".jpg")
            if rendered.stat().st_size > settings.max_bytes:
                raise DocumentExtractionError("document_too_large")
            image = _image(rendered.read_bytes(), "image/jpeg")
            images.append(crop_image(image, crop.area) if crop is not None else image)
        return PreparedDocument(
            len(images), tuple(images), text, dgii_qr=read_dgii_qr(images)
        )


def crop_image(page: bytes, area: ReceiptArea) -> bytes:
    """Only the bounded pixels enter the request, not the original page text."""

    with Image.open(BytesIO(page)) as source:
        width, height = source.size
        box = (
            ceil(area.left * width), ceil(area.top * height),
            floor(area.right * width), floor(area.bottom * height),
        )
        if box[0] >= box[2] or box[1] >= box[3]:
            raise DocumentExtractionError("invalid_document")
        output = BytesIO()
        source.crop(box).convert("RGB").save(output, format="JPEG")
        return output.getvalue()


def _email(
    content: bytes, settings: DocumentExtractionSettings, *, count_only: bool = False
) -> PreparedDocument:
    """An email is one document: its text is page 1, each attachment adds pages.

    Image pages keep the order of the attachments; text pages are labelled so the
    model can number what it read."""

    from argus.domain.ingestion.documents.email_source import parse_email

    parsed = parse_email(content)
    email_image_budget((part.content, part.media_type) for part in parsed.attachments)
    if not parsed.readable:
        raise DocumentExtractionError(
            "unsupported_email_attachment" if parsed.skipped else "empty_document"
        )
    pages, images, texts = 1, [], []
    currency, ecf = None, None
    if parsed.text.strip():
        texts.append("Page 1 (email message text):\n" + parsed.text)
    for part in parsed.attachments:
        if count_only:
            pages += source_pages(part.content, part.media_type, settings)
        elif part.media_type in ("image/png", "image/jpeg"):
            pages += 1
            images.append(_image(part.content, part.media_type))
        elif part.media_type == "application/pdf":
            nested = prepare_document(part.content, "application/pdf", settings)
            images.extend(nested.images)
            if nested.text and nested.text.strip():
                texts.append(
                    f"Pages {pages + 1} to {pages + nested.pages} (attachment "
                    f"{part.filename!r} PDF text):\n{nested.text}"
                )
            pages += nested.pages
        elif part.media_type in FLAT_MEDIA_TYPES:
            count, text = flat_text(part.content, part.media_type)
            currency = currency or document_currency(part.content, part.media_type)
            if ecf is None and part.media_type in XML_MEDIA_TYPES:
                ecf = read_ecf(part.content)
            texts.append(
                f"Attachment {part.filename!r}, starting at page {pages + 1}:\n{text}"
            )
            pages += count
        require_page_limit(pages, settings)
    if count_only:
        return PreparedDocument(pages, ())
    if parsed.skipped:
        texts.append(
            "Parts not read: "
            + "; ".join(
                f"{part.filename} ({part.media_type}, {part.reason})"
                for part in parsed.skipped
            )
        )
    text = "\n\n".join(texts)
    if len(text.encode("utf-8")) > MAX_TEXT_BYTES:
        raise DocumentExtractionError("document_text_limit")
    return PreparedDocument(
        pages, tuple(images), text or None, currency, ecf, read_dgii_qr(images)
    )


def join_documents(
    first: PreparedDocument,
    second: PreparedDocument,
    settings: DocumentExtractionSettings | None = None,
) -> PreparedDocument:
    """Two files of one receipt as one document, the way an email with
    attachments is one: the first file's pages, then the second's, under the
    one page limit. Text pages are labelled so the model can number what it read."""

    pages = first.pages + second.pages
    require_page_limit(pages, settings or load_document_extraction_settings())
    text = "\n\n".join(
        f"Pages {start} to {start + part.pages - 1} (file text):\n{part.text}"
        for start, part in ((1, first), (first.pages + 1, second))
        if part.text and part.text.strip()
    )
    if len(text.encode("utf-8")) > MAX_TEXT_BYTES:
        raise DocumentExtractionError("document_text_limit")
    images = first.images + second.images
    return PreparedDocument(
        pages,
        images,
        text or None,
        first.document_currency or second.document_currency,
        first.ecf or second.ecf,
        read_dgii_qr(images),
    )


def validate_source(content: bytes, media_type: str) -> None:
    """Validate bounded capture without requiring extraction tools or credentials.

    An image is judged from its header in the capped child: size, frame count
    and format. The full decode happens once, when the receipt is read, and a
    body that fails it settles as an invalid document there."""
    if not content:
        raise DocumentExtractionError("document_empty")
    if len(content) > load_document_extraction_settings().max_bytes:
        raise DocumentExtractionError("document_too_large")
    if media_type == "message/rfc822":
        from argus.domain.ingestion.documents.email_source import parse_email

        parsed = parse_email(content)
        email_image_budget((part.content, part.media_type) for part in parsed.attachments)
        if not parsed.readable:
            raise DocumentExtractionError(
                "unsupported_email_attachment" if parsed.skipped else "empty_document"
            )
        for part in parsed.attachments:
            validate_source(part.content, part.media_type)
    elif media_type in FLAT_MEDIA_TYPES:
        flat_text(content, media_type)
    elif media_type in ("image/jpeg", "image/png"):
        image_pixels(content, media_type)
    elif media_type == "application/pdf":
        if not content.startswith(b"%PDF-"):
            raise DocumentExtractionError("invalid_document")
    else:
        raise DocumentExtractionError("unsupported_media_type")
