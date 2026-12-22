"""When a document is not this Business's, or not of its saved type: the rule
as a table, and what the server sends for it."""

from __future__ import annotations

from itertools import product

import pytest
from argus.domain.business.contracts.dossier import DetailReadiness
from argus.domain.business.document_type import Party, SideProblem, side_problem
from argus.domain.business.fiscal_identity import NCF_TYPES, taxpayer_id_validity
from argus.domain.business.rnc_registry import UnknownRncRegistry
from argus.domain.ingestion.documents.dgii_qr import parse_dgii_url

from tests.dgii_qr_support import URL
from tests.tax_id_support import business_cedula, business_rnc

KINDS = ("rnc", "cedula")
OWN = {"rnc": business_rnc(), "cedula": business_cedula()}
OTHER = {"rnc": business_rnc(), "cedula": business_cedula()}
THIRD = {"rnc": business_rnc(), "cedula": business_cedula()}
#: The right length with a check digit that does not hold.
MISREAD = {
    kind: digits[:-1] + str((int(digits[-1]) + 1) % 10) for kind, digits in OTHER.items()
}
#: The Business's own number with one digit read wrong.
OWN_MISREAD = {
    kind: digits[:3] + str((int(digits[3]) + 1) % 10) + digits[4:]
    for kind, digits in OWN.items()
}
NUMBERS = {"own": OWN, "other": OTHER, "own_misread": OWN_MISREAD}


def _code(code: str) -> str:
    return code + "0" * (7 if code.startswith("B") else 9) + "1"


def _judged(  # noqa: ANN202
    document_type: str,
    code: str | None,
    issuer: tuple[str | None, str | None],
    buyer: tuple[str | None, str | None],
    *,
    own: str | None,
    qr: bool,
    names: tuple[str | None, str | None] = ("Emisor", "Comprador"),
):
    """The rule over each side's two numbers: the QR's and the printed one."""

    return side_problem(
        document_type,
        number=code,
        printed=(Party(names[0], issuer[1]), Party(names[1], buyer[1])),
        qr=parse_dgii_url(URL).model_copy(
            update={"rnc_emisor": issuer[0] or "", "rnc_comprador": buyer[0]}
        )
        if qr
        else None,
        business_tax_id=own,
    )


#: How a document can show one number: what its QR carries, what the read printed.
EVIDENCE = {
    "qr_only": lambda number, third: (number, None),
    "print_only": lambda number, third: (None, number),
    "both_agree": lambda number, third: (number, number),
    "qr_has_it_print_differs": lambda number, third: (number, number and third),
    "print_has_it_qr_differs": lambda number, third: (number and third, number),
}


def _reason(  # noqa: ANN202
    document_type, code, issuer, buyer, evidence, kind, own="own"
) -> str | None:
    def side(who: str | None) -> tuple[str | None, str | None]:
        return EVIDENCE[evidence](who and NUMBERS[who][kind], THIRD[kind])

    found = _judged(
        document_type,
        code,
        side(issuer),
        side(buyer),
        own=own and OWN[kind],
        qr=evidence != "print_only",
    )
    return found.reason if found else None


#: type, issuer, buyer, reason, for every code the seller issues. A side holds
#: the Business, somebody else, or nothing.
ORDINARY = [
    ("recibo", "other", "own", None),
    ("recibo", "own", "own", None),
    ("recibo", None, "own", None),
    ("recibo", "own", "other", "looks_like_sale"),
    ("recibo", "own", None, "looks_like_sale"),
    ("recibo", "other", "other", "made_out_to_other"),
    ("recibo", None, "other", "made_out_to_other"),
    ("recibo", "other", None, None),
    ("recibo", None, None, None),
    ("venta", "own", "other", None),
    ("venta", "own", "own", None),
    ("venta", "own", None, None),
    ("venta", "other", "own", "looks_like_purchase"),
    ("venta", None, "own", "looks_like_purchase"),
    ("venta", "other", "other", "issued_by_other"),
    ("venta", "other", None, "issued_by_other"),
    ("venta", None, "other", None),
    ("venta", None, None, None),
]


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("evidence", EVIDENCE)
@pytest.mark.parametrize("code", [_code("B01"), _code("E31"), _code("B02"), None, "B01"])
@pytest.mark.parametrize("document_type,issuer,buyer,reason", ORDINARY)
def test_a_document_its_seller_issues_against_the_side_the_business_is_on(
    document_type, issuer, buyer, reason, code, evidence, kind
):
    assert _reason(document_type, code, issuer, buyer, evidence, kind) == reason


BUYER_CODES = tuple(code for code, allows in NCF_TYPES.items() if allows.buyer_issued)
#: The buyer-issued codes that name a seller, which a read may print as the issuer.
SELLER_CODES = ("B11", "E41")

#: issuer, buyer, the reason with a QR and without one, for a purchase on a
#: code the buyer issues.
BUYER_ISSUED = [
    ("own", "other", None, None),
    ("own", None, None, None),
    ("other", "own", "issued_by_other", None),
    ("other", "other", "issued_by_other", "issued_by_other"),
    ("other", None, "issued_by_other", "issued_by_other"),
    (None, "own", None, None),
    (None, "other", None, None),
    (None, None, None, None),
]


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("evidence", EVIDENCE)
@pytest.mark.parametrize("code", BUYER_CODES)
@pytest.mark.parametrize("issuer,buyer,with_qr,without", BUYER_ISSUED)
def test_a_purchase_on_a_code_the_buyer_issues(
    issuer, buyer, with_qr, without, code, evidence, kind
):
    expected = with_qr if evidence != "print_only" else without
    if evidence == "print_only" and kind == "cedula" and code in SELLER_CODES:
        # The read may have put the seller, a person, on the issuer's side.
        expected = None
    assert _reason("recibo", _code(code), issuer, buyer, evidence, kind) == expected


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("buyer", ["other", "own", None])
@pytest.mark.parametrize("code", BUYER_CODES)
def test_a_misread_of_the_business_as_the_issuer_is_nobody_else(code, buyer, kind):
    """The print alone, and beside a QR that names the Business."""

    assert (
        _reason("recibo", _code(code), "own_misread", buyer, "print_only", kind) is None
    )
    printed = (OWN[kind], OWN_MISREAD[kind])
    shown = buyer and NUMBERS[buyer][kind]
    assert (
        _judged("recibo", _code(code), printed, (shown, shown), own=OWN[kind], qr=True)
        is None
    )


def _slip(own, misread) -> tuple[str, str]:  # noqa: ANN001
    """A Business number, and one way a read can misprint it that still passes
    a check digit."""

    for digits in iter(own, None):
        for shown in misread(digits):
            valid = taxpayer_id_validity(shown, UnknownRncRegistry()) == "valid"
            if valid and shown != digits:
                return digits, shown


SLIPS = {
    "one_digit_wrong": _slip(
        business_rnc,
        lambda own: (
            own[:at] + d + own[at + 1 :] for at in range(9) for d in "0123456789"
        ),
    ),
    "cut_short": _slip(business_cedula, lambda own: (own[:9], own[2:])),
    "run_on_into_a_phone": _slip(business_rnc, lambda own: (own + "80", own + "82")),
}
#: Where a purchase or a sale looks for the Business, and so finds somebody else.
SLIP_SIDES = [
    ("recibo", _code("B01"), "buyer", "made_out_to_other"),
    ("venta", _code("B01"), "issuer", "issued_by_other"),
    ("recibo", _code("B13"), "issuer", "issued_by_other"),
    ("recibo", _code("E41"), "issuer", "issued_by_other"),
]


@pytest.mark.parametrize("slip", SLIPS)
@pytest.mark.parametrize("document_type,code,side,reason", SLIP_SIDES)
def test_a_printed_misread_of_the_business_is_nobody_else(
    document_type, code, side, reason, slip
):
    """Not even when it passes a check digit. A QR's number still counts, and
    never takes the name printed beside the misread."""

    own, shown = SLIPS[slip]

    def judged(stated: str | None, *, qr: bool):  # noqa: ANN202
        sides = {"issuer": (None, None), "buyer": (None, None), side: (stated, shown)}
        return _judged(document_type, code, **sides, own=own, qr=qr)

    assert judged(None, qr=False) is None
    assert judged(None, qr=True) is None
    assert judged(OTHER["rnc"], qr=True) == SideProblem(reason, Party(None, OTHER["rnc"]))
    # A QR is exact: the same digits there are somebody else's, name and all.
    name = {"issuer": "Emisor", "buyer": "Comprador"}[side]
    assert judged(shown, qr=True) == SideProblem(reason, Party(name, shown))


@pytest.mark.parametrize("slip", SLIPS)
@pytest.mark.parametrize(
    "document_type,misread,reason",
    [
        ("recibo", "issuer", "made_out_to_other"),
        ("venta", "buyer", "issued_by_other"),
    ],
)
def test_a_misread_never_puts_the_business_on_a_side(
    document_type, misread, reason, slip
):
    own, shown = SLIPS[slip]
    other = {"issuer": "buyer", "buyer": "issuer"}[misread]
    sides = {misread: (None, shown), other: (None, OTHER["rnc"])}

    found = _judged(document_type, _code("B01"), **sides, own=own, qr=False)

    assert found.reason == reason


@pytest.mark.parametrize("own", ["own", None])
@pytest.mark.parametrize("evidence", EVIDENCE)
@pytest.mark.parametrize("code", BUYER_CODES)
@pytest.mark.parametrize("issuer,buyer", product(("own", "other", None), repeat=2))
def test_a_sale_on_a_code_the_buyer_issues_is_always_named(
    issuer, buyer, code, evidence, own
):
    found = _reason("venta", _code(code), issuer, buyer, evidence, "rnc", own)
    assert found == "purchase_only_number"


@pytest.mark.parametrize("document_type", ["recibo", "venta"])
@pytest.mark.parametrize("code", [_code("B01"), _code("E31"), None])
@pytest.mark.parametrize("issuer,buyer", product(("other", None), repeat=2))
def test_a_business_with_no_number_is_on_no_side(document_type, code, issuer, buyer):
    assert _reason(document_type, code, issuer, buyer, "both_agree", "rnc", None) is None


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize(
    "document_type,named", [("recibo", "Comprador"), ("venta", "Emisor")]
)
@pytest.mark.parametrize(
    "qr,printed,shown,with_name",
    [
        (OTHER, {}, OTHER, True),
        ({}, OTHER, OTHER, True),
        (OTHER, OTHER, OTHER, True),
        (OTHER, THIRD, OTHER, False),
        (MISREAD, THIRD, THIRD, True),
        (OTHER, MISREAD, OTHER, False),
        (MISREAD, MISREAD, None, False),
        (MISREAD, {}, None, False),
        ({}, MISREAD, None, False),
        ({"rnc": "12345", "cedula": "0" * 11}, {}, None, False),
    ],
)
def test_the_other_party_is_the_first_valid_number_the_qrs_first(
    qr, printed, shown, with_name, document_type, named, kind
):
    """With the name printed beside that number, or beside no number at all."""

    side = (qr.get(kind), printed.get(kind))
    found = _judged(document_type, _code("E31"), side, side, own=OWN[kind], qr=True)
    name = named if with_name else None
    assert (found and found.party) == (shown and Party(name, shown[kind]))


@pytest.mark.parametrize(
    "document_type,side,reason",
    [("recibo", "buyer", "made_out_to_other"), ("venta", "issuer", "issued_by_other")],
)
@pytest.mark.parametrize(
    "beside,across",
    [
        (OWN["rnc"][:8], None),
        (OWN["rnc"][1:], None),
        (OWN["rnc"] + "7", None),
        ("7" + OWN["rnc"], None),
        (None, OWN_MISREAD["rnc"]),
        (None, OWN["rnc"][:8]),
        (None, THIRD["rnc"]),
        (None, MISREAD["rnc"]),
    ],
    ids=[
        "cut_end",
        "cut_start",
        "digit_after",
        "digit_before",
        "named_twice",
        "named_twice_cut",
        "another_party_named_twice",
        "another_party_named_twice_misread",
    ],
)
def test_the_business_name_never_stands_beside_another_number(
    beside, across, document_type, side, reason
):
    """The QR names one party where the print names another: beside its number
    as a read gave it, or with no number and that number across the document."""

    sides = {
        "issuer": (None, across),
        "buyer": (None, across),
        side: (OTHER["rnc"], beside),
    }
    names = ("Colmado José SRL", "COLMADO JOSE SRL" if across else "Comprador")
    if side == "buyer" and not across:
        names = ("Emisor", "Colmado José SRL")
    found = _judged(
        document_type, _code("B01"), **sides, own=OWN["rnc"], qr=True, names=names
    )

    assert found == SideProblem(reason, Party(None, OTHER["rnc"]))


@pytest.mark.parametrize("across", [OTHER["rnc"], None], ids=["same_number", "no_number"])
def test_a_name_printed_twice_stays_when_no_number_beside_it_is_another(across):
    issuer, buyer = (None, across), (OTHER["rnc"], None)
    found = _judged(
        "recibo",
        _code("B01"),
        issuer,
        buyer,
        own=OWN["rnc"],
        qr=True,
        names=("COLMADO JOSE SRL", "Colmado José SRL"),
    )
    assert found.party == Party("Colmado José SRL", OTHER["rnc"])


@pytest.mark.parametrize(
    "document_type,code,reason",
    [
        ("recibo", _code("E31"), None),
        ("venta", _code("E31"), None),
        ("recibo", _code("E41"), None),
        ("venta", _code("E41"), "purchase_only_number"),
        ("venta", _code("B11"), "purchase_only_number"),
    ],
)
def test_a_draft_that_kept_no_printed_parties_answers_for_its_code_alone(
    document_type, code, reason
):
    """Its print could still name the Business where its QR does not."""

    found = side_problem(
        document_type,
        number=code,
        printed=None,
        qr=parse_dgii_url(URL).model_copy(
            update={"rnc_emisor": OTHER["rnc"], "rnc_comprador": THIRD["rnc"]}
        ),
        business_tax_id=OWN["rnc"],
    )
    assert (found and found.reason) == reason


def test_a_party_with_no_printed_name_is_its_number_alone():
    side = (None, OTHER["rnc"])
    found = _judged(
        "recibo", _code("B01"), side, side, own=OWN["rnc"], qr=False, names=(None, None)
    )
    assert found.party == Party(None, OTHER["rnc"])


def test_printed_dashes_change_neither_side():
    dashed = {
        name: f"{digits[0]}-{digits[1:3]}-{digits[3:8]}-{digits[8]}"
        for name, digits in (("own", OWN["rnc"]), ("other", OTHER["rnc"]))
    }

    def judged(buyer: str, own: str):  # noqa: ANN202
        return _judged(
            "recibo", _code("B01"), (None, None), (None, buyer), own=own, qr=False
        )

    assert judged(dashed["own"], OWN["rnc"]) is None
    assert judged(OWN["rnc"], dashed["own"]) is None
    assert judged(dashed["other"], OWN["rnc"]).party.tax_id == OTHER["rnc"]


@pytest.mark.parametrize(
    "printed_issuer,printed_buyer,name",
    [
        (OTHER, {}, "Emisor"),
        (THIRD, OTHER, "Comprador"),
        (THIRD, {}, None),
        ({}, {}, None),
    ],
)
def test_a_name_on_a_buyer_issued_document_belongs_to_the_number_beside_it(
    printed_issuer, printed_buyer, name
):
    """The read may print the seller as the issuer: the QR's issuer never
    takes the seller's name."""

    found = _judged(
        "recibo",
        _code("E41"),
        (OTHER["rnc"], printed_issuer.get("rnc")),
        (None, printed_buyer.get("rnc")),
        own=OWN["rnc"],
        qr=True,
    )
    assert (found.reason, found.party) == ("issued_by_other", Party(name, OTHER["rnc"]))


@pytest.mark.parametrize(
    "side,sent",
    [
        (
            SideProblem("made_out_to_other", Party("Ejemplo SRL", OTHER["rnc"])),
            {"field": None, "party": {"name": "Ejemplo SRL", "tax_id": OTHER["rnc"]}},
        ),
        (
            SideProblem("issued_by_other", Party(None, OTHER["cedula"])),
            {"field": None, "party": {"name": None, "tax_id": OTHER["cedula"]}},
        ),
        (SideProblem("looks_like_sale"), {"field": "document_type"}),
        (SideProblem("looks_like_purchase"), {"field": "document_type"}),
        (SideProblem("purchase_only_number"), {"field": "document_type"}),
    ],
    ids=lambda value: value.reason if isinstance(value, SideProblem) else "",
)
def test_only_a_reason_that_says_somebody_else_sends_the_party(side, sent):
    gaps = (side.reason, "missing_rnc")
    reasons = DetailReadiness.from_codes((), gaps, side).model_dump(mode="json")[
        "reasons"
    ]

    assert reasons[side.reason] == {
        **sent,
        "words": f"business.dossier.gap.{side.reason}.title",
    }
    assert "party" not in reasons["missing_rnc"]
