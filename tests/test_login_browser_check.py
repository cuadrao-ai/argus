import json
import time
from collections import Counter
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from typing import Any
from unittest.mock import MagicMock

import httpx
import pytest
from argus.api.account_access import AllowlistEntry
from argus.api.main import app
from argus.api.routers import auth as auth_router
from argus.domain.login_browser_check import CaptchaVerificationError
from argus.domain.supabase_gateway import SupabaseGateway, _auth_client_factory
from faker import Faker
from fastapi.testclient import TestClient
from supabase_auth.errors import AuthApiError

client = TestClient(app)

_LOGIN_PAYLOAD = {
    "email": "mama@example.com",
    "password": "password123",
    "captcha_token": "captcha-proof",
}
_EXPECTED_UNAUTHORIZED = {
    "title": "Unauthorized",
    "status": 401,
    "detail": "Invalid email or password.",
    "code": "unauthorized",
}
_PUBLIC_HEADER_KEYS = (
    "content-type",
    "cache-control",
    "www-authenticate",
    "set-cookie",
)


class _CaptchaRejected(Exception):
    def __init__(self) -> None:
        super().__init__("captcha verification process failed")
        self.code = "captcha_failed"


class _Session:
    session = object()

    def model_dump(self, mode: str) -> dict[str, object]:
        return {"user": {"id": "user-1"}, "session": {"access_token": "issued"}}


def _gateway(auth: object) -> SupabaseGateway:
    return SupabaseGateway(client=MagicMock(), auth_client_factory=lambda: auth)


def _configure_login_route(
    monkeypatch: pytest.MonkeyPatch,
    *,
    allowed: bool = True,
    disabled: bool = False,
    login_side_effect: object | None = None,
) -> MagicMock:
    auth_router.reset_auth_attempt_limiter_for_tests()
    monkeypatch.setenv("NEXT_PUBLIC_MOCK_AUTH", "false")
    monkeypatch.setenv("CUADRAO_MOCK_AUTH", "false")
    monkeypatch.delenv("CUADRAO_PUBLIC_ACCOUNT_ACCESS_ENABLED", raising=False)
    gateway = MagicMock()
    gateway.private_alpha_entry.return_value = (
        AllowlistEntry("user", disabled=True) if disabled else AllowlistEntry("user", disabled=False) if allowed else None
    )
    if login_side_effect is not None:
        gateway.login.side_effect = login_side_effect
    monkeypatch.setattr("argus.api.state.supabase_gateway", gateway)
    return gateway


def _public_problem_body(payload: dict[str, Any]) -> dict[str, Any]:
    return {key: payload[key] for key in payload if key != "request_id"}


def _public_headers(response: httpx.Response) -> dict[str, str | None]:
    lowered = {key.lower(): value for key, value in response.headers.items()}
    return {key: lowered.get(key) for key in _PUBLIC_HEADER_KEYS}


def _post_login() -> httpx.Response:
    return client.post("/api/v1/auth/login", json=_LOGIN_PAYLOAD)


def test_login_returns_the_provider_session() -> None:
    class Auth:
        def sign_in_with_password(self, payload: dict[str, object]) -> _Session:
            assert payload["options"] == {"captcha_token": "token"}
            return _Session()

    issued = _gateway(Auth()).login(
        email="mama@example.com",
        password="password123",
        captcha_token="token",
    )

    assert issued == {
        "user": {"id": "user-1"},
        "session": {"access_token": "issued"},
    }


def test_captcha_rejection_is_a_verification_error_not_a_login_failure() -> None:
    class Auth:
        def sign_in_with_password(self, _payload: dict[str, object]) -> None:
            raise _CaptchaRejected()

    with pytest.raises(CaptchaVerificationError):
        _gateway(Auth()).login(
            email="mama@example.com",
            password="password123",
            captcha_token="token",
        )


def test_provider_timeout_is_a_verification_error_not_a_session() -> None:
    class Auth:
        def sign_in_with_password(self, _payload: dict[str, object]) -> None:
            raise httpx.ReadTimeout("timed out")

    with pytest.raises(CaptchaVerificationError):
        _gateway(Auth()).login(
            email="mama@example.com",
            password="password123",
            captcha_token="token",
        )


def test_a_stalled_provider_does_not_wait_out_the_client_and_returns_no_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Auth:
        def sign_in_with_password(self, _payload: dict[str, object]) -> _Session:
            time.sleep(1)
            return _Session()

    monkeypatch.setattr(
        "argus.domain.supabase_gateway.LOGIN_PROVIDER_TIMEOUT_SECONDS",
        0.05,
    )
    started = time.monotonic()
    with pytest.raises(CaptchaVerificationError):
        _gateway(Auth()).login(
            email="mama@example.com",
            password="password123",
            captcha_token="token",
        )
    assert time.monotonic() - started < 0.5


@pytest.mark.parametrize("timeout_seconds", [0.02, 0.05])
def test_stalled_login_ends_its_http_call_without_shortening_other_auth_calls(
    monkeypatch: pytest.MonkeyPatch,
    timeout_seconds: float,
) -> None:
    release = Event()
    finished = Event()
    login_timeouts: list[dict[str, float]] = []
    other_timeouts: list[dict[str, float]] = []

    def stalled_transport(request: httpx.Request) -> httpx.Response:
        timeouts = request.extensions["timeout"]
        if request.url.params.get("grant_type") != "password":
            other_timeouts.append(timeouts)
            return httpx.Response(200, json={})
        assert request.url.path == "/auth/v1/token"
        assert request.url.params["grant_type"] == "password"
        login_timeouts.append(timeouts)
        try:
            # Model a socket read that waits until its configured timeout expires.
            release.wait(timeouts["read"])
            raise httpx.ReadTimeout("stalled read", request=request)
        finally:
            finished.set()

    real_client = httpx.Client
    clients: list[httpx.Client] = []

    def http_client(**kwargs: Any) -> httpx.Client:
        client = real_client(transport=httpx.MockTransport(stalled_transport), **kwargs)
        clients.append(client)
        return client

    monkeypatch.setattr("argus.domain.supabase_gateway.httpx.Client", http_client)
    monkeypatch.setattr(
        "argus.domain.supabase_gateway.LOGIN_PROVIDER_TIMEOUT_SECONDS", timeout_seconds
    )
    factory = _auth_client_factory("https://auth.example.test", "placeholder-key")
    gateway = SupabaseGateway(client=MagicMock(), auth_client_factory=factory)
    try:
        factory().resend({"type": "signup", "email": _LOGIN_PAYLOAD["email"]})
        started = time.monotonic()
        with pytest.raises(CaptchaVerificationError):
            gateway.login(**_LOGIN_PAYLOAD)
        assert time.monotonic() - started < 0.5
        assert finished.wait(0.2), "The HTTP call outlived the sign-in timeout."
        assert login_timeouts == [httpx.Timeout(timeout_seconds).as_dict()]
        factory().resend({"type": "signup", "email": _LOGIN_PAYLOAD["email"]})
        # Other grants share the token endpoint but keep the general timeout.
        clients[0].post(
            "https://auth.example.test/auth/v1/token",
            params={"grant_type": "refresh_token"},
        )
        assert other_timeouts == [httpx.Timeout(120).as_dict()] * 3
        assert clients[0].timeout == httpx.Timeout(120)
    finally:
        release.set()
        if login_timeouts:
            assert finished.wait(1), "The test did not release its stalled HTTP call."
        for client in clients:
            client.close()


def test_wrong_password_stays_a_login_failure() -> None:
    class Auth:
        def sign_in_with_password(self, _payload: dict[str, object]) -> None:
            raise RuntimeError("Invalid login credentials")

    with pytest.raises(RuntimeError, match="Login failed") as caught:
        _gateway(Auth()).login(
            email="mama@example.com",
            password="password123",
            captcha_token="token",
        )
    assert not isinstance(caught.value, CaptchaVerificationError)


@pytest.mark.parametrize(
    "login_side_effect",
    [
        CaptchaVerificationError("captcha_failed"),
        RuntimeError("invalid provider password"),
    ],
)
def test_login_route_maps_server_failures_to_one_public_contract(
    monkeypatch: pytest.MonkeyPatch,
    login_side_effect: Exception,
) -> None:
    gateway = _configure_login_route(
        monkeypatch,
        login_side_effect=login_side_effect,
    )

    response = _post_login()

    assert response.status_code == 401
    assert _public_problem_body(response.json()) == {
        **_EXPECTED_UNAUTHORIZED,
        "type": "https://api.argus.app/problems/unauthorized",
    }
    assert response.headers.get("set-cookie") is None
    gateway.login.assert_called_once()


def test_denied_and_approved_sign_in_run_the_same_password_check(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    denied = _configure_login_route(monkeypatch, allowed=False)
    denied.login.return_value = {
        "user": {"id": "user-1"},
        "session": {
            "access_token": "issued-token",
            "refresh_token": "issued-refresh",
        },
    }
    denied_response = _post_login()

    approved = _configure_login_route(
        monkeypatch,
        login_side_effect=RuntimeError("invalid provider password"),
    )
    approved_response = _post_login()

    assert denied_response.status_code == approved_response.status_code == 401
    assert _public_problem_body(denied_response.json()) == _public_problem_body(
        approved_response.json()
    )
    assert _public_problem_body(denied_response.json()) == {
        **_EXPECTED_UNAUTHORIZED,
        "type": "https://api.argus.app/problems/unauthorized",
    }
    assert _public_headers(denied_response) == _public_headers(approved_response)
    assert denied_response.headers.get("set-cookie") is None
    assert denied.login.call_args == approved.login.call_args
    assert denied.login.call_args.kwargs == {
        "email": _LOGIN_PAYLOAD["email"],
        "password": _LOGIN_PAYLOAD["password"],
        "captcha_token": _LOGIN_PAYLOAD["captcha_token"],
    }
    denied.client.auth.admin.sign_out.assert_called_once_with(
        "issued-token", scope="local"
    )


def test_login_route_denied_admission_matches_provider_auth_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    denied = _configure_login_route(monkeypatch, allowed=False)
    denied_response = _post_login()

    gateway = _configure_login_route(
        monkeypatch,
        login_side_effect=RuntimeError("invalid provider password"),
    )
    provider_response = _post_login()

    assert denied_response.status_code == provider_response.status_code == 401
    assert _public_problem_body(denied_response.json()) == _public_problem_body(
        provider_response.json()
    )
    assert _public_headers(denied_response) == _public_headers(provider_response)
    denied.login.assert_called_once()
    gateway.login.assert_called_once()


def test_login_route_maps_captcha_deadline_like_captcha_rejection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rejection = _configure_login_route(
        monkeypatch,
        login_side_effect=CaptchaVerificationError("captcha_failed"),
    )
    rejected = _post_login()

    deadline = _configure_login_route(
        monkeypatch,
        login_side_effect=CaptchaVerificationError("deadline"),
    )
    timed_out = _post_login()

    assert rejected.status_code == timed_out.status_code == 401
    assert _public_problem_body(rejected.json()) == _public_problem_body(timed_out.json())
    rejection.login.assert_called_once()
    deadline.login.assert_called_once()


@pytest.mark.parametrize(
    "provider_error",
    [_CaptchaRejected(), httpx.ReadTimeout("timed out"), None],
    ids=["rejection", "transport-timeout", "deadline"],
)
def test_login_route_maps_real_gateway_browser_failures_to_admission_denial(
    monkeypatch: pytest.MonkeyPatch,
    provider_error: Exception | None,
) -> None:
    _configure_login_route(monkeypatch, allowed=False)
    denied = _post_login()
    release = Event()
    finished = Event()
    provider_payloads: list[dict[str, object]] = []

    class Auth:
        def sign_in_with_password(self, payload: dict[str, object]) -> _Session:
            provider_payloads.append(payload)
            try:
                if provider_error is not None:
                    raise provider_error
                assert release.wait(5), "The test did not release the provider."
                return _Session()
            finally:
                finished.set()

    gateway = _gateway(Auth())
    monkeypatch.setattr(gateway, "private_alpha_entry", lambda _email: AllowlistEntry("user", disabled=False))
    monkeypatch.setattr("argus.api.state.supabase_gateway", gateway)
    monkeypatch.setattr(
        "argus.domain.supabase_gateway.LOGIN_PROVIDER_TIMEOUT_SECONDS", 0.05
    )
    try:
        rejected = _post_login()

        if provider_error is None:
            assert not finished.is_set()
        assert rejected.status_code == denied.status_code == 401
        assert _public_problem_body(rejected.json()) == {
            **_EXPECTED_UNAUTHORIZED,
            "type": "https://api.argus.app/problems/unauthorized",
        }
        assert _public_problem_body(rejected.json()) == _public_problem_body(
            denied.json()
        )
        assert _public_headers(rejected) == _public_headers(denied)
        assert rejected.headers.get("set-cookie") is None
        assert provider_payloads == [
            {
                "email": _LOGIN_PAYLOAD["email"],
                "password": _LOGIN_PAYLOAD["password"],
                "options": {"captcha_token": _LOGIN_PAYLOAD["captcha_token"]},
            }
        ]
    finally:
        release.set()
        assert finished.wait(5), "The provider did not finish after cleanup."


_REFUSED_TOKEN = "refused-token"
_RIGHT_PASSWORD = "the-right-password"


class _Provider:
    """The sign-in service: it answers a refused browser check before it reads
    the password."""

    def __init__(self, wrong_password: Exception | None = None) -> None:
        self.wrong_password = wrong_password or AuthApiError(
            "Invalid login credentials", 400, "invalid_credentials"
        )
        self.checked: list[str] = []

    def sign_in_with_password(self, payload: dict[str, Any]) -> _Session:
        time.sleep(0.01)
        if payload["options"]["captcha_token"] == _REFUSED_TOKEN:
            raise AuthApiError("request disallowed", 400, "captcha_failed")
        self.checked.append(payload["password"])
        if payload["password"] != _RIGHT_PASSWORD:
            raise self.wrong_password
        return _Session()


def _signs_in_through(monkeypatch: pytest.MonkeyPatch, provider: _Provider) -> None:
    _configure_login_route(monkeypatch)
    gateway = _gateway(provider)
    monkeypatch.setattr(
        gateway, "private_alpha_entry", lambda _email: AllowlistEntry("user", disabled=False)
    )
    monkeypatch.setattr("argus.api.state.supabase_gateway", gateway)


def _ask(address: str, **changes: str) -> httpx.Response:
    return client.post(
        "/api/v1/auth/login",
        content=json.dumps({**_LOGIN_PAYLOAD, **changes}),
        headers={"CF-Connecting-IP": address, "Content-Type": "application/json"},
    )


def _try(address: str, **changes: str) -> int:
    return _ask(address, **changes).status_code


def _addresses(count: int) -> list[str]:
    fake = Faker()
    return [fake.unique.ipv4_public() for _ in range(count)]


def test_tries_the_browser_check_refuses_leave_the_email_its_sign_in(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = _Provider()
    _signs_in_through(monkeypatch, provider)
    *others, owner = _addresses(21)

    assert [_try(address, captcha_token=_REFUSED_TOKEN) for address in others] == [401] * 20
    assert provider.checked == []
    assert _try(owner, password=_RIGHT_PASSWORD) == 200


def test_a_try_the_browser_check_refuses_still_counts_for_its_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _signs_in_through(monkeypatch, _Provider())
    [address] = _addresses(1)

    assert [_try(address, captcha_token=_REFUSED_TOKEN) for _ in range(9)] == [401] * 8 + [429]


@pytest.mark.parametrize(
    "answer",
    [
        None,
        httpx.ReadTimeout("timed out"),
        AuthApiError("captcha verification process failed", 500, "unexpected_failure"),
        AuthApiError("captcha_failed", 400, None),
        ValueError("not an answer"),
    ],
    ids=["wrong-password", "timeout", "other-code", "no-code", "unknown"],
)
def test_any_other_failed_try_keeps_its_place_in_the_email_count(
    monkeypatch: pytest.MonkeyPatch, answer: Exception | None
) -> None:
    provider = _Provider(answer)
    _signs_in_through(monkeypatch, provider)
    *others, owner = _addresses(9)

    assert [_try(address) for address in others] == [401] * 8
    assert _try(owner, password=_RIGHT_PASSWORD) == 429
    assert len(provider.checked) == 8


def test_tries_at_the_same_time_never_check_more_passwords_than_the_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = _Provider()
    _signs_in_through(monkeypatch, provider)
    addresses = _addresses(50)
    tokens = [_REFUSED_TOKEN, "solved"] * 20

    with ThreadPoolExecutor(20) as people:
        together = Counter(
            people.map(
                lambda address, token: _try(address, captcha_token=token), addresses, tokens
            )
        )
    assert set(together) <= {401, 429}
    assert len(provider.checked) <= 8

    for address in addresses[40:]:
        _try(address)
    assert len(provider.checked) == 8


_PROVIDER_BODY_BYTES = 1024 * 1024


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """The passwords the sign-in service read, behind the real client. It
    answers a body it will not read, and a refused browser check, before that."""
    read: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        if len(request.content) > _PROVIDER_BODY_BYTES:
            return httpx.Response(413, json={"error_code": "request_entity_too_large"})
        body = json.loads(request.content)
        if body["gotrue_meta_security"]["captcha_token"] == _REFUSED_TOKEN:
            return httpx.Response(400, json={"error_code": "captcha_failed"})
        read.append(body["password"])
        if body["password"] != _RIGHT_PASSWORD:
            return httpx.Response(400, json={"error_code": "invalid_credentials"})
        person = {
            "id": Faker().uuid4(), "aud": "authenticated", "email": body["email"],
            "app_metadata": {}, "user_metadata": {}, "created_at": "2026-01-01T00:00:00Z",
        }
        return httpx.Response(200, json={
            "access_token": "issued", "refresh_token": "issued-refresh",
            "token_type": "bearer", "expires_in": 3600, "user": person,
        })

    _configure_login_route(monkeypatch)
    real_client = httpx.Client
    with real_client(transport=httpx.MockTransport(answer)) as http_client:
        monkeypatch.setattr(
            "argus.domain.supabase_gateway.httpx.Client", lambda **_kwargs: http_client
        )
        gateway = SupabaseGateway(
            client=MagicMock(),
            auth_client_factory=_auth_client_factory("https://auth.example.test", "placeholder"),
        )
        monkeypatch.setattr(
            gateway, "private_alpha_entry", lambda _email: AllowlistEntry("user", disabled=False)
        )
        monkeypatch.setattr("argus.api.state.supabase_gateway", gateway)
        yield read


def _longest_password() -> str:
    around = json.dumps({**_LOGIN_PAYLOAD, "password": ""})
    return "x" * (_PROVIDER_BODY_BYTES - len(around))


@pytest.mark.parametrize(
    ("changes", "status"),
    [
        ({"password": "a\ud800"}, 422),
        ({"captcha_token": "a\ud800"}, 422),
        ({"email": "mama@example.com\ud800"}, 422),
        ({"password": ""}, 401),
        ({"password": _longest_password()}, 401),
        ({"captcha_token": _REFUSED_TOKEN}, 401),
        ({"captcha_token": " " * 4096 + "x"}, 422),
    ],
    ids=["password", "browser-check", "email", "empty", "longest", "refused", "check-too-long"],
)
def test_tries_whose_password_nobody_reads_leave_the_email_its_sign_in(
    sent: list[str], changes: dict[str, str], status: int
) -> None:
    *others, owner = _addresses(9)

    assert [_try(address, **changes) for address in others] == [status] * 8
    assert sent == []
    assert _try(owner, password=_RIGHT_PASSWORD) == 200


@pytest.mark.parametrize(
    "password",
    [" ", "contraseña segura", "\U0001f511" * 3, "x" * 73, "x" * 4096],
    ids=["space", "accented", "emoji", "over-72", "long"],
)
def test_every_password_a_person_can_type_is_read_and_counted(
    sent: list[str], password: str
) -> None:
    *others, owner = _addresses(9)

    assert [_try(address, password=password) for address in others] == [401] * 8
    assert sent == [password] * 8
    assert _try(owner, password=_RIGHT_PASSWORD) == 429


@pytest.mark.parametrize("password", ["", _longest_password()], ids=["empty", "longest"])
def test_a_password_nobody_reads_counts_for_its_address_and_reads_like_a_wrong_one(
    sent: list[str], password: str
) -> None:
    [address, other] = _addresses(2)

    unread, wrong = _ask(address, password=password), _ask(other, password="wrong")
    assert unread.status_code == wrong.status_code == 401
    assert _public_problem_body(unread.json()) == _public_problem_body(wrong.json())
    assert _public_headers(unread) == _public_headers(wrong)
    assert [_try(address, password=password) for _ in range(8)] == [401] * 7 + [429]
