from __future__ import annotations

from datetime import datetime
from typing import Any

from argus.api.schemas import Language


class SupabaseAuthMixin:
    def get_auth_user_from_token(self, token: str) -> dict[str, Any]:
        response = self.client.auth.get_user(token)
        if not response or not response.user:
            raise RuntimeError("Invalid or missing user in token response.")
        return response.user.model_dump(mode="json")

    def refresh_browser_session(self, refresh_token: str) -> dict[str, Any]:
        response = self._auth().refresh_session(refresh_token)
        if not response or not response.session:
            raise RuntimeError("Session renewal returned no session.")
        return response.model_dump(mode="json")

    def delete_auth_user(self, user_id: str) -> None:
        self.client.auth.admin.delete_user(user_id)

    def signup(
        self,
        email: str,
        password: str,
        captcha_token: str,
        display_name: str | None = None,
        username: str | None = None,
        language: Language = "en",
        age_confirmed_at: datetime | None = None,
    ) -> dict[str, Any]:
        try:
            metadata: dict[str, Any] = {
                "display_name": display_name,
                "username": username,
                "language": language,
            }
            if age_confirmed_at is not None:
                metadata["age_confirmed_at"] = age_confirmed_at.isoformat()
            response = self._auth().sign_up(
                {
                    "email": email,
                    "password": password,
                    "options": {
                        "data": metadata,
                        "captcha_token": captcha_token,
                    },
                }
            )
            if not response.user:
                raise RuntimeError("Signup failed: No user returned.")
            return response.model_dump(mode="json")
        except Exception as e:
            raise RuntimeError(f"Signup failed: {e}") from e

    def record_age_confirmation(self, user_id: str, confirmed_at: datetime) -> None:
        (
            self.client.table("profiles")
            .update({"age_confirmed_at": confirmed_at.isoformat()})
            .eq("id", user_id)
            .is_("age_confirmed_at", "null")
            .execute()
        )
