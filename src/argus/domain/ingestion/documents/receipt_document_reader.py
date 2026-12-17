"""The measured receipt-bundle variant of the existing document read."""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime
from functools import lru_cache
from itertools import combinations

from pydantic import ConfigDict, Field, model_validator

from argus.domain.document_geometry import (
    MAX_DOCUMENT_PAGES,
    ReceiptArea,
)
from argus.domain.ingestion.documents.dgii_qr import read_dgii_qr, with_qr
from argus.domain.ingestion.documents.models import (
    DocumentExtractionError,
    ExtractedObservation,
    ExtractionResult,
    ObservationRow,
    ReceiptDetails,
    ReceiptDocumentEvidence,
    _Frozen,
)
from argus.domain.ingestion.documents.preparation import PreparedDocument, crop_image

# Changes against the normal reader prompt; all shared instructions stay there.
_PROMPT_CHANGES = (
    (
        'or invoice (factura, comprobante fiscal).\n',
        'or invoice (factura, comprobante fiscal). One file can hold several receipts.\n',
    ),
    (
        (
            '2. Record the purchase. A readable receipt that supports a purchase must include\n'
            '   exactly one purchase in observations, alongside receipt details. Use its printed\n'
            '   final paid total and only the date, currency and direction the source supports.\n'
            '   The purchase date is the issue date from step 5. Receipt details supplement this\n'
            '   observation; they do not replace it. Never create separate transactions for\n'
        ),
        (
            '   Count the receipts. A file can also hold several different receipts: several\n'
            '   papers on one page, or papers on different pages. Each receipt is one sale. It\n'
            '   ends with its own total, and it normally has its own header, fiscal number and\n'
            '   date. Pieces of one receipt continue each other and share one total. One\n'
            '   receipt with many item lines is ONE receipt. A second sale printed further\n'
            '   down the same paper, with its own total, is its own receipt. Two papers that\n'
            '   print exactly the same values are TWO receipts when both are visible. Never\n'
            '   merge them. A receipt paper you can see but cannot read still counts.\n'
            '   Set receipt_count to the number of different receipts in the file. Return one\n'
            '   entry in receipts for each, in reading order, and no entry for anything else.\n'
            '\n'
            "   Mark each receipt's area. In its entry, page is the 1-based source page that\n"
            '   holds the receipt. box is the rectangle around the whole receipt as visible on\n'
            '   that page, with nothing of another receipt inside: y_min, x_min, y_max and\n'
            '   x_max, each from 0 to 1000, where 0 is the top or left edge of the page image\n'
            '   and 1000 is the bottom or right edge.\n'
            '\n'
            "   Keep each receipt's values apart. Steps 2 to 8 apply to each receipt on its\n"
            "   own. Every value in a receipt's entry must be printed inside that receipt's\n"
            '   own box. A value you cannot tie to that box is null. Never copy a value from\n'
            '   another receipt, even one from the same business. Never copy a value from a\n'
            '   page header, cover sheet, stamp or note outside the receipt. When a receipt is\n'
            '   cut by the page edge, torn, covered or smudged, the values on the missing part\n'
            '   are null. Never complete them from another receipt and never calculate them.\n'
            '\n'
            '2. Record the purchase. Each readable receipt that supports a purchase must include\n'
            '   exactly one purchase in observations, alongside its entry in receipts. Use its\n'
            '   printed final paid total and only the date, currency and direction the source\n'
            '   supports. The purchase date is the issue date from step 5. The receipt entry\n'
            '   supplements this observation; it does not replace it. Give the entry the page\n'
            '   and row of its purchase observation. Never create separate transactions for\n'
        ),
    ),
    (
        '     do not make a receipt incomplete. Return the items you can read.\n',
        (
            '     do not make a receipt incomplete. Return the items you can read.\n'
            '   - With several receipts, one receipt with a fiscal field visibly cut off or\n'
            '     unreadable makes complete=false.\n'
        ),
    ),
)


@lru_cache(maxsize=1)
def receipt_documents_prompt(original: str) -> str:
    for before, after in _PROMPT_CHANGES:
        if original.count(before) != 1:
            raise ValueError("The measured receipt documents prompt needs its original anchor")
        original = original.replace(before, after, 1)
    return original


class ReceiptBox(_Frozen):
    y_min: int = Field(ge=0, le=1000, description="Top edge, 0 to 1000 of the page height.")
    x_min: int = Field(ge=0, le=1000, description="Left edge, 0 to 1000 of the page width.")
    y_max: int = Field(ge=0, le=1000, description="Bottom edge, 0 to 1000 of the page height.")
    x_max: int = Field(ge=0, le=1000, description="Right edge, 0 to 1000 of the page width.")


class _ReceiptPlace(_Frozen):
    page: int = Field(
        ge=1,
        le=MAX_DOCUMENT_PAGES,
        description="1-based source page that holds this receipt. For a receipt that "
        "continues on a later page, the page where it starts.",
    )
    row: ObservationRow | None = Field(
        default=None,
        description="Row of this receipt's purchase observation on that page. Null when "
        "the receipt has no purchase observation.",
    )
    box: ReceiptBox = Field(
        description="Rectangle around this whole receipt as visible on its page, with "
        "nothing of another receipt inside.",
    )


class ReceiptRead(ReceiptDetails, _ReceiptPlace):
    """One receipt of the file: where it is, then today's receipt details, each
    value printed inside this receipt's own box or null."""


class ReceiptDocumentExtractionResult(_Frozen):
    model_config = ConfigDict(title="SplitExtractionResult")

    complete: bool = Field(
        strict=True,
        description="For a statement, false if any row or page is cut off, omitted or "
        "unreadable. For receipts, false only if a fiscal field (supplier RNC, NCF or "
        "e-NCF, issue date, printed ITBIS, total) of any receipt is visibly cut off or "
        "unreadable; cut, covered or faded item lines do not make it false.",
    )
    readable: bool = Field(strict=True)
    pages_read: tuple[int, ...] = Field(max_length=MAX_DOCUMENT_PAGES)
    observations: tuple[ExtractedObservation, ...] = Field(
        max_length=300,
        description="Financial evidence from the source. Include one source-supported "
        "purchase per receipt at its printed final paid total alongside its receipts "
        "entry, never separate item, tax, subtotal, tender or change transactions. "
        "Empty when unreadable or no financial observation is supported.",
    )
    receipt_count: int = Field(
        ge=0,
        description="Number of different receipts in the file. One receipt with many "
        "item lines is 1. Pieces of one receipt are 1. A statement or notice has 0.",
    )
    receipts: tuple[ReceiptRead, ...] = Field(
        max_length=300,
        description="One entry per receipt, in reading order. Empty when the file "
        "holds no receipt.",
    )

    @model_validator(mode="after")
    def _count(self) -> ReceiptDocumentExtractionResult:
        if len(self.receipts) != self.receipt_count:
            raise ValueError("receipt count does not match the entries")
        return self


def _details(read: ReceiptRead) -> ReceiptDetails:
    return ReceiptDetails.model_validate(read.model_dump(exclude={"page", "row", "box"}))


def _area(box: ReceiptBox) -> ReceiptArea | None:
    if box.x_min >= box.x_max or box.y_min >= box.y_max:
        return None
    return ReceiptArea(
        left=box.x_min / 1000, top=box.y_min / 1000,
        right=box.x_max / 1000, bottom=box.y_max / 1000,
    )


def _overlaps(a: ReceiptArea, b: ReceiptArea) -> bool:
    return (
        max(a.left, b.left) < min(a.right, b.right)
        and max(a.top, b.top) < min(a.bottom, b.bottom)
    )


def _areas(reads: tuple[ReceiptRead, ...]) -> list[ReceiptArea | None]:
    boxes = [_area(read.box) for read in reads]
    rejected = set()
    for (i, a), (j, b) in combinations(enumerate(boxes), 2):
        if a is not None and b is not None and reads[i].page == reads[j].page and _overlaps(a, b):
            rejected.update((i, j))
    return [None if i in rejected else box for i, box in enumerate(boxes)]


def document_evidence(
    read: ReceiptDocumentExtractionResult, prepared: PreparedDocument, observed_at: datetime
) -> tuple[ReceiptDocumentEvidence, ...]:
    observations: dict[tuple[int, int], list[ExtractedObservation]] = defaultdict(list)
    for row in read.observations:
        if row.evidence == "transaction":
            observations[row.page, row.row].append(row)
    claims = Counter((receipt.page, receipt.row) for receipt in read.receipts)
    found = []
    for entry, area in zip(read.receipts, _areas(read.receipts), strict=True):
        # Only the unique transaction on this receipt supplies side hints. All
        # printed facts still come from the receipt entry itself.
        matches = (
            observations.get((entry.page, entry.row), ())
            if entry.row is not None and claims[entry.page, entry.row] == 1 else ()
        )
        side = matches[0] if len(matches) == 1 else None
        qr = None
        if area is not None and prepared.images:
            try:
                pixels = crop_image(prepared.images[entry.page - 1], area)
            except DocumentExtractionError:
                area = None
            else:
                qr = read_dgii_qr((pixels,))
        found.append(ReceiptDocumentEvidence(
            page=entry.page, area=area, receipt=_details(entry),
            direction=side.direction if side else "unknown",
            kind_hint=side.kind_hint if side else "unknown",
            dgii_qr=qr, ecf_checks=with_qr(None, qr, observed_at),
        ))
    return tuple(found)


def ordinary_result(read: ReceiptDocumentExtractionResult) -> ExtractionResult:
    """No bundle: the normal projection reads just the one receipt or notice."""

    return ExtractionResult(
        readable=read.readable, complete=read.complete, pages_read=read.pages_read,
        observations=read.observations,
        receipt=_details(read.receipts[0]) if read.receipts else None,
    )
