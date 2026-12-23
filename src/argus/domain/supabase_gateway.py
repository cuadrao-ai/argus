from __future__ import annotations

import http.cookiejar
import os
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

import httpx
from loguru import logger
from supabase_auth import SyncGoTrueClient

from argus.api.access_tokens import AccessTokenVerifier
from argus.api.account_access import AllowlistEntry
from argus.api.age_confirmation import parse_age_confirmation
from argus.api.rate_limits import LockPerKey
from argus.api.schemas import Language, Locale, User, shorten_display_name
from argus.domain.db_timing import CappedReadPool
from argus.domain.identity_pool import identity_pool_for_database_url
from argus.domain.login_browser_check import (
    LOGIN_PROVIDER_TIMEOUT_SECONDS,
    complete_password_login,
)
from argus.domain.preferred_name import first_name_typed
from argus.domain.store import utcnow
from argus.domain.supabase_auth import SupabaseAuthMixin
from argus.domain.usage_counter_reader import UsageCounterReader, align_usage_period
from argus.domain.usage_limits import (
    QuotaExceededError,
)
from argus.domain.usage_limits import (
    check_usage_limits as _check_usage_limits,
)
from supabase import Client, ClientOptions, create_client

_PROFILE_LOCALE_BY_LANGUAGE: dict[Language, Locale] = {
    "en": "en-US",
    "es-419": "es-419",
}


_usage_counter_locks = LockPerKey()


def _now_iso() -> str:
    return utcnow().isoformat()


def _row_one(result: Any) -> dict[str, Any] | None:
    data = getattr(result, "data", None)
    if not data:
        return None
    if isinstance(data, list):
        return data[0] if data else None
    return data


def _normalize_email(email: str) -> str:
    return email.strip().lower()


def profile_repair(profile: User, email: str, is_admin: bool) -> dict[str, Any] | None:
    if profile.email is None:
        return {"email": email, "is_admin": is_admin}
    if is_admin and not profile.is_admin:
        return {"is_admin": True}
    return None


def apply_profile_repair(
    gateway: SupabaseGateway, profile: User, email: str, is_admin: bool
) -> User:
    updates = profile_repair(profile, email, is_admin)
    return profile if updates is None else gateway.update_user(profile.id, updates)


def _normalize_username(username: object) -> str | None:
    if not isinstance(username, str):
        return None
    normalized = username.strip().casefold()
    return normalized or None


def _supabase_client_options() -> ClientOptions:
    return ClientOptions(
        httpx_client=httpx.Client(http2=False, timeout=120),
        postgrest_client_timeout=120,
    )


AuthClientFactory = Callable[[], SyncGoTrueClient]


def _auth_url(url: str) -> str:
    """The sign-in service's base URL, which is also its token issuer."""
    return f"{url.rstrip('/')}/auth/v1"


def _auth_client_factory(url: str, key: str) -> AuthClientFactory:
    """One throwaway Auth client per call: the server keeps no user's session.

    A shared supabase-py client retains, auto-refreshes, and forwards as its
    default Authorization header the last session it signed in.
    """
    auth_url = _auth_url(url)
    headers = {"apiKey": key, "Authorization": f"Bearer {key}"}

    def limit_password_login(request: httpx.Request) -> None:
        if (
            request.method == "POST"
            and request.url.copy_with(query=None) == httpx.URL(f"{auth_url}/token")
            and request.url.params.get("grant_type") == "password"
        ):
            request.extensions["timeout"] = httpx.Timeout(
                LOGIN_PROVIDER_TIMEOUT_SECONDS
            ).as_dict()

    refuse_cookies = http.cookiejar.DefaultCookiePolicy(allowed_domains=[])
    http_client = httpx.Client(
        http2=False,
        timeout=120,
        cookies=http.cookiejar.CookieJar(policy=refuse_cookies),
        event_hooks={"request": [limit_password_login]},
    )

    def build() -> SyncGoTrueClient:
        return SyncGoTrueClient(
            url=auth_url,
            headers=dict(headers),
            auto_refresh_token=False,
            persist_session=False,
            flow_type="pkce",
            http_client=http_client,
        )

    return build


@dataclass
class SupabaseGateway(
    SupabaseAuthMixin,
    UsageCounterReader,
):
    client: Client
    auth_client_factory: AuthClientFactory | None = None
    token_verifier: AccessTokenVerifier | None = None
    identity_pool: CappedReadPool | None = None
    mock_user_email: str | None = os.getenv("MOCK_USER_EMAIL")
    mock_user_password: str | None = os.getenv("MOCK_USER_PASSWORD")
    _cached_mock_user: User | None = None
    signup_confirmation_factory: Callable[[bool], httpx.AsyncClient] | None = None
    check_usage_limits = _check_usage_limits

    @classmethod
    def from_env(cls) -> SupabaseGateway:
        url = os.getenv("SUPABASE_URL") or os.getenv("SUPABASE_PROJECT_URL")
        key = os.getenv("SUPABASE_SERVICE_ROLE_KEY")
        database_url = os.getenv("DATABASE_URL", "").strip()
        if not url or not key or not database_url:
            raise RuntimeError(
                "Supabase mode requires SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY, "
                "and DATABASE_URL."
            )
        auth_key = (
            os.getenv("SUPABASE_ANON_KEY", "").strip()
            or os.getenv("SUPABASE_ANON_PUBLIC_KEY", "").strip()
        )
        if not auth_key:
            logger.error("startup_config_refused{reason=missing_SUPABASE_ANON_KEY}")
            raise RuntimeError("Set SUPABASE_ANON_KEY or SUPABASE_ANON_PUBLIC_KEY.")
        identity_pool = identity_pool_for_database_url(database_url)
        token_verifier = AccessTokenVerifier(_auth_url(url))
        logger.info("Sign-in tokens are checked locally for issuer {}", token_verifier.issuer)
        return cls(
            client=create_client(url, key, options=_supabase_client_options()),
            auth_client_factory=_auth_client_factory(url, auth_key),
            token_verifier=token_verifier,
            identity_pool=identity_pool,
            signup_confirmation_factory=lambda privileged: httpx.AsyncClient(
                base_url=f"{_auth_url(url)}/",
                headers={
                    "apikey": key if privileged else auth_key,
                    "Authorization": f"Bearer {key if privileged else auth_key}",
                },
                timeout=8.0,
            ),
        )

    def new_id(self) -> str:
        return str(uuid4())

    def _auth(self) -> SyncGoTrueClient:
        if self.auth_client_factory is None:
            raise RuntimeError("Supabase Auth is not configured.")
        return self.auth_client_factory()

    def signup_confirmation_client(self, *, privileged: bool) -> httpx.AsyncClient:
        if self.signup_confirmation_factory is None:
            raise RuntimeError("Signup confirmation is not configured.")
        return self.signup_confirmation_factory(privileged)

    def reset_dev_data(self) -> None:
        user = self.get_or_create_mock_user()
        user_id = user.id
        for table in ("feedback", "usage_counters"):
            self.client.table(table).delete().eq("user_id", user_id).execute()

    def get_or_create_mock_user(self) -> User:
        if self._cached_mock_user is not None:
            return self._cached_mock_user
        user_id: str | None = None
        try:
            created = self.client.auth.admin.create_user(
                {
                    "email": self.mock_user_email,
                    "password": self.mock_user_password,
                    "email_confirm": True,
                }
            )
            user_id = created.user.id if created and created.user else None
        except Exception:
            try:
                listed_raw = self.client.auth.admin.list_users(page=1, per_page=200)
                if isinstance(listed_raw, list):
                    listed = listed_raw
                else:
                    listed = getattr(listed_raw, "users", []) or getattr(
                        listed_raw, "data", []
                    )
                existing = next(
                    (
                        row
                        for row in listed
                        if getattr(row, "email", None) == self.mock_user_email
                    ),
                    None,
                )
                if existing is not None:
                    user_id = existing.id
            except Exception:
                pass

        if user_id is None:
            existing_profile = (
                self.client.table("profiles")
                .select("id")
                .eq("email", self.mock_user_email)
                .limit(1)
                .execute()
                .data
                or []
            )
            if existing_profile:
                user_id = existing_profile[0]["id"]

        if user_id is None:
            raise RuntimeError("Unable to resolve mock auth user.")

        existing = (
            self.client.table("profiles").select("*").eq("id", user_id).limit(1).execute()
        )
        existing_row = _row_one(existing)
        if existing_row is not None:
            user = User.model_validate(existing_row)
            self._cached_mock_user = user
            return user

        now = _now_iso()
        profile = {
            "id": user_id,
            "email": self.mock_user_email,
            "username": "mock-developer",
            "display_name": "Mock Developer",
            "language": "en",
            "locale": "en-US",
            "is_admin": True,
            "updated_at": now,
        }
        self.client.table("profiles").upsert(profile, on_conflict="id").execute()
        loaded = (
            self.client.table("profiles").select("*").eq("id", user_id).single().execute()
        )
        user = User.model_validate(_row_one(loaded))
        self._cached_mock_user = user
        return user

    def get_auth_user_by_id(self, user_id: str) -> dict[str, Any]:
        response = self.client.auth.admin.get_user_by_id(user_id)
        if response.user is None:
            raise RuntimeError("Auth user was not found.")
        return response.user.model_dump(mode="json")

    def private_alpha_entry(self, email: str) -> AllowlistEntry | None:
        rows = (
            self.client.table("private_alpha_allowlist")
            .select("role,disabled_at")
            .eq("email", _normalize_email(email))
            .limit(1)
            .execute()
        )
        row = _row_one(rows)
        if not row:
            return None
        return AllowlistEntry(
            role=str(row.get("role") or ""), disabled=row.get("disabled_at") is not None
        )

    def private_alpha_role_for_email(self, email: str) -> str | None:
        entry = self.private_alpha_entry(email)
        return entry.role if entry is not None and entry.active else None

    def request_private_alpha_access(
        self,
        *,
        email: str,
        language: Language,
    ) -> None:
        self.client.table("private_alpha_allowlist").upsert(
            {
                "email": _normalize_email(email),
                "role": "requested",
                "language": language,
            },
            on_conflict="email",
            ignore_duplicates=True,
        ).execute()

    def login(self, email: str, password: str, captcha_token: str) -> dict[str, Any]:
        # HTTP timeouts bound individual I/O waits; retain the total wait limit.
        return complete_password_login(
            lambda: self._auth().sign_in_with_password(
                {
                    "email": email,
                    "password": password,
                    "options": {"captcha_token": captcha_token},
                }
            ),
            LOGIN_PROVIDER_TIMEOUT_SECONDS,
        )

    def update_user(self, user_id: str, updates: dict[str, Any]) -> User:
        payload = {key: value for key, value in updates.items() if key != "id"}
        payload["updated_at"] = _now_iso()
        self.client.table("profiles").update(payload).eq("id", user_id).execute()
        loaded = (
            self.client.table("profiles").select("*").eq("id", user_id).single().execute()
        )
        return User.model_validate(_row_one(loaded))

    def get_user(self, *, user_id: str) -> User | None:
        rows = (
            self.client.table("profiles").select("*").eq("id", user_id).limit(1).execute()
        )
        row = _row_one(rows)
        return User.model_validate(row) if row else None

    def health_check(self) -> dict[str, Any]:
        started = time.perf_counter()
        self.client.table("profiles").select("id").limit(1).execute()
        return {
            "status": "ready",
            "duration_ms": int((time.perf_counter() - started) * 1000),
        }

    def check_and_increment_usage(
        self, *, user_id: str, resource: str, period: str, limit_count: int
    ) -> None:
        self.check_and_increment_usage_limits(
            user_id=user_id,
            resource=resource,
            limits=[(period, limit_count)],
        )

    def check_and_increment_usage_limits(
        self,
        *,
        user_id: str,
        resource: str,
        limits: list[tuple[str, int]],
    ) -> None:
        if not limits:
            return
        now = datetime.now(timezone.utc)
        with _usage_counter_locks.of(user_id):
            checked_rows: list[tuple[dict[str, Any], int, int, str]] = []
            for period, limit_count in limits:
                row = self._get_or_create_usage_counter_row(
                    user_id=user_id,
                    resource=resource,
                    period=period,
                    limit_count=limit_count,
                    now=now,
                )
                current_used = int(row.get("used_count", 0))
                if current_used >= limit_count:
                    raise QuotaExceededError(f"Quota exceeded for {resource} ({period})")
                checked_rows.append((row, current_used, limit_count, period))

            for row, current_used, limit_count, period in checked_rows:
                updated = (
                    self.client.table("usage_counters")
                    .update(
                        {
                            "used_count": current_used + 1,
                            "limit_count": limit_count,
                            "updated_at": _now_iso(),
                        }
                    )
                    .eq("id", row["id"])
                    .eq("used_count", current_used)
                    .execute()
                )
                if updated.data:
                    continue

                raise RuntimeError(
                    f"Failed to increment usage counter for {resource} ({period})."
                )

    def _get_or_create_usage_counter_row(
        self,
        *,
        user_id: str,
        resource: str,
        period: str,
        limit_count: int,
        now: datetime,
    ) -> dict[str, Any]:
        start, end = align_usage_period(now, period)
        start_iso = start.isoformat()
        end_iso = end.isoformat()
        for _ in range(5):
            rows = (
                self.client.table("usage_counters")
                .select("*")
                .eq("user_id", user_id)
                .eq("resource", resource)
                .eq("period", period)
                .eq("period_start", start_iso)
                .limit(1)
                .execute()
            )
            row = _row_one(rows)
            if row is not None:
                return row

            try:
                self.client.table("usage_counters").insert(
                    {
                        "user_id": user_id,
                        "resource": resource,
                        "period": period,
                        "period_start": start_iso,
                        "period_end": end_iso,
                        "used_count": 0,
                        "limit_count": limit_count,
                        "created_at": _now_iso(),
                        "updated_at": _now_iso(),
                    }
                ).execute()
            except Exception:
                pass

        raise RuntimeError(
            f"Failed to initialize usage counter for {resource} ({period})."
        )

    def get_or_create_profile_for_auth_user(self, auth_user: dict[str, Any]) -> User:
        user_id = auth_user["id"]
        email = str(auth_user.get("email") or "").strip()
        if auth_user.get("is_anonymous") is True or not email:
            raise RuntimeError("Permanent Auth user is missing a verified email.")
        entry = self.private_alpha_entry(email)
        is_admin = entry is not None and entry.admin
        existing = self.get_user(user_id=user_id)
        if existing is not None:
            return apply_profile_repair(self, existing, email, is_admin)

        now = _now_iso()
        raw_user_metadata = auth_user.get("user_metadata")
        user_metadata = raw_user_metadata if isinstance(raw_user_metadata, dict) else {}
        metadata_language = user_metadata.get("language")
        language: Language = "es-419" if metadata_language == "es-419" else "en"
        payload = {
            "id": user_id,
            "email": email,
            "username": _normalize_username(user_metadata.get("username")),
            "display_name": shorten_display_name(user_metadata.get("display_name")),
            "language": language,
            "locale": _PROFILE_LOCALE_BY_LANGUAGE[language],
            "is_admin": is_admin,
            "created_at": now,
            "updated_at": now,
        }

        greeting_name = first_name_typed(payload["display_name"])
        if greeting_name is not None:
            payload["preferred_name"] = greeting_name

        if user_metadata.get("age_confirmed_at") is not None:
            with suppress(ValueError):
                payload["age_confirmed_at"] = parse_age_confirmation(
                    user_metadata["age_confirmed_at"]
                ).isoformat()

        created = (
            self.client.table("profiles")
            .upsert(payload, on_conflict="id", ignore_duplicates=True)
            .execute()
        )
        row = _row_one(created)
        if row is not None:
            return User.model_validate(row)
        existing = self.get_user(user_id=user_id)
        if existing is None:
            raise RuntimeError("Failed to create user profile.")
        return apply_profile_repair(self, existing, email, is_admin)

    @staticmethod
    def parse_iso(value: str) -> datetime:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))

    def create_feedback(
        self,
        user_id: str,
        feedback_type: str,
        message: str,
        context: dict[str, Any] | None = None,
    ) -> None:
        """Persists feedback to the Supabase database."""
        self.client.table("feedback").insert(
            {
                "id": self.new_id(),
                "user_id": user_id,
                "type": feedback_type,
                "message": message,
                "context": context,
                "created_at": _now_iso(),
            }
        ).execute()
