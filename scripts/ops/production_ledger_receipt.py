"""Share only signed, SHA-bound migration ledger facts between operator tools."""

from __future__ import annotations

import base64
import binascii
import json
import re
from typing import Literal

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from scripts.ops.production_migration_gate import (
    GateTarget,
    LedgerMigration,
    MigrationGateError,
)

MAX_RECEIPT = 60_000
CHALLENGE_TTL = 900
CLOCK_SKEW = 30
_SCHEMA = "cuadrao.migration-ledger.v1"
_SHA = r"^[0-9a-f]{40}$"


class Challenge(BaseModel):
    model_config = ConfigDict(
        extra="forbid", frozen=True, strict=True, hide_input_in_errors=True
    )

    repository: str = Field(pattern=r"^[A-Za-z0-9-]+/[A-Za-z0-9_.-]+$", max_length=200)
    pull_request: int = Field(gt=0, le=2**53 - 1)
    mode: Literal["promotion", "landed"]
    target: GateTarget
    service_name: str = Field(pattern=r"^[a-z0-9-]+$", max_length=100)
    candidate_sha: str = Field(pattern=_SHA)
    workflow_sha: str = Field(pattern=_SHA)
    build_sha: str = Field(pattern=_SHA)
    project_ref: str = Field(pattern=r"^[a-z0-9]{20}$")
    nonce: str = Field(pattern=r"^[0-9a-f]{64}$")
    issued_at: int = Field(gt=0)

    def encode(self) -> str:
        return _encode(self.model_dump_json().encode())

    @classmethod
    def decode(cls, token: str) -> Challenge:
        if len(token) > 1_024:
            raise MigrationGateError("ledger challenge exceeds the size limit")
        try:
            return cls.model_validate(_parse_json(_decode(token)))
        except (ValueError, ValidationError):
            raise MigrationGateError("invalid ledger challenge") from None

    def require_fresh(self, now: int) -> None:
        if not self.issued_at - CLOCK_SKEW <= now <= self.issued_at + CHALLENGE_TTL:
            raise MigrationGateError("ledger challenge expired or is not yet valid")


class Receipt(BaseModel):
    model_config = ConfigDict(
        extra="forbid", frozen=True, strict=True, hide_input_in_errors=True
    )

    schema_id: Literal["cuadrao.migration-ledger.v1"]
    challenge: Challenge
    read_at: int = Field(gt=0)
    rows: list[LedgerMigration] = Field(max_length=400)


def _encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def _decode(value: str) -> bytes:
    if not re.fullmatch(r"[A-Za-z0-9_-]+", value):
        raise ValueError("invalid encoding")
    decoded = base64.b64decode(
        value + "=" * (-len(value) % 4), altchars=b"-_", validate=True
    )
    if _encode(decoded) != value:
        raise ValueError("noncanonical encoding")
    return decoded


def _parse_json(payload: bytes) -> object:
    def unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
        values = dict(pairs)
        if len(values) != len(pairs):
            raise ValueError("duplicate JSON key")
        return values

    return json.loads(payload, object_pairs_hook=unique)


def _require_unique_versions(rows: list[LedgerMigration]) -> None:
    if len({row.version for row in rows}) != len(rows):
        raise MigrationGateError("duplicate ledger migration version")


def signing_key(encoded: str) -> Ed25519PrivateKey:
    try:
        return Ed25519PrivateKey.from_private_bytes(
            base64.b64decode(encoded, validate=True)
        )
    except (ValueError, binascii.Error):
        raise MigrationGateError("ledger signing key is missing or invalid") from None


def sign_receipt(
    challenge: Challenge,
    service: str,
    rows: list[LedgerMigration],
    private_key: Ed25519PrivateKey | str,
    *,
    read_at: int,
) -> str:
    if service != challenge.service_name:
        raise MigrationGateError("ledger receipt cannot be signed by a different service")
    challenge.require_fresh(read_at)
    _require_unique_versions(rows)
    key = signing_key(private_key) if isinstance(private_key, str) else private_key
    receipt = Receipt.model_validate(
        {
            "schema_id": _SCHEMA,
            "challenge": challenge,
            "read_at": read_at,
            "rows": sorted(rows, key=lambda row: row.version),
        }
    )
    payload = receipt.model_dump_json().encode()
    token = f"{_encode(payload)}.{_encode(key.sign(payload))}"
    if len(token) > MAX_RECEIPT - 128:
        raise MigrationGateError("ledger receipt exceeds the size limit")
    return token


def verify_receipt(
    token: str, challenge: Challenge, public_key: str, *, now: int
) -> list[LedgerMigration]:
    challenge.require_fresh(now)
    if len(token) > MAX_RECEIPT:
        raise MigrationGateError("ledger receipt exceeds the size limit")
    try:
        payload, signature = map(_decode, "".join(token.split()).split("."))
        verifier = Ed25519PublicKey.from_public_bytes(
            base64.b64decode(public_key, validate=True)
        )
        verifier.verify(signature, payload)
        receipt = Receipt.model_validate(_parse_json(payload))
    except (InvalidSignature, ValueError, ValidationError):
        raise MigrationGateError("ledger receipt could not be authenticated") from None
    if receipt.challenge != challenge:
        raise MigrationGateError("ledger receipt does not match the trusted challenge")
    challenge.require_fresh(receipt.read_at)
    if receipt.read_at > now + CLOCK_SKEW:
        raise MigrationGateError("ledger receipt time is in the future")
    _require_unique_versions(receipt.rows)
    return receipt.rows
