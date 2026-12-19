"""Every emitted issue has a named fix or a deliberate exception, in both directions."""

import ast
from dataclasses import replace
from pathlib import Path
from typing import get_args

from argus.domain import business
from argus.domain.business.accepted_dates import DateRefusalCode
from argus.domain.business.contracts.dgii import PurchaseDeclaration, SalesDeclaration
from argus.domain.business.dgii_line import ISSUE_REASON
from argus.domain.business.dgii_validation import record_issues
from argus.domain.business.reporting_projection import BLOCKER_REASON

from tests.dgii.test_packet import practice_records

Pair = tuple[str, str | None]
DECLARATION_FIELDS = PurchaseDeclaration.model_fields.keys() | SalesDeclaration.model_fields.keys()
UNNAMED: frozenset[Pair] = frozenset({
    ("fiscal_607_ecf_excluded", "ncf"),
    ("fiscal_activity_revision_changed", "amount"),
    ("fiscal_amount_precision_or_limit", "billed_amount"),
    ("fiscal_amount_precision_or_limit", "itbis"),
    ("fiscal_approval_evidence_missing", "approved_revision"),
    ("fiscal_conversion_required", "currency"),
    ("fiscal_direction_conflict", "kind"),
    ("fiscal_fact_required", "billed_amount"),
    ("fiscal_fact_required", "id_type"),
    ("fiscal_fact_required", "itbis"),
    ("fiscal_identity_type_unsupported", "id_type"),
    ("fiscal_invoice_total_conflict", "amount"),
    ("fiscal_itbis_exceeds_billed_amount", "billed_amount"),
    ("fiscal_payment_total_conflict", "cash"),
    ("fiscal_perception_regime_unsupported", "income_perceived"),
    ("fiscal_perception_regime_unsupported", "itbis_perceived"),
    *(("fiscal_unsafe_field", name) for name in DECLARATION_FIELDS),
    ("fiscal_withholding_date_required", "withheld_on"),
    # Workflow blockers have no fiscal ISSUE_REASON. Registros reads BLOCKER_REASON.
    ("account_ineligible", "funding"),
    ("activity_kind_unsupported", "kind"),
    ("amount_positive_required", "amount"),
    ("business_allocation_unsupported", "business_share"),
    ("business_category_unsupported", "category_id"),
    ("business_date_after_today", "occurred_on"),
    ("business_date_before_minimum", "occurred_on"),
    ("business_draft_not_open", None),
    ("business_funding_unsupported", "funding"),
    ("business_questions_unresolved", None),
    ("business_record_not_found", "funding"),
    ("fact_required", "amount"),
    ("fact_required", "currency"),
    ("fact_required", "funding"),
    ("fact_required", "kind"),
    ("fact_required", "occurred_on"),
    ("import_currency_mismatch", "funding"),
    ("possible_duplicate", None),
})


def _required_fields() -> set[str]:
    """Exercise the validator's dynamic field loop with each form empty."""
    found = set()
    for record in practice_records():
        model = type(record.declaration)
        blank = model(**{
            **dict.fromkeys(name for name, field in model.model_fields.items() if field.is_required()),
            "form": record.declaration.form,
        })
        issues = record_issues(replace(record, declaration=blank), {}, filer_identity=None)
        found.update(issue["field"] for issue in issues if issue["code"] == "fiscal_fact_required")
    return found


def _pairs(call: ast.Call, name: str, tree: ast.Module) -> set[Pair]:
    args = call.args[1:] if name == "_reject" else call.args
    values = dict(zip(("code", "field"), args, strict=False))
    values.update({kw.arg: kw.value for kw in call.keywords})
    code, field = values["code"], values.get("field", ast.Constant(None))
    if ast.unparse(code) == "reason.code":
        return {(item, ast.literal_eval(field)) for item in get_args(DateRefusalCode)}
    key = ast.literal_eval(code)
    if isinstance(field, ast.Constant):
        return {(key, field.value)}
    assert isinstance(field, ast.Name) and field.id == "name", ast.unparse(call)
    if key == "fiscal_fact_required":
        fields = _required_fields()
    elif key == "fiscal_unsafe_field":
        fields = DECLARATION_FIELDS
    else:
        # The two remaining loops enumerate their fields as literal tuples.
        loop = next(node for node in ast.walk(tree) if isinstance(node, (ast.For, ast.ListComp)) and call in ast.walk(node))
        fields = ast.literal_eval(loop.iter if isinstance(loop, ast.For) else loop.generators[0].iter)
    return {(key, item) for item in fields}


def test_issue_reasons_and_exceptions_match_every_emitted_pair():
    emitted: set[Pair] = set()
    blockers: set[str] = set()
    names = {"issue", "_reject", "Blocker"}
    for path in Path(business.__file__).parent.rglob("*.py"):
        source = path.read_text(encoding="utf-8")
        if not any(name in source for name in names) and '"code"' not in source:
            continue
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
                if name in names:
                    pairs = _pairs(node, name, tree)
                    emitted.update(pairs)
                    if name == "Blocker":
                        blockers.update(code for code, _ in pairs)
            elif isinstance(node, ast.Dict):
                # The manifest also emits missing NCF and duplicate issues directly.
                values = {key.value: value for key, value in zip(node.keys, node.values, strict=True)
                          if isinstance(key, ast.Constant)}
                if ({"code", "field", "activity_id"} <= values.keys() and "message_key" not in values
                        and isinstance(values["code"], ast.Constant)
                        and not isinstance(values["activity_id"], ast.Constant)):
                    emitted.add((values["code"].value, ast.literal_eval(values["field"])))

    assert not ISSUE_REASON.keys() & UNNAMED
    assert emitted == ISSUE_REASON.keys() | UNNAMED
    assert BLOCKER_REASON.keys() <= blockers
