"""Over HTTP on the real app, Auth and Postgres: the Business search index
finds a stored text by that same text as typed. One SQL function folds both
the stored text and the query's terms, so the two cannot disagree."""

from __future__ import annotations

import unicodedata

import psycopg
import pytest
from argus.domain.business import search_index
from argus.domain.business.search import parse

from tests import test_financial_accounts_postgres as shared
from tests.test_business_document_type_postgres import (  # noqa: F401
    _account,
    pytestmark,
    web,
)

CORPUS = (
    "Ferretería Ochoa, S.R.L.",
    "PRÁCTICA Taller",
    "Colmado El Niño",
    "COMPAÑÍA DOMINICANA DE TELÉFONOS",
    "pingüino Ñandú ÁÉÍÓÚ áéíóú àèìòù âêîôû äëïöü ãõ ç",
    "José & María / Hnos. (Santo Domingo)",
    "factura_2026-09.PDF",
    "Recibo  N.º 12\tfinal\nsegunda línea",
    "Straße 1ª 2º ½ ﬁn",
    "ＲＮＣ １３０－１２３４５－６",
    "RD$ 1,180.00",
    "US$1,180.00",
    "100% _literal_ \\ barra",
    "199-99002-1",
    "1 9999 0021",
    "B0100000001",
    "b01-0000-0001",
    "E310000000001",
    "001-1234567-8",
    "ventas@ferreteria-ochoa.com.do",
    "ᾀbc Ελληνικά Ωμέγα",
    "Ёлка Й Київ",
)
# Latin, Greek and Cyrillic letters with every accent, the combining marks
# themselves, the punctuation and symbols a keyboard or a PDF produces, and
# the full-width forms a scanned document yields.
RANGES = ((0x20, 0x530), (0x1E00, 0x2200), (0xFF00, 0xFFF0))


def _texts() -> list[str]:
    """The corpus, then each sampled character inside a text no other text
    contains, whichever way the query parser reads the character: as part of
    a word, as a space between two words, or as punctuation."""

    letters = [
        chr(point)
        for start, end in RANGES
        for point in range(start, end)
        if unicodedata.category(chr(point)) != "Cn"
    ]
    return [
        *CORPUS,
        *(f"k{place}a{letter}b{place}k" for place, letter in enumerate(letters)),
    ]


def test_a_stored_text_is_found_by_its_own_text(web) -> None:  # noqa: ANN001, F811
    account = _account(web)
    texts = _texts()
    with psycopg.connect(shared.DSN) as db:
        stored = db.execute(
            "insert into public.financial_accounts"
            " select (jsonb_populate_record(a, jsonb_build_object("
            "'id', gen_random_uuid(), 'nickname', t.nickname))).*"
            " from public.financial_accounts a, unnest(%s::text[]) t(nickname)"
            " where a.id = %s returning id::text, nickname",
            (texts, account),
        ).fetchall()
        db.commit()
        assert sorted(text for _, text in stored) == sorted(texts)
        assert search_index.drift(db, [web.alice.space_id]) == 0
        missed = [
            text
            for record, text in stored
            if record
            not in {
                hit.record_id
                for hit in search_index.find(
                    db, web.alice.space_id, parse(text), limit=20
                )["accounts"].rows
            }
        ]
    assert missed == []


@pytest.mark.parametrize("q", ["café ochoa", "cafe\u0301 ochoa", "CAFE\u0301  Ochoa"])
def test_an_accent_typed_as_its_own_character_still_reads_as_words(web, q) -> None:  # noqa: ANN001, F811
    account = _account(web)
    with psycopg.connect(shared.DSN) as db:
        changed = db.execute(
            "update public.financial_accounts set nickname = 'Ochoa Café' where id = %s",
            (account,),
        )
        assert changed.rowcount == 1
        found = search_index.find(db, web.alice.space_id, parse(q), limit=20)
        db.rollback()
    assert [hit.record_id for hit in found["accounts"].rows] == [account]
