"""Folded text matching for Search queries."""

import unicodedata

from argus.domain.search_text import normalize_search_text


def fold(value: str) -> str:
    return "".join(
        c
        for c in unicodedata.normalize("NFKD", value.casefold())
        if not unicodedata.combining(c)
    )


def matches(query: str, text: str) -> bool:
    if not query:
        return True
    text = fold(text)
    # Query punctuation is literal rather than a wildcard or an empty browse.
    if any(not c.isalnum() and not c.isspace() for c in query):
        return query in text
    return all(
        token in normalize_search_text(text)
        for token in normalize_search_text(query).split()
    )


def query_text(q: str) -> str:
    return " ".join(fold(q).split())
