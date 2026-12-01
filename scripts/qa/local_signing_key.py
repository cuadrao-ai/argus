"""Give the local Supabase stack an ES256 signing key, once.

The API checks sign-in tokens against the stack's published key and refuses
HS256, so the stack must sign with an asymmetric key. ``supabase/config.toml``
reads the key from ``supabase/signing_keys.json``, which stays out of git.
"""

from __future__ import annotations

import json
import os
import sys
import uuid
from pathlib import Path

import jwt
from cryptography.hazmat.primitives.asymmetric import ec
from loguru import logger

KEYS_PATH = Path(__file__).resolve().parents[2] / "supabase" / "signing_keys.json"


def signing_key() -> dict[str, object]:
    private = ec.generate_private_key(ec.SECP256R1())
    jwk = jwt.get_algorithm_by_name("ES256").to_jwk(private, as_dict=True)
    return {
        **jwk,
        "kid": str(uuid.uuid4()),
        "alg": "ES256",
        "use": "sig",
        "key_ops": ["sign", "verify"],
        "ext": True,
    }


def write_once(path: Path) -> bool:
    """Write a new key set unless one is already there. True when written."""
    if path.exists() and path.stat().st_size:
        return False
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w") as keys:
        json.dump([signing_key()], keys)
    return True


def main(argv: list[str]) -> int:
    path = Path(argv[1]) if len(argv) > 1 else KEYS_PATH
    if write_once(path):
        logger.info("Wrote a local ES256 signing key to {}", path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
