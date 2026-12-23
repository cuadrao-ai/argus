import pytest
from argus.domain.business.space_name import MAX_NAME_LENGTH
from argus.domain.business.spaces import InMemorySpaceStore


def test_default_name_is_required_until_renamed():
    store = InMemorySpaceStore()
    default, _ = store.create("new-owner", "My business")
    assert default.name_required
    renamed = store.rename("new-owner", "Colmado La Esquina")
    assert not renamed.name_required
    custom, _ = store.create("owner", "Colmado La Esquina")
    assert not custom.name_required


@pytest.fixture
def invitations_configured(monkeypatch):
    monkeypatch.setenv("CUADRAO_BUSINESS_INVITE_EMAIL_ENABLED", "true")
    monkeypatch.setenv("CUADRAO_BUSINESS_INVITE_ADMISSION_ENABLED", "true")
    monkeypatch.setenv("CUADRAO_APP_ORIGIN", "https://app.example.test")
    monkeypatch.setattr(
        "argus.domain.business.invite_email.send_resend_email",
        lambda **message: "fake-receipt",
    )


def test_invite_requires_custom_name_and_no_first_visit_prompt_exists(
    biz, identities, invitations_configured
):
    from tests.business.conftest import ALICE

    headers = {"Authorization": f"Bearer {ALICE}"}
    base = "/api/v1/business"
    started = biz.post(base + "/space", headers=headers, json={}).json()
    # A new Business's first steps live in Inicio's setup guide; nothing claims a first-visit prompt.
    assert (
        biz.post(
            base + "/space/name-prompt", headers=headers, json={"space_id": started["id"]}
        ).status_code
        == 404
    )
    blocked = biz.post(
        base + "/access", headers=headers, json={"email": "accountant@example.test"}
    )
    assert blocked.status_code == 409
    assert blocked.json()["code"] == "business_name_required"
    renamed = biz.patch(
        base + "/space/name",
        headers=headers,
        json={"space_id": started["id"], "name": " Colmado La Esquina "},
    )
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "Colmado La Esquina"
    assert renamed.json()["name_required"] is False
    assert (
        biz.post(
            base + "/access", headers=headers, json={"email": "accountant@example.test"}
        ).status_code
        == 201
    )


@pytest.mark.parametrize("name", ["", " " * 4, "x" * (MAX_NAME_LENGTH + 1)])
def test_invalid_name_does_not_replace_current_name(biz, name):
    from tests.business.conftest import ALICE

    headers = {"Authorization": f"Bearer {ALICE}"}
    base = "/api/v1/business"
    space = biz.post(base + "/space", headers=headers, json={}).json()
    response = biz.patch(
        base + "/space/name",
        headers=headers,
        json={"space_id": space["id"], "name": name},
    )
    assert response.status_code == 422
    assert biz.get(base + "/space/name", headers=headers).json()["name"] == space["name"]


def test_accountant_never_renames_another_business(biz, identities):
    from argus.api.business_spaces import business_access

    from tests.business.conftest import ALICE, BOB

    base = "/api/v1/business"
    owner = {"Authorization": f"Bearer {ALICE}"}
    space = biz.post(base + "/space", headers=owner, json={}).json()
    access = business_access()
    access.confirm(identities[BOB]["id"], "accountant@example.test")
    _, listing = access.give(
        space["id"], identities[ALICE]["id"], "accountant@example.test"
    )
    access.accept_invite(identities[BOB]["id"], space["id"], listing.invites[0].id)
    grant = access.spaces_for(identities[BOB]["id"])[0]
    accountant = {"Authorization": f"Bearer {BOB}", "X-Business-Grant": grant.grant_id}
    assert biz.get(base + "/space/name", headers=accountant).status_code == 200
    renamed = biz.patch(
        base + "/space/name",
        headers=accountant,
        json={"space_id": space["id"], "name": "Changed"},
    )
    assert renamed.status_code == 403
    assert biz.get(base + "/space/name", headers=owner).json()["name"] == space["name"]


def test_wrong_business_id_cannot_rename_current_business(biz):
    from uuid import uuid4

    from tests.business.conftest import ALICE

    headers = {"Authorization": f"Bearer {ALICE}"}
    base = "/api/v1/business"
    biz.post(base + "/space", headers=headers, json={})
    response = biz.patch(
        base + "/space/name",
        headers=headers,
        json={"space_id": str(uuid4()), "name": "Changed"},
    )
    assert response.status_code == 404
    assert biz.get(base + "/space/name", headers=headers).json()["name"] is None


@pytest.mark.parametrize(
    "role,name,expected",
    [
        ("owner", "Mi negocio", 409),
        ("owner", "Colmado La Esquina", 200),
        ("editor", "Mi negocio", 200),
    ],
)
def test_export_requires_name_only_for_owner(monkeypatch, role, name, expected):
    from datetime import datetime, timezone
    from types import SimpleNamespace
    from uuid import uuid4

    from argus.api.business import BusinessPerson, require_business_person
    from argus.api.business_drafts import require_drafts
    from argus.api.documents import require_saved_documents
    from argus.api.routers import business_export
    from argus.domain.business.export import ExportPackage
    from argus.domain.business.roles import ROLE_PERMISSIONS, BusinessRole
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    owner = str(uuid4())
    spaces = InMemorySpaceStore()
    space, _ = spaces.create(owner, name)
    context = SimpleNamespace(
        actor=SimpleNamespace(space_id=space.id),
        permissions=ROLE_PERMISSIONS[BusinessRole(role)],
    )
    app = FastAPI()
    app.include_router(business_export.router)

    @app.middleware("http")
    async def request_id(request, call_next):
        request.state.request_id = "naming-export-test"
        return await call_next(request)

    app.dependency_overrides[require_business_person] = lambda: BusinessPerson(
        owner, spaces
    )
    app.dependency_overrides[require_drafts] = lambda: SimpleNamespace(
        for_space=lambda *_: context, service=SimpleNamespace(authority=None)
    )
    app.dependency_overrides[require_saved_documents] = lambda: SimpleNamespace(
        store=SimpleNamespace(objects=object())
    )
    called = []
    package = ExportPackage(b"PKfixture", name, None, datetime.now(timezone.utc))
    monkeypatch.setattr(
        business_export, "export_package", lambda *_: called.append(True) or package
    )
    with TestClient(app) as client:
        result = client.get("/business/exports?start=2026-10-01&end=2026-10-31")
    assert result.status_code == expected
    assert bool(called) == (expected == 200)


def test_invite_rechecks_name_after_client_read(biz, identities, invitations_configured):
    from tests.business.conftest import ALICE

    headers = {"Authorization": f"Bearer {ALICE}"}
    base = "/api/v1/business"
    biz.post(base + "/space", headers=headers, json={})
    biz.patch(base + "/space", headers=headers, json={"name": "Colmado La Esquina"})
    assert not biz.get(base + "/space/name", headers=headers).json()["name_required"]
    biz.patch(base + "/space", headers=headers, json={"name": "Mi negocio"})
    response = biz.post(
        base + "/access", headers=headers, json={"email": "accountant@example.test"}
    )
    assert response.status_code == 409
    assert response.json()["code"] == "business_name_required"
    assert biz.get(base + "/access", headers=headers).json()["invites"] == []


@pytest.mark.parametrize("language", ["en", "es-419"])
def test_an_unnamed_business_has_no_name_on_the_wire(biz, language):
    from tests.business.conftest import ALICE

    headers = {"Authorization": f"Bearer {ALICE}"}
    base = "/api/v1/business"
    started = biz.post(base + "/space", headers=headers, json={"language": language})
    naming = biz.get(base + "/space/name", headers=headers).json()
    listed = biz.get(base + "/spaces", headers=headers).json()["spaces"]
    assert started.json()["name"] is None
    assert biz.get(base + "/space", headers=headers).json()["name"] is None
    assert (naming["name"], naming["name_required"]) == (None, True)
    assert [space["name"] for space in listed] == [None]
    profile = biz.get(f"{base}/spaces/{started.json()['id']}/profile", headers=headers)
    assert profile.json()["name"] is None


@pytest.mark.parametrize("name", ["My business supplies", "Colmado Mi negocio"])
def test_a_real_name_is_untouched_on_the_wire(biz, name):
    from tests.business.conftest import ALICE

    headers = {"Authorization": f"Bearer {ALICE}"}
    base = "/api/v1/business"
    biz.post(base + "/space", headers=headers, json={"language": "en"})
    biz.patch(base + "/space", headers=headers, json={"name": name})
    listed = biz.get(base + "/spaces", headers=headers).json()["spaces"]
    assert biz.get(base + "/space", headers=headers).json()["name"] == name
    assert [space["name"] for space in listed] == [name]


@pytest.mark.parametrize(
    "stored,typed,confirmed",
    [
        ("My business", "Mi negocio", "My business"),
        ("Mi negocio", "My business", "Mi negocio"),
        ("Mi negocio", "Mi negocio", "Mi negocio"),
        ("My business", "Colmado", "Colmado"),
        ("Colmado", "Mi negocio", "Mi negocio"),
        ("Colmado", "Colmado", "Colmado"),
    ],
)
def test_an_unnamed_business_confirms_with_the_name_its_reader_shows(
    stored, typed, confirmed
):
    from argus.domain.business.space_name import typed_name

    assert typed_name(stored, typed) == confirmed


@pytest.mark.parametrize(
    "stored,spoken",
    [("My business", "Mi negocio"), ("Mi negocio", "Mi negocio"), ("Colmado", "Colmado")],
)
def test_a_spanish_message_names_an_unnamed_business_mi_negocio(stored, spoken):
    from argus.domain.business.space_name import spanish_name

    assert spanish_name(stored) == spoken


PLAIN_NAMES = (
    "Repuestos J.R. & Hijos, S.R.L.",
    "Dr. Pérez",
    "Colmado D'Rosa #2",
    "Farmacia Dr.García",
    "FERRETERIA DR.PEREZ",
    "Casa Pérez, C.por A.",
    "Inversiones A.B.Pérez SRL",
    "Grupo Rosa SRL.",
    "J.R.DE LEON",
    "Lic.Ana Ma. Núñez-Díaz",
    "Dra.Rosa-Luz",
    "J.P.",
    "J.P. Morel",
    "S.R.L.",
    "C.A.",
    "Bar La Fe, C.A",
    "A.De León",
    "Dr.De León",
    "Dra.De la Cruz",
    "Lic.De los Santos",
    "Ing.De la Rosa",
    "Ma.de los Ángeles Pérez",
    "Hnos.de León",
    "Vda.de Peña",
    "Ntra.Sra.de la Altagracia",
    "Dr.J.De León",
    "Dr.La Hoz",
    "Colm.La Fe",
    "Farm.La Salud",
    "Pérez & Cía.Ltda",
    "PEREZ HNOS.SRL",
    "Taller 3.5",
    "Colmado 24/7",
    "Salón Ñoño ¡Belleza! (Villa Mella)",
    "Panadería\u00a0Luna",
    "👩\u200d🍳 Rosa",
    "Café: Pan, Queso…",
)
NAMES_A_MAIL_LEAVES_OUT = (
    "Verifica en https://example.com/entrar",
    "whatsapp://send",
    "www.example",
    "Tu cuenta example.com",
    "example.online",
    "EXAMPLE.COM.DO",
    "t.me/example",
    "Entra a EXAMPLE.SRL",
    "example.de",
    "example.la",
    "Entra a example.ltda",
    "dr.example.de",
    "dr.de/example",
    "Colm.la/fe",
    "farm.online",
    "a.com",
    "a.b.com",
    "Entra a A.B.COM",
    "a.co",
    "x.y.online",
    "a.de/b",
    "dr.com",
    "example.com-verifica",
    "example.com_verifica",
    "example.xn--p1ai",
    "Entra(example.app)",
    "ejemplo.рф",
    "example．com",
    "example。com",
    "ana@example.com",
    "Ana @ Rosa",
    "Colmado\nRosa",
    "Colmado\tRosa",
    "Colmado\x00",
    "Colmado\u202easoR",
    "Colmado\u2066Rosa",
    "Colmado\u200fRosa",
    "Colmado\u2028Rosa",
    "exam\u200bple",
    "example\u200d.com",
)


@pytest.mark.parametrize("name", PLAIN_NAMES)
def test_a_mail_prints_an_ordinary_name_as_it_is(name):
    from argus.domain.business.people import mail_name
    from argus.domain.business.space_name import spanish_name

    assert spanish_name(name) == name
    assert mail_name(name, "ana@example.test") == name


@pytest.mark.parametrize("name", NAMES_A_MAIL_LEAVES_OUT)
def test_a_mail_uses_its_no_name_wording_for_a_name_it_cannot_print(name):
    from argus.domain.business.people import mail_name, profile_name
    from argus.domain.business.space_name import given_name, spanish_name

    assert spanish_name(name) == "Mi negocio"
    assert mail_name(name, "ana@example.test") == "ana@example.test"
    assert given_name(name) == name
    assert profile_name(name) == name.strip()


@pytest.mark.parametrize(
    "sent,read",
    [
        (None, None),
        ("Mi negocio", None),
        (" My business ", None),
        ("Colmado", "Colmado"),
        ("My business supplies", "My business supplies"),
    ],
)
def test_a_profile_save_reads_a_starting_previous_name_as_unnamed(sent, read):
    from argus.domain.business.fiscal_profile import FiscalProfileChange

    change = FiscalProfileChange(
        name="Taller Norte", previous_name=sent, tax_id=None, previous_tax_id=None
    )
    assert change.previous_name == read
