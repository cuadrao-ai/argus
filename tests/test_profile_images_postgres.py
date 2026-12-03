"""Profile photos and Business logos on real Postgres and the local Storage.

``ARGUS_DISPOSABLE_DATABASE_URL`` on a throwaway stack with every migration
applied. The Storage round trip also needs ``ARGUS_LOCAL_SUPABASE_URL`` and
``ARGUS_LOCAL_SUPABASE_SERVICE_ROLE_KEY``, as the CI gate exports them.
"""

from __future__ import annotations

import hashlib
import os
from types import SimpleNamespace
from uuid import uuid4

import httpx
import psycopg
import pytest
from argus.domain.business.spaces import PostgresSpaceStore
from argus.domain.profile_images import ProfileImages, business, person
from argus.domain.profile_images.objects import (
    PROFILE_IMAGE_BUCKET,
    SupabaseProfileImageObjects,
)
from argus.domain.profile_images.store import PostgresProfileImageStore
from psycopg_pool import ConnectionPool

from tests import test_financial_accounts_postgres as shared
from tests.business_cleanup import delete_spaces
from tests.profile_images.pictures import jpeg_with_gps, png, webp
from tests.profile_images.test_service import HeldAtCleanup, HeldAtWrite, overlap
from tests.profile_images_support import logo_address, photo_address

users = shared.users
DSN = shared.DSN
LOCAL_STORAGE = all(
    os.getenv(name, "").strip()
    for name in ("ARGUS_LOCAL_SUPABASE_URL", "ARGUS_LOCAL_SUPABASE_SERVICE_ROLE_KEY")
)
pytestmark = pytest.mark.skipif(not DSN, reason="Disposable database required")


@pytest.fixture
def pool():
    with ConnectionPool(DSN, min_size=0, max_size=4) as pool:
        yield pool


def _objects() -> SupabaseProfileImageObjects:
    from tests.local_supabase_support import local_supabase_gateway

    return SupabaseProfileImageObjects(local_supabase_gateway().client.storage)


def stored_paths(connection, prefix: str) -> list[str]:
    return [
        name
        for (name,) in connection.execute(
            "select name from storage.objects where bucket_id = %s"
            " and starts_with(name, %s) order by name",
            (PROFILE_IMAGE_BUCKET, prefix),
        ).fetchall()
    ]


def test_the_bucket_is_private_and_takes_only_small_webp() -> None:
    with psycopg.connect(DSN) as db:
        row = db.execute(
            "select public, file_size_limit, allowed_mime_types from storage.buckets"
            " where id = %s",
            (PROFILE_IMAGE_BUCKET,),
        ).fetchone()
    assert row == (False, 1048576, ["image/webp"])


@pytest.mark.parametrize("table", ["profile_photos", "business_logos"])
@pytest.mark.parametrize("role", ["anon", "authenticated"])
def test_no_client_role_reads_or_writes_the_rows(users, table: str, role: str) -> None:
    with psycopg.connect(DSN) as db, db.transaction():
        db.execute(f"set local role {role}")
        db.execute(
            "select set_config('request.jwt.claims', %s, true)",
            (f'{{"sub": "{users["owner"]}", "role": "{role}"}}',),
        )
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with db.transaction():
                db.execute(f"select count(*) from public.{table}")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with db.transaction():
                db.execute(
                    f"insert into public.{table} values (%s, %s)",
                    (users["owner"], "a" * 64),
                )


def test_person_photo_write_selects_the_photo_and_remove_returns_to_the_saved_color(pool, users):
    store = PostgresProfileImageStore(pool)
    owner = users["owner"]
    assert store.person_choices([owner]) == {owner: ("color", "ocean")}

    store.save("person", owner, "a" * 64)
    assert store.person_choices([owner]) == {owner: ("photo", "ocean")}

    with pool.connection() as db:
        db.execute(
            "update public.profiles set appearance_kind='color', avatar_theme='plum' where id=%s",
            (owner,),
        )
    assert store.get_many("person", [owner])[owner].sha256 == "a" * 64
    assert store.person_choices([owner]) == {owner: ("color", "plum")}
    store.save("person", owner, "b" * 64)
    assert store.person_choices([owner]) == {owner: ("photo", "plum")}
    assert store.delete("person", owner)
    assert store.person_choices([owner]) == {owner: ("color", "plum")}
    assert store.get_many("person", [owner]) == {}


def test_person_appearance_kind_is_only_read_and_written_through_the_server(users):
    with psycopg.connect(DSN) as db, db.transaction():
        db.execute("set local role authenticated")
        db.execute(
            "select set_config('request.jwt.claims', %s, true)",
            (f'{{"sub": "{users["owner"]}", "role": "authenticated"}}',),
        )
        for statement in (
            "select appearance_kind from public.profiles where id = %s",
            "update public.profiles set appearance_kind = 'photo' where id = %s",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
                db.execute(statement, (users["owner"],))


def test_rows_are_replaced_in_place_and_go_with_their_user_or_space(pool, users) -> None:
    store = PostgresProfileImageStore(pool)
    owner = users["owner"]
    space, _ = PostgresSpaceStore(pool).create(owner, "Colmado")
    first = store.save("person", owner, "a" * 64)
    second = store.save("person", owner, "b" * 64)
    assert second.sha256 == "b" * 64 and second.updated_at >= first.updated_at
    store.save("business", space.id, "c" * 64)
    assert store.get_many("person", [owner, users["other"]]) == {owner: second}
    assert store.all_rows("person")[owner] == second
    assert users["other"] not in store.all_rows("person")
    assert store.all_rows("business")[space.id].sha256 == "c" * 64
    assert set(store.get_many("business", [space.id])) == {space.id}
    assert store.get_many("person", []) == {}

    with psycopg.connect(DSN) as db:
        with db.transaction(force_rollback=True):
            delete_spaces(db, "id = %s", (space.id,))
            assert db.execute("select count(*) from public.business_logos where space_id = %s", (space.id,)).fetchone() == (0,)
        with db.transaction(force_rollback=True):
            # A Business still naming its owner refuses the bare Auth delete;
            # account deletion hands it to a custodian or the purge removes it.
            with pytest.raises(
                psycopg.errors.CheckViolation,
                match="business_custody_identity_detachment_required",
            ), db.transaction():
                db.execute("delete from auth.users where id = %s", (owner,))
            delete_spaces(db, "id = %s", (space.id,))
            db.execute("delete from auth.users where id = %s", (owner,))
            assert db.execute("select count(*) from public.profile_photos where user_id = %s", (owner,)).fetchone() == (0,)
            assert db.execute("select count(*) from public.business_logos where space_id = %s", (space.id,)).fetchone() == (0,)

    assert store.delete("person", owner) is True
    assert store.delete("person", owner) is False
    assert store.get_many("person", [owner]) == {}


@pytest.mark.parametrize("first", ["replace", "remove"])
def test_two_servers_writing_one_photo_at_once_leave_the_photo_the_row_names(
    users, first: str
) -> None:
    """Each server has its own pool, so only the database makes them take turns."""

    subject = person(users["owner"])
    objects = HeldAtCleanup()
    with (
        ConnectionPool(DSN, min_size=0, max_size=2) as one_pool,
        ConnectionPool(DSN, min_size=0, max_size=2) as other_pool,
    ):
        one = ProfileImages(PostgresProfileImageStore(one_pool), objects)
        other = ProfileImages(PostgresProfileImageStore(other_pool), objects)
        try:
            one.replace(subject, png(120, 120), "image/png")

            overlap(
                objects,
                (lambda: one.replace(subject, png(), "image/png"))
                if first == "replace"
                else (lambda: one.remove(subject)),
                lambda: other.replace(subject, webp(64, 64), "image/webp"),
            )

            shown = other.pictures("person", [subject.id])[subject.id]
            assert shown is not None
            assert set(objects.objects) == {subject.address(shown.version)}
            assert (
                hashlib.sha256(objects.read(subject.address(shown.version))).hexdigest()
                == shown.version
            )
        finally:
            other.remove(subject)


@pytest.mark.parametrize("writer", ["replace", "copy"])
def test_a_person_erased_on_one_server_while_another_stores_their_photo_keeps_no_object(
    users, writer: str
) -> None:
    """Account deletion records the folder as erased, and nothing finds an
    object stored after that: its row goes with the person."""

    subject = person(users["owner"])
    objects = HeldAtWrite()
    with (
        ConnectionPool(DSN, min_size=0, max_size=2) as one_pool,
        ConnectionPool(DSN, min_size=0, max_size=2) as other_pool,
    ):
        one = ProfileImages(PostgresProfileImageStore(one_pool), objects)
        other = ProfileImages(PostgresProfileImageStore(other_pool), objects)
        try:
            if writer == "copy":
                photo = webp(64, 64)
                objects.objects[f"people/{subject.id}/256.webp"] = photo
                PostgresProfileImageStore(one_pool).save(
                    "person", subject.id, hashlib.sha256(photo).hexdigest()
                )

            overlap(
                objects,
                one.copy_legacy_photos
                if writer == "copy"
                else (lambda: one.replace(subject, png(), "image/png")),
                lambda: other.erase(subject),
            )

            assert objects.objects == {}
        finally:
            other.remove(subject)


@pytest.mark.skipif(not LOCAL_STORAGE, reason="Local Supabase Storage required")
def test_a_picture_round_trips_through_the_bucket_and_its_signed_url(pool, users) -> None:
    from tests.local_supabase_support import local_supabase_gateway

    owner = users["owner"]
    images = ProfileImages(PostgresProfileImageStore(pool), _objects(), url_ttl_seconds=120)
    subject = person(owner)
    try:
        assert images.url(subject) is None
        images.replace(subject, jpeg_with_gps(), "image/jpeg")
        url = images.url(subject)
        assert url is not None
        served = httpx.get(url, timeout=10)
        assert served.status_code == 200, served.text
        assert served.headers["content-type"].startswith("image/webp")
        assert served.content[:4] == b"RIFF" and served.content[8:12] == b"WEBP"
        first = subject.address(hashlib.sha256(served.content).hexdigest())
        with psycopg.connect(DSN) as db:
            assert stored_paths(db, f"people/{owner}/") == [first]

        images.replace(subject, png(), "image/png")
        replaced = images.url(subject)
        assert replaced is not None and replaced != url
        again = httpx.get(replaced, timeout=10)
        assert again.status_code == 200 and again.content != served.content
        # The replaced photo has an address of its own, and the old one is gone.
        second = subject.address(hashlib.sha256(again.content).hexdigest())
        with psycopg.connect(DSN) as db:
            assert stored_paths(db, f"people/{owner}/") == [second]
        assert second != first
        assert httpx.get(url, timeout=10).status_code in (400, 404)

        gateway = local_supabase_gateway()
        saved = gateway.update_user(owner, {"appearance_kind": "color", "avatar_theme": "plum"})
        assert saved.appearance_kind == "color"
        assert gateway.get_user(user_id=owner).avatar_theme == "plum"
        assert images.person_appearances([owner]) == {
            owner: {"avatar_theme": "plum", "photo_url": None, "photo_version": None},
        }
        assert httpx.get(images.url(subject), timeout=10).content == again.content
        gateway.update_user(owner, {"appearance_kind": "photo"})
        shown = images.person_appearances([owner])[owner]
        assert shown["photo_url"]
        assert shown["photo_version"] == hashlib.sha256(again.content).hexdigest()

        images.remove(subject)
        assert images.url(subject) is None
        with psycopg.connect(DSN) as db:
            assert stored_paths(db, f"people/{owner}/") == []
        assert httpx.get(replaced, timeout=10).status_code in (400, 404)
        images.remove(subject)
    finally:
        images.remove(subject)


@pytest.mark.skipif(not LOCAL_STORAGE, reason="Local Supabase Storage required")
def test_the_api_start_copies_an_old_photo_to_its_versioned_address_and_removes_nothing(
    pool, users, monkeypatch: pytest.MonkeyPatch
) -> None:
    from argus.api import profile_images as api

    from tests.local_supabase_support import local_supabase_gateway

    store, objects = PostgresProfileImageStore(pool), _objects()
    images = ProfileImages(store, objects, url_ttl_seconds=120)
    mine, theirs, lost = (person(users[name]) for name in ("owner", "other", "guest"))
    old_address = f"people/{theirs.id}/256.webp"
    old_photo = webp()
    version = hashlib.sha256(old_photo).hexdigest()
    monkeypatch.setattr(api.api_state, "PERSISTENCE_MODE", "supabase")
    monkeypatch.setattr(api.api_state, "supabase_gateway", local_supabase_gateway())
    app = SimpleNamespace(state=SimpleNamespace(financial_accounts_pool=pool))
    serving = api.profile_images()

    def photos() -> dict[str, bytes | None]:
        """What a reader of the three people downloads through the API now."""
        shown = api.pictures("person", [mine.id, theirs.id, lost.id])
        return {
            user: httpx.get(picture.url, timeout=10).content if picture else None
            for user, picture in shown.items()
        }

    def at_the_old_address() -> bytes:
        """What a server from before versioned addresses downloads."""
        url = objects.signed_urls([old_address], 60)[old_address]
        return httpx.get(url, timeout=10).content

    try:
        images.replace(mine, png(), "image/png")
        uploaded = httpx.get(images.url(mine), timeout=10).content
        objects.put(old_address, old_photo, "image/webp")
        store.save("person", theirs.id, version)
        # A row with no object at either address, and no folder.
        store.save("person", lost.id, "0" * 64)

        api.start_profile_images(app)
        # Two addresses in the batch have no object: those people have no
        # photo, and the other still has theirs.
        copied = {mine.id: uploaded, theirs.id: old_photo, lost.id: None}
        assert photos() == copied
        with psycopg.connect(DSN) as db:
            assert stored_paths(db, f"people/{theirs.id}/") == sorted(
                [old_address, theirs.address(version)]
            )
        assert at_the_old_address() == old_photo

        api.start_profile_images(app)
        assert images.copy_legacy_photos().copied == 0
        assert photos() == copied
        assert at_the_old_address() == old_photo
        with psycopg.connect(DSN) as db:
            assert stored_paths(db, f"people/{theirs.id}/") == sorted(
                [old_address, theirs.address(version)]
            )
            assert stored_paths(db, f"people/{mine.id}/") == [photo_address(db, mine.id)]
            assert stored_paths(db, f"people/{lost.id}/") == []
    finally:
        api.configure_profile_images(serving)
        for subject in (mine, theirs, lost):
            images.remove(subject)


@pytest.mark.skipif(not LOCAL_STORAGE, reason="Local Supabase Storage required")
def test_erase_removes_the_object_and_leaves_other_subjects(pool, users) -> None:
    images = ProfileImages(PostgresProfileImageStore(pool), _objects())
    space, _ = PostgresSpaceStore(pool).create(users["owner"], "Colmado")
    mine, theirs, logo = person(users["owner"]), person(users["other"]), business(space.id)
    try:
        for subject in (mine, theirs, logo):
            images.replace(subject, png(), "image/png")
        images.erase(mine)
        images.erase(mine)
        images.erase(business(str(uuid4())))
        with psycopg.connect(DSN) as db:
            assert stored_paths(db, "people/") == [photo_address(db, theirs.id)]
            assert stored_paths(db, "business/") == [logo_address(logo.id)]
        images.erase(logo)
        with psycopg.connect(DSN) as db:
            assert stored_paths(db, "business/") == []
    finally:
        for subject in (mine, theirs, logo):
            images.remove(subject)


def test_a_member_grant_carries_seen_only_after_its_own_receipt(pool, users) -> None:
    """The Postgres access list is the one owner of ``seen``, which gates the
    member's photo in the owner's access reply."""

    from argus.domain.business.access import PostgresAccessStore

    owner, member = users["owner"], users["other"]
    space, _ = PostgresSpaceStore(pool).create(owner, "Colmado")
    access = PostgresAccessStore(pool)
    with psycopg.connect(DSN) as db:
        email = db.execute(
            "update auth.users set email_confirmed_at=now() where id=%s returning lower(email)",
            (member,),
        ).fetchone()[0]
    created, listed = access.give(space.id, owner, email)
    assert created
    assert [(g.owner, g.seen) for g in listed.grants] == [(True, True)]
    grant_id = access.accept_invite(member, space.id, listed.invites[0].id)
    assert [(g.owner, g.seen) for g in access.list(space.id, owner).grants] == [(True, True), (False, False)]
    access.mark_seen(member, grant_id)
    assert [(g.owner, g.seen) for g in access.list(space.id, owner).grants] == [
        (True, True),
        (False, True),
    ]
