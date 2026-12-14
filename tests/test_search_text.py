import json
from importlib.resources import files

from argus.domain.search_text import search_has_indexable_token, search_query_is_indexable


def test_search_uses_the_shared_token_and_symbol_boundaries() -> None:
    limits = json.loads(files("cuadrao_shared").joinpath("search_text.json").read_text("utf-8"))
    token = "a" * limits["indexable_token_min_length"]
    symbol = "a" + "." * (limits["symbol_query_min_length"] - 1)
    assert search_has_indexable_token(token)
    assert not search_has_indexable_token(token[:-1])
    assert search_query_is_indexable(symbol)
    assert not search_query_is_indexable(symbol[:-1])
