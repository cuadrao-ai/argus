"""The number agrees with its document (#2865). The document's number is the
receipt QR's e-NCF, or with no QR the reader's original value. Only another
comprobante type is a flag: other digits of the same type are a fix. Against
the QR the flag holds the record off the 606; against the read an accept over
it clears it. A record typed by hand has one witness and is never flagged."""

from __future__ import annotations

from dataclasses import replace
from urllib.parse import urlencode
from uuid import uuid4

import pytest
from argus.domain.business.bandeja_group import CONFIRMABLE, group_of, listo_gaps
from argus.domain.business.contracts.facts import BusinessFacts, FiscalFacts, Known
from argus.domain.business.dgii_line import hard_rejects, missing_items
from argus.domain.business.review_flags import (
    NumberWitness,
    ncf_type_flag,
    read_number,
    review_flags,
)
from argus.domain.ingestion.documents.dgii_qr import parse_dgii_url
from faker import Faker

from tests.business.test_bandeja_group import LISTO
from tests.dgii.test_606_review_and_rnc import MapRegistry, codes, one, purchase
from tests.tax_id_support import fake_rnc

fake = Faker()
fake.seed_instance(2865)
SOURCE = (uuid4(),)


def number(code: str) -> str:
    return code + fake.numerify("#" * (8 if code.startswith("B") else 10))


def qr(encf: str):
    query = urlencode(
        {
            "RncEmisor": fake_rnc(fake),
            "ENCF": encf,
            "MontoTotal": "1180.00",
            "CodigoSeguridad": "AbC123",
        }
    )
    return parse_dgii_url(f"https://fc.dgii.gov.do/eCF/ConsultaTimbreFC?{query}")


def with_number(value: str, *, field: str = "ecf") -> BusinessFacts:
    fact = Known(value=value, origin="owner_stated", source_ids=SOURCE)
    return BusinessFacts(fiscal=FiscalFacts(**{field: fact}))


def flag_of(value: str | None, witness: NumberWitness):
    found = ncf_type_flag(value, witness)
    return None if found is None else (found.code, found.field, found.confirm)


class TestOwner:
    def test_another_type_than_the_qr_is_a_confirm_flag(self):
        assert flag_of(number("E31"), NumberWitness(qr=qr(number("E32")))) == (
            "ncf_type_differs",
            "ncf",
            True,
        )

    def test_another_type_than_the_read_is_a_plain_flag(self):
        assert flag_of(number("E32"), NumberWitness(read=number("E31"))) == (
            "ncf_type_differs",
            "ncf",
            False,
        )

    @pytest.mark.parametrize("code", ["E31", "E32", "E33", "E34"])
    def test_other_digits_of_the_same_type_raise_nothing(self, code):
        assert flag_of(number(code), NumberWitness(qr=qr(number(code)))) is None
        assert flag_of(number(code), NumberWitness(read=number(code))) is None

    def test_the_qr_is_the_witness_whenever_the_receipt_has_one(self):
        shown = number("E31")
        witnessed = NumberWitness(qr=qr(number("E31")), read=number("E32"))
        contradicted = NumberWitness(qr=qr(number("E32")), read=shown)
        assert flag_of(shown, witnessed) is None
        assert flag_of(shown, contradicted) == ("ncf_type_differs", "ncf", True)

    def test_another_series_is_another_type(self):
        assert flag_of(number("B01"), NumberWitness(qr=qr(number("E31")))) is not None

    @pytest.mark.parametrize(
        "shown", [None, "", "E3100", "NOT-AN-NCF"], ids=["none", "blank", "short", "text"]
    )
    def test_a_number_with_no_type_is_left_to_its_own_flags(self, shown):
        witness = NumberWitness(qr=qr(number("E32")), read=number("E32"))
        assert flag_of(shown, witness) is None

    def test_a_read_with_no_type_witnesses_nothing(self):
        assert flag_of(number("E31"), NumberWitness(read="E3100")) is None

    def test_a_record_typed_by_hand_has_one_witness_and_no_flag(self):
        assert flag_of(number("E31"), NumberWitness()) is None


class TestReviewFlags:
    def test_the_flag_joins_the_records_review_flags(self):
        facts = with_number(number("E31"))
        flags = review_flags(facts, witness=NumberWitness(qr=qr(number("E32"))))
        assert [(flag.code, flag.confirm) for flag in flags] == [("ncf_type_differs", True)]

    def test_an_ncf_is_judged_like_an_e_cf(self):
        facts = with_number(number("B01"), field="ncf")
        flags = review_flags(facts, witness=NumberWitness(read=number("B02")))
        assert [(flag.code, flag.confirm) for flag in flags] == [("ncf_type_differs", False)]

    def test_with_no_witness_nothing_is_flagged(self):
        assert review_flags(with_number(number("E31"))) == ()

    def test_a_new_edit_to_the_number_is_judged_again(self):
        witness = NumberWitness(qr=qr(number("E31")))
        wrong = review_flags(with_number(number("E32")), witness=witness)
        fixed = review_flags(with_number(number("E31")), witness=witness)
        assert [flag.code for flag in wrong] == ["ncf_type_differs"]
        assert fixed == ()


def revision(actor_kind, value, origin="extracted", field="ecf"):
    fiscal = {} if value is None else {field: {"state": "known", "value": value, "origin": origin}}
    return actor_kind, fiscal


class TestReadNumber:
    def test_the_readers_value_is_the_read_number(self):
        read = number("E31")
        assert read_number([revision("extractor", read)]) == read

    def test_a_persons_value_is_never_the_read(self):
        read = number("E31")
        history = [
            revision("extractor", read),
            revision("member", number("E32"), "owner_stated"),
            revision("extractor", number("E32"), "owner_stated"),
        ]
        assert read_number(history) == read

    def test_a_later_read_replaces_an_earlier_one(self):
        later = number("B01")
        history = [
            revision("extractor", number("E31")),
            revision("extractor", later, field="ncf"),
        ]
        assert read_number(history) == later

    def test_a_record_no_reader_wrote_has_no_read(self):
        assert read_number([]) is None
        assert read_number([revision("member", number("E31"), "owner_stated")]) is None
        assert read_number([revision("extractor", None)]) is None


class TestBandeja:
    @pytest.mark.parametrize("against", ["qr", "read"])
    def test_an_open_draft_with_the_flag_needs_attention_and_may_be_accepted_over_it(
        self, against
    ):
        other = number("E32")
        witness = NumberWitness(qr=qr(other)) if against == "qr" else NumberWitness(read=other)
        draft = replace(LISTO, flags=(ncf_type_flag(number("E31"), witness),))
        assert listo_gaps(draft) == ("review_flag",)
        assert "review_flag" in CONFIRMABLE
        row = {"status": "saved", "draft_id": draft.draft_id, "version": draft.version}
        assert group_of(row, draft)["group"] == "attention"


def with_ecf(record, value: str, witness: str | None):
    fiscal = record.facts.fiscal.model_copy(
        update={"ecf": record.facts.fiscal.ncf.model_copy(update={"value": value})}
    )
    return replace(
        record,
        facts=record.facts.model_copy(update={"fiscal": fiscal}),
        dgii_qr=qr(witness) if witness else None,
    )


class TestThe606:
    def test_a_number_of_another_type_than_its_qr_holds_the_606_line(self):
        record = with_ecf(purchase(), number("E31"), number("E32"))
        found = hard_rejects(record, MapRegistry({}))
        assert [(issue["code"], issue["field"]) for issue in found] == [
            ("fiscal_ncf_type_differs", "ncf")
        ]
        assert missing_items(record, found) == ("invalid_ncf",)
        assert "fiscal_ncf_type_differs" in codes(one(record))

    def test_other_digits_of_the_qrs_type_keep_the_606_line(self):
        record = with_ecf(purchase(), number("E31"), number("E31"))
        assert hard_rejects(record, MapRegistry({})) == []
        assert "fiscal_ncf_type_differs" not in codes(one(record))

    def test_with_no_qr_the_606_line_is_kept(self):
        record = with_ecf(purchase(), number("E31"), None)
        assert hard_rejects(record, MapRegistry({})) == []


class TestTheBandejaList:
    """The receipt list judges each open draft with its own QR and read."""

    @pytest.fixture
    def standing(self, monkeypatch):
        from types import SimpleNamespace

        from argus.domain.business.actions import listos
        from argus.domain.business.contracts.facts import BusinessResolution

        def judged(facts, *, dgii_qr=None, read=None):
            event = SimpleNamespace(
                id=str(uuid4()),
                state="open",
                version=2,
                resolution={
                    "business": BusinessResolution(facts=facts, dgii_qr=dgii_qr).model_dump(
                        mode="json"
                    )
                },
            )
            stubs = {
                "review_questions": lambda tx, ids: {},
                "attachment_reads": lambda tx, ids, *, live_siblings=False: dict.fromkeys(
                    ids, "finished"
                ),
                "_upload_years": lambda tx, ids: {},
                "read_numbers": lambda tx, ids: {event.id: read},
                "repeated_comprobantes": lambda tx, events: {},
                "record_context": lambda tx: SimpleNamespace(accounts=()),
                "rnc_registry": lambda tx: None,
                "workflow_blockers": lambda *args: ([], ()),
                "email_draft_standings": lambda *args, **more: {},
            }
            for name, answer in stubs.items():
                monkeypatch.setattr(listos, name, answer)
            tx = SimpleNamespace(
                connection=None,
                read_only=False,
                context=SimpleNamespace(actor=SimpleNamespace(space_id=uuid4())),
            )
            return listos.draft_standings(tx, [event])[event.id]

        return judged

    def facts(self, shown: str) -> BusinessFacts:
        fiscal = LISTO.facts.fiscal.model_copy(
            update={"ecf": Known[str](value=shown, origin="owner_stated", source_ids=SOURCE)}
        )
        return LISTO.facts.model_copy(update={"fiscal": fiscal})

    def test_a_number_of_another_type_than_the_qr_needs_attention(self, standing):
        found = standing(self.facts(number("E31")), dgii_qr=qr(number("E32")))
        assert [(flag.code, flag.confirm) for flag in found.flags] == [("ncf_type_differs", True)]
        assert listo_gaps(found) == ("review_flag",)

    def test_a_number_of_another_type_than_the_read_needs_attention(self, standing):
        found = standing(self.facts(number("E31")), read=number("E32"))
        assert [(flag.code, flag.confirm) for flag in found.flags] == [("ncf_type_differs", False)]
        assert listo_gaps(found) == ("review_flag",)

    def test_a_typed_number_with_no_document_is_listo(self, standing):
        found = standing(self.facts(number("E31")))
        assert found.flags == ()
        assert listo_gaps(found) == ()
