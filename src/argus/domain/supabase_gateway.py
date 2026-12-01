from __future__ import annotations

import http.cookiejar
import os
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4

import httpx
from loguru import logger
from supabase_auth import SyncGoTrueClient

from argus.api.access_tokens import AccessTokenVerifier
from argus.api.age_confirmation import parse_age_confirmation
from argus.api.schemas import (
    BacktestRun,
    Conversation,
    EvidenceArtifact,
    Language,
    Locale,
    User,
)
from argus.domain.chat_turn_lifecycle_gateway import (
    ChatTurnLifecycleGatewayMixin,
)
from argus.domain.login_browser_check import (
    LOGIN_PROVIDER_TIMEOUT_SECONDS,
    complete_password_login,
)
from argus.domain.owner_scope import OwnerScope, postgrest_scoped, scope_of, space_id
from argus.domain.postgres_history_reader import (
    PostgresHistoryReader,
    history_reader_for_database_url,
)
from argus.domain.postgres_keyset_reader import (
    ConversationKeysetCursorError,
    PostgresKeysetReader,
)
from argus.domain.postgres_search_reader import (
    PostgresSearchReader,
    SearchReadResult,
)
from argus.domain.preferred_name import first_name_typed
from argus.domain.store import utcnow
from argus.domain.supabase_auth import SupabaseAuthMixin
from argus.domain.supabase_computed_answers import SupabaseComputedAnswerReadMixin
from argus.domain.supabase_conversation_activity import (
    SupabaseConversationActivityMixin,
)
from argus.domain.supabase_conversation_messages import (
    ConversationMessagePersistenceMixin,
)
from argus.domain.supabase_decisions import DecisionAttachmentPersistenceMixin
from argus.domain.supabase_guest_retention import GuestRetentionMixin
from argus.domain.supabase_message_reads import (
    _COMPLETED_RESULT_BATCH_SIZE,
    SupabaseMessageReadMixin,
    _distinct_chunks,
    _unique_owned_rows_by_id,
)
from argus.domain.supabase_message_reads import (
    MessageAnchorError as MessageAnchorError,
)
from argus.domain.supabase_message_reads import (
    MessageCursorError as MessageCursorError,
)
from argus.domain.supabase_public_excerpts import SupabasePublicExcerptMixin
from argus.domain.supabase_query_helpers import fetch_all_rows as fetch_all_rows_batched
from argus.domain.usage_counter_reader import UsageCounterReader, align_usage_period
from argus.domain.usage_limits import (
    USAGE_COUNTER_LOCK as _USAGE_COUNTER_LOCK,
)
from argus.domain.usage_limits import (
    QuotaExceededError,
)
from argus.domain.usage_limits import (
    check_usage_limits as _check_usage_limits,
)
from argus.observability.cost_ledger import normalize_cost_ledger_entry
from supabase import Client, ClientOptions, create_client


class ConversationCursorError(ValueError):
    """Raised when a conversation cursor pivot cannot be resolved exactly."""


_PROFILE_LOCALE_BY_LANGUAGE: dict[Language, Locale] = {
    "en": "en-US",
    "es-419": "es-419",
}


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
    GuestRetentionMixin,
    ChatTurnLifecycleGatewayMixin,
    SupabaseConversationActivityMixin,
    SupabaseMessageReadMixin,
    SupabasePublicExcerptMixin,
    ConversationMessagePersistenceMixin,
    UsageCounterReader,
    DecisionAttachmentPersistenceMixin,
    SupabaseComputedAnswerReadMixin,
):
    client: Client
    auth_client_factory: AuthClientFactory | None = None
    token_verifier: AccessTokenVerifier | None = None
    history_reader: PostgresHistoryReader | None = None
    search_reader: PostgresSearchReader | None = None
    keyset_reader: PostgresKeysetReader | None = None
    mock_user_email: str | None = os.getenv("MOCK_USER_EMAIL")
    mock_user_password: str | None = os.getenv("MOCK_USER_PASSWORD")
    _cached_mock_user: User | None = None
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
        history_reader = history_reader_for_database_url(database_url)
        token_verifier = AccessTokenVerifier(_auth_url(url))
        logger.info("Sign-in tokens are checked locally for issuer {}", token_verifier.issuer)
        return cls(
            client=create_client(url, key, options=_supabase_client_options()),
            auth_client_factory=_auth_client_factory(url, auth_key),
            token_verifier=token_verifier,
            history_reader=history_reader,
            keyset_reader=PostgresKeysetReader(history_reader.pool),
            search_reader=PostgresSearchReader(history_reader.pool),
        )

    def new_id(self) -> str:
        return str(uuid4())

    def _auth(self) -> SyncGoTrueClient:
        if self.auth_client_factory is None:
            raise RuntimeError("Supabase Auth is not configured.")
        return self.auth_client_factory()

    def _fetch_all_rows(
        self,
        query_factory: Callable[[int, int], Any],
    ) -> list[dict[str, Any]]:
        return fetch_all_rows_batched(query_factory)

    def reset_dev_data(self) -> None:
        user = self.get_or_create_mock_user()
        user_id = user.id
        for table in (
            "feedback",
            "usage_counters",
            "conversation_read_states",
            "chat_turn_lifecycles",
            "collection_strategies",
            "decision_notes",
            "evidence_artifacts",
            "idea_versions",
            "ideas",
            "backtest_runs",
            "messages",
            "strategies",
            "collections",
            "conversations",
        ):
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

    def private_alpha_email_disabled(self, email: str) -> bool:
        rows = (
            self.client.table("private_alpha_allowlist")
            .select("disabled_at")
            .eq("email", email.strip().lower())
            .limit(1)
            .execute()
        )
        row = _row_one(rows)
        return bool(row and row.get("disabled_at") is not None)

    def private_alpha_role_for_email(self, email: str) -> str | None:
        rows = (
            self.client.table("private_alpha_allowlist")
            .select("email,role,disabled_at")
            .eq("email", _normalize_email(email))
            .limit(1)
            .execute()
        )
        row = _row_one(rows)
        if not row or row.get("disabled_at") is not None:
            return None
        role = str(row.get("role") or "").strip().lower()
        return role if role in {"admin", "developer", "user"} else None

    def private_alpha_email_allowed(self, email: str) -> bool:
        return self.private_alpha_role_for_email(email) is not None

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

    def get_requested_private_alpha_access(self, email: str) -> dict[str, Any] | None:
        rows = (
            self.client.table("private_alpha_allowlist")
            .select("email,role,language,disabled_at")
            .eq("email", _normalize_email(email))
            .eq("role", "requested")
            .is_("disabled_at", "null")
            .limit(1)
            .execute()
        )
        row = _row_one(rows)
        if row is None or row.get("language") not in {"en", "es-419"}:
            return None
        return row

    def get_private_alpha_access_welcome_delivery(
        self,
        email: str,
    ) -> dict[str, Any] | None:
        rows = (
            self.client.table("private_alpha_access_welcome_deliveries")
            .select(
                "recipient_email,language,content_version,subject,"
                "provider_receipt,sent_at"
            )
            .eq("recipient_email", _normalize_email(email))
            .limit(1)
            .execute()
        )
        return _row_one(rows)

    def claim_private_alpha_access_welcome(
        self,
        *,
        email: str,
        language: Language,
        content_version: str,
        subject: str,
    ) -> dict[str, Any] | None:
        result = self.client.rpc(
            "claim_private_alpha_access_welcome",
            {
                "p_email": _normalize_email(email),
                "p_language": language,
                "p_content_version": content_version,
                "p_subject": subject,
            },
        ).execute()
        return _row_one(result)

    def complete_private_alpha_access_welcome(
        self,
        *,
        email: str,
        language: Language,
        content_version: str,
        subject: str,
        provider_receipt: str,
        claim_token: str | None,
    ) -> bool:
        result = self.client.rpc(
            "complete_private_alpha_access_welcome",
            {
                "p_email": _normalize_email(email),
                "p_language": language,
                "p_content_version": content_version,
                "p_subject": subject,
                "p_provider_receipt": provider_receipt,
                "p_claim_token": claim_token,
            },
        ).execute()
        return result.data is True

    def release_expired_private_alpha_access_welcome_claims(self) -> int:
        result = self.client.rpc(
            "release_expired_private_alpha_access_welcome_claims",
            {},
        ).execute()
        return int(result.data or 0)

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

    def create_conversation(
        self,
        *,
        user_id: str,
        title: str,
        title_source: str,
        language: str | None,
        scope: OwnerScope,
    ) -> Conversation:
        now = _now_iso()
        payload: dict[str, Any] = {
            "user_id": user_id,
            "title": title,
            "title_source": title_source,
            "language": language,
            "created_at": now,
            "updated_at": now,
            "pinned": False,
            "archived": False,
        }
        if (owner_space_id := space_id(scope)) is not None:
            payload["owner_space_id"] = owner_space_id
        created = self.client.table("conversations").insert(payload).execute()
        return Conversation.model_validate(_row_one(created))

    def list_conversations(
        self,
        *,
        user_id: str,
        scope: OwnerScope,
        limit: int | None,
        archived: bool | None = None,
        deleted: bool = False,
        cursor_updated_at: datetime | None = None,
        cursor_id: str | None = None,
    ) -> list[Conversation]:
        if (cursor_updated_at is None) != (cursor_id is None):
            raise ConversationCursorError("invalid conversation cursor pivot")

        if cursor_id is not None:
            try:
                normalized_cursor_id = str(UUID(cursor_id))
            except (AttributeError, TypeError, ValueError):
                raise ConversationCursorError(
                    "invalid conversation cursor pivot"
                ) from None
            if normalized_cursor_id != cursor_id:
                raise ConversationCursorError("invalid conversation cursor pivot")

        if limit is not None and self.keyset_reader is not None:
            try:
                keyset_rows = self.keyset_reader.list_conversation_rows(
                    user_id=user_id,
                    scope=scope,
                    limit=limit,
                    archived=archived,
                    deleted=deleted,
                    cursor_updated_at=cursor_updated_at,
                    cursor_id=cursor_id,
                )
            except ConversationKeysetCursorError as exc:
                raise ConversationCursorError(
                    "invalid conversation cursor pivot"
                ) from exc
            return [Conversation.model_validate(row) for row in keyset_rows]

        cursor_pinned: bool | None = None
        canonical_cursor_id: str | None = None
        if cursor_updated_at is not None and cursor_id is not None:
            pivot_rows = (
                self.client.table("conversations")
                .select("id,pinned")
                .eq("user_id", user_id)
                .eq("id", cursor_id)
                .limit(2)
                .execute()
                .data
                or []
            )
            if len(pivot_rows) != 1:
                raise ConversationCursorError("invalid conversation cursor pivot")
            pivot = pivot_rows[0]
            canonical_cursor_id = str(pivot.get("id") or "")
            pinned = pivot.get("pinned")
            if canonical_cursor_id != cursor_id or not isinstance(pinned, bool):
                raise ConversationCursorError("invalid conversation cursor pivot")
            cursor_pinned = pinned

        query = postgrest_scoped(
            self.client.table("conversations").select("*").eq("user_id", user_id),
            scope,
            "owner_space_id",
        )
        if deleted:
            query = query.not_.is_("deleted_at", "null")
        else:
            query = query.is_("deleted_at", "null")

        if archived is not None:
            query = query.eq("archived", archived)

        if (
            cursor_updated_at is not None
            and canonical_cursor_id is not None
            and cursor_pinned is not None
        ):
            timestamp = cursor_updated_at.isoformat()
            within_tier = (
                f"or(updated_at.lt.{timestamp},"
                f"and(updated_at.eq.{timestamp},id.lt.{canonical_cursor_id}))"
            )
            if cursor_pinned:
                keyset_filter = f"pinned.eq.false,and(pinned.eq.true,{within_tier})"
            else:
                keyset_filter = f"and(pinned.eq.false,{within_tier})"
            query = query.or_(keyset_filter)

        ordered = (
            query.order("pinned", desc=True)
            .order("updated_at", desc=True)
            .order("id", desc=True)
        )
        if limit is None:
            rows_data = self._fetch_all_rows(lambda start, end: ordered.range(start, end))
        else:
            rows_data = ordered.limit(limit + 1).execute().data or []
        return [Conversation.model_validate(row) for row in rows_data]

    def get_conversation(
        self, *, user_id: str, conversation_id: str
    ) -> Conversation | None:
        rows = (
            self.client.table("conversations")
            .select("*")
            .eq("user_id", user_id)
            .eq("id", conversation_id)
            .limit(1)
            .execute()
        )
        row = _row_one(rows)
        return Conversation.model_validate(row) if row else None

    def patch_conversation(
        self, *, user_id: str, conversation_id: str, patch: dict[str, Any]
    ) -> Conversation | None:
        patch["updated_at"] = _now_iso()
        self.client.table("conversations").update(patch).eq("id", conversation_id).eq(
            "user_id", user_id
        ).execute()
        return self.get_conversation(user_id=user_id, conversation_id=conversation_id)

    def soft_delete_conversation(self, *, user_id: str, conversation_id: str) -> bool:
        now = _now_iso()
        result = (
            self.client.table("conversations")
            .update({"deleted_at": now, "updated_at": now})
            .eq("id", conversation_id)
            .eq("user_id", user_id)
            .execute()
        )
        return bool(result.data)

    def soft_delete_all_conversations(self, *, user_id: str, scope: OwnerScope) -> int:
        now = _now_iso()
        query = (
            self.client.table("conversations")
            .update({"deleted_at": now, "updated_at": now})
            .eq("user_id", user_id)
            .is_("deleted_at", "null")
        )
        result = postgrest_scoped(query, scope, "owner_space_id").execute()
        return len(result.data or [])

    def conversation_scope(
        self, *, user_id: str, conversation_id: str
    ) -> OwnerScope | None:
        """The stored conversation's scope, or None when the person has no such row."""
        rows = (
            self.client.table("conversations")
            .select("owner_space_id")
            .eq("user_id", user_id)
            .eq("id", conversation_id)
            .limit(1)
            .execute()
        )
        row = _row_one(rows)
        return scope_of(row.get("owner_space_id")) if row else None

    def get_evidence_artifact(
        self, *, user_id: str, artifact_id: str
    ) -> EvidenceArtifact | None:
        rows = (
            self.client.table("evidence_artifacts")
            .select("*")
            .eq("user_id", user_id)
            .eq("id", artifact_id)
            .limit(1)
            .execute()
        )
        row = _row_one(rows)
        return EvidenceArtifact.model_validate(row) if row else None

    def get_backtest_jobs_by_ids(
        self,
        *,
        user_id: str,
        conversation_id: str,
        job_ids: list[str],
    ) -> dict[str, dict[str, Any]]:
        if not job_ids:
            return {}
        jobs_by_id: dict[str, dict[str, Any]] = {}
        for requested in _distinct_chunks(
            job_ids,
            size=_COMPLETED_RESULT_BATCH_SIZE,
        ):
            rows = (
                self.client.table("backtest_jobs")
                .select("*")
                .eq("user_id", user_id)
                .eq("conversation_id", conversation_id)
                .in_("id", requested)
                .limit(len(requested) + 1)
                .execute()
                .data
                or []
            )
            if len(rows) > len(requested):
                continue
            jobs_by_id.update(
                _unique_owned_rows_by_id(
                    rows,
                    requested_ids=set(requested),
                    user_id=user_id,
                    conversation_id=conversation_id,
                )
            )
        return jobs_by_id

    def create_route_receipt(
        self,
        *,
        user_id: str | None,
        receipt: dict[str, Any],
        conversation_id: str | None = None,
        message_id: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload = {
            "user_id": user_id,
            "conversation_id": conversation_id,
            "message_id": message_id,
            "task": receipt["task"],
            "tier": receipt["tier"],
            "model": receipt.get("model"),
            "fallback_model": receipt.get("fallback_model"),
            "mode": receipt["mode"],
            "schema_name": receipt.get("schema_name"),
            "latency_ms": receipt.get("latency_ms", 0),
            "outcome": receipt["outcome"],
            "failure_mode": receipt.get("failure_mode"),
            "fallback_used": bool(receipt.get("fallback_used")),
            "token_usage": receipt.get("token_usage"),
            "context_packet_ids": receipt.get("context_packet_ids") or [],
            "metadata": metadata or {},
            "created_at": receipt.get("created_at") or _now_iso(),
        }
        created = self.client.table("route_receipts").insert(payload).execute()
        return dict(_row_one(created) or {})

    def create_cost_ledger_entry(self, *, entry: dict[str, Any]) -> dict[str, Any]:
        payload = normalize_cost_ledger_entry(entry)
        payload["occurred_at"] = payload["occurred_at"] or _now_iso()
        created = self.client.table("cost_ledger_entries").insert(payload).execute()
        return dict(_row_one(created) or {})

    def health_check(self) -> dict[str, Any]:
        started = time.perf_counter()
        self.client.table("profiles").select("id").limit(1).execute()
        return {
            "status": "ready",
            "duration_ms": int((time.perf_counter() - started) * 1000),
        }

    def get_backtest_runs_by_ids(
        self,
        *,
        user_id: str,
        conversation_id: str,
        run_ids: list[str],
    ) -> dict[str, BacktestRun]:
        if not run_ids:
            return {}
        runs_by_id: dict[str, BacktestRun] = {}
        for requested in _distinct_chunks(
            run_ids,
            size=_COMPLETED_RESULT_BATCH_SIZE,
        ):
            rows = (
                self.client.table("backtest_runs")
                .select("*")
                .eq("user_id", user_id)
                .eq("conversation_id", conversation_id)
                .in_("id", requested)
                .limit(len(requested) + 1)
                .execute()
                .data
                or []
            )
            if len(rows) > len(requested):
                continue
            owned_rows = _unique_owned_rows_by_id(
                rows,
                requested_ids=set(requested),
                user_id=user_id,
                conversation_id=conversation_id,
            )
            runs_by_id.update(
                {
                    run_id: BacktestRun.model_validate(row)
                    for run_id, row in owned_rows.items()
                }
            )
        return runs_by_id

    def touch_conversation_title(
        self,
        *,
        user_id: str,
        conversation_id: str,
        title: str,
        title_source: str,
        last_message_preview: str,
    ) -> None:
        self.client.table("conversations").update(
            {
                "title": title,
                "title_source": title_source,
                "last_message_preview": last_message_preview,
                "updated_at": _now_iso(),
            }
        ).eq("id", conversation_id).eq("user_id", user_id).execute()

    def list_history_rows(
        self,
        *,
        user_id: str,
        scope: OwnerScope,
        limit: int,
        archived: bool = False,
        deleted: bool = False,
        cursor_activity_at: datetime | None = None,
        cursor_id: str | None = None,
        cursor_pinned: bool | None = None,
        cursor_type_rank: int | None = None,
    ) -> dict[str, list[dict[str, Any]]]:
        if self.history_reader is None:
            raise RuntimeError("Persistent History requires its Postgres reader.")
        return self.history_reader.list_rows(
            user_id=user_id,
            scope=scope,
            limit=limit,
            archived=archived,
            deleted=deleted,
            cursor_activity_at=cursor_activity_at,
            cursor_id=cursor_id,
            cursor_pinned=cursor_pinned,
            cursor_type_rank=cursor_type_rank,
        )

    def read_conversation_preview_messages(
        self, *, user_id: str, conversation_ids: list[str]
    ) -> list[dict[str, Any]]:
        if self.keyset_reader is None:
            raise RuntimeError("Persistent previews require the Postgres reader.")
        return self.keyset_reader.read_conversation_preview_messages(
            user_id=user_id, conversation_ids=conversation_ids
        )

    def search_rows(
        self,
        *,
        user_id: str,
        scope: OwnerScope,
        query: str,
        source_limit: int,
        cursor_updated_at: datetime | None = None,
        cursor_id: str | None = None,
        decision_state: str | None = None,
        include_ledger_groups: bool = False,
        conversation_ids: list[str] | None = None,
    ) -> SearchReadResult:
        if self.search_reader is None:
            raise RuntimeError("Persistent Search requires its Postgres reader.")
        kwargs: dict[str, Any] = {
            "user_id": user_id,
            "scope": scope,
            "query": query,
            "source_limit": source_limit,
            "cursor_updated_at": cursor_updated_at,
            "cursor_id": cursor_id,
            "decision_state": decision_state,
            "include_ledger_groups": include_ledger_groups,
        }
        if conversation_ids is not None:
            kwargs["conversation_ids"] = conversation_ids
        return self.search_reader.search_rows(
            **kwargs,
        )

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
        with _USAGE_COUNTER_LOCK:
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
        allowlist_role = self.private_alpha_role_for_email(email)
        is_admin = allowlist_role in {"admin", "developer"}
        existing = self.get_user(user_id=user_id)
        if existing is not None:
            if existing.email is None:
                return self.update_user(
                    user_id=user_id,
                    updates={"id": user_id, "email": email, "is_admin": is_admin},
                )
            if is_admin and not existing.is_admin:
                return self.update_user(user_id, {"id": user_id, "is_admin": True})
            return existing

        now = _now_iso()
        raw_user_metadata = auth_user.get("user_metadata")
        user_metadata = raw_user_metadata if isinstance(raw_user_metadata, dict) else {}
        metadata_language = user_metadata.get("language")
        language: Language = "es-419" if metadata_language == "es-419" else "en"
        payload = {
            "id": user_id,
            "email": email,
            "username": _normalize_username(user_metadata.get("username")),
            "display_name": user_metadata.get("display_name"),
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
        if is_admin and not existing.is_admin:
            return self.update_user(user_id, {"id": user_id, "is_admin": True})
        return existing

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
