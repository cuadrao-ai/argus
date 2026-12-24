"""Every API problem code a Business page can receive has exactly one web owner for its words.

No single source lists the server's problem codes, so the server side walks the
Python AST of the Business API, the Business domain, the shared request guards
and the receipt document pipeline. A code is a snake_case string constant given:

- as ``code=`` to ``problem()`` or to an API helper that forwards ``code`` to it;
- as the ``code`` argument of an exception class with a ``code`` parameter that an
  API module names (MembershipError, ActionError, BusinessLifecycleError, ...);
- as ``code=`` to a result class that an API function turns into a problem
  (Refused, OutcomeUnknown);
- as the message of a non-builtin exception the API sends as ``code=str(error)``;
- as a value of a ``*Refusal`` / ``*RefusalCode`` Literal, for refusals passed
  through tuples (``InviteSendRefused(*refused)``);
- as ``"code"`` in a raw problem body dict in an API module.

Not seen: codes built at runtime, codes carried by a builtin exception's message
(ExportPeriod's ValueError in business_export.py) and codes from shared modules
outside the scope, such as the import reconciler.

The web side runs web/__tests__/fixtures/problem-code-owners.ts, which reads the
TypeScript AST. A web place is a source file that reads the code as a literal (map
key, case, comparison, call argument, list member, named constant), a locale
key family read through a template key such as ``business.dgii.error.${code}``,
or the generated ``reason_paths`` map that ``rowSaveFailure`` reads.
"""

from __future__ import annotations

import ast
import builtins
import json
import re
import shutil
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest
from argus.domain.business.missing_reasons import REASONS

from scripts import generate_records_file_words

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
SCOPE = (
    "argus.api.routers.business",
    "argus.api.business",
    "argus.api.dependencies",
    "argus.api.documents",
    "argus.domain.business",
    "argus.domain.ingestion.documents",
)
CODE = re.compile(r"^[a-z][a-z0-9]*(?:_[a-z0-9]+)+$")

# Today's gaps: a code with no web owner, or with more than one. Delete the entry
# when its code gets exactly one web owner; the test fails while a stale entry stays.
PINNED: dict[str, str] = {
    "account_not_in_space": "bank matching: no web words yet",
    "activity_kind_unsupported": "accepted record edit: no web words yet",
    "amount_positive_required": "accepted record edit: no web words yet",
    "artifact_destination_denied": "fiscal service client: stays on the server",
    "artifact_invalid": "fiscal service client: stays on the server",
    "artifact_not_available": "fiscal service client: stays on the server",
    "artifact_unavailable": "fiscal service client: stays on the server",
    "auth_session_verification_unavailable": "shared sign-in and access guard: no web words yet",
    "balance_coverage_required": "accepted record edit: no web words yet",
    "business_606_not_applicable": "action preparation and binding: no web words yet",
    "business_access_not_found": "Business receipt, access and period routes: no web words yet",
    "business_access_unavailable": "Business receipt, access and period routes: no web words yet",
    "business_action_index_invalid": "action preparation and binding: no web words yet",
    "business_action_required": "receipt draft routes: no web words yet",
    "business_activity_unavailable": "Historial activity route: no web words yet",
    "business_allocation_unsupported": "accepted record edit: no web words yet",
    "business_amount_inheritance_invalid": "amounts preview: no web words yet",
    "business_approval_reconciliation_required": "record approval: no web words yet",
    "business_bank_matching_off": "bank matching: no web words yet",
    "business_bank_unavailable": "bank movements route: no web words yet",
    "business_capture_query_invalid": "capture query: no web words yet",
    "business_closed": "decided in BusinessWorkspace.tsx, business-reporting-wire.ts, failure-screen.ts",
    "business_date_after_today": "decided in business-date-errors.ts, business.accepted_dates.{code}",
    "business_date_before_minimum": "decided in business-date-errors.ts, business.accepted_dates.{code}",
    "business_default_required": "Business spaces: no web words yet",
    "business_document_ambiguous": "document delete and restore: no web words yet",
    "business_document_deleted": "receipt draft routes: no web words yet",
    "business_document_linked": "accepted record edit: no web words yet",
    "business_document_matched": "decided in transacciones-adapter.ts, business-month-close.ts, business.transactions.error.codes.{code}",
    "business_document_not_deleted": "document delete and restore: no web words yet",
    "business_document_not_open": "document delete and restore: no web words yet",
    "business_document_purge_busy": "document purge: no web words yet",
    "business_document_purge_not_due": "document purge: no web words yet",
    "business_document_reading": "document delete and restore: no web words yet",
    "business_document_restore_expired": "document delete and restore: no web words yet",
    "business_document_settlement_conflict": "month close settlement: no web words yet",
    "business_draft_not_recorded": "action preparation and binding: no web words yet",
    "business_draft_reference_invalid": "action plans: no web words yet",
    "business_export_column_unavailable": "Registros export file: no web words yet",
    "business_export_currency_required": "Registros export file: no web words yet",
    "business_export_family_required": "Registros export file: no web words yet",
    "business_export_unavailable": "export download: no web words yet",
    "business_fact_provenance_invalid": "record draft edits and owner questions: no web words yet",
    "business_funding_unsupported": "accepted record edit: no web words yet",
    "business_grant_not_live": "decided in business-grant.ts, business-lifecycle-api.ts, business-reporting-wire.ts",
    "business_guide_unavailable": "Business guide route: no web words yet",
    "business_human_command_required": "record approval: no web words yet",
    "business_image_not_found": "Business spaces: no web words yet",
    "business_invite_membership_changed": "access and invitation commands: no web words yet",
    "business_invite_not_available": "access and invitation commands: no web words yet",
    "business_invite_recipient_required": "membership commands: no web words yet",
    "business_invite_role_conflict": "access and invitation commands: no web words yet",
    "business_last_owner_required": "membership commands: no web words yet",
    "business_legacy_conversion_unsupported": "action sources: no web words yet",
    "business_membership_already_active": "access and invitation commands: no web words yet",
    "business_model_outcome_unknown": "action plans: no web words yet",
    "business_month_close_unavailable": "month close routes: no web words yet",
    "business_name_mismatch": "decided in BusinessLifecycleEntry.tsx, BusinessTransferEntry.tsx, business-lifecycle-api.ts",
    "business_owner_question_pending": "record draft edits and owner questions: no web words yet",
    "business_permission_denied": "decided in WhatsAppHeldFiles.tsx, business.dgii.error.{code}",
    "business_plan_authority_changed": "action preparation and binding: no web words yet",
    "business_plan_conflict": "action plans: no web words yet",
    "business_plan_required": "action preparation and binding: no web words yet",
    "business_preparation_authority_changed": "action preparation and binding: no web words yet",
    "business_preparation_batch_changed": "action preparation and binding: no web words yet",
    "business_preparation_binding_conflict": "action preparation and binding: no web words yet",
    "business_preparation_binding_live": "action preparation and binding: no web words yet",
    "business_preparation_binding_missing": "action preparation and binding: no web words yet",
    "business_preparation_source_changed": "record draft edits and owner questions: no web words yet",
    "business_preparation_unavailable": "receipt document pipeline: no web words yet",
    "business_preparation_unsettled": "action preparation and binding: no web words yet",
    "business_prior_action_missing": "action plans: no web words yet",
    "business_prior_action_not_applied": "action plans: no web words yet",
    "business_prior_action_unsettled": "action preparation and binding: no web words yet",
    "business_question_answer_missing": "record draft edits and owner questions: no web words yet",
    "business_question_closed": "record draft edits and owner questions: no web words yet",
    "business_question_requires_member": "record draft edits and owner questions: no web words yet",
    "business_read_budget_day": "receipt read budget: no web words yet",
    "business_read_budget_month": "receipt read budget: no web words yet",
    "business_receipt_consent_changed": "receipt reading consent: no web words yet",
    "business_receipt_reading_off": "document service: no web words yet",
    "business_record_not_found": "decided in ReceiptReviewPanel.tsx, business-lifecycle-api.ts, business-month-close.ts",
    "business_recording_unsettled": "record approval: no web words yet",
    "business_remainder_none": "action preparation and binding: no web words yet",
    "business_report_too_large": "decided in records-export-job.ts, business-reporting-wire.ts",
    "business_report_view_not_found": "saved Registros views: no web words yet",
    "business_rnc_registered": "decided in BusinessFiscalProfile.tsx, business-lifecycle-api.ts, business.dgii.error.{code}",
    "business_search_recent_not_found": "Business search recents: no web words yet",
    "business_self_role_change_forbidden": "access and invitation commands: no web words yet",
    "business_sender_lease_lost": "action plans: no web words yet",
    "business_settlement_unavailable": "month close routes: no web words yet",
    "business_space_missing": "decided in BusinessConsentGate.tsx, business-api.ts",
    "business_transfer_target_invalid": "decided in BusinessTransferEntry.tsx, business-lifecycle-api.ts",
    "business_typed_notes_unavailable": "manual capture notes: no web words yet",
    "business_unavailable": "decided in BusinessApp.tsx, BusinessLifecycleControls.tsx, BusinessLifecycleEntry.tsx, BusinessTransferEntry.tsx, business-lifecycle-api.ts, failure-screen.ts, auth.{code}.title, business.lifecycle.errors.{code}",
    "business_workspace_stale": "Business spaces: no web words yet",
    "certificate_expiry_unavailable": "invoice certificate upload, switched off: no web words yet",
    "customer_invalid": "decided in ConnectedInvoicingWorkspace.tsx, InvoiceEditor.tsx",
    "destination_denied": "fiscal service client: kept as the diagnostic of a send, no web words yet",
    "document_already_prepared": "document service: no web words yet",
    "document_attempt_superseded": "action preparation and binding: no web words yet",
    "document_delivery_failed": "document service: no web words yet",
    "document_disconnected": "document service: no web words yet",
    "document_entered_by_owner": "document service: no web words yet",
    "document_extraction_consent_required": "Business receipt, access and period routes: no web words yet",
    "document_extraction_disabled": "document reader setup: no web words yet",
    "document_extraction_unavailable": "receipt document pipeline: no web words yet",
    "document_invalid_extraction": "document service: no web words yet",
    "document_lease_lost": "action preparation and binding: no web words yet",
    "document_media_type_unsupported": "receipt document pipeline: no web words yet",
    "document_memory_limit": "document preparation limits: no web words yet",
    "document_preparation_interrupted": "document preparation limits: no web words yet",
    "document_preparation_not_queued": "document service: no web words yet",
    "document_preparation_timeout": "document preparation limits: no web words yet",
    "document_rate_limited": "receipt document pipeline: no web words yet",
    "document_reading_not_allowed": "action preparation and binding: no web words yet",
    "document_source_changed": "document service: no web words yet",
    "document_storage_unavailable": "Business expense service: no web words yet",
    "document_tools_unavailable": "document preparation limits: no web words yet",
    "document_type_conflict": "document service: no web words yet",
    "document_type_invalid": "Business receipt, access and period routes: no web words yet",
    "document_type_locked": "record draft edits and owner questions: no web words yet",
    "document_unavailable": "document service: no web words yet",
    "document_version_conflict": "document service: no web words yet",
    "duplicate_comprobante": "decided in ReceiptDossierReview.tsx, ReceptionApprovalFailure.tsx, business-api.ts",
    "duplicate_evidence_unavailable": "duplicate resolution: no web words yet",
    "duplicate_pair_not_available": "duplicate resolution: no web words yet",
    "email_original_not_a_receipt": "Business receipt, access and period routes: no web words yet",
    "email_store_unavailable": "email original download: no web words yet",
    "expense_not_found": "Business expense service: no web words yet",
    "export_archive_limit": "export package limits: no web words yet",
    "export_cell_limit": "export package limits: no web words yet",
    "export_draft_limit": "export package limits: no web words yet",
    "export_history_limit": "export package limits: no web words yet",
    "export_record_limit": "export package limits: no web words yet",
    "export_source_limit": "export package limits: no web words yet",
    "extraction_provider_failed": "document reader setup: no web words yet",
    "financial_document_not_found": "receipt document pipeline: no web words yet",
    "fiscal_amount_precision_or_limit": "record draft edits and owner questions: no web words yet",
    "fiscal_artifact_unavailable": "fiscal sandbox: no web words yet",
    "fiscal_case_unavailable": "fiscal sandbox: no web words yet",
    "fiscal_contact_disabled": "fiscal sandbox: no web words yet",
    "fiscal_direction_unsupported": "amounts preview: no web words yet",
    "fiscal_identity_conflict": "fiscal sandbox store: no web words yet",
    "fiscal_identity_missing": "fiscal sandbox: no web words yet",
    "fiscal_payload_changed": "fiscal sandbox store: no web words yet",
    "held_message_unavailable": "document service: no web words yet",
    "held_read_charge_missing": "document service: no web words yet",
    "http_error": "the generic refusal: two readers only tell it from a named code",
    "idempotency_conflict": "decided in business-reporting-wire.ts, business.dossier.blocker.{code}",
    "idempotency_key_invalid": "action plans: no web words yet",
    "idempotency_key_required": "bank statement upload: no web words yet",
    "identity_mismatch": "fiscal service client: kept as the diagnostic of a send, no web words yet",
    "import_currency_mismatch": "accepted record edit: no web words yet",
    "invalid_business_details": "Business details save: no web words yet",
    "invalid_callback": "fiscal service client: stays on the server",
    "invalid_date_range": "Historial activity route: no web words yet",
    "invalid_email": "Business receipt, access and period routes: no web words yet",
    "invalid_idempotency_key": "access and invitation commands: no web words yet",
    "invalid_mapping": "bank statement upload: no web words yet",
    "invalid_period": "bank statement upload: no web words yet",
    "invalid_provider_id": "fiscal service client: kept as the diagnostic of a send, no web words yet",
    "invalid_provider_response": "fiscal service client: kept as the diagnostic of a send, no web words yet",
    "invalid_stamp": "fiscal service client: kept as the diagnostic of a send, no web words yet",
    "invalid_statement": "bank statement reader: no web words yet",
    "invoice_already_prepared": "invoice store: no web words yet",
    "invoice_amount_precision": "invoice preparation: no web words yet",
    "invoice_artifact_unavailable": "invoice sending, switched off: no web words yet",
    "invoice_certificate_pending": "invoice sending, switched off: no web words yet",
    "invoice_certificate_required": "invoice sending, switched off: no web words yet",
    "invoice_certificate_rnc_changed": "invoice sending, switched off: no web words yet",
    "invoice_company_link_required": "invoice sending, switched off: no web words yet",
    "invoice_delivery_unavailable": "invoice sending, switched off: no web words yet",
    "invoice_issuer_incomplete": "invoice sending, switched off: no web words yet",
    "invoice_local_recipient_required": "invoice sending, switched off: no web words yet",
    "invoice_not_ready": "invoice preparation: no web words yet",
    "invoice_observation_conflict": "invoice sending, switched off: no web words yet",
    "invoice_range_invalid": "invoice sending, switched off: no web words yet",
    "invoice_range_unavailable": "invoice sending, switched off: no web words yet",
    "invoice_review_changed": "invoice sending, switched off: no web words yet",
    "invoice_totals_version_changed": "invoice preparation: no web words yet",
    "invoice_version_conflict": "invoice store: no web words yet",
    "invoice_version_invalid": "invoice store: no web words yet",
    "layout_not_ready": "bank statement reader: no web words yet",
    "legal_name_not_in_registry": "fiscal profile registry check: no web words yet",
    "line_marked_no_receipt": "decided in transacciones-adapter.ts, business.transactions.error.codes.{code}",
    "line_not_found": "decided in transacciones-adapter.ts, business.transactions.error.codes.{code}",
    "line_not_marked": "decided in transacciones-adapter.ts, business.transactions.error.codes.{code}",
    "line_not_matched": "decided in transacciones-adapter.ts, business.transactions.error.codes.{code}",
    "lookup_incomplete": "fiscal service client: stays on the server",
    "missing_api_key": "document reader setup: no web words yet",
    "missing_vision_model": "document reader setup: no web words yet",
    "month_invalid": "month close routes: no web words yet",
    "not_listo": "decided in ReceptionApprovalFailure.tsx, business-api.ts",
    "one_account": "bank matching: no web words yet",
    "owner_grant_required": "Business receipt, access and period routes: no web words yet",
    "payload_disallowed": "fiscal service client: kept as the diagnostic of a send, no web words yet",
    "period_reversed": "Business receipt, access and period routes: no web words yet",
    "possible_duplicate": "Business expense service: no web words yet",
    "private_alpha_access_required": "shared sign-in and access guard: no web words yet",
    "provider_delivery_enabled": "invoice certificate upload, switched off: no web words yet",
    "receipt_not_found": "Business receipt, access and period routes: no web words yet",
    "receipt_not_prepared": "Business expense service: no web words yet",
    "receipt_requires_review": "record draft edits and owner questions: no web words yet",
    "recorded_correction_unsupported": "decided in FiscalDeclarationEditor.tsx, business.dgii.error.{code}",
    "request_too_large": "fiscal service client: kept as the diagnostic of a send, no web words yet",
    "response_too_large": "fiscal service client: kept as the diagnostic of a send, no web words yet",
    "sandbox_configuration_invalid": "fiscal service client: stays on the server",
    "service_unreachable": "fiscal service client: kept as the diagnostic of a send, no web words yet",
    "source_identity_conflict": "action sources: no web words yet",
    "source_key_invalid": "action sources: no web words yet",
    "stale_version": "decided in ManualCaptureDialog.tsx, ReceiptDossierReview.tsx, ReceiptDuplicateCompare.tsx, receipt-review-save.ts, ReceptionApprovalFailure.tsx, business-reporting-wire.ts, business.dgii.error.{code}",
    "statement_too_large": "bank statement upload: no web words yet",
    "supporting_file_capture_unsettled": "supporting files: no web words yet",
    "supporting_file_not_found": "supporting files: no web words yet",
    "supporting_file_restore_expired": "supporting files: no web words yet",
    "transport_uncertain": "fiscal service client: kept as the diagnostic of a send, no web words yet",
    "unsupported_layout": "bank statement reader: no web words yet",
    "unsupported_media_type": "decided in business.email.no_receipt_reason.{code}, business.email.part_error.{code}",
    "validation_error": "Registros report request check: no web words yet",
    "whatsapp_unavailable": "document service: no web words yet",
}


def _module(path: Path) -> str:
    name = ".".join(path.relative_to(SRC).with_suffix("").parts)
    return name.removesuffix(".__init__")


def _strings(node: ast.AST | None) -> Iterator[str]:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        yield node.value
    elif isinstance(node, ast.IfExp):
        yield from _strings(node.body)
        yield from _strings(node.orelse)


def _name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    return node.attr if isinstance(node, ast.Attribute) else None


def _code_keyword(call: ast.Call) -> ast.expr | None:
    return next((k.value for k in call.keywords if k.arg == "code"), None)


def _problem_calls(node: ast.AST) -> Iterator[ast.Call]:
    for call in ast.walk(node):
        if isinstance(call, ast.Call) and _name(call.func) == "problem":
            yield call


def server_codes() -> dict[str, str]:
    """Each problem code the scope can send, with the first place that names it."""
    trees = {
        _module(path): ast.parse(path.read_text(encoding="utf-8"))
        for path in sorted((SRC / "argus").rglob("*.py"))
        if _module(path).startswith(SCOPE)
    }
    api = [tree for module, tree in trees.items() if module.startswith("argus.api")]
    named_by_api = {_name(n) for tree in api for n in ast.walk(tree)} - {None}

    # Callable name -> index of its positional `code` parameter (None: keyword only).
    builders: dict[str, int | None] = {"problem": None}
    for tree in api:
        for fn in ast.walk(tree):
            if not isinstance(fn, ast.FunctionDef) or fn.name == "problem":
                continue
            positional = [a.arg for a in fn.args.args]
            sent = {
                ast.unparse(c)
                for p in _problem_calls(fn)
                if (c := _code_keyword(p)) is not None
            }
            if "code" in sent and "code" in positional + [
                a.arg for a in fn.args.kwonlyargs
            ]:
                builders[fn.name] = (
                    positional.index("code") if "code" in positional else None
                )
            # Classes this function checks or takes, then sends as problem(code=<x>.code).
            if any(s.endswith(".code") for s in sent):
                for n in ast.walk(fn):
                    if isinstance(n, ast.arg) and n.annotation is not None:
                        builders.setdefault(ast.unparse(n.annotation), None)
                    if (
                        isinstance(n, ast.Call)
                        and _name(n.func) == "isinstance"
                        and len(n.args) == 2
                    ):
                        types = (
                            n.args[1].elts
                            if isinstance(n.args[1], ast.Tuple)
                            else [n.args[1]]
                        )
                        for t in types:
                            builders.setdefault(ast.unparse(t), None)
    for tree in trees.values():
        for cls in ast.walk(tree):
            if isinstance(cls, ast.ClassDef) and cls.name in named_by_api:
                for fn in cls.body:
                    if isinstance(fn, ast.FunctionDef) and fn.name == "__init__":
                        params = [a.arg for a in fn.args.args][1:]
                        if "code" in params:
                            builders[cls.name] = params.index("code")
    messages = set()
    for tree in api:
        for handler in ast.walk(tree):
            if isinstance(handler, ast.ExceptHandler) and handler.name and handler.type:
                sent = {
                    ast.unparse(c)
                    for p in _problem_calls(handler)
                    if (c := _code_keyword(p)) is not None
                }
                if f"str({handler.name})" in sent:
                    types = (
                        handler.type.elts
                        if isinstance(handler.type, ast.Tuple)
                        else [handler.type]
                    )
                    messages |= {ast.unparse(t) for t in types} - set(dir(builtins))

    found: dict[str, str] = {}
    for module, tree in trees.items():
        for node in ast.walk(tree):
            given: list[ast.AST | None] = []
            if isinstance(node, ast.Call) and (callee := _name(node.func)) in builders:
                given.append(_code_keyword(node))
                index = builders[callee]
                if index is not None and len(node.args) > index:
                    given.append(node.args[index])
            if isinstance(node, ast.Call) and _name(node.func) in messages and node.args:
                given.append(node.args[0])
            if (
                isinstance(node, ast.Assign)
                and isinstance(node.targets[0], ast.Name)
                and re.search(r"Refusal(Code)?$", node.targets[0].id)
                and isinstance(node.value, ast.Subscript)
                and _name(node.value.value) == "Literal"
            ):
                given.extend(ast.walk(node.value.slice))
            if isinstance(node, ast.Dict) and module.startswith("argus.api"):
                given.extend(
                    v
                    for k, v in zip(node.keys, node.values, strict=True)
                    if isinstance(k, ast.Constant) and k.value == "code"
                )
            for value in given:
                for code in _strings(value):
                    if CODE.match(code):
                        found.setdefault(code, f"{module}:{getattr(node, 'lineno', 0)}")
    return dict(sorted(found.items()))


def web_owners(codes: list[str]) -> dict[str, list[str]]:
    bun = shutil.which("bun")
    assert (
        bun is not None
    ), "The web side needs Bun and the installed web packages, as in CI"
    result = subprocess.run(
        [bun, "run", "__tests__/fixtures/problem-code-owners.ts"],
        cwd=ROOT / "web",
        input=json.dumps(codes),
        capture_output=True,
        text=True,
        check=True,
    )
    owners: dict[str, list[str]] = json.loads(result.stdout)
    generated = generate_records_file_words.TARGET
    reason_paths = json.loads(generated.read_text(encoding="utf-8"))["reason_paths"]
    assert reason_paths == {code: reason.words for code, reason in REASONS.items()}
    for code in set(codes).intersection(reason_paths):
        owners.setdefault(code, []).append(f"{generated.name}:reason_paths")
    return owners


@pytest.fixture(scope="module")
def codes() -> dict[str, str]:
    return server_codes()


@pytest.fixture(scope="module")
def owners(codes: dict[str, str]) -> dict[str, list[str]]:
    return web_owners(list(codes))


def test_scan_sees_refusals_passed_through_tuples(codes: dict[str, str]) -> None:
    # The staging walk's code: sent as InviteSendRefused(*refused), never as a literal argument.
    assert "business_invite_send_cap_reached" in codes


def test_every_problem_code_has_one_web_owner(
    codes: dict[str, str], owners: dict[str, list[str]]
) -> None:
    gaps = {code for code in codes if len(owners.get(code, [])) != 1}
    new = [
        f"{code} (sent at {codes[code]}): "
        + (
            f"{len(owners[code])} web owners: {', '.join(owners[code])}"
            if code in owners
            else "no web owner"
        )
        for code in sorted(gaps - PINNED.keys())
    ]
    stale = sorted(PINNED.keys() - gaps)
    assert not new, (
        "Give each code exactly one web place that turns it into words, or pin it in PINNED with a reason:\n"
        + "\n".join(new)
    )
    assert not stale, f"These pinned codes now have one web owner or are no longer sent; delete them from PINNED: {stale}"
