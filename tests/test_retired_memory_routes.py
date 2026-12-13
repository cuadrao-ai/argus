"""Old personalization URLs do not expose a service or touch stored records."""

import pytest
from argus.api.main import app
from fastapi.testclient import TestClient


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "availability"),
        ("GET", "settings"),
        ("POST", "enable"),
        ("POST", "disable"),
        ("POST", "reset"),
        ("GET", "export"),
        ("POST", "retrieval"),
        ("POST", "candidates"),
        ("POST", "candidates/saved-decision"),
        ("POST", "candidates/old/confirm"),
        ("POST", "candidates/old/decline"),
        ("GET", "records"),
        ("GET", "records/old/explanation"),
        ("PATCH", "records/old"),
        ("DELETE", "records/old"),
    ],
)
def test_retired_memory_url_is_an_ordinary_missing_route(method, path):
    client = TestClient(app)
    removed = client.request(method, f"/api/v1/memory/{path}")
    unknown = client.request(method, "/api/v1/unknown-retired-memory-test")
    assert removed.status_code == unknown.status_code == 404
    assert removed.json() == unknown.json() == {"detail": "Not Found"}
