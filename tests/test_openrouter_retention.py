from __future__ import annotations

import json

import httpx
import pytest
from argus.llm import openrouter
from faker import Faker
from loguru import logger
from pydantic import BaseModel


class Result(BaseModel):
    answer: str


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("CUADRAO_OPENROUTER_API_KEY_DEV", "synthetic-test-key")
    monkeypatch.setenv("CUADRAO_STRUCTURED_MODEL", "openai/test-primary")
    monkeypatch.setattr(openrouter, "resolve_openrouter_api_key", lambda: "synthetic-test-key")


@pytest.mark.parametrize("task", list(openrouter.OPENROUTER_PROFILES))
def test_schema_request_requires_retention_policy(task):
    payload = openrouter.openrouter_schema_payload(
        model="openai/test-primary", messages=[{"role": "user", "content": "synthetic"}],
        schema_model=Result, schema_name="Result", profile=openrouter.openrouter_profile_for_task(task),
    )
    assert payload["provider"]["zdr"] is True
    assert payload["provider"]["data_collection"] == "deny"
    assert payload["provider"]["allow_fallbacks"] is False


@pytest.mark.asyncio
async def test_chat_http_request_requires_retention_policy(configured, monkeypatch):
    requests = []
    def respond(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})
    client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
    monkeypatch.setattr(openrouter.httpx, "AsyncClient", lambda **kwargs: client)
    assert await openrouter.invoke_openrouter_chat_completion(task="chat_composer", messages=[], model_name="openai/test") == "ok"
    assert requests[0]["provider"]["zdr"] is True
    assert requests[0]["provider"]["data_collection"] == "deny"


@pytest.mark.parametrize("mode", ["sync", "async", "chat"])
@pytest.mark.parametrize("status,code", [(404, 404), (200, 404), (400, 400)])
@pytest.mark.asyncio
async def test_zdr_unavailable_stops_before_model_fallback(configured, monkeypatch, mode, status, code):
    from argus.llm.openrouter_retention import OpenRouterZDRUnavailableError
    from loguru import logger

    requests, records = [], []
    private_text = "synthetic-private-receipt-and-provider-body"
    def respond(request):
        requests.append(json.loads(request.content))
        return httpx.Response(status, json={"error": {"code": code, "message": "No endpoints matching your data policy " + private_text}})
    transport = httpx.MockTransport(respond)
    client = httpx.Client(transport=transport) if mode == "sync" else httpx.AsyncClient(transport=transport)
    monkeypatch.setattr(openrouter.httpx, "Client" if mode == "sync" else "AsyncClient", lambda **kwargs: client)
    monkeypatch.setattr(openrouter, "openrouter_model_candidates", lambda *a, **k: ["openai/primary", "openai/fallback"])
    monkeypatch.setattr(openrouter, "openrouter_structured_model_candidates", lambda *a, **k: ["openai/primary", "openai/fallback"])
    args = dict(task="interpretation", messages=[{"role": "user", "content": private_text}])
    sink = logger.add(lambda message: records.append(message.record))
    try:
        with pytest.raises(OpenRouterZDRUnavailableError) as error:
            if mode == "chat":
                await openrouter.invoke_openrouter_chat_completion(**args)
            elif mode == "async":
                await openrouter.invoke_openrouter_json_schema(**args, schema_model=Result, schema_name="Result")
            else:
                openrouter.invoke_openrouter_json_schema_sync(**args, schema_model=Result, schema_name="Result")
    finally:
        logger.remove(sink)
    assert len(requests) == 1
    assert error.value.model == "openai/primary"
    assert private_text not in str(error.value) + str(records)
    events = [record for record in records if record["message"] == "llm_zdr_unavailable"]
    assert len(events) == 1
    assert events[0]["extra"] == {"model": "openai/primary"}


def test_request_guard_cannot_opt_out_of_retention():
    from argus.llm.openrouter_request_policy import (
        guard_openrouter_request,
        openrouter_request_guard,
    )
    payload = {"model": "openai/test"}
    def weaken(task, value):
        return {**value, "provider": {"zdr": False, "data_collection": "allow", "allow_fallbacks": True}}
    with openrouter_request_guard(weaken):
        with pytest.raises(PermissionError, match="openrouter_retention_policy_changed"):
            guard_openrouter_request("interpretation", payload)


@pytest.mark.parametrize("mode", ["sync", "async", "stream", "astream"])
@pytest.mark.asyncio
async def test_langchain_enforces_policy_at_invocation(monkeypatch, mode):
    from argus.llm.openrouter_langchain import BaseChatOpenRouter, ChatOpenRouter
    observed = []
    def sync(self, *a, **kwargs):
        observed.append(kwargs)
        return "ok"
    async def asynchronous(self, *a, **kwargs):
        return sync(self, *a, **kwargs)
    def stream(self, *a, **kwargs):
        yield sync(self, *a, **kwargs)
    async def astream(self, *a, **kwargs):
        yield sync(self, *a, **kwargs)
    for name, fake in [("_generate", sync), ("_agenerate", asynchronous), ("_stream", stream), ("_astream", astream)]:
        monkeypatch.setattr(BaseChatOpenRouter, name, fake)
    model = ChatOpenRouter(model_name="openai/test", openrouter_api_key="synthetic-test-key")
    args = {"provider": {"zdr": True, "data_collection": "deny"}}
    if mode == "sync":
        assert model._generate([], **args) == "ok"
    elif mode == "async":
        assert await model._agenerate([], **args) == "ok"
    elif mode == "stream":
        assert list(model._stream([], **args)) == ["ok"]
    else:
        assert [chunk async for chunk in model._astream([], **args)] == ["ok"]
    assert observed[0]["provider"] == openrouter.openrouter_provider_policy()


@pytest.mark.asyncio
async def test_langchain_maps_sdk_404_to_typed_error(monkeypatch):
    from argus.llm.openrouter_langchain import BaseChatOpenRouter, ChatOpenRouter
    from argus.llm.openrouter_retention import OpenRouterZDRUnavailableError
    class SDKError(Exception):
        status_code = 404
        body = {"error": {"code": 404, "message": "No endpoints matching your data policy"}}
    async def fail(*a, **k):
        raise SDKError("synthetic-private-provider-body")
    monkeypatch.setattr(BaseChatOpenRouter, "_agenerate", fail)
    model = ChatOpenRouter(model_name="openai/test", openrouter_api_key="synthetic-test-key")
    with pytest.raises(OpenRouterZDRUnavailableError) as error:
        await model._agenerate([])
    assert str(error.value) == "llm_zdr_unavailable"
    assert error.value.__suppress_context__ is True


@pytest.mark.parametrize("mode", ["sync", "async"])
@pytest.mark.asyncio
async def test_reasoning_retry_keeps_retention_policy(configured, monkeypatch, mode):
    requests = []
    def respond(request):
        requests.append(json.loads(request.content))
        if len(requests) == 1:
            return httpx.Response(400, json={"error": {"code": 400, "message": "Unsupported reasoning parameter"}})
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"answer":"ok"}'}}]})
    transport = httpx.MockTransport(respond)
    client = httpx.Client(transport=transport) if mode == "sync" else httpx.AsyncClient(transport=transport)
    monkeypatch.setattr(openrouter.httpx, "Client" if mode == "sync" else "AsyncClient", lambda **kwargs: client)
    monkeypatch.setattr(openrouter.model_policy, "can_retry_without_reasoning", lambda payload: True)
    args = dict(task="interpretation", messages=[], model_name="openai/test", schema_model=Result, schema_name="Result")
    result = openrouter.invoke_openrouter_json_schema_sync(**args) if mode == "sync" else await openrouter.invoke_openrouter_json_schema(**args)
    assert result.answer == "ok"
    assert len(requests) == 2
    assert "reasoning" not in requests[1]
    assert all(body["provider"] == openrouter.openrouter_provider_policy() for body in requests)


@pytest.mark.parametrize("mode", ["sync", "async"])
@pytest.mark.parametrize("first_status", [400, 200])
@pytest.mark.asyncio
async def test_a_resend_without_reasoning_logs_one_warning(configured, monkeypatch, mode, first_status):
    """The resend patches around a refused request, so it says when it fires.
    The line names the task and model, never the request or the key."""
    fake = Faker()
    model = f"openai/{fake.word()}"
    secret_text = fake.sentence()
    requests = []
    def respond(request):
        requests.append(json.loads(request.content))
        if len(requests) == 1 and first_status == 400:
            return httpx.Response(400, json={"error": {"code": 400, "message": "Unsupported reasoning parameter"}})
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"answer":"ok"}'}}]})
    transport = httpx.MockTransport(respond)
    client = httpx.Client(transport=transport) if mode == "sync" else httpx.AsyncClient(transport=transport)
    monkeypatch.setattr(openrouter.httpx, "Client" if mode == "sync" else "AsyncClient", lambda **kwargs: client)
    warnings = []
    sink = logger.add(lambda message: warnings.append(message.record), level="WARNING")
    try:
        args = dict(task="interpretation", messages=[{"role": "user", "content": secret_text}], model_name=model, schema_model=Result, schema_name="Result")
        result = openrouter.invoke_openrouter_json_schema_sync(**args) if mode == "sync" else await openrouter.invoke_openrouter_json_schema(**args)
    finally:
        logger.remove(sink)
    assert result.answer == "ok"
    assert "reasoning" in requests[0]
    resent = [record for record in warnings if record["message"].startswith("openrouter_resent_without_reasoning")]
    if first_status == 200:
        assert len(requests) == 1 and resent == []
        return
    assert len(requests) == 2 and "reasoning" not in requests[1]
    [line] = resent
    assert line["extra"] == {"task": "interpretation", "model": model, "status": 400}
    assert "task=interpretation" in line["message"] and f"model={model}" in line["message"]
    assert secret_text not in str(line) and "synthetic-test-key" not in str(line)


@pytest.mark.parametrize("status", [200, 404])
@pytest.mark.asyncio
async def test_real_langchain_sdk_wire_policy_and_failure(status):
    from argus.llm.openrouter_langchain import ChatOpenRouter
    from argus.llm.openrouter_retention import OpenRouterZDRUnavailableError
    from openrouter import OpenRouter

    requests = []
    def respond(request):
        requests.append(json.loads(request.content))
        body = {"error": {"code": 404, "message": "No endpoints found matching your data policy"}}
        if status == 200:
            body = {"id": "synthetic", "model": "openai/test", "object": "chat.completion", "created": 1, "system_fingerprint": None, "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "ok"}}]}
        return httpx.Response(status, json=body)
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        sdk = OpenRouter(api_key="synthetic-test-key", async_client=client)
        model = ChatOpenRouter(model_name="openai/test", openrouter_api_key="synthetic-test-key", client=sdk)
        if status == 200:
            assert (await model.ainvoke("synthetic")).content == "ok"
        else:
            with pytest.raises(OpenRouterZDRUnavailableError):
                await model.ainvoke("synthetic")
    assert len(requests) == 1
    assert requests[0]["provider"] == openrouter.openrouter_provider_policy()


@pytest.mark.asyncio
async def test_real_langchain_sdk_embedded_error_is_typed():
    from argus.llm.openrouter_langchain import ChatOpenRouter
    from argus.llm.openrouter_retention import OpenRouterZDRUnavailableError
    from openrouter import OpenRouter
    def respond(request):
        return httpx.Response(200, json={"error": {"code": 404, "message": "No endpoints matching your data policy"}})
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        model = ChatOpenRouter(model_name="openai/test", openrouter_api_key="synthetic", client=OpenRouter(api_key="synthetic", async_client=client))
        with pytest.raises(OpenRouterZDRUnavailableError):
            await model.ainvoke("synthetic")


@pytest.mark.parametrize("setting", ["zdr", "data_collection", "allow_fallbacks", "require_parameters"])
def test_langchain_rejects_policy_override_before_sdk_dispatch(monkeypatch, setting):
    from argus.llm.openrouter_langchain import BaseChatOpenRouter, ChatOpenRouter
    def unexpected(*args, **kwargs):
        pytest.fail("Policy override reached the SDK")
    monkeypatch.setattr(BaseChatOpenRouter, "_generate", unexpected)
    model = ChatOpenRouter(model_name="openai/test", openrouter_api_key="synthetic")
    value = "allow" if setting == "data_collection" else not openrouter.openrouter_provider_policy()[setting]
    with pytest.raises(PermissionError, match="openrouter_retention_policy_changed"):
        model._generate([], provider={setting: value})


@pytest.mark.parametrize("key,value", [("zdr", 1), ("require_parameters", 1), ("allow_fallbacks", 0)])
def test_retention_boolean_parameters_require_json_booleans(key, value):
    from argus.llm.openrouter_retention import enforce_openrouter_retention
    with pytest.raises(PermissionError, match="openrouter_retention_policy_changed"):
        enforce_openrouter_retention({"provider": {key: value}})




@pytest.mark.parametrize("status", [200, 404])
@pytest.mark.parametrize("mode", ["sync", "async", "chat"])
@pytest.mark.parametrize("error_body", [
    {"code": 404, "message": "No endpoints found for unknown/model"},
    {"code": 404, "message": "private data policy text", "metadata": {"error_type": "not_found"}},
])
@pytest.mark.asyncio
async def test_unknown_model_is_not_reported_as_zdr(configured, monkeypatch, mode, status, error_body):
    from argus.llm.openrouter_retention import OpenRouterNotFoundError
    from loguru import logger

    requests, records = [], []
    def respond(request):
        requests.append(json.loads(request.content))
        return httpx.Response(status, json={"error": error_body})
    transport = httpx.MockTransport(respond)
    client = httpx.Client(transport=transport) if mode == "sync" else httpx.AsyncClient(transport=transport)
    monkeypatch.setattr(openrouter.httpx, "Client" if mode == "sync" else "AsyncClient", lambda **kwargs: client)
    monkeypatch.setattr(openrouter, "openrouter_model_candidates", lambda *a, **k: ["unknown/model", "openai/fallback"])
    monkeypatch.setattr(openrouter, "openrouter_structured_model_candidates", lambda *a, **k: ["unknown/model", "openai/fallback"])
    args = dict(task="interpretation", messages=[])
    sink = logger.add(lambda message: records.append(message.record))
    try:
        with pytest.raises(OpenRouterNotFoundError) as error:
            if mode == "chat":
                await openrouter.invoke_openrouter_chat_completion(**args)
            elif mode == "async":
                await openrouter.invoke_openrouter_json_schema(**args, schema_model=Result, schema_name="Result")
            else:
                openrouter.invoke_openrouter_json_schema_sync(**args, schema_model=Result, schema_name="Result")
    finally:
        logger.remove(sink)
    assert len(requests) == 1
    assert str(error.value) == "llm_route_not_found"
    assert error.value.model == "unknown/model"
    assert not any(record["message"] == "llm_zdr_unavailable" for record in records)
    events = [record for record in records if record["message"] == "llm_route_not_found"]
    assert len(events) == 1
    assert events[0]["extra"] == {"model": "unknown/model"}
    assert error_body["message"] not in str(records)


@pytest.mark.parametrize("status", [200, 404])
@pytest.mark.asyncio
async def test_real_langchain_sdk_unknown_model_is_not_zdr(status):
    from argus.llm.openrouter_langchain import ChatOpenRouter
    from argus.llm.openrouter_retention import OpenRouterNotFoundError
    from openrouter import OpenRouter

    requests = []
    def respond(request):
        requests.append(request)
        return httpx.Response(status, json={"error": {"code": 404, "message": "No endpoints found for unknown/model", "metadata": {"error_type": "not_found"}}})
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        model = ChatOpenRouter(model_name="unknown/model", openrouter_api_key="synthetic", client=OpenRouter(api_key="synthetic", async_client=client))
        with pytest.raises(OpenRouterNotFoundError, match="llm_route_not_found"):
            await model.ainvoke("synthetic")
    assert len(requests) == 1


def test_unclassified_404_does_not_claim_zdr_unavailable():
    from argus.llm.openrouter_retention import (
        OpenRouterNotFoundError,
        check_retention_response,
    )

    response = httpx.Response(404, text="synthetic non-JSON body")
    with pytest.raises(OpenRouterNotFoundError, match="llm_route_not_found"):
        check_retention_response(response, "unknown/model")
