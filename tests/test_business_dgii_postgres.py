import io
import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from pathlib import Path
from uuid import uuid4
from zipfile import ZipFile

import pytest
from argus.domain.business.authority import ActionError
from argus.domain.business.contracts.actions import (
    ApproveExpense,
    ApproveIncome,
    ApproveRefund,
    CaptureNote,
    ResolveDuplicate,
    ReviewDraft,
)
from argus.domain.business.contracts.authority import TrustedActor
from argus.domain.business.contracts.dgii import FiscalReview, PurchaseReview
from argus.domain.business.contracts.facts import BusinessFactPatch
from argus.domain.business.dgii_export import line_values
from argus.domain.business.export import ExportPeriod, export_package
from argus.domain.business.fiscal_profile import (
    FiscalProfileChange,
    read_profile,
    set_profile,
)
from argus.domain.business.reporting_store import read_export_source
from argus.domain.ingestion.documents.objects import InMemorySourceObjects
from argus.domain.recording.repository import NewAccount
from psycopg.rows import dict_row

from tests import test_business_actions_postgres as shared
from tests.business_accept_support import seen_gaps
from tests.dgii.test_packet import packet
from tests.tax_id_support import business_cedula, business_rnc

users = shared.users
shared_actions = shared.actions
pytestmark = [shared.pytestmark, pytest.mark.owner_acts]
FIXTURES = Path(__file__).parent / "dgii/fixtures"
INPUTS = json.loads((FIXTURES / "practice-inputs.json").read_text())["records"]
ORACLE = {
    row["id"]: row
    for row in json.loads((FIXTURES / "practice-oracle.json").read_text())["records"]
}
PRACTICE_NAME = "PRÁCTICA José"


@pytest.fixture
def actions(shared_actions):
    from argus.domain.business.spaces import PostgresSpaceStore

    service, context, grant = shared_actions
    PostgresSpaceStore(service.authority.pool).rename(context.owner_id, PRACTICE_NAME)
    yield service, context, grant


def filer_change(
    value: str | None,
    previous: str | None = None,
    *,
    name: str = PRACTICE_NAME,
    previous_name: str = PRACTICE_NAME,
):
    def tax(digits: str | None):
        if digits is None:
            return None
        return {"type": "cedula" if len(digits) == 11 else "rnc", "value": digits}

    return FiscalProfileChange(
        name=name,
        previous_name=previous_name,
        tax_id=tax(value),
        previous_tax_id=tax(previous),
    )


def business_account(service, context, kind="cash", nickname="PRÁCTICA caja"):
    return service.imports.money.repository.create(
        user_id=context.owner_id,
        idempotency_key=str(uuid4()),
        identity_hash=uuid4().hex,
        account=NewAccount(
            type=kind,
            currency="DOP",
            nickname=nickname,
            ownership_share_bps=10000,
        ),
        opening=shared.shared._opening(
            1000000, datetime(2026, 9, 1, 12, tzinfo=timezone.utc)
        ),
        scope=context.scope,
    ).stored.account.id


def cash_account(service, context):
    return business_account(service, context)


def reviewed(service, context, account, index=0, purchase=None, override=None):
    result, kind = review(service, context, account, index, purchase, override)
    assert result.outcome == "applied", result
    return result.draft_id, result.version, kind


def review(
    service, context, account, index=0, purchase=None, override=None, declared=None
):
    item = INPUTS[index]
    data = ORACLE[item["record_id"]]
    value = json.loads(json.dumps(item["input"]))
    if purchase:
        value["declaration"]["purchase_activity_id"] = str(purchase)
    if override:
        value["fiscal"].update(override)
    if declared:
        value["declaration"].update(declared)
    capture = service.capture(
        context,
        CaptureNote(
            text=f"PRÁCTICA {item['record_id']} {data['date']} {data['gross']} DOP"
        ),
        str(uuid4()),
    )
    kind = (
        "refund"
        if purchase
        else "expense"
        if value["declaration"]["form"] == "606"
        else "income"
    )
    facts = BusinessFactPatch.model_validate(
        {
            name: {"state": "known", "value": value}
            for name, value in {
                "kind": kind,
                "amount": data["gross"],
                "currency": "DOP",
                "occurred_on": data["date"],
                "counterparty": f"PRÁCTICA {item['record_id']}",
                "funding": {"kind": "business_account", "account_id": str(account)},
                "business_share": {"kind": "all"},
                "receipt_state": "fiscal_receipt",
            }.items()
        }
    )
    result = service.review(
        context,
        capture.draft_id,
        ReviewDraft(
            version=capture.version, facts=facts, dgii=FiscalReview.model_validate(value)
        ),
        str(uuid4()),
    )
    return result, kind


def handover_dgii(service, context, period):
    """The DGII summary the handover ZIP carries for ``period`` and, per form,
    the line values of each approved record the summary places on it."""

    blob = export_package(service.authority, context, period, InMemorySourceObjects()).content
    with ZipFile(io.BytesIO(blob)) as archive:
        manifest = json.loads(archive.read("manifest.json"))["dgii"]
    approved = read_export_source(service.authority, context).approved
    return manifest, {
        form: [
            line_values(approved[item["activity_id"]])
            for item in manifest["reconciliation"]
            if item["disposition"] == form
        ]
        for form in manifest["forms"]
    }


def approve(service, context, draft):
    identifier, version, kind = draft
    gaps = seen_gaps(service, context, identifier)
    request = {
        "expense": ApproveExpense(
            version=version, action="record_expense", accept_gaps=gaps
        ),
        "income": ApproveIncome(
            version=version, action="record_income", accept_gaps=gaps
        ),
        "refund": ApproveRefund(
            version=version, action="record_refund", accept_gaps=gaps
        ),
    }[kind]
    return {
        "expense": service.approve,
        "income": service.approve_income,
        "refund": service.approve_refund,
    }[kind](context, identifier, request, str(uuid4()))


def test_practice_human_capture_revision_approval_and_actual_export(actions):
    """Detail lines match the practice packet.

    Activity ids do not define annex order, so the comparison ignores line order.
    The seeded-month test locks supplied-record order.
    """
    service, context, _ = actions
    account = cash_account(service, context)
    set_profile(
        service.authority,
        context,
        filer_change(business_rnc()),
        "rnc",
    )
    first = None
    drafts = []
    for index in range(6):
        draft = reviewed(service, context, account, index, first if index == 3 else None)
        outcome = approve(service, context, draft)
        assert outcome.outcome == "applied", outcome
        if index == 0:
            first = outcome.activity_id
        drafts.append(draft)
    period = ExportPeriod(date(2026, 9, 1), date(2026, 9, 30))
    blob = export_package(service.authority, context, period, InMemorySourceObjects()).content
    with ZipFile(io.BytesIO(blob)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
    assert manifest["dgii"]["issues"] == []
    assert manifest["dgii"]["totals_dop"]["itbis_por_adelantar"] == "252.00"
    assert manifest["dgii"]["totals_dop"]["itbis_facturado"] == "450.00"
    assert len(manifest["records"]) == 6
    reference = packet()
    summary, rows = handover_dgii(service, context, period)
    assert summary["forms"] == reference.manifest["forms"]
    assert summary["totals_dop"] == reference.manifest["totals_dop"]
    for form in ("606", "607"):
        assert sorted(rows[form]) == sorted(reference.rows[form])
    output = os.getenv("CUADRAO_DGII_FIXTURE_OUTPUT")
    if output:
        root = Path(output)
        root.mkdir(parents=True, exist_ok=True)
        (root / "taller-ensayo-local-export.zip").write_bytes(blob)
    for draft, _, _ in drafts:
        dossier = service.dossier(context, draft)
        assert dossier.dgii is not None
        assert dossier.history[-1].after_dgii is not None
        assert dossier.history[-1].actor.actor_id == context.actor.actor_id
        assert dossier.approval_result.approved_revision == dossier.history[-1].version


@pytest.mark.parametrize(
    "answer",
    [{"category": "02"}, {"payment_method": "01"}, {"paid_on": "2026-09-08"}],
    ids=["tipo de gasto", "forma de pago", "fecha de pago"],
)
def test_practice_consumer_purchase_takes_no_606_answer(actions, answer):
    """P03 is a B02 purchase the 606 never lists: a review that answers its
    Tipo de gasto, Forma de pago or Fecha de pago is refused."""

    service, context, _ = actions
    account = cash_account(service, context)
    result, _ = review(service, context, account, 2, declared=answer)
    assert (result.outcome, result.code) == (
        "invalid_input",
        "business_606_not_applicable",
    )


@pytest.mark.parametrize("sale,buyer", [(False, None), (True, "199990048"), (True, None)])
def test_fiscal_duplicate_approvals_create_one_money_activity(actions, sale, buyer):
    service, context, _ = actions
    account = cash_account(service, context)
    index = 4 if sale else 0
    first = reviewed(service, context, account, index)
    second = reviewed(
        service, context, account, index, override={"rnc": buyer} if sale else None
    )
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(
            executor.map(lambda draft: approve(service, context, draft), [first, second])
        )
    assert sorted(result.outcome for result in results) == ["applied", "invalid_input"]
    assert next(
        result.code for result in results if result.outcome == "invalid_input"
    ) == ("fiscal_duplicate_document" if sale else "duplicate_comprobante")
    kept = next(
        draft
        for draft, result in zip((first, second), results, strict=True)
        if result.outcome == "applied"
    )
    refused = next(
        draft
        for draft, result in zip((first, second), results, strict=True)
        if result.outcome == "invalid_input"
    )
    dossier = service.dossier(context, refused[0])
    [candidate] = dossier.duplicate_candidates
    assert (candidate.draft_id, candidate.basis, candidate.decisions) == (
        kept[0],
        "fiscal_number",
        ("same_purchase",),
    )
    decision = service.resolve_duplicate(
        context,
        refused[0],
        ResolveDuplicate(
            version=dossier.version,
            other_draft_id=candidate.draft_id,
            other_version=candidate.version,
            decision="different_purchase",
        ),
        str(uuid4()),
    )
    assert (decision.outcome, decision.code) == (
        "invalid_input",
        "duplicate_same_comprobante",
    )
    with service.authority.pool.connection() as db:
        assert (
            db.execute(
                "select count(*) from public.financial_records where user_id=%s and record_kind in ('expense','income')",
                (context.owner_id,),
            ).fetchone()[0]
            == 1
        )


def test_conflicting_amount_same_ncf_is_refused_before_money_and_review_keeps_tax(
    actions,
):
    service, context, _ = actions
    account = cash_account(service, context)
    first = reviewed(service, context, account)
    assert approve(service, context, first).outcome == "applied"
    second = reviewed(service, context, account)
    changed = service.review(
        context,
        second[0],
        ReviewDraft(
            version=second[1],
            facts=BusinessFactPatch(amount={"state": "known", "value": "1200"}),
        ),
        "amount-change",
    )
    before = service.dossier(context, second[0])
    assert before.dgii is not None
    change = before.history[-1]
    assert change.before_dgii.services_amount == "0.00"
    assert change.after_dgii == change.before_dgii.model_copy(
        update={"services_amount": "20.00"}
    )
    assert change.inherited_declaration_fields == ("services_amount",)
    outcome = approve(service, context, (second[0], changed.version, second[2]))
    assert outcome.code == "duplicate_comprobante"
    assert outcome.existing_record_id == first[0]


def test_accountant_cannot_change_rnc_or_approve_refund_but_reads_same_fiscal_packet(
    actions, users
):
    service, context, _ = actions
    with service.authority.pool.connection() as db:
        grant = db.execute(
            "insert into public.business_client_grants(space_id,grantee_id,issuer_id,capabilities) values(%s,%s,%s,array['read','prepare']) returning id",
            (context.actor.space_id, users["other"], users["owner"]),
        ).fetchone()[0]
    accountant = service.resolve_actor(
        TrustedActor(
            actor_id=users["other"], actor_kind="member", space_id=context.actor.space_id
        ),
        grant_id=grant,
    )
    assert read_profile(service.authority, accountant)["can_edit"] is False
    with pytest.raises(ActionError, match="business_permission_denied"):
        set_profile(
            service.authority,
            accountant,
            filer_change(business_rnc()),
            "rnc",
        )
    denied = service.approve_refund(
        accountant, uuid4(), ApproveRefund(version=1, action="record_refund"), "refund"
    )
    assert denied.code == "business_permission_denied"
    period = ExportPeriod(date(2026, 9, 1), date(2026, 9, 30))
    owner_blob = export_package(
        service.authority, context, period, InMemorySourceObjects()
    ).content
    accountant_blob = export_package(
        service.authority, accountant, period, InMemorySourceObjects()
    ).content
    with (
        ZipFile(io.BytesIO(owner_blob)) as owner,
        ZipFile(io.BytesIO(accountant_blob)) as other,
    ):
        assert (
            json.loads(owner.read("manifest.json"))["dgii"]
            == json.loads(other.read("manifest.json"))["dgii"]
        )


def test_rnc_profile_revision_and_accepted_fiscal_edit_keep_the_original_activity(actions):
    service, context, _ = actions
    account = cash_account(service, context)
    command = filer_change(business_rnc())
    assert set_profile(service.authority, context, command, "same") == set_profile(
        service.authority, context, command, "same"
    )
    with pytest.raises(ActionError, match="stale_version"):
        set_profile(
            service.authority,
            context,
            filer_change(None),
            "stale",
        )
    draft = reviewed(service, context, account)
    assert approve(service, context, draft).outcome == "applied"
    saved = service.dossier(context, draft[0])
    corrected = json.loads(json.dumps(INPUTS[0]["input"]))
    corrected["fiscal"]["ncf"] = "B0100000091"
    result = service.review(
        context,
        draft[0],
        ReviewDraft(version=saved.version, dgii=FiscalReview.model_validate(corrected)),
        "late-fiscal",
    )
    assert result.outcome == "applied", result
    after = service.dossier(context, draft[0])
    assert after.review_state == "accepted"
    assert after.facts.fiscal.ncf.value == "B0100000091"
    assert after.approval_result == saved.approval_result
    assert len(read_export_source(service.authority, context).approved) == 1


def test_legacy_printed_supplier_identity_blocks_new_canonical_duplicate(actions):
    from dataclasses import replace

    from argus.domain.business.actions import mutations
    from argus.domain.business.contracts.facts import BusinessResolution
    from argus.domain.business.transactions import transaction

    service, context, _ = actions
    account = cash_account(service, context)
    first = reviewed(service, context, account)
    source_id = shared.source(
        service,
        context,
        "PRÁCTICA legacy printed source RNC 199-99002-1, NCF b0100000001",
    )
    with transaction(service.authority, context, "prepare") as tx:
        event = tx.imports.event(str(first[0]))
        facts = BusinessResolution.model_validate(event.resolution["business"]).facts
        fiscal = facts.fiscal.model_copy(
            update={
                "rnc": facts.fiscal.rnc.model_copy(update={"value": "199-99002-1"}),
                "ncf": facts.fiscal.ncf.model_copy(update={"value": "b0100000001"}),
            }
        )
        event = replace(event, version=event.version + 1)
        changed = mutations.save_revision(
            tx,
            event,
            facts,
            facts.model_copy(update={"fiscal": fiscal}),
            (source_id,),
            tx.authorization.provenance,
            None,
        )
    assert (
        approve(service, context, (first[0], changed.version, first[2])).outcome
        == "applied"
    )
    second = reviewed(service, context, account)
    assert approve(service, context, second).code == "duplicate_comprobante"


def test_fiscal_profile_api_and_column_privileges_keep_owner_boundary(actions, users):
    from argus.api.business import BusinessPerson, require_business_person
    from argus.api.business_drafts import DraftContext, require_drafts
    from argus.api.routers.business_fiscal import router
    from argus.domain.business.spaces import PostgresSpaceStore
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    service, context, grant = actions
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[require_drafts] = lambda: DraftContext(
        service, context.actor.actor_id, str(context.actor.space_id), grant
    )
    app.dependency_overrides[require_business_person] = lambda: BusinessPerson(
        str(context.actor.actor_id), PostgresSpaceStore(service.authority.pool)
    )

    @app.middleware("http")
    async def request_id(request, call_next):
        request.state.request_id = "dgii-synthetic-api"
        return await call_next(request)

    with TestClient(app) as client:
        profile = client.get("/business/fiscal-profile")
        assert profile.status_code == 200 and profile.json() == {
            "name": "PRÁCTICA José",
            "tax_id": None,
            "legal_name": None,
            "can_edit": True,
        }
        assert profile.headers["cache-control"] == "no-store"
        fields = client.get("/business/fiscal-profile/fields")
        assert fields.status_code == 200
        assert next(
            field for field in fields.json()["607"] if field["name"] == "income_type"
        )["options"] == ["1", "2", "3", "4", "5", "6"]
        invalid = client.patch(
            "/business/fiscal-profile",
            json={
                "name": "PRÁCTICA José",
                "previous_name": "PRÁCTICA José",
                "tax_id": {"type": "rnc", "value": "000000000"},
                "previous_tax_id": None,
            },
            headers={"Idempotency-Key": "invalid"},
        )
        assert (
            invalid.status_code == 422
            and invalid.headers["cache-control"] == "no-store"
            and invalid.json()["detail"]["code"] == "tax_id_all_zero"
        )
        rnc = business_rnc()
        changed = client.patch(
            "/business/fiscal-profile",
            json={
                "name": "PRÁCTICA José",
                "previous_name": "PRÁCTICA José",
                "tax_id": {"type": "rnc", "value": f"{rnc[:3]}-{rnc[3:8]}-{rnc[8]}"},
                "previous_tax_id": None,
            },
            headers={"Idempotency-Key": "valid"},
        )
        assert changed.status_code == 200 and changed.json()["tax_id"] == {
            "type": "rnc",
            "value": rnc,
        }
        with service.authority.pool.connection() as db:
            db.execute(
                "insert into public.business_client_grants(space_id,grantee_id,issuer_id,business_role,capabilities) values(%s,%s,%s,'owner',array['read','prepare','approve'])",
                (context.actor.space_id, users["other"], context.owner_id),
            )
            assert (
                db.execute(
                    "select has_column_privilege('authenticated','public.spaces','business_rnc','SELECT')"
                ).fetchone()[0]
                is False
            )
            assert (
                db.execute(
                    "select has_column_privilege('anon','public.spaces','business_tax_id_type','UPDATE')"
                ).fetchone()[0]
                is False
            )
            db.execute(
                "update public.business_client_grants set revoked_at=now() where id=%s",
                (grant,),
            )
        denied = client.get("/business/fiscal-profile")
        assert denied.status_code == 404 and denied.headers["cache-control"] == "no-store"


def test_cedula_filer_persists_and_exports_both_formats(actions):
    service, context, _ = actions
    account = cash_account(service, context)
    filer = business_cedula()
    profile = set_profile(
        service.authority,
        context,
        filer_change(filer),
        "cedula-profile",
    )
    assert profile["tax_id"]["value"] == filer
    from psycopg.errors import CheckViolation

    with service.authority.pool.connection() as db:
        with pytest.raises(CheckViolation):
            with db.transaction():
                db.execute(
                    "update public.spaces set business_rnc=%s where id=%s",
                    ("00000000000", context.actor.space_id),
                )
    assert read_profile(service.authority, context)["tax_id"]["value"] == filer
    for index in (0, 4):
        assert (
            approve(service, context, reviewed(service, context, account, index)).outcome
            == "applied"
        )
    with ZipFile(
        io.BytesIO(
            export_package(
                service.authority,
                context,
                ExportPeriod(date(2026, 9, 1), date(2026, 9, 30)),
                InMemorySourceObjects(),
            ).content
        )
    ) as archive:
        manifest = json.loads(archive.read("manifest.json"))["dgii"]
    assert (manifest["reporter_rnc"], manifest["period"]) == (filer, "202609")
    for form in ("606", "607"):
        assert manifest["forms"][form]["status"] == "prepared_candidate"
        assert manifest["forms"][form]["record_count"] == 1


def _blank_purchase():
    return {
        "form": "606",
        "id_type": "1",
        "modified_ncf": None,
        "selective_tax": "1.10",
        "other_taxes": "2.20",
        "legal_tip": "0.25",
        "category": None,
        "paid_on": None,
        "services_amount": None,
        "goods_amount": None,
        "itbis_withheld": None,
        "itbis_proportionality": None,
        "itbis_cost": None,
        "itbis_perceived": None,
        "income_withholding_type": None,
        "income_withheld": None,
        "income_perceived": None,
        "payment_method": None,
    }


def test_purchase_review_save_applies_payment_withholding_and_the_base(actions):
    from argus.domain.business.contracts.facts import MontosReview

    service, context, _ = actions
    account = cash_account(service, context)
    capture = service.capture(
        context, CaptureNote(text="PRÁCTICA compra con centavos"), str(uuid4())
    )
    facts = BusinessFactPatch.model_validate(
        {
            name: {"state": "known", "value": value}
            for name, value in {
                "kind": "expense",
                "amount": "1180.55",
                "currency": "DOP",
                "occurred_on": "2026-09-03",
                "counterparty": "PRÁCTICA centavos",
                "funding": {"kind": "business_account", "account_id": str(account)},
                "business_share": {"kind": "all"},
                "receipt_state": "fiscal_receipt",
            }.items()
        }
    )
    stored = service.review(
        context,
        capture.draft_id,
        ReviewDraft(
            version=capture.version,
            facts=facts,
            montos=MontosReview(legal_tip={"state": "known", "value": "0.25"}),
            dgii=FiscalReview.model_validate(
                {
                    "fiscal": {
                        "rnc": "199990021",
                        "ncf": "B0100000001",
                        "itbis": "180.10",
                    },
                    "declaration": _blank_purchase(),
                }
            ),
        ),
        str(uuid4()),
    )
    assert stored.outcome == "applied", stored
    saved = service.review(
        context,
        capture.draft_id,
        ReviewDraft(
            version=stored.version,
            purchase=PurchaseReview(
                category="09",
                payment_method="04",
                paid_on=date(2026, 9, 3),
                itbis_withheld="18.40",
                income_withholding_type="02",
                income_withheld="10.15",
                goods_amount="996.90",
            ),
        ),
        str(uuid4()),
    )
    assert saved.outcome == "applied", saved
    dossier = service.dossier(context, capture.draft_id)
    assert dossier.dgii.goods_amount == "996.90"
    assert dossier.dgii.services_amount == "0.00"
    assert dossier.dgii.payment_method == "04"
    assert dossier.dgii.itbis_withheld == "18.40"
    assert dossier.dgii.income_withholding_type == "02"
    assert dossier.dgii.income_withheld == "10.15"
    assert dossier.history[-1].after_dgii.payment_method == "04"
    assert dossier.history[-1].after_dgii.goods_amount == "996.90"


def test_a_listed_bad_check_digit_stays_in_the_606(actions):
    service, context, _ = actions
    account = cash_account(service, context)
    set_profile(service.authority, context, filer_change(business_rnc()), "rnc")
    listed_rnc = "138888003"
    with service.authority.pool.connection() as connection, connection.transaction():
        connection.execute(
            "insert into public.dgii_rnc (rnc, name, trade_name, status, file_date)"
            " values (%s, %s, %s, 'ACTIVO', %s)",
            (listed_rnc, "FARMACIA CAROL", "FARMACIA", date(2026, 10, 17)),
        )
    try:
        draft = reviewed(service, context, account, override={"rnc": listed_rnc})
        assert approve(service, context, draft).outcome == "applied"
        blob = export_package(
            service.authority,
            context,
            ExportPeriod(date(2026, 9, 1), date(2026, 9, 30)),
            InMemorySourceObjects(),
        ).content
    finally:
        with service.authority.pool.connection() as connection, connection.transaction():
            connection.execute("delete from public.dgii_rnc where rnc=%s", (listed_rnc,))
    with ZipFile(io.BytesIO(blob)) as archive:
        manifest = json.loads(archive.read("manifest.json"))["dgii"]
    assert manifest["forms"]["606"]["status"] == "prepared_candidate"
    assert not any(
        item["code"] == "fiscal_identity_check_digit" for item in manifest["issues"]
    )
    assert not any(
        item["code"] == "fiscal_identity_check_digit" for item in manifest["warnings"]
    )
    assert manifest["rnc_checks"][0]["status"] == "verificado"
    assert manifest["rnc_checks"][0]["name"] == "FARMACIA CAROL"


def test_an_income_draft_without_a_declaration_does_not_gain_a_606(actions):
    service, context, _ = actions
    capture = service.capture(
        context, CaptureNote(text="PRÁCTICA ingreso sin declaración"), str(uuid4())
    )
    saved = service.review(
        context,
        capture.draft_id,
        ReviewDraft(
            version=capture.version,
            facts=BusinessFactPatch.model_validate(
                {
                    "kind": {"state": "known", "value": "income"},
                    "amount": {"state": "known", "value": "100.50"},
                }
            ),
            purchase=PurchaseReview(category="09", payment_method="04"),
        ),
        str(uuid4()),
    )
    assert saved.code == "fiscal_direction_unsupported", saved
    dossier = service.dossier(context, capture.draft_id)
    assert dossier.dgii is None and dossier.version == capture.version


def test_an_unnamed_business_saves_its_first_name_from_an_empty_field(actions):
    from argus.domain.business.spaces import PostgresSpaceStore

    service, context, _ = actions
    PostgresSpaceStore(service.authority.pool).rename(context.owner_id, "My business")
    assert read_profile(service.authority, context)["name"] == "My business"
    saved = set_profile(
        service.authority,
        context,
        FiscalProfileChange(
            name="Taller Norte",
            previous_name=None,
            tax_id=None,
            previous_tax_id=None,
        ),
        "profile-first-name",
    )
    assert saved["name"] == "Taller Norte"


def test_a_profile_save_moves_the_workspace_revision_only_with_a_new_name(actions):
    from argus.domain.business.spaces import PostgresSpaceStore

    service, context, _ = actions
    store = PostgresSpaceStore(service.authority.pool)

    def revision() -> int:
        return store.read_workspace(str(context.actor.actor_id), str(context.actor.space_id)).revision

    before = revision()
    rnc = business_rnc()
    set_profile(service.authority, context, filer_change(rnc), "same-name")
    assert revision() == before
    saved = set_profile(
        service.authority,
        context,
        filer_change(rnc, rnc, name="  Taller Norte  "),
        "new-name",
    )
    assert (saved["name"], revision()) == ("Taller Norte", before + 1)


def test_typed_profile_feeds_the_export_header_and_a_non_owner_cannot_edit(
    actions, users
):
    service, context, _ = actions
    rnc, cedula = business_rnc(), business_cedula()
    saved = set_profile(
        service.authority,
        context,
        FiscalProfileChange(
            name="Taller Norte",
            previous_name="PRÁCTICA José",
            tax_id={"type": "rnc", "value": f"{rnc[:3]}-{rnc[3:8]}-{rnc[8]}"},
            previous_tax_id=None,
        ),
        "profile-rnc",
    )
    assert saved == {
        "name": "Taller Norte",
        "tax_id": {"type": "rnc", "value": rnc},
        "legal_name": None,
        "can_edit": True,
        "retyped_drafts": 0,
    }
    profile = set_profile(
        service.authority,
        context,
        FiscalProfileChange(
            name="Taller Norte",
            previous_name="Taller Norte",
            tax_id={"type": "cedula", "value": f"{cedula[:3]} {cedula[3:10]} {cedula[10]}"},
            previous_tax_id={"type": "rnc", "value": rnc},
        ),
        "profile-cedula",
    )
    assert profile["tax_id"] == {"type": "cedula", "value": cedula}
    with service.authority.pool.connection() as db:
        row = (
            db.cursor(row_factory=dict_row)
            .execute(
                "select actor_id::text as actor_id, created_at, command"
                " from public.business_action_receipts"
                " where space_id=%s and idempotency_key=%s",
                (context.actor.space_id, "profile-cedula"),
            )
            .fetchone()
        )
        assert row["actor_id"] == str(context.actor.actor_id)
        assert row["created_at"] is not None
        assert row["command"]["tax_id"]["type"] == "cedula"
        assert row["command"]["tax_id"]["value"] == cedula
        assert row["command"]["name"] == "Taller Norte"
        from psycopg.errors import CheckViolation

        with pytest.raises(CheckViolation):
            with db.transaction():
                db.execute(
                    "update public.spaces set business_tax_id_type=%s, business_rnc=%s where id=%s",
                    ("rnc", cedula, context.actor.space_id),
                )
        with pytest.raises(CheckViolation):
            with db.transaction():
                db.execute(
                    "update public.spaces set business_tax_id_type=%s, business_rnc=%s where id=%s",
                    ("cedula", rnc, context.actor.space_id),
                )
    with service.authority.pool.connection() as db:
        grant = db.execute(
            "insert into public.business_client_grants(space_id,grantee_id,issuer_id,capabilities)"
            " values(%s,%s,%s,array['read','prepare']) returning id",
            (context.actor.space_id, users["other"], users["owner"]),
        ).fetchone()[0]
    accountant = service.resolve_actor(
        TrustedActor(
            actor_id=users["other"],
            actor_kind="member",
            space_id=context.actor.space_id,
        ),
        grant_id=grant,
    )
    assert read_profile(service.authority, accountant)["can_edit"] is False
    with pytest.raises(ActionError, match="business_permission_denied"):
        set_profile(
            service.authority,
            accountant,
            FiscalProfileChange(
                name="Otro nombre",
                previous_name="Taller Norte",
                tax_id={"type": "rnc", "value": business_rnc()},
                previous_tax_id={"type": "cedula", "value": cedula},
            ),
            "accountant-edit",
        )
    account = cash_account(service, context)
    for index in (0, 4):
        assert (
            approve(service, context, reviewed(service, context, account, index)).outcome
            == "applied"
        )
    with ZipFile(
        io.BytesIO(
            export_package(
                service.authority,
                context,
                ExportPeriod(date(2026, 9, 1), date(2026, 9, 30)),
                InMemorySourceObjects(),
            ).content
        )
    ) as archive:
        manifest = json.loads(archive.read("manifest.json"))["dgii"]
    assert manifest["business_name"] == "Taller Norte"
    assert (manifest["reporter_rnc"], manifest["period"]) == (cedula, "202609")
    for form in ("606", "607"):
        assert manifest["forms"][form]["status"] == "prepared_candidate"
        assert manifest["forms"][form]["record_count"] == 1
