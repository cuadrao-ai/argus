from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal
from importlib.resources import files
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from argus.domain.business.rnc_registry import RncRegistry

# How many digits each kind of filer tax id has, and the number that is none:
# all zeros. The app reads the same file.
_FILER_TAX_ID = json.loads(
    files("cuadrao_shared").joinpath("filer_tax_id.json").read_text("utf-8")
)
FILER_TAX_ID_LENGTH: dict[str, int] = _FILER_TAX_ID["digits"]
_ALL_ZEROS = re.compile(_FILER_TAX_ID["all_zeros"])
COUNTERPARTY_ID_LENGTH = {
    "1": FILER_TAX_ID_LENGTH["rnc"],
    "2": FILER_TAX_ID_LENGTH["cedula"],
}

_DIGIT_RUN = r"(?<![0-9])(?<![0-9][ -])[0-9](?:[ -]?[0-9]){{{}}}(?![ -]?[0-9])"
_PRINTED_RNC = re.compile(f"{_DIGIT_RUN.format(10)}|{_DIGIT_RUN.format(8)}")
_PRINTED_NCF = re.compile(
    r"(?<![A-Za-z0-9])[BE][0-9]{8,12}(?![A-Za-z0-9])", re.IGNORECASE
)


# The only characters that may sit right next to an identifier, besides one
# space. Anything else adjacent keeps the whole read.
EDGE_PUNCTUATION = frozenset(":,.;()[]/")


def _note_letter(char: str) -> bool:
    """A letter that may start a label or note after one space: any Unicode
    letter whose compatibility form holds no digit."""

    return unicodedata.category(char).startswith("L") and not any(
        part.isdigit() for part in unicodedata.normalize("NFKC", char)
    )


def _edge_clean(side: str) -> bool:
    """Whether the text next to a candidate, nearest character first, ends it.
    Clean is the string boundary, an EDGE_PUNCTUATION character, or one space
    of any kind (Unicode Zs, so a PDF's no-break space counts) followed by the string boundary, an EDGE_PUNCTUATION character or a
    letter. Every other neighbor keeps the read whole."""

    if not side or side[0] in EDGE_PUNCTUATION:
        return True
    if unicodedata.category(side[0]) != "Zs":
        return False
    return len(side) == 1 or side[1] in EDGE_PUNCTUATION or _note_letter(side[1])


def _isolated(value: str, match: re.Match[str]) -> str:
    """The matched token when both of its edges are clean and the pattern does
    not match again later in the read, otherwise the read. A second identifier
    anywhere after the first, whatever separates them, keeps the read whole.
    The token itself is returned exactly as printed."""

    if match.re.search(value, match.end()) is not None:
        return value
    before = value[: match.start()][::-1]
    after = value[match.end() :]
    if _edge_clean(before) and _edge_clean(after):
        return match.group(0)
    return value


def printed_rnc(value: str) -> str:
    """The RNC or cédula as printed, without label or note text around it.
    The token is the first 9 or 11 digit number with its printed dashes or
    spaces. Each edge must be the string boundary, one of ": , . ; ( ) [ ] /",
    or one space (any Unicode Zs, such as a no-break space) followed by the boundary, one of those characters or a
    letter. So
    "RNC 1-23-45678-9 (ficticio)" gives "1-23-45678-9", and a read whose number
    runs on ("1 131000002", "131000002 9", "131000002ñ") or has no such number
    is returned unchanged."""

    match = _PRINTED_RNC.search(value)
    return value if match is None else _isolated(value, match)


def printed_tax_id(value: str | None) -> str | None:
    """The tax ID a receipt read printed for one party, without label or note text."""

    printed = (value or "").strip()
    return printed_rnc(printed) if printed else None


def printed_ncf(value: str) -> str:
    """The NCF or e-CF number as printed, without label or note text around it.
    Same edge rule as printed_rnc. Characters are never padded, fixed or
    recased; a read with no clean B or E series token stays unchanged."""

    match = _PRINTED_NCF.search(value)
    return value if match is None else _isolated(value, match)


def identity_digits(value: str | None) -> str | None:
    """Digits only. Length is not decided here: a 9-digit RNC and an 11-digit
    cédula are both identities, and anything else is still the number we were given."""

    if value is None or re.fullmatch(r"[0-9 -]+", value) is None:
        return None
    digits = value.replace(" ", "").replace("-", "")
    return digits or None


def normalized_taxpayer_id(value: str | None) -> str | None:
    digits = identity_digits(value)
    if (
        digits is None
        or len(digits) not in set(FILER_TAX_ID_LENGTH.values())
        or _ALL_ZEROS.fullmatch(digits)
    ):
        return None
    return digits


def misread_of(value: str | None, tax_id: str) -> bool:
    """Whether a printed number is ``tax_id`` as a read can give it: whole, with
    one digit wrong, cut short, or run on into other digits."""

    printed = re.sub(r"\D", "", value or "")
    if len(printed) == len(tax_id):
        return sum(a != b for a, b in zip(printed, tax_id, strict=True)) <= 1
    return tax_id in printed or (printed in tax_id and 2 * len(printed) > len(tax_id))


def sale_buyer_identity(value: str | None, filer: str | None) -> str | None:
    """The filer's own tax identity cannot be the buyer on its sale."""
    own = normalized_taxpayer_id(filer)
    return None if own is not None and normalized_taxpayer_id(value) == own else value


def valid_foreign_id(value: str | None) -> bool:
    """The nonzero alphanumeric identity admitted by 607 ID type 3."""
    return (
        value is not None
        and re.fullmatch(r"[A-Z0-9]{1,11}", value) is not None
        and any(char in "123456789" for char in value)
    )


_FILER_TAX_ID_KIND = {length: kind for kind, length in FILER_TAX_ID_LENGTH.items()}
_COUNTERPARTY_ID_TYPE = {length: code for code, length in COUNTERPARTY_ID_LENGTH.items()}


def counterparty_id_type(value: str | None) -> str | None:
    """The Tipo Id an RNC or cédula states by its length: 1 for an RNC, 2
    for a cédula. None for any other number."""

    return _COUNTERPARTY_ID_TYPE.get(len(identity_digits(value) or ""))


def filer_tax_id(value: str, kind: str | None = None) -> tuple[str, str]:
    """A filer's tax id as its kind and digits. The length names the kind, as
    the two lengths never overlap. A stated kind must be the one the length names."""

    if kind is not None and kind not in FILER_TAX_ID_LENGTH:
        raise ValueError("tax_id_type")
    digits = identity_digits(value)
    if digits is None:
        raise ValueError("tax_id_not_digits")
    named = _FILER_TAX_ID_KIND.get(len(digits))
    if named is None or kind not in (None, named):
        raise ValueError("tax_id_length")
    if _ALL_ZEROS.fullmatch(digits):
        raise ValueError("tax_id_all_zero")
    return named, digits


def rnc_check_digit_ok(digits: str) -> bool:
    """Mod-11 over the first 8 digits. Weights 7, 9, 8, 6, 5, 4, 3, 2.
    Remainder 0 checks as 2, remainder 1 checks as 1, otherwise 11 minus the remainder."""

    if re.fullmatch(r"[0-9]{9}", digits) is None:
        return False
    weights = (7, 9, 8, 6, 5, 4, 3, 2)
    remainder = (
        sum(
            int(digit) * weight for digit, weight in zip(digits[:8], weights, strict=True)
        )
        % 11
    )
    expected = 2 if remainder == 0 else 1 if remainder == 1 else 11 - remainder
    return expected == int(digits[8])


def cedula_check_digit_ok(digits: str) -> bool:
    """Luhn over the 11 digits. The check digit is the last one."""

    if re.fullmatch(r"[0-9]{11}", digits) is None:
        return False
    total = 0
    for index, character in enumerate(reversed(digits)):
        number = int(character)
        if index % 2 == 1:
            number *= 2
            if number > 9:
                number -= 9
        total += number
    return total % 10 == 0


def taxpayer_id_validity(
    digits: str | None, registry: RncRegistry
) -> Literal["valid", "length", "check_digit"]:
    """An RNC or cédula with a bad check digit is valid only if listed."""

    kind = _FILER_TAX_ID_KIND.get(len(digits or ""))
    if digits is None or kind is None:
        return "length"
    check = rnc_check_digit_ok if kind == "rnc" else cedula_check_digit_ok
    if check(digits) or registry.lookup(digits) is not None:
        return "valid"
    return "check_digit"


def normalized_ncf(value: str | None) -> str | None:
    if value is None:
        return None
    normalized = value.strip().upper()
    return normalized if re.fullmatch(r"(?:B[0-9]{10}|E[0-9]{12})", normalized) else None


def document_identity(direction: str, taxpayer_id: str | None, ncf: str | None):
    number = normalized_ncf(ncf)
    if number is None:
        return None
    return (
        ("sale", number)
        if direction == "income"
        else ("purchase", normalized_taxpayer_id(taxpayer_id), number)
    )


NoteKind = Literal["credit", "debit"]


@dataclass(frozen=True)
class NcfType:
    """What a comprobante of one type allows."""

    #: The note it is, for a type that modifies another comprobante.
    note: NoteKind | None = None
    #: Issued to a final consumer.
    consumer_final: bool = False
    #: A purchase on it is a 606 line.
    purchase_606: bool = False
    #: A sale on it is a 607 line.
    sale_607: bool = False
    #: The buyer issues it for its own purchase.
    buyer_issued: bool = False
    #: The filer issues it for its own purchase, so the supplier is the filer.
    filer_is_supplier: bool = False
    #: A credit note on the 606 may modify it.
    credit_original: bool = False
    #: A purchase on it names the supplier's RNC or cédula.
    rnc_required: bool = False


#: Every comprobante type DGII defines, by its code: the series letter and the
#: two type digits. The one owner of what a number's type allows.
NCF_TYPES: dict[str, NcfType] = {
    "B01": NcfType(
        purchase_606=True, sale_607=True, credit_original=True, rnc_required=True
    ),
    "B02": NcfType(consumer_final=True, sale_607=True),
    "B03": NcfType(note="debit", purchase_606=True),
    "B04": NcfType(note="credit", purchase_606=True, sale_607=True),
    "B11": NcfType(purchase_606=True, buyer_issued=True),
    "B12": NcfType(),
    "B13": NcfType(purchase_606=True, buyer_issued=True, filer_is_supplier=True),
    "B14": NcfType(purchase_606=True, sale_607=True),
    "B15": NcfType(purchase_606=True, sale_607=True),
    "B16": NcfType(sale_607=True),
    "B17": NcfType(purchase_606=True, buyer_issued=True, filer_is_supplier=True),
    "E31": NcfType(purchase_606=True, credit_original=True),
    "E32": NcfType(consumer_final=True),
    "E33": NcfType(note="debit", purchase_606=True),
    "E34": NcfType(note="credit", purchase_606=True),
    "E41": NcfType(purchase_606=True, buyer_issued=True),
    "E43": NcfType(purchase_606=True, buyer_issued=True, filer_is_supplier=True),
    "E44": NcfType(purchase_606=True),
    "E45": NcfType(purchase_606=True),
    "E46": NcfType(),
    "E47": NcfType(purchase_606=True, buyer_issued=True, filer_is_supplier=True),
}


def ncf_code(value: str | None) -> str | None:
    """The type code of a well-formed number, B01 or E31, listed or not."""

    number = normalized_ncf(value)
    return number[:3] if number else None


def ncf_kind(value: str | None) -> NcfType | None:
    """What the number's type allows, or None for a malformed number or a
    code DGII does not define."""

    return NCF_TYPES.get(ncf_code(value) or "")


def self_billed(value: str | None) -> bool:
    """A purchase comprobante the filer issues for what someone else sold it."""

    kind = ncf_kind(value)
    return kind is not None and kind.buyer_issued and not kind.filer_is_supplier


def _type_digits(value: str | None) -> str | None:
    code = ncf_code(value)
    return code[1:] if code else None


def consumer_final(value: str | None) -> bool:
    """A comprobante issued to a final consumer."""

    kind = ncf_kind(value)
    return kind is not None and kind.consumer_final


def kept_off_606(value: str | None) -> bool:
    """A purchase comprobante the 606 never lists: a consumer-final one. The
    606 export, the purchase declaration and the month's figures read this."""

    return consumer_final(value)


#: The total from which the DGII wants the client of a consumer-final sale.
CONSUMER_FINAL_LIMIT = Decimal(250000)


def client_required(
    number: str | None,
    total: str | Decimal | None,
    *,
    original_sale: tuple[str | None, str | Decimal | None] | None = None,
) -> bool:
    """Whether a sale must name its buyer. Consumer-final sales under the DGII
    limit (or with no total yet) can be unnamed, as can a credit note for such
    a sale when the original is known."""

    if credit_note(number) and original_sale is not None:
        original_number, original_total = original_sale
        return client_required(original_number, original_total)
    return type_requires_client(ncf_code(number), total)


def type_requires_client(code: str | None, total: str | Decimal | None) -> bool:
    """The same rule for a sale of this type that has no number yet."""

    kind = NCF_TYPES.get(code or "")
    if kind is not None and kind.consumer_final:
        return total is not None and Decimal(total) >= CONSUMER_FINAL_LIMIT
    return True


#: The note each type is, read by its two digits alone in either series: B33
#: is a debit note too.
NOTE_KINDS: dict[str, NoteKind] = {
    code[1:]: kind.note for code, kind in NCF_TYPES.items() if kind.note
}
#: The types a 606 credit note may modify, by their two digits alone.
CREDIT_ORIGINALS = frozenset(
    code[1:] for code, kind in NCF_TYPES.items() if kind.credit_original
)


def note_kind(value: str | None) -> NoteKind | None:
    """The note a comprobante number names, or None for any other number."""

    return NOTE_KINDS.get(_type_digits(value) or "")


def credit_original(value: str | None) -> bool:
    """Whether a 606 credit note may modify this comprobante."""

    return _type_digits(value) in CREDIT_ORIGINALS


def credit_note(value: str | None) -> bool:
    return note_kind(value) == "credit"


def debit_note(value: str | None) -> bool:
    return note_kind(value) == "debit"
