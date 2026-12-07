"""A member's Business search memory over HTTP: recents per member and per
Business, and the records they opened ranked first in their next search."""

from __future__ import annotations

from uuid import uuid4

from tests.business.test_business_api import Owner, alice, bob  # noqa: F401


def remember(owner: Owner, q: str) -> dict:
    saved = owner.post("/search/recents", {"q": q})
    assert saved.status_code == 201, saved.text
    assert set(saved.json()) == {"id", "q", "searched_at"}
    return saved.json()


def recents(owner: Owner) -> list[str]:
    listed = owner.get("/search/recents")
    assert listed.status_code == 200, listed.text
    return [item["q"] for item in listed.json()["items"]]


def test_recents_are_newest_first_one_per_query_and_capped(alice: Owner) -> None:  # noqa: F811
    first = remember(alice, "Ferretería")
    remember(alice, "B0100000001")
    again = remember(alice, "  ferreteria ")
    assert again["id"] == first["id"]
    assert recents(alice) == ["ferreteria", "B0100000001"]

    for n in range(11):
        remember(alice, f"gasto {n}")
    assert recents(alice) == [f"gasto {n}" for n in reversed(range(11))][:10]


def test_a_recent_is_removed_alone_or_with_all(alice: Owner, bob: Owner) -> None:  # noqa: F811
    kept = remember(alice, "colmado")
    gone = remember(alice, "taller")
    bobs = remember(bob, "taller")

    assert (
        alice.client.delete(
            f"/api/v1/business/search/recents/{gone['id']}", headers=alice.auth
        ).status_code
        == 204
    )
    assert recents(alice) == ["colmado"]
    for missing in (gone["id"], bobs["id"], str(uuid4())):
        refused = alice.client.delete(
            f"/api/v1/business/search/recents/{missing}", headers=alice.auth
        )
        assert (refused.status_code, refused.json()["code"]) == (
            404,
            "business_search_recent_not_found",
        )
    assert recents(bob) == ["taller"]

    assert (
        alice.client.delete(
            "/api/v1/business/search/recents", headers=alice.auth
        ).status_code
        == 204
    )
    assert recents(alice) == []
    assert recents(bob) == ["taller"]
    assert kept["q"] == "colmado"


def test_a_recent_query_is_bounded(alice: Owner) -> None:  # noqa: F811
    for q in ("", "   ", "x" * 513):
        assert alice.post("/search/recents", {"q": q}).status_code == 422
    assert recents(alice) == []


def test_a_query_that_folds_to_nothing_is_refused_and_a_long_fold_is_kept(
    alice: Owner,  # noqa: F811
) -> None:
    assert alice.post("/search/recents", {"q": "́"}).status_code == 422
    remember(alice, "ﬃ" * 200)
    assert recents(alice) == ["ﬃ" * 200]


def test_old_search_open_route_is_gone(alice: Owner) -> None:  # noqa: F811
    assert alice.post("/search/opens", {}).status_code == 404
