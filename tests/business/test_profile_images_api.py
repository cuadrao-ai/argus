"""Profile photos and Business logos through the real app on the in-memory stores."""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import pytest
from argus.api.business_spaces import business_access
from argus.api.profile_images import profile_images
from argus.domain.profile_images import business, person
from argus.domain.profile_images.images import MAX_BYTES
from fastapi.testclient import TestClient

from tests.business.conftest import ALICE, BOB
from tests.business.test_business_api import BASE, Owner, bob  # noqa: F401
from tests.ingestion.conftest import ANONYMOUS_TOKEN
from tests.profile_images.pictures import jpeg_with_gps, png, webp

ME = "/api/v1/me"
PHOTO = "/api/v1/me/photo"
LOGO = BASE + "/logo"


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _put(client: TestClient, url: str, content: bytes, media_type: str, **headers: str):
    return client.put(
        url, content=content, headers={"Content-Type": media_type, **headers}
    )


def _me(client: TestClient, token: str) -> dict:
    read = client.get(ME, headers=_bearer(token))
    assert read.status_code == 200, read.text
    return read.json()


@pytest.fixture(autouse=True)
def _no_apple_identity(monkeypatch: pytest.MonkeyPatch) -> None:
    # The profile read checks the linked Apple identity in Postgres; in memory there is none.
    monkeypatch.setattr("argus.api.routers.profile._apple_identity", lambda *_: None)


@pytest.fixture(autouse=True)
def invitations_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CUADRAO_BUSINESS_INVITE_EMAIL_ENABLED", "true")
    monkeypatch.setenv("CUADRAO_BUSINESS_INVITE_ADMISSION_ENABLED", "true")
    monkeypatch.setenv("CUADRAO_APP_ORIGIN", "https://app.example.test")
    monkeypatch.setattr(
        "argus.domain.business.invite_email.send_resend_email",
        lambda **message: "fake-receipt",
    )


@pytest.fixture
def alice(biz: TestClient, identities) -> Owner:
    owner = Owner(biz, ALICE, identities[ALICE]["id"])
    assert owner.start({"name": "Colmado La Esquina"}).status_code == 201
    return owner


@pytest.fixture
def member(alice: Owner, bob: Owner, request: pytest.FixtureRequest) -> dict[str, str]:  # noqa: F811
    store = business_access()
    assert store is not None
    store.confirm(bob.person, "bob@example.test")
    given = alice.post(
        "/access",
        {"email": "bob@example.test", "role": getattr(request, "param", "editor")},
    )
    assert given.status_code == 201, given.text
    assert all(g["owner"] for g in given.json()["grants"])
    invite = given.json()["invites"][0]
    accepted = bob.post(
        f"/invitations/{invite['id']}/accept",
        {"space_id": alice.scope().owner.space_id},
    )
    assert accepted.status_code == 200, accepted.text
    return {"X-Business-Grant": accepted.json()["grant_id"]}


# --------------------------------------------------------------------------- #
# The person's photo
# --------------------------------------------------------------------------- #


def test_upload_replace_and_remove_the_own_photo(biz: TestClient, identities) -> None:
    assert _me(biz, ALICE)["photo_url"] is None
    first = _put(biz, PHOTO, jpeg_with_gps(), "image/jpeg", **_bearer(ALICE))
    assert first.status_code == 200, first.text
    url = first.json()["photo_url"]
    current = _me(biz, ALICE)
    assert set(first.json()) == set(current)
    assert set(first.json()["user"]) == set(current["user"])
    assert url and url == current["photo_url"]
    assert first.json()["user"]["id"] == identities[ALICE]["id"]

    version = first.json()["photo_version"]
    assert version and version == current["photo_version"]

    replaced = _put(biz, PHOTO, png(), "image/png", **_bearer(ALICE))
    assert replaced.status_code == 200, replaced.text
    assert replaced.json()["photo_url"] != url, "a replaced photo is a new URL"
    assert replaced.json()["photo_version"] not in (None, version)
    stored = profile_images()
    assert stored is not None and stored.url(person(identities[ALICE]["id"]))

    gone = biz.delete(PHOTO, headers=_bearer(ALICE))
    assert gone.status_code == 204
    assert _me(biz, ALICE)["photo_url"] is None
    assert _me(biz, ALICE)["photo_version"] is None
    assert stored.url(person(identities[ALICE]["id"])) is None
    assert biz.delete(PHOTO, headers=_bearer(ALICE)).status_code == 204


def test_saving_a_color_keeps_the_photo_for_reselection(biz: TestClient, alice: Owner, gateway) -> None:
    from argus.api import state

    gateway.get_user.side_effect = lambda *, user_id: state.store.users.get(user_id)
    gateway.update_user.side_effect = lambda user_id, updates: state.store.users[user_id].model_copy(
        update={key: value for key, value in updates.items() if key != "updated_at"}
    )
    upload = _put(biz, PHOTO, png(), "image/png", **alice.auth)
    assert upload.status_code == 200
    photo = upload.json()["photo_url"]
    assert photo

    def choose(kind: str, **fields: str) -> dict:
        result = biz.patch(ME, headers=alice.auth, json={"appearance_kind": kind, **fields})
        assert result.status_code == 200, result.text
        assert result.json()["user"].get("appearance_kind") == kind
        return result.json()

    assert choose("color", avatar_theme="plum")["photo_url"] == photo
    profile = _me(biz, ALICE)
    assert (profile["user"]["appearance_kind"], profile["user"]["avatar_theme"]) == ("color", "plum")
    assert profile["photo_url"] == photo
    owner = alice.get("/access").json()["grants"][0]
    assert (owner["photo_url"], owner["avatar_theme"]) == (None, "plum")

    assert choose("photo")["photo_url"] == photo
    assert alice.get("/access").json()["grants"][0]["photo_url"] == photo
    assert biz.delete(PHOTO, headers=alice.auth).status_code == 204
    profile = _me(biz, ALICE)
    assert (profile["user"]["appearance_kind"], profile["photo_url"]) == ("color", None)
    assert profile["user"]["avatar_theme"] == "plum"


@pytest.mark.parametrize(
    "content,media_type,status,code",
    [
        (b"%PDF-1.4", "application/pdf", 415, "image_media_type_unsupported"),
        (b"\x89PNG" + b"\0" * MAX_BYTES, "image/png", 413, "image_too_large"),
        (b"not a picture", "image/png", 422, "image_invalid"),
        (png(300, 40), "image/png", 422, "image_invalid"),
    ],
)
def test_a_wrong_type_an_oversized_body_or_bad_bytes_are_refused(
    biz: TestClient, content: bytes, media_type: str, status: int, code: str
) -> None:
    refused = _put(biz, PHOTO, content, media_type, **_bearer(ALICE))
    assert refused.status_code == status, refused.text
    assert refused.json()["code"] == code
    assert _me(biz, ALICE)["photo_url"] is None


@pytest.mark.parametrize(
    "media_type,status,code,reason",
    [
        ("image/heic", 415, "image_media_type_unsupported", None),
        ("image/heif", 415, "image_media_type_unsupported", None),
        (None, 422, "image_invalid", "undecodable"),
        ("application/octet-stream", 422, "image_invalid", "undecodable"),
        ("image/jpeg", 422, "image_invalid", "undecodable"),
        ("image/png", 422, "image_invalid", "undecodable"),
        ("image/webp", 422, "image_invalid", "undecodable"),
    ],
)
@pytest.mark.parametrize("kind", ["photo", "logo", "identity"])
def test_unsupported_picture_format_changes_no_saved_picture(
    biz: TestClient,
    alice: Owner,
    media_type: str | None,
    status: int,
    code: str,
    reason: str | None,
    kind: str,
) -> None:
    content = (Path(__file__).parents[1] / "profile_images" / "plain.heic").read_bytes()
    stored = profile_images()
    assert stored is not None
    before = dict(stored.objects.objects)
    headers = alice.auth.copy()
    if media_type is not None:
        headers["Content-Type"] = media_type
    path = f"{BASE}/spaces/{alice.scope().owner.space_id}"
    if kind == "identity":
        prior = biz.get(path + "/profile", headers=alice.auth).json()
        refused = biz.post(
            path + "/appearance/assets",
            params={"crop": '{"mode":"fill"}', "expected_revision": prior["revision"]},
            headers={**headers, "Idempotency-Key": str(uuid4())},
            content=content,
        )
    else:
        refused = biz.put(PHOTO if kind == "photo" else LOGO, headers=headers, content=content)

    assert refused.status_code == status, refused.text
    assert refused.json()["code"] == code
    if reason is not None:
        assert refused.json()["context"]["reason"] == reason
    assert stored.objects.objects == before
    assert _me(biz, ALICE)["photo_url"] is None
    assert alice.get("/space").json()["logo_url"] is None
    assert biz.get(path + "/profile", headers=alice.auth).json()["image"] is None


def test_anonymous_sessions_cannot_access_profile_or_photo(biz: TestClient) -> None:
    refused = _put(biz, PHOTO, png(), "image/png", **_bearer(ANONYMOUS_TOKEN))
    assert refused.status_code == 401, refused.text
    assert biz.delete(PHOTO, headers=_bearer(ANONYMOUS_TOKEN)).status_code == 401
    assert biz.get(ME, headers=_bearer(ANONYMOUS_TOKEN)).status_code == 401


def test_the_media_type_is_read_case_insensitively(biz: TestClient) -> None:
    accepted = _put(biz, PHOTO, png(), "IMAGE/PNG; charset=binary", **_bearer(ALICE))
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["photo_url"]


def test_another_person_sees_nothing_and_changes_only_their_own(
    biz: TestClient, identities
) -> None:
    alice_url = _put(biz, PHOTO, png(), "image/png", **_bearer(ALICE)).json()["photo_url"]
    assert _me(biz, BOB)["photo_url"] is None
    bob_url = _put(biz, PHOTO, webp(), "image/webp", **_bearer(BOB)).json()["photo_url"]
    assert bob_url != alice_url
    assert _me(biz, ALICE)["photo_url"] == alice_url
    assert biz.delete(PHOTO, headers=_bearer(BOB)).status_code == 204
    assert _me(biz, ALICE)["photo_url"] == alice_url
    stored = profile_images()
    assert stored is not None
    assert stored.url(person(identities[BOB]["id"])) is None


def test_a_member_photo_reaches_the_owner_only_once_the_member_opened_the_grant(
    biz: TestClient,
    alice: Owner,
    bob: Owner,  # noqa: F811
    member: dict[str, str],  # noqa: F811
) -> None:
    """Acceptance grants access; the member photo still requires access_seen."""

    bob_photo = _put(biz, PHOTO, png(), "image/png", **bob.auth).json()
    bob_url = bob_photo["photo_url"]
    grants = alice.get("/access").json()["grants"]
    assert [(g["owner"], g["photo_url"]) for g in grants] == [(True, None), (False, None)]
    assert [g["photo_version"] for g in grants] == [None, None]
    assert [
        s["access_seen"]
        for s in bob.get("/spaces").json()["spaces"]
        if s["role"] != "owner"
    ] == [False]

    opened = biz.post(
        f"{BASE}/spaces/{member['X-Business-Grant']}/seen", headers=bob.auth
    )
    assert opened.status_code == 204
    grants = alice.get("/access").json()["grants"]
    assert [(g["owner"], g["photo_url"]) for g in grants] == [
        (True, None),
        (False, bob_url),
    ]
    assert [g["photo_version"] for g in grants] == [None, bob_photo["photo_version"]]
    # The owner's own photo reaches the list without a receipt.
    alice_url = _put(biz, PHOTO, webp(), "image/webp", **alice.auth).json()["photo_url"]
    assert [g["photo_url"] for g in alice.get("/access").json()["grants"]] == [
        alice_url,
        bob_url,
    ]
    # No other member-listing response exists: the Business list carries no people.
    assert all("photo_url" not in s for s in bob.get("/spaces").json()["spaces"])


# --------------------------------------------------------------------------- #
# The Business logo
# --------------------------------------------------------------------------- #


def test_the_owner_uploads_replaces_and_removes_the_logo(
    biz: TestClient, alice: Owner
) -> None:
    assert alice.get("/space").json()["logo_url"] is None
    first = _put(biz, LOGO, png(alpha=True), "image/png", **alice.auth)
    assert first.status_code == 200, first.text
    space_id = alice.scope().owner.space_id
    url = first.json()["logo_url"]
    assert first.json()["id"] == space_id and url
    assert alice.get("/space").json()["logo_url"] == url
    assert alice.get("/workspace").json()["logo_url"] == url
    assert [s["logo_url"] for s in alice.get("/spaces").json()["spaces"]] == [url]
    assert alice.get("/space/name").json()["logo_url"] == url

    replaced = _put(biz, LOGO, jpeg_with_gps(), "image/jpeg", **alice.auth)
    assert replaced.status_code == 200 and replaced.json()["logo_url"] != url

    assert biz.delete(LOGO, headers=alice.auth).status_code == 204
    assert alice.get("/space").json()["logo_url"] is None
    stored = profile_images()
    assert stored is not None and stored.url(business(space_id)) is None
    assert biz.delete(LOGO, headers=alice.auth).status_code == 204


@pytest.mark.parametrize("member", ["admin"], indirect=True)
def test_an_admin_sees_the_logo_and_can_replace_it(
    biz: TestClient,
    alice: Owner,
    bob: Owner,  # noqa: F811
    member: dict[str, str],  # noqa: F811
) -> None:
    url = _put(biz, LOGO, png(), "image/png", **alice.auth).json()["logo_url"]
    listed = {s["space_id"]: s["logo_url"] for s in bob.get("/spaces").json()["spaces"]}
    assert listed == {alice.scope().owner.space_id: url, bob.scope().owner.space_id: None}
    seen = biz.get(BASE + "/workspace", headers={**bob.auth, **member})
    assert seen.status_code == 200 and seen.json()["logo_url"] == url

    replaced = _put(biz, LOGO, webp(), "image/webp", **bob.auth, **member)
    assert replaced.status_code == 200, replaced.text
    assert replaced.json()["id"] == alice.scope().owner.space_id
    assert replaced.json()["logo_url"] != url
    assert alice.get("/space").json()["logo_url"] == replaced.json()["logo_url"]
    # Bob's own Business kept its (absent) logo.
    assert bob.get("/space").json()["logo_url"] is None


@pytest.mark.parametrize("member", ["editor", "viewer"], indirect=True)
def test_editor_and_viewer_see_the_logo_but_cannot_change_it(
    biz: TestClient,
    alice: Owner,
    bob: Owner,  # noqa: F811
    member: dict[str, str],  # noqa: F811
) -> None:
    url = _put(biz, LOGO, png(), "image/png", **alice.auth).json()["logo_url"]
    seen = biz.get(BASE + "/workspace", headers={**bob.auth, **member})
    assert seen.status_code == 200 and seen.json()["logo_url"] == url
    refused = _put(biz, LOGO, webp(), "image/webp", **bob.auth, **member)
    assert refused.status_code == 403, refused.text
    assert refused.json()["code"] == "business_permission_denied"
    assert biz.delete(LOGO, headers={**bob.auth, **member}).status_code == 403
    assert alice.get("/space").json()["logo_url"] == url


def test_a_non_member_cannot_see_or_change_the_logo(
    biz: TestClient,
    alice: Owner,
    bob: Owner,  # noqa: F811
) -> None:
    url = _put(biz, LOGO, png(), "image/png", **alice.auth).json()["logo_url"]
    assert [s["logo_url"] for s in bob.get("/spaces").json()["spaces"]] == [None]
    foreign = {"X-Business-Grant": alice.get("/access").json()["grants"][0]["id"]}
    seen = biz.get(BASE + "/workspace", headers={**bob.auth, **foreign})
    assert seen.status_code == 403 and seen.json()["code"] == "business_grant_not_live"
    refused = _put(biz, LOGO, png(), "image/png", **bob.auth, **foreign)
    assert refused.status_code == 403
    # Bob's upload without a grant lands on Bob's own Business.
    own = _put(biz, LOGO, png(), "image/png", **bob.auth)
    assert own.status_code == 200 and own.json()["id"] == bob.scope().owner.space_id
    assert alice.get("/space").json()["logo_url"] == url
    assert biz.delete(LOGO, headers={**bob.auth, **foreign}).status_code == 403
    assert alice.get("/space").json()["logo_url"] == url


def test_a_revoked_member_loses_the_logo_at_once(
    biz: TestClient,
    alice: Owner,
    bob: Owner,  # noqa: F811
    member: dict[str, str],  # noqa: F811
) -> None:
    _put(biz, LOGO, png(), "image/png", **alice.auth)
    grant_id = member["X-Business-Grant"]
    assert (
        biz.delete(f"{BASE}/access/grants/{grant_id}", headers=alice.auth).status_code
        == 204
    )
    assert [s["logo_url"] for s in bob.get("/spaces").json()["spaces"]] == [None]
    refused = _put(biz, LOGO, png(), "image/png", **bob.auth, **member)
    assert (
        refused.status_code == 403 and refused.json()["code"] == "business_grant_not_live"
    )


def test_the_logo_needs_a_started_business(biz: TestClient) -> None:
    refused = _put(biz, LOGO, png(), "image/png", **_bearer(ALICE))
    assert (
        refused.status_code == 404 and refused.json()["code"] == "business_space_missing"
    )


@pytest.mark.parametrize(
    "content,media_type,status,code",
    [
        (b"not an image", "application/pdf", 415, "image_media_type_unsupported"),
        (b"\0" * (MAX_BYTES + 1), "image/png", 413, "image_too_large"),
        (b"not an image", "image/png", 422, "image_invalid"),
    ],
    ids=["unsupported", "oversized", "undecodable"],
)
@pytest.mark.parametrize("boundary", ["allowed", "denied", "unavailable"])
def test_logo_validation_preserves_permission_and_availability_error_precedence(
    biz: TestClient,
    alice: Owner,
    bob: Owner,  # noqa: F811
    member: dict[str, str],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    content: bytes,
    media_type: str,
    status: int,
    code: str,
    boundary: str,
) -> None:
    headers = alice.auth
    if boundary == "denied":
        headers = {**bob.auth, **member}
        status, code = 403, "business_permission_denied"
    elif boundary == "unavailable":
        monkeypatch.setattr("argus.api.profile_images._images", None)
        status, code = 503, "profile_images_unavailable"

    refused = _put(biz, LOGO, content, media_type, **headers)
    assert refused.status_code == status, refused.text
    assert refused.json()["code"] == code
    assert refused.headers["cache-control"] == "no-store"


def test_erasing_a_subject_removes_only_its_object(biz: TestClient, identities) -> None:
    """What account deletion and the Business purge call: the object goes,
    other subjects keep theirs, and a second erase is a no-op."""

    _put(biz, PHOTO, png(), "image/png", **_bearer(ALICE))
    _put(biz, PHOTO, png(), "image/png", **_bearer(BOB))
    stored = profile_images()
    assert stored is not None
    objects = stored.objects
    alice_photo, bob_photo = (person(identities[t]["id"]) for t in (ALICE, BOB))
    assert len(objects.files(alice_photo.folder)) == 1
    bobs = objects.files(bob_photo.folder)
    assert len(bobs) == 1
    stored.erase(alice_photo)
    stored.erase(alice_photo)
    assert set(objects.objects) == set(bobs)
    stored.erase(business(str(uuid4())))
    assert set(objects.objects) == set(bobs)


def test_one_business_image_request_commits_the_crop(biz: TestClient, alice: Owner) -> None:
    scope = alice.scope()
    url = f"{BASE}/spaces/{scope.owner.space_id}"
    headers = alice.auth
    prior = biz.get(url + "/profile", headers=headers).json()
    crop = '{"mode":"fit","zoom":2,"x":0.5,"y":0}'
    saved = biz.post(
        url + "/appearance/assets",
        params={"crop": crop, "expected_revision": prior["revision"]},
        headers={**headers, "Idempotency-Key": str(uuid4()), "Content-Type": "image/png"},
        content=png(alpha=True),
    )
    assert saved.status_code == 200, saved.text
    profile = biz.get(url + "/profile", headers=headers).json()
    assert saved.json() == profile
    assert profile["appearance"]["crop"] == {"mode": "fit", "zoom": 2, "x": 0.5, "y": 0}
    assert profile["image"]["rendered_url"]


def test_each_editor_reads_transport_policy_from_its_existing_profile(
    biz: TestClient, alice: Owner, monkeypatch: pytest.MonkeyPatch
) -> None:
    from argus.domain.business import workspace_images
    from argus.domain.profile_images import images

    path = f"{BASE}/spaces/{alice.scope().owner.space_id}/profile"

    def current() -> tuple[dict, dict]:
        return (
            _me(biz, ALICE)["picture_transport"],
            biz.get(path, headers=alice.auth).json()["picture_transport"],
        )

    personal, business = current()
    assert personal["media_types"] == ["image/jpeg", "image/png", "image/webp"]
    assert personal == {"edge": images.SIZE, "media_types": list(images.MEDIA_TYPES)}
    assert business == {
        "edge": workspace_images.SOURCE_EDGE,
        "media_types": list(images.MEDIA_TYPES),
    }

    monkeypatch.setattr(images, "SIZE", 192)
    monkeypatch.setattr(workspace_images, "SOURCE_EDGE", 960)
    assert [policy["edge"] for policy in current()] == [192, 960]


def test_picture_documentation_uses_the_same_validation_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    from argus.api.profile_images import image_dimension_description, image_max_mib
    from argus.domain.profile_images import images

    monkeypatch.setattr(images, "MAX_BYTES", 9 * 1024 * 1024)
    monkeypatch.setattr(images, "MIN_SIDE", 72)
    monkeypatch.setattr(images, "MAX_PIXELS", 19_000_000)
    assert image_max_mib() == "9 MiB"
    assert image_dimension_description() == (
        "one still picture of at least 72 pixels on each side and at most 19 million pixels in all"
    )
    assert images.Crop(zoom=images.MAX_ZOOM).zoom == images.MAX_ZOOM
    with pytest.raises(ValueError):
        images.Crop(zoom=images.MAX_ZOOM + 1)
