from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from typing import Literal
from urllib.parse import urlparse
from uuid import UUID

import httpx

Outcome = Literal["pending", "deleted", "failed", "operator_needed"]
DeletionAccess = Literal["accepted", "refused", "unavailable"]
PENDING_STATUSES = {"draft", "pending", "approved", "in_progress", "queued"}
# The provider refuses the key, the project or the permission. A retry can't
# fix these; an operator has to.
REFUSED_STATUSES = {401, 403, 404}


def _event_query(distinct_id: str) -> str | None:
    if not re.fullmatch(r"argus_actor_[a-f0-9]{32}", distinct_id):
        return None
    return f"SELECT uuid FROM events WHERE distinct_id = '{distinct_id}'"


class DeletionSetting(Enum):
    HOST = "CUADRAO_POSTHOG_DELETION_HOST"
    PROJECT_ID = "CUADRAO_POSTHOG_DELETION_PROJECT_ID"
    API_KEY = "CUADRAO_POSTHOG_DELETION_API_KEY"

    @property
    def failure_message(self) -> str:
        return f"{self.value} is missing or invalid in dedicated deletion configuration"


class DeletionConfigurationError(ValueError):
    def __init__(self, setting: DeletionSetting) -> None:
        self.setting = DeletionSetting(setting)
        super().__init__(self.setting.failure_message)


@dataclass(frozen=True)
class EventDeletionResult:
    outcome: Outcome
    request_id: str | None = None
    provider_status: str | None = None
    count: int | None = None
    http_status: int | None = None

    def evidence(self, submission_id: str) -> dict[str, str | int | None]:
        return {
            "submission_id": submission_id,
            "request_id": self.request_id,
            "provider_status": self.provider_status,
            "selected_event_count": self.count,
            "http_status": self.http_status,
            "outcome": self.outcome,
        }


class PostHogEventDeletion:
    def __init__(
        self,
        host: str,
        project_id: str,
        api_key: str,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        try:
            parsed = urlparse(host)
        except ValueError:
            raise DeletionConfigurationError(DeletionSetting.HOST) from None
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
            or parsed.path not in ("", "/")
        ):
            raise DeletionConfigurationError(DeletionSetting.HOST)
        if not project_id.isdecimal():
            raise DeletionConfigurationError(DeletionSetting.PROJECT_ID)
        if not api_key.strip():
            raise DeletionConfigurationError(DeletionSetting.API_KEY)
        self._url = (
            f"{host.rstrip('/')}/api/projects/{project_id}/data_deletion_requests/"
        )
        self._key = api_key
        self._transport = transport

    def _client(self) -> httpx.Client:
        return httpx.Client(
            transport=self._transport,
            timeout=10,
            follow_redirects=False,
            headers={"Authorization": f"Bearer {self._key}"},
        )

    def check_access(self, distinct_id: str) -> DeletionAccess:
        """Ask the provider to count this person's events with the deletion
        permission. It deletes nothing and never raises."""
        query = _event_query(distinct_id)
        if query is None:
            return "refused"
        try:
            with self._client() as client:
                response = client.post(
                    f"{self._url}preview/", json={"query": query, "variables": {}}
                )
            if response.status_code in REFUSED_STATUSES:
                return "refused"
            if response.status_code != 200:
                return "unavailable"
            count = response.json()["count"]
            if not isinstance(count, int) or isinstance(count, bool):
                return "unavailable"
            return "accepted"
        except (httpx.HTTPError, ValueError, TypeError, KeyError):
            return "unavailable"

    def advance(
        self, distinct_id: str, submission_id: str, request_id: str | None
    ) -> EventDeletionResult:
        """Submit once by durable identity, then independently poll completion."""
        try:
            submission_id = str(UUID(submission_id))
            query = _event_query(distinct_id)
            if query is None:
                return EventDeletionResult("operator_needed")
            if request_id is not None:
                request_id = str(UUID(request_id))
            with self._client() as client:
                if request_id is not None:
                    response = client.get(f"{self._url}{request_id}/")
                else:
                    response = client.post(
                        self._url,
                        json={
                            "submission_id": submission_id,
                            "query": query,
                            "variables": {},
                        },
                    )
            if response.status_code == 409:
                return EventDeletionResult(
                    "pending", request_id, http_status=response.status_code
                )
            if response.status_code in REFUSED_STATUSES:
                return EventDeletionResult(
                    "operator_needed", request_id, http_status=response.status_code
                )
            if response.status_code not in {200, 201}:
                return EventDeletionResult(
                    "failed", request_id, http_status=response.status_code
                )
            body = response.json()
            returned_id = str(UUID(body["id"]))
            if body["submission_id"] != submission_id or (
                request_id is not None and returned_id != request_id
            ):
                return EventDeletionResult("operator_needed", request_id)
            status = body["status"]
            count = body.get("count")
            if count is not None and (
                not isinstance(count, int) or isinstance(count, bool) or count < 0
            ):
                return EventDeletionResult("operator_needed", returned_id)
            if status == "completed":
                outcome: Outcome = "deleted" if request_id is not None else "pending"
            elif status == "failed":
                outcome = "operator_needed"
            elif status in PENDING_STATUSES:
                outcome = "pending"
            else:
                return EventDeletionResult("operator_needed", returned_id)
            return EventDeletionResult(
                outcome, returned_id, status, count, response.status_code
            )
        except (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError):
            return EventDeletionResult("failed", request_id)
