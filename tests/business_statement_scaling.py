"""The Business reads a screen sends, as requests on a seeded Business: the
ones whose statements must not grow with its records."""

from __future__ import annotations

from collections.abc import Iterator

from tests.business_list_mix import MONTH, MONTH_KEY
from tests.test_business_scope_switch_routes_postgres import API

#: The month's purchases, as the export dialog asks for them.
PURCHASES = {
    "schema_version": 2,
    "filters": {
        "record_families": ["purchase"],
        "period": {"kind": "custom", "from_date": MONTH["from"], "to_date": MONTH["to"]},
    },
}
#: Records the Business holds at each measurement.
SIZES = (5, 25, 100)
#: Reads that name no record: name, method, path, request arguments.
SCREEN_READS = (
    ("GET /business/overview", "GET", "/business/overview", {"params": MONTH}),
    ("GET /business/receipts inbox", "GET", "/business/receipts", {"params": {"view": "inbox"}}),
    ("GET /business/receipts all", "GET", "/business/receipts", {"params": {"view": "all"}}),
    ("POST /business/reports/query", "POST", "/business/reports/query", {"json": {}}),
    ("POST /business/reports/export/preview", "POST", "/business/reports/export/preview", {"json": {"report": PURCHASES}}),
    ("GET /business/workspace", "GET", "/business/workspace", {}),
    ("GET /business/spaces", "GET", "/business/spaces", {}),
    ("GET /business/captures", "GET", "/business/captures", {"params": {"q": "", "limit": 50, "view": "inbox"}}),
    ("GET /business/month-close", "GET", "/business/month-close", {"params": {"month": MONTH_KEY}}),
    ("GET /business/setup", "GET", "/business/setup", {}),
    ("GET /business/email", "GET", "/business/email", {}),
    ("GET /business/email/deliveries", "GET", "/business/email/deliveries", {}),
    ("GET /business/receipt-activity", "GET", "/business/receipt-activity", {}),
    ("GET /business/notifications", "GET", "/business/notifications", {}),
)


def reads(rig, kinds: dict[str, str]) -> Iterator[tuple[str, str, str, dict]]:  # noqa: ANN001
    """Every screen read, then the detail and the dossier of the first
    receipt of each kind, named ``route [kind]``."""

    yield from SCREEN_READS
    first: dict[str, str] = {}
    for receipt_id, kind in kinds.items():
        first.setdefault(kind, receipt_id)
    for kind, receipt_id in first.items():
        yield f"GET /business/receipts/{{id}} [{kind}]", "GET", f"/business/receipts/{receipt_id}", {}
        detail = rig.client.get(f"{API}/business/receipts/{receipt_id}", headers=rig.alice.headers)
        draft = detail.json().get("draft_id")
        if draft:
            yield f"GET /business/drafts/{{id}}/dossier [{kind}]", "GET", f"/business/drafts/{draft}/dossier", {}
