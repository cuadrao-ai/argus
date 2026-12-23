"""A Business picture converts and is stored with no pooled connection held.

The conversion gate can wait up to two seconds for a free slot, a large
picture takes longer to convert, and storage answers in its own time. None of
them may hold a connection, so a pool of one still serves another request
meanwhile. Access is checked before any conversion work is spent and again
where a row names the result."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from io import BytesIO

import psycopg
import pytest
from argus.domain.business.memberships import MembershipError
from argus.domain.business.spaces import PostgresSpaceStore
from argus.domain.business.workspace import SaveWorkspace
from argus.domain.profile_images import images
from argus.domain.profile_images.objects import InMemoryProfileImageObjects
from PIL import Image
from psycopg_pool import ConnectionPool

from tests import test_financial_accounts_postgres as shared

users = shared.users
pytestmark = pytest.mark.skipif(not shared.DSN, reason="Disposable database required")

DENIED = "business_permission_denied"


class Gate:
    """Stands in for the conversion slots: each wait for one runs ``waiting``."""

    def __init__(self) -> None:
        self.waits = 0
        self.waiting: Callable[[], None] = lambda: None

    def acquire(self, timeout: float) -> bool:
        self.waits += 1
        self.waiting()
        return True

    def release(self) -> None:
        pass


@pytest.fixture
def gate(monkeypatch: pytest.MonkeyPatch) -> Gate:
    gate = Gate()
    monkeypatch.setattr(images, "_conversions", gate)
    return gate


@pytest.fixture
def one() -> Iterator[ConnectionPool]:
    """One connection, and a short wait for it so a held one fails fast."""

    with ConnectionPool(shared.DSN, min_size=0, max_size=1, timeout=3) as pool:
        yield pool


def _png(color: str = "blue") -> bytes:
    content = BytesIO()
    Image.new("RGB", (160, 80), color).save(content, format="PNG")
    return content.getvalue()


def _image(asset_id: str, revision: int = 0) -> SaveWorkspace:
    return SaveWorkspace(
        expected_revision=revision,
        appearance={"kind": "image", "asset_id": asset_id, "crop": {"mode": "fit"}},
    )


def _member(space_id: str, owner: str, person: str, role: str) -> None:
    with psycopg.connect(shared.DSN) as db:
        db.execute(
            "insert into public.business_client_grants"
            " (space_id,grantee_id,issuer_id,business_role,capabilities)"
            " values (%s,%s,%s,%s,'{}')",
            (space_id, person, owner, role),
        )


def _demote(space_id: str, person: str) -> None:
    with psycopg.connect(shared.DSN) as db:
        db.execute(
            "update public.business_client_grants set business_role='viewer'"
            " where space_id=%s and grantee_id=%s",
            (space_id, person),
        )


def _assets(space_id: str) -> int:
    with psycopg.connect(shared.DSN) as db:
        return db.execute(
            "select count(*) from argus_private.business_workspace_assets"
            " where space_id=%s",
            (space_id,),
        ).fetchone()[0]


def test_an_upload_waiting_to_convert_holds_no_connection(one, users, gate):
    store, objects = PostgresSpaceStore(one), InMemoryProfileImageObjects()
    actor = users["owner"]
    space, _ = store.create(actor, "First")
    served = []
    gate.waiting = lambda: served.append(store.read_workspace(actor, space.id))

    asset = store.upload_workspace_image(
        actor, space.id, _png(), "image/png", "upload", objects
    )

    assert [snapshot.space_id for snapshot in served] == [space.id]
    assert store.workspace_asset(actor, space.id, asset.id) == asset
    assert list(objects.objects) == [asset.source_path]


def test_storing_an_upload_holds_no_connection(one, users, gate):
    store, served = PostgresSpaceStore(one), []
    actor = users["owner"]
    space, _ = store.create(actor, "First")

    class Storage(InMemoryProfileImageObjects):
        def put(self, *stored):
            served.append(store.read_workspace(actor, space.id))
            super().put(*stored)

    objects = Storage()
    asset = store.upload_workspace_image(
        actor, space.id, _png(), "image/png", "upload", objects
    )

    assert [snapshot.space_id for snapshot in served] == [space.id]
    assert list(objects.objects) == [asset.source_path]


def test_a_save_waiting_to_render_holds_no_connection(one, users, gate):
    store, objects = PostgresSpaceStore(one), InMemoryProfileImageObjects()
    actor = users["owner"]
    space, _ = store.create(actor, "First")
    asset = store.upload_workspace_image(
        actor, space.id, _png(), "image/png", "upload", objects
    )
    served = []
    gate.waiting = lambda: served.append(store.read_workspace(actor, space.id))

    saved = store.save_workspace(actor, space.id, _image(asset.id), "save", objects)

    assert [snapshot.revision for snapshot in served] == [0]
    assert saved.revision == 1
    assert saved.appearance.asset_id == asset.id
    assert asset.render_path(saved.appearance.crop) in objects.objects
    waits = gate.waits
    assert (
        store.save_workspace(actor, space.id, _image(asset.id), "save", objects) == saved
    )
    assert gate.waits == waits


@pytest.mark.parametrize("role", ["editor", "viewer", None])
def test_a_non_manager_is_refused_before_any_conversion(one, users, gate, role):
    store, objects = PostgresSpaceStore(one), InMemoryProfileImageObjects()
    owner, other = users["owner"], users["other"]
    space, _ = store.create(owner, "First")
    asset = store.upload_workspace_image(
        owner, space.id, _png(), "image/png", "upload", objects
    )
    if role:
        _member(space.id, owner, other, role)
    waits, stored = gate.waits, dict(objects.objects)

    for content in (_png(), b"not a picture"):
        with pytest.raises(MembershipError, match=DENIED):
            store.upload_workspace_image(
                other, space.id, content, "image/png", "theirs", objects
            )
    with pytest.raises(MembershipError, match=DENIED):
        store.save_workspace(other, space.id, _image(asset.id), "theirs", objects)

    assert gate.waits == waits
    assert objects.objects == stored
    assert _assets(space.id) == 1


@pytest.mark.parametrize("command", ["upload", "save"])
def test_a_manager_demoted_while_converting_changes_nothing(one, users, gate, command):
    store, objects = PostgresSpaceStore(one), InMemoryProfileImageObjects()
    owner, other = users["owner"], users["other"]
    space, _ = store.create(owner, "First")
    asset = store.upload_workspace_image(
        owner, space.id, _png(), "image/png", "upload", objects
    )
    _member(space.id, owner, other, "admin")
    gate.waiting = lambda: _demote(space.id, other)
    waits = gate.waits

    with pytest.raises(MembershipError, match=DENIED):
        if command == "upload":
            store.upload_workspace_image(
                other, space.id, _png("red"), "image/png", "theirs", objects
            )
        else:
            store.save_workspace(other, space.id, _image(asset.id), "theirs", objects)

    assert gate.waits == waits + 1
    assert _assets(space.id) == 1
    unchanged = store.read_workspace(owner, space.id)
    assert (unchanged.revision, unchanged.appearance.kind) == (0, "default")
