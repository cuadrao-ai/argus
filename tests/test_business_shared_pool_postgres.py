"""Management operations keep the grant lock without reacquiring its pool."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from datetime import date
from threading import Barrier, Event
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from argus.api import (
    bank_matching,
    business_spaces,
    email_intake,
    financial_accounts,
    profile_images,
)
from argus.api.business import (
    BusinessContext,
    BusinessPerson,
    require_business_document_write,
    require_business_management,
    require_business_person,
)
from argus.api.documents import DocumentContext, require_document_context
from argus.api.routers import business, business_logo
from argus.api.routers import email_intake as email_routes
from argus.domain.business.access import PostgresAccessStore
from argus.domain.business.roles import BusinessRole
from argus.domain.business.scope import BusinessScope
from argus.domain.business.service import BusinessService
from argus.domain.business.spaces import PostgresSpaceStore
from argus.domain.ingestion.email_intake.service import (
    EmailCapture,
    grant_route_authority,
)
from argus.domain.ingestion.email_intake.store import PostgresEmailStore
from argus.domain.owner_scope import BusinessSpace
from argus.domain.profile_images import ProfileImages
from argus.domain.profile_images import business as logo_subject
from argus.domain.profile_images.objects import InMemoryProfileImageObjects
from argus.domain.profile_images.store import PostgresProfileImageStore
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.testclient import TestClient
from psycopg_pool import ConnectionPool

from tests import test_business_actions_postgres as shared_actions
from tests.business_cleanup import delete_spaces
from tests.profile_images.pictures import png
from tests.profile_images.test_service import HeldAtWrite, overlap

actions = shared_actions.actions
users = shared_actions.users
shared = shared_actions.shared

pytestmark = [
    pytest.mark.skipif(not shared.DSN, reason="Disposable PostgreSQL required"),
    pytest.mark.owner_acts,
]


@pytest.fixture
def management(actions, monkeypatch, request):
    service, actor, grant = actions
    size = 1 if getattr(request, "param", True) == "single" else 2
    with ConnectionPool(shared.DSN, min_size=size, max_size=size, timeout=0.5) as pool:
        scope = BusinessScope(
            person_id=actor.owner_id,
            owner=BusinessSpace(str(actor.actor.space_id)),
            actor_id=str(actor.actor.actor_id),
            grant_id=str(grant),
        )
        context = BusinessContext(
            scope, BusinessService(Mock(), service.imports)
        )
        monkeypatch.setattr(service.imports.money.accounts._repository, "_pool", pool)
        runtime = EmailCapture(
            PostgresEmailStore(pool),
            Mock(),
            grant_route_authority(pool),
            Mock(),
            lambda: True,
        )
        if getattr(request, "param", True):
            runtime.store.create_route(
                recipient=f"{uuid4().hex}@recibos.example.test",
                space_id=scope.owner.space_id,
                principal_id=scope.person_id,
                granted_by=scope.acting_person_id,
                grant_id=scope.grant_id,
            )
        monkeypatch.setattr(email_intake, "_runtime", runtime)
        monkeypatch.setattr(business_spaces, "_spaces", PostgresSpaceStore(pool))
        monkeypatch.setattr(business_spaces, "_access", PostgresAccessStore(pool))
        monkeypatch.setattr(
            profile_images,
            "_images",
            ProfileImages(PostgresProfileImageStore(pool), InMemoryProfileImageObjects()),
        )
        request = Request(
            {
                "type": "http",
                "method": "POST",
                "path": "/business",
                "headers": [],
                "app": SimpleNamespace(
                    state=SimpleNamespace(financial_accounts_pool=pool)
                ),
            }
        )
        request.state.request_id = str(uuid4())
        yield pool, request, context


def create_account(request, context):
    return business.create_account(
        request,
        Response(),
        business.CreateBusinessAccount(
            type="checking", currency="DOP", nickname=uuid4().hex
        ),
        idempotency_key=uuid4().hex,
        context=context,
    )


@pytest.mark.parametrize("operation", ["email", "account", "logo"])
def test_two_management_requests_reuse_their_grant_connections(management, operation):
    pool, request, context = management
    ready = Barrier(2, timeout=3)

    def run():
        with contextmanager(require_business_management)(request, context) as guarded:
            ready.wait()
            connection = guarded.connection
            settings = (
                connection.row_factory,
                connection.autocommit,
                connection.isolation_level,
            )
            transaction_id = connection.execute("select txid_current()").fetchone()[0]
            if operation == "email":
                result = email_routes.create_receiving_address(
                    request, Response(), guarded
                )
                assert result["receiving_address"] is not None
            elif operation == "account":
                result = create_account(request, guarded)
                assert result["currency"] == "DOP"
                account_id = result["id"]
            else:
                assert business_logo.delete_logo(request, guarded).status_code == 204
                assert (
                    business_logo._payload(
                        request, context.scope.owner.space_id, guarded.connection
                    )["id"]
                    == context.scope.owner.space_id
                )

            assert settings == (
                connection.row_factory,
                connection.autocommit,
                connection.isolation_level,
            )
            assert (
                connection.execute("select txid_current()").fetchone()[0]
                == transaction_id
            )
            return account_id if operation == "account" else None

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(run) for _ in range(2)]
        for future in futures:
            account_id = future.result(timeout=4)
            if operation == "account":
                assert (
                    context.service.imports.money.accounts.get(
                        user_id=context.scope.person_id,
                        account_id=account_id,
                        scope=context.scope.owner,
                    ).account.id
                    == account_id
                )
    assert pool.get_stats().get("requests_waiting", 0) == 0


def test_management_failure_rolls_back_account_write(management):
    pool, request, context = management
    with pytest.raises(RuntimeError, match="abort"):
        with contextmanager(require_business_management)(request, context) as guarded:
            result = create_account(request, guarded)
            raise RuntimeError("abort")
    with pool.connection() as connection:
        assert (
            connection.execute(
                "select id from public.financial_accounts where id = %s", (result["id"],)
            ).fetchone()
            is None
        )
    # A failed request returns its slot and cannot leave a borrowed connection behind.
    with contextmanager(require_business_management)(request, context) as guarded:
        assert create_account(request, guarded)["currency"] == "DOP"


def test_management_revoked_grant_denies_before_writing(management, users):
    pool, request, context = management
    from argus.domain.business.roles import BusinessRole

    with pool.connection() as connection:
        grant = connection.execute(
            "insert into public.business_client_grants"
            "(space_id,grantee_id,issuer_id,business_role,capabilities,revoked_at)"
            " values(%s,%s,%s,'admin',array['read','prepare'],now()) returning id",
            (context.scope.owner.space_id, users["other"], context.scope.person_id),
        ).fetchone()[0]
    context = replace(
        context,
        scope=replace(
            context.scope,
            actor_id=users["other"],
            grant_id=str(grant),
            business_role=BusinessRole.ADMIN,
        ),
    )
    with pytest.raises(HTTPException) as error:
        with contextmanager(require_business_management)(request, context):
            pytest.fail("Revoked grant reached the route")
    assert error.value.status_code == 403
    assert pool.get_stats().get("requests_waiting", 0) == 0


@pytest.mark.parametrize("callback", ["account", "catalog", "import"])
def test_bank_callbacks_reuse_authorized_transaction(
    management, actions, monkeypatch, callback
):
    from argus.domain.business.bank.service import bank_matching_service

    pool, request, context = management
    _, actor, grant = actions
    account_id = UUID(create_account(request, context)["id"])
    monkeypatch.setattr(bank_matching, "business_bank_matching_enabled", lambda: True)
    monkeypatch.setattr(
        financial_accounts, "_service", context.service.imports.money.accounts
    )
    bank_matching.start_bank_matching(request.app)
    service = bank_matching_service()
    assert service is not None
    ready = Barrier(2, timeout=3)

    def run():
        with service.store.authorized_transaction(actor.actor, grant, "prepare"):
            ready.wait()
            if callback == "account":
                found = service.account_of(
                    actor.actor.space_id, UUID(actor.owner_id), account_id
                )
                assert found.account_id == account_id
            elif callback == "catalog":
                assert (
                    service.catalog.approved_targets(
                        actor.actor.space_id,
                        kind="receipt",
                        period_start=date(2026, 1, 1),
                        period_end=date(2026, 12, 31),
                    )
                    == ()
                )
            else:
                result = service.import_statement(
                    space_id=actor.actor.space_id,
                    actor_id=actor.actor.actor_id,
                    owner_id=UUID(actor.owner_id),
                    capabilities=frozenset({"prepare"}),
                    content=b"# synthetic\nFecha,Descripcion,Debito,Credito,Moneda\n01/10/2026,Synthetic receipt,10.00,,DOP\n",
                    account_id=account_id,
                    reader_id=None,
                    mapping=None,
                    idempotency_key=str(uuid4()),
                )
                assert len(result.lines) == 1

    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(run) for _ in range(2)]
            for future in futures:
                future.result(timeout=4)
    finally:
        bank_matching.stop_bank_matching(request.app)


def test_concurrent_refund_dossiers_reuse_owner_transaction(
    management, actions, monkeypatch
):
    from threading import local

    from argus.domain.business.contracts.actions import ReviewDraft
    from argus.domain.business.contracts.facts import BusinessFactPatch

    pool, _, _ = management
    service, actor, _ = actions
    draft, version = shared_actions.create(service, actor)
    service.review(
        actor,
        draft,
        ReviewDraft(
            version=version,
            facts=BusinessFactPatch.model_validate(
                {
                    "kind": {"state": "known", "value": "refund"},
                    "currency": {"state": "known", "value": "DOP"},
                    "occurred_on": {"state": "known", "value": "2026-10-01"},
                }
            ),
        ),
        str(uuid4()),
    )
    monkeypatch.setattr(service.authority, "pool", pool)
    ready, seen = Barrier(2, timeout=3), local()
    getconn = pool.getconn

    def acquire(*args, **kwargs):
        connection = getconn(*args, **kwargs)
        if not getattr(seen, "arrived", False):
            seen.arrived = True
            ready.wait()
        return connection

    monkeypatch.setattr(pool, "getconn", acquire)
    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(service.dossier, actor, draft) for _ in range(2)]
        for future in futures:
            result = future.result(timeout=4)
            assert result.facts.kind.value == "refund"
            assert result.refund_candidates == ()


def test_async_logo_uploads_keep_distinct_borrowed_connections(management, users, monkeypatch):
    import asyncio

    pool, request, context = management
    other, _ = PostgresSpaceStore(pool).create(users["other"], "Synthetic second")
    grant = next(
        entry for entry in PostgresAccessStore(pool).spaces_for(users["other"])
        if entry.space_id == other.id
    )
    second = replace(context, scope=BusinessScope(
        person_id=users["other"], owner=BusinessSpace(other.id),
        actor_id=users["other"], grant_id=grant.grant_id,
    ))
    ready = Barrier(2, timeout=3)
    connections = []
    payload = business_logo._payload

    def read(request, space_id, connection):
        connections.append(connection)
        ready.wait()
        return payload(request, space_id, connection)

    monkeypatch.setattr(business_logo, "_payload", read)

    async def exercise():
        upload = "image/png", png()
        results = await asyncio.wait_for(asyncio.gather(
            asyncio.to_thread(business_logo.put_logo, request, upload, context),
            asyncio.to_thread(business_logo.put_logo, request, upload, second),
        ), timeout=6)
        assert [result["id"] for result in results] == [context.scope.owner.space_id, other.id]
        assert all(result["logo_url"] for result in results)

    asyncio.run(exercise())
    assert len(connections) == 2 and connections[0] is not connections[1]


@pytest.mark.parametrize("management", ["single"], indirect=True)
@pytest.mark.parametrize("action", ["read", "revoke"])
def test_logo_conversion_leaves_a_single_connection_free_and_rechecks_manage(
    management, users, monkeypatch, action,
):
    from argus.domain.profile_images import service

    pool, request, context = management
    with pool.connection() as db:
        grant = db.execute(
            "insert into public.business_client_grants"
            "(space_id,grantee_id,issuer_id,business_role,capabilities)"
            " values(%s,%s,%s,'admin',array['read','prepare','approve']) returning id",
            (context.scope.owner.space_id, users["other"], context.scope.person_id),
        ).fetchone()[0]
    context = replace(context, scope=replace(
        context.scope, actor_id=users["other"], grant_id=str(grant),
        business_role=BusinessRole.ADMIN,
    ))
    images = profile_images.profile_images()
    started, release = Event(), Event()
    convert = service.square_webp

    def blocked(*args, **kwargs):
        started.set()
        assert release.wait(4)
        return convert(*args, **kwargs)

    monkeypatch.setattr(service, "square_webp", blocked)
    app = FastAPI()
    app.state.financial_accounts_pool = pool

    def selected(request: Request) -> BusinessContext:
        request.state.request_id = "synthetic"
        return context

    app.dependency_overrides[require_document_context] = lambda: DocumentContext(
        Mock(), users["other"]
    )
    app.dependency_overrides[require_business_document_write] = selected
    app.dependency_overrides[require_business_person] = lambda: BusinessPerson(
        users["other"], PostgresSpaceStore(pool)
    )
    app.include_router(business_logo.router, prefix="/business")
    app.add_api_route("/business/space", business.get_space, methods=["GET"])
    headers = {"content-type": "image/png", "X-Business-Grant": str(grant)}
    with TestClient(app) as client, ThreadPoolExecutor(max_workers=1) as executor:
        saving = executor.submit(client.put, "/business/logo", content=png(), headers=headers)
        try:
            assert started.wait(3)
            if action == "read":
                read = client.get("/business/space", headers=headers)
                assert read.status_code == 200, read.text
                assert read.json()["logo_url"] is None
            else:
                with pool.connection() as db:
                    db.execute(
                        "update public.business_client_grants set revoked_at=clock_timestamp() where id=%s",
                        (grant,),
                    )
        finally:
            release.set()
        saved = saving.result(timeout=5)
        if action == "read":
            assert saved.status_code == 200 and saved.json()["logo_url"]
        else:
            assert saved.status_code == 403, saved.text
            assert saved.json()["detail"]["code"] == "business_permission_denied"
            assert not images.objects.files(logo_subject(context.scope.owner.space_id).folder)
            assert not images.url(logo_subject(context.scope.owner.space_id))


def test_logo_upload_and_erasure_leave_neither_row_nor_object(management, monkeypatch):
    pool, request, context = management
    subject = logo_subject(context.scope.owner.space_id)
    objects = HeldAtWrite()
    images = ProfileImages(PostgresProfileImageStore(pool), objects)
    monkeypatch.setattr(profile_images, "_images", images)

    def erase_closed():
        # Close waits for a write that already holds its management grant.
        with pool.connection() as db:
            db.execute(
                "update public.spaces set closed_at=clock_timestamp() where id=%s",
                (subject.id,),
            )
        images.erase(subject)
        with pool.connection() as db:
            delete_spaces(db, "id = %s", (subject.id,))

    overlap(
        objects,
        lambda: business_logo.put_logo(request, ("image/png", png()), context),
        erase_closed,
    )
    assert objects.objects == {}
    assert PostgresProfileImageStore(pool).get_many("business", [subject.id]) == {}
