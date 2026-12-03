from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Literal

import httpx
from loguru import logger

from argus.llm import openrouter_model_env as model_policy
from argus.llm.openrouter_request_policy import guard_openrouter_request as _guard_request
from argus.llm.openrouter_retention import check_retention_response
from argus.llm.openrouter_tasks import OpenRouterTask
from argus.llm.provider_permit import ProviderCallPermit

OpenRouterRetryAttempt = tuple[OpenRouterTask, float, str, Literal["json_schema", "chat_model"], str | None, list[str] | None]


class IncompleteAnswer(ValueError):
    """The provider's answer did not end by "stop". ``finish_reason`` says how
    it ended; ``documents.failures`` owns what each reason means for a read."""

    def __init__(self, finish_reason: str) -> None:
        super().__init__("Incomplete document response")
        self.finish_reason = finish_reason


def finish_reason(data: dict[str, object]) -> str | None:
    """How the one choice of a response ended; None when it has no single
    choice or names no reason."""
    choices = data.get("choices")
    if isinstance(choices, list) and len(choices) == 1 and isinstance(choices[0], dict):
        reason = choices[0].get("finish_reason")
        return reason if isinstance(reason, str) else None
    return None


def check_whole(data: dict[str, object]) -> None:
    """Raise unless the document answer is whole: one choice, ended by "stop"."""
    reason = finish_reason(data)
    if reason is None:
        raise ValueError("Invalid document response")
    if reason != "stop":
        raise IncompleteAnswer(reason)


def timed_out(exc: BaseException) -> bool:
    """The transport gave up waiting, on the request's own deadline or on the
    call's. A refusal or a broken answer is never a timeout."""
    return isinstance(exc, (TimeoutError, asyncio.TimeoutError, httpx.TimeoutException))


def prepare_json_schema_request(
    *, client: httpx.AsyncClient, api_key: str, payload: dict[str, object],
    task: OpenRouterTask,
) -> httpx.Request:
    return client.build_request(
        "POST", "https://openrouter.ai/api/v1/chat/completions",
        headers=_openrouter_headers(api_key), json=_guard_request(task, payload),
    )


async def _post_openrouter_json_schema(
    *,
    client: httpx.AsyncClient,
    api_key: str,
    payload: dict[str, object],
    retry_attempt: OpenRouterRetryAttempt,
    reserve_attempt: Callable[..., ProviderCallPermit | None],
    prepared_request: httpx.Request | None = None,
) -> httpx.Response | None:
    if prepared_request is None:
        response = await client.post(
            "https://openrouter.ai/api/v1/chat/completions", headers=_openrouter_headers(api_key), json=_guard_request(retry_attempt[0], payload)
        )
    else:
        response = await client.send(prepared_request)
    try:
        check_retention_response(response, str(payload["model"]))
        response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code != 400 or not model_policy.can_retry_without_reasoning(payload):
            raise
        if (permit := reserve_attempt(*retry_attempt)) is None:
            return None
        fallback_payload = _without_reasoning(payload, retry_attempt[0])
        response = await client.post(
            "https://openrouter.ai/api/v1/chat/completions", headers=_openrouter_headers(api_key),
            json=_guard_request(retry_attempt[0], fallback_payload),
            timeout=permit.timeout_seconds,
        )
        check_retention_response(response, str(payload["model"]))
        response.raise_for_status()
    return response


def _post_openrouter_json_schema_sync(
    *,
    client: httpx.Client,
    api_key: str,
    payload: dict[str, object],
    retry_attempt: OpenRouterRetryAttempt,
    reserve_attempt: Callable[..., ProviderCallPermit | None],
) -> httpx.Response | None:
    response = client.post(
        "https://openrouter.ai/api/v1/chat/completions", headers=_openrouter_headers(api_key), json=_guard_request(retry_attempt[0], payload)
    )
    try:
        check_retention_response(response, str(payload["model"]))
        response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code != 400 or not model_policy.can_retry_without_reasoning(payload):
            raise
        if (permit := reserve_attempt(*retry_attempt)) is None:
            return None
        fallback_payload = _without_reasoning(payload, retry_attempt[0])
        response = client.post(
            "https://openrouter.ai/api/v1/chat/completions", headers=_openrouter_headers(api_key),
            json=_guard_request(retry_attempt[0], fallback_payload),
            timeout=permit.timeout_seconds,
        )
        check_retention_response(response, str(payload["model"]))
        response.raise_for_status()
    return response


def _without_reasoning(payload: dict[str, object], task: OpenRouterTask) -> dict[str, object]:
    """The request to resend after a 400: the same request minus its reasoning
    object. It logs, since it patches around the provider refusing a request."""
    model = str(payload["model"])
    logger.bind(task=task, model=model, status=400).warning(
        f"openrouter_resent_without_reasoning task={task} model={model} status=400"
    )
    return {key: value for key, value in payload.items() if key != "reasoning"}


def _openrouter_headers(api_key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}


