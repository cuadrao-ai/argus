from __future__ import annotations

import json
import stat
from pathlib import Path

import jwt
from faker import Faker

from scripts.qa.local_signing_key import write_once


def test_the_local_stack_gets_one_private_es256_key(tmp_path: Path, faker: Faker) -> None:
    path = tmp_path / "signing_keys.json"

    assert write_once(path) is True
    (key,) = json.loads(path.read_text())
    signer = jwt.PyJWK(key, "ES256")
    claims = {"sub": faker.uuid4()}
    token = jwt.encode(claims, signer.key, algorithm="ES256", headers={"kid": key["kid"]})

    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert (key["kty"], key["crv"], key["alg"]) == ("EC", "P-256", "ES256")
    assert jwt.decode(token, signer.key.public_key(), algorithms=["ES256"]) == claims


def test_an_existing_key_set_is_kept(tmp_path: Path) -> None:
    path = tmp_path / "signing_keys.json"
    write_once(path)
    first = path.read_text()

    assert write_once(path) is False
    assert path.read_text() == first
