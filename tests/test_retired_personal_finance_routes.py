"""The retired Personal finance transport is absent, not hidden by a flag."""

import pytest
from argus.api.main import app
from fastapi.testclient import TestClient


@pytest.mark.parametrize("enabled", ["true", "false"])
@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/api/v1/financial-accounts"),
        ("GET", "/api/v1/financial-accounts/example/activity"),
        ("POST", "/api/v1/financial-accounts/example/asset-estimates"),
        ("POST", "/api/v1/financial-activities/preview"),
        ("GET", "/api/v1/financial-categories"),
        ("POST", "/api/v1/financial-connections/example/disconnect"),
        ("GET", "/api/v1/financial-home"),
        ("GET", "/api/v1/financial-imports"),
        ("POST", "/api/v1/financial-plan/goals"),
        ("POST", "/api/v1/financial-plan/debts"),
        ("GET", "/api/v1/financial-search"),
    ],
)
def test_personal_finance_is_not_mounted(monkeypatch, enabled, method, path):
    monkeypatch.setenv("CUADRAO_FINANCIAL_ACCOUNTS_ENABLED", enabled)
    monkeypatch.setenv("CUADRAO_INGESTION_ENABLED", enabled)
    response = TestClient(app).request(method, path)
    assert response.status_code == 404
    assert response.json() == {"detail": "Not Found"}


def test_account_deletion_beta_invites_and_business_stay_mounted():
    paths = app.openapi()["paths"]
    assert not [
        p for p in paths if p.startswith(("/api/v1/financial-", "/api/v1/ingestion/"))
    ]
    assert "post" in paths["/api/v1/account/delete"]
    assert "post" in paths["/api/v1/invites/redeem"]
    assert "get" in paths["/api/v1/business/workspace"]
    assert "post" in paths["/api/v1/business/receipts"]
