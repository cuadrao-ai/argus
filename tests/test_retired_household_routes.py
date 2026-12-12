"""Household HTTP exposure is gone; beta invites are a separate surface."""

import pytest
from argus.api.main import app
from fastapi.testclient import TestClient


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/households"),
        ("POST", "/household-invitations/preview"),
        ("GET", "/households/00000000-0000-0000-0000-000000000000/snapshot"),
        ("GET", "/households/00000000-0000-0000-0000-000000000000/plan"),
    ],
)
def test_retired_household_routes_are_not_mounted(monkeypatch, method, path):
    monkeypatch.setenv("CUADRAO_HOUSEHOLDS_ENABLED", "true")
    response = TestClient(app).request(method, "/api/v1" + path)
    assert response.status_code == 404
    assert response.json() == {"detail": "Not Found"}


def test_openapi_keeps_beta_invites_without_any_household_routes() -> None:
    paths = app.openapi()["paths"]
    assert not any(
        path.startswith(("/api/v1/households", "/api/v1/household-invitations"))
        for path in paths
    )
    assert "post" in paths["/api/v1/invites/preview"]
    assert "post" in paths["/api/v1/invites/redeem"]
