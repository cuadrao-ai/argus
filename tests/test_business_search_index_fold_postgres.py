"""Real PostgreSQL: the search index folds a record's text exactly as the
query parser folds a query, and reads a fiscal number's digits the same way.
Two definitions hold each rule (SQL for the stored text, Python for the
query), and this is what keeps them equal."""

from __future__ import annotations

import os
import unicodedata

import psycopg
import pytest
from argus.domain.business.search import digits
from argus.domain.financial_search import fold

DSN = os.getenv("ARGUS_DISPOSABLE_DATABASE_URL", "").strip()
pytestmark = pytest.mark.skipif(
    not DSN, reason="ARGUS_DISPOSABLE_DATABASE_URL is not configured"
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
    "",
)
# Latin letters with every accent, the punctuation a keyboard or a PDF
# produces, and the full-width forms a scanned document yields.
RANGES = ((0x20, 0x250), (0x2000, 0x2070), (0xFF00, 0xFFF0))


def _texts() -> list[str]:
    letters = [
        chr(point)
        for start, end in RANGES
        for point in range(start, end)
        if unicodedata.category(chr(point)) != "Cn"
    ]
    return [*CORPUS, *letters, *(f"a{letter}B" for letter in letters)]


def test_the_index_folds_text_as_the_query_parser_does() -> None:
    texts = _texts()
    with psycopg.connect(DSN) as db:
        rows = db.execute(
            "select t, argus_private.business_search_fold(t),"
            " argus_private.business_search_digits(t)"
            " from unnest(%s::text[]) t",
            (texts,),
        ).fetchall()
    assert len(rows) == len(texts)
    folded = [text for text, stored, _ in rows if stored != fold(text)]
    assert folded == []
    numbered = [text for text, _, stored in rows if (stored or "") != digits(text)]
    assert numbered == []
