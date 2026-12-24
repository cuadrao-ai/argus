from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import yaml
from argus.api.ops_contract import REQUESTED_SIGNUP_DENIAL_PATH

ROOT = Path(__file__).resolve().parents[1]



def test_reliability_contract_locks_openapi_authority_and_exclusions() -> None:
    contract = (ROOT / "docs" / "API_CONTRACT.md").read_text(encoding="utf-8")
    start = contract.index('<a id="contract-openapi-authority"></a>')
    authority = contract[start : contract.index("\n## Error Responses\n", start)]

    for exact_rule in (
        "FastAPI `app.openapi()` is the canonical machine-readable source",
        "`docs/api/openapi.yaml` is the checked compatibility artifact",
        "`GET /health`",
        "`GET /internal/readiness`",
        f"`POST {REQUESTED_SIGNUP_DENIAL_PATH}`",
        "`POST /api/v1/dev/reset`",
        "`/api/v1` appears exactly once",
    ):
        assert exact_rule in authority

    excluded_operations = {
        line.removeprefix("- ").strip()
        for line in authority.splitlines()
        if line.startswith("- `")
    }
    assert excluded_operations == {
        "`GET /health`",
        "`GET /internal/readiness`",
        f"`POST {REQUESTED_SIGNUP_DENIAL_PATH}`",
        "`POST /api/v1/dev/reset`",
    }




def test_active_openapi_uses_alpha_contract_names() -> None:
    openapi = ROOT / "docs" / "api" / "openapi.yaml"

    text = openapi.read_text(encoding="utf-8")

    for path in (
        "/api/v1/me",
        "/api/v1/business/search",
    ):
        assert path in text
    assert "/api/v1/conversations" not in text
    assert "/api/v1/history" not in text
    assert "/api/v1/collections" not in text
    assert "/api/v1/strategies" not in text
    assert "backtest_runs" in text
    assert "portfolios" not in text.lower()
    assert "simulations" not in text.lower()
    contract = yaml.safe_load(text)
    assert all(
        "summary" not in (schema.get("properties") or {})
        for schema in contract["components"]["schemas"].values()
        if isinstance(schema, dict)
    )


def test_registered_profile_contract() -> None:
    architecture = (ROOT / "docs" / "ARCHITECTURE.md").read_text(encoding="utf-8")
    api_contract = (ROOT / "docs" / "API_CONTRACT.md").read_text(encoding="utf-8")
    data_model = (ROOT / "docs" / "DATA_MODEL.md").read_text(encoding="utf-8")
    assert "CUADRAO_PUBLIC_ACCOUNT_ACCESS_ENABLED" in architecture
    assert "cost_ledger_entries" in api_contract
    assert "profiles.email" in data_model
    openapi = yaml.safe_load(
        (ROOT / "docs" / "api" / "openapi.yaml").read_text(encoding="utf-8")
    )

    assert "AccountCapabilities" in openapi["components"]["schemas"]
    user_response = openapi["components"]["schemas"]["UserResponse"]
    assert set(user_response["required"]) == {
        "user",
        "picture_transport",
        "account_kind",
        "capabilities",
        "public_account_access_enabled",
        "personal_invitations_enabled",
        "whatsapp_settings",
    }
    assert user_response["properties"]["picture_transport"]["$ref"] == (
        "#/components/schemas/PictureTransport"
    )
    assert user_response["properties"]["public_account_access_enabled"] == {
        "type": "boolean",
        "description": (
            "Server-authoritative permission to expose ordinary account creation."
        ),
    }
    assert user_response["properties"]["user"] == {
        "$ref": "#/components/schemas/User"
    }
    assert openapi["components"]["schemas"]["User"]["properties"]["email"] == {
        "anyOf": [{"type": "string"}, {"type": "null"}]
    }
    assert "avatar_theme" in openapi["components"]["schemas"]["User"]["properties"]


def test_logout_openapi_declares_browser_origin_rejection() -> None:
    openapi = ROOT / "docs" / "api" / "openapi.yaml"

    document = yaml.safe_load(openapi.read_text(encoding="utf-8"))
    responses = document["paths"]["/api/v1/auth/logout"]["post"]["responses"]

    assert "untrusted browser origin" in responses["403"]["description"].lower()


def test_password_auth_openapi_requires_bounded_captcha_tokens() -> None:
    openapi = yaml.safe_load(
        (ROOT / "docs" / "api" / "openapi.yaml").read_text(encoding="utf-8")
    )

    for schema_name in ("SignupRequest", "LoginRequest"):
        schema = openapi["components"]["schemas"][schema_name]
        assert "captcha_token" in schema["required"]
        assert schema["properties"]["captcha_token"] == {
            "type": "string",
            "minLength": 1,
            "maxLength": 4096,
        }


def test_signup_openapi_keeps_private_alpha_denial_generic() -> None:
    openapi = yaml.safe_load(
        (ROOT / "docs" / "api" / "openapi.yaml").read_text(encoding="utf-8")
    )

    responses = openapi["paths"]["/api/v1/auth/signup"]["post"]["responses"]
    assert "403" not in responses


def test_authenticated_openapi_declares_session_verification_unavailable() -> None:
    openapi = ROOT / "docs" / "api" / "openapi.yaml"

    text = openapi.read_text(encoding="utf-8")
    assert "AuthSessionVerificationUnavailable" in text
    assert "auth_session_verification_unavailable" in text
    contract = yaml.safe_load(text)
    for path, path_contract in contract["paths"].items():
        for method in ("get", "post", "patch", "put", "delete"):
            operation = path_contract.get(method)
            if operation is None or operation.get("security") == []:
                continue
            if path == "/api/v1/me":
                response = operation["responses"]["503"]
                assert "auth_session_verification_unavailable" in response["description"]
                assert "apple_identity_unavailable" in response["description"]
                assert response["content"]["application/json"]["schema"] == {
                    "$ref": "#/components/schemas/Error"
                }
                continue
            if path in {"/api/v1/account/delete", "/api/v1/account/deletion"}:
                # Lane 6: the deletion POST adds its own 503s (note 7); the
                # check before it says only that it is unavailable.
                response = operation["responses"]["503"]
                assert "auth_session_verification_unavailable" in response["description"]
                if path.endswith("/delete"):
                    assert "account_deletion_incomplete" in response["description"]
                assert "account_deletion_unavailable" in response["description"]
                assert response["content"]["application/json"]["schema"] == {
                    "$ref": "#/components/schemas/Error"
                }
                continue
            assert operation["responses"]["503"] == {
                "$ref": "#/components/responses/AuthSessionVerificationUnavailable"
            }


def test_api_contract_documents_recovery_transport_rejections() -> None:
    contract = (ROOT / "docs" / "API_CONTRACT.md").read_text(encoding="utf-8")
    start = contract.index("**Account recovery:**")
    end = contract.index("**Password and session controls:**")
    recovery_contract = contract[start:end]

    assert "`413 Payload Too Large`" in recovery_contract
    assert "4,096 bytes" in recovery_contract
    assert "`415 Unsupported Media Type`" in recovery_contract
    assert "`application/json`" in recovery_contract


def test_supabase_migration_matches_alpha_data_model() -> None:
    migration = ROOT / "supabase" / "migrations_archive" / "20260424000001_alpha_core.sql"

    text = migration.read_text(encoding="utf-8").lower()

    for table in (
        "profiles",
        "conversations",
        "messages",
        "strategies",
        "collections",
        "collection_strategies",
        "backtest_runs",
        "feedback",
        "usage_counters",
    ):
        assert f"create table if not exists public.{table}" in text
        assert f"alter table public.{table} enable row level security" in text

    assert "using gin(symbols)" in text
    assert "unique(user_id, resource, period, period_start)" in text
    assert "simulations" not in text
    assert "portfolios" not in text


def test_p1_evidence_spine_migration_freezes_immutable_fields_only() -> None:
    text = "\n".join(
        path.read_text(encoding="utf-8").lower()
        for path in sorted((ROOT / "supabase").glob("migrations*/*.sql"), key=lambda path: path.name)
    )

    assert (
        "create or replace function public.prevent_idea_version_immutable_update" in text
    )
    assert "create trigger prevent_idea_versions_immutable_update" in text
    assert "before update on public.idea_versions" in text
    assert (
        "create or replace function public.prevent_evidence_artifact_immutable_update"
        in text
    )
    assert "create trigger prevent_evidence_artifacts_immutable_update" in text
    assert "before update on public.evidence_artifacts" in text

    for column in (
        "id",
        "user_id",
        "idea_id",
        "source_conversation_id",
        "source_run_id",
        "version_number",
        "canonical_spec",
        "strategy_snapshot",
        "title",
        "summary",
        "created_at",
    ):
        assert f"new.{column} is distinct from old.{column}" in text

    for column in (
        "id",
        "user_id",
        "idea_id",
        "idea_version_id",
        "source_conversation_id",
        "source_run_id",
        "artifact_type",
        "title",
        "digest",
        "payload",
        "created_at",
    ):
        assert f"new.{column} is distinct from old.{column}" in text

    assert "new.lifecycle is distinct from old.lifecycle" not in text
    assert "new.updated_at is distinct from old.updated_at" not in text


def test_usage_counter_resource_constraint_covers_quota_callers() -> None:
    migration_sql = "\n".join(
        path.read_text(encoding="utf-8").lower()
        for path in sorted((ROOT / "supabase").glob("migrations*/*.sql"), key=lambda path: path.name)
    )
    constraint_index = migration_sql.rfind("usage_counters_resource_check")
    assert constraint_index >= 0
    constraint_sql = migration_sql[constraint_index : constraint_index + 500]

    resources = _usage_counter_resources_from_api_code()
    resources.add("backtest_jobs")

    for resource in resources:
        assert f"'{resource}'" in constraint_sql


def _usage_counter_resources_from_api_code() -> set[str]:
    resources: set[str] = set()
    for path in (ROOT / "src" / "argus" / "api").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            # A route may name its resource in an Allowance it passes on.
            if _is_named_call(node, {"Allowance"}) and node.args:
                if isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                    resources.add(node.args[0].value)
            if not _is_named_call(node, {"check_and_increment_usage", "check_and_increment_usage_limits", "Allowance"}):
                continue
            for keyword in node.keywords:
                if (
                    keyword.arg == "resource"
                    and isinstance(keyword.value, ast.Constant)
                    and isinstance(keyword.value.value, str)
                ):
                    resources.add(keyword.value.value)
    assert resources
    return resources


def _is_named_call(node: ast.Call, names: set[str]) -> bool:
    if isinstance(node.func, ast.Attribute):
        return node.func.attr in names
    return isinstance(node.func, ast.Name) and node.func.id in names


def test_api_start_does_not_import_the_retired_picture_decoder() -> None:
    result = subprocess.run(
        [sys.executable, "-c", "import argus.api.main; import sys; assert 'pillow_heif' not in sys.modules"],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_picture_request_bodies_declare_only_supported_formats() -> None:
    document = yaml.safe_load((ROOT / "docs" / "api" / "openapi.yaml").read_text(encoding="utf-8"))
    for path, method in (
        ("/api/v1/me/photo", "put"),
        ("/api/v1/business/spaces/{space_id}/appearance/assets", "post"),
    ):
        content = document["paths"][path][method]["requestBody"]["content"]
        assert set(content) == {"image/jpeg", "image/png", "image/webp", "application/octet-stream"}
