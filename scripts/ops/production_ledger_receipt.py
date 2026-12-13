"""Share only signed, SHA-bound migration ledger facts between operator tools."""

from __future__ import annotations

import base64
import binascii
import json
import re
import zlib
from typing import Annotated, Literal

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from scripts.ops.production_migration_gate import (
    SERVICE_ID_PATTERN,
    GateTarget,
    LedgerMigration,
    MigrationGateError,
)

MAX_RECEIPT = 60_000
CHALLENGE_TTL = 900
CLOCK_SKEW = 30
_PACKED_PREFIX = b"\x02"
_MAX_DECODED_BYTES = 1_048_576
_SHA = r"^[0-9a-f]{40}$"


class Challenge(BaseModel):
    model_config = ConfigDict(
        extra="forbid", frozen=True, strict=True, hide_input_in_errors=True
    )

    repository: str = Field(pattern=r"^[A-Za-z0-9-]+/[A-Za-z0-9_.-]+$", max_length=200)
    pull_request: int = Field(gt=0, le=2**53 - 1)
    mode: Literal["promotion", "landed"]
    target: GateTarget
    service_id: str = Field(pattern=SERVICE_ID_PATTERN, max_length=100)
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


class _ReceiptHeader(BaseModel):
    model_config = ConfigDict(
        extra="forbid", frozen=True, strict=True, hide_input_in_errors=True
    )

    challenge: Challenge
    read_at: int = Field(gt=0)


class _LegacyReceipt(_ReceiptHeader):
    schema_id: Literal["cuadrao.migration-ledger.v1"]
    rows: list[LedgerMigration] = Field(max_length=400)


# Accept JSON arrays as tuples without relaxing validation of their values.
_EncodedDigest = Annotated[str, Field(min_length=43, max_length=43)]
_PackedRow = Annotated[
    tuple[str, str, int | None, _EncodedDigest | None, _EncodedDigest | None],
    Field(strict=False),
]


class _PackedReceipt(_ReceiptHeader):
    rows: list[_PackedRow]


def _pack_row(row: LedgerMigration) -> _PackedRow:
    return (
        row.version,
        row.name,
        row.statement_count,
        _pack_digest(row.statements_sha256),
        _pack_digest(row.singleton_sha256),
    )


def _pack_digest(digest: str | None) -> str | None:
    return _encode(bytes.fromhex(digest)) if digest is not None else None


def _unpack_row(row: _PackedRow) -> LedgerMigration:
    version, name, count, statements, singleton = row
    return LedgerMigration(
        version=version,
        name=name,
        statement_count=count,
        statements_sha256=_decode(statements).hex() if statements is not None else None,
        singleton_sha256=_decode(singleton).hex() if singleton is not None else None,
    )


def _inflate(payload: bytes) -> bytes:
    stream = zlib.decompressobj()
    decoded = stream.decompress(payload, max_length=_MAX_DECODED_BYTES + 1)
    if len(decoded) > _MAX_DECODED_BYTES or not stream.eof or stream.unused_data:
        raise ValueError("invalid compressed ledger receipt")
    return decoded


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
    service_id: str,
    rows: list[LedgerMigration],
    private_key: Ed25519PrivateKey | str,
    *,
    read_at: int,
) -> str:
    if service_id != challenge.service_id:
        raise MigrationGateError("ledger receipt cannot be signed by a different service")
    challenge.require_fresh(read_at)
    _require_unique_versions(rows)
    key = signing_key(private_key) if isinstance(private_key, str) else private_key
    receipt = _PackedReceipt(
        challenge=challenge,
        read_at=read_at,
        rows=[_pack_row(row) for row in sorted(rows, key=lambda row: row.version)],
    )
    decoded = receipt.model_dump_json().encode()
    payload = _PACKED_PREFIX + zlib.compress(decoded, level=9)
    token = f"{_encode(payload)}.{_encode(key.sign(payload))}"
    if len(token) > MAX_RECEIPT - 128 or len(decoded) > _MAX_DECODED_BYTES:
        raise MigrationGateError(
            f"ledger receipt exceeds the size limit (rows={len(rows)}, receipt_length={len(token)})"
        )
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
        if payload.startswith(_PACKED_PREFIX):
            receipt = _PackedReceipt.model_validate(
                _parse_json(_inflate(payload[len(_PACKED_PREFIX) :]))
            )
            rows = [_unpack_row(row) for row in receipt.rows]
        else:
            receipt = _LegacyReceipt.model_validate(_parse_json(payload))
            rows = receipt.rows
    except (InvalidSignature, ValueError, ValidationError, zlib.error):
        raise MigrationGateError("ledger receipt could not be authenticated") from None
    if receipt.challenge != challenge:
        raise MigrationGateError("ledger receipt does not match the trusted challenge")
    challenge.require_fresh(receipt.read_at)
    if receipt.read_at > now + CLOCK_SKEW:
        raise MigrationGateError("ledger receipt time is in the future")
    _require_unique_versions(rows)
    return rows
