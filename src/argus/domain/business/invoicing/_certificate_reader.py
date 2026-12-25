"""Opens one certificate file in a process of its own, and prints when it ends.
The standard input is the length of the password in two bytes, the password, the file."""

import sys
from datetime import datetime, timezone

from cryptography.hazmat.primitives.serialization import pkcs12

WRONG_PASSWORD, UNREADABLE, CANNOT_SIGN = 10, 11, 12


def main() -> int:
    size = int.from_bytes(sys.stdin.buffer.read(2), "big")
    password, file = sys.stdin.buffer.read(size), sys.stdin.buffer.read()
    try:
        _, certificate, _ = pkcs12.load_key_and_certificates(file, password)
        if certificate is None:  # The library gives one only with its private key.
            return CANNOT_SIGN
        starts, ends = certificate.not_valid_before_utc, certificate.not_valid_after_utc
    except BaseException as error:  # A zero byte in the password makes it panic.
        return WRONG_PASSWORD if "password" in str(error) else UNREADABLE
    if datetime.now(timezone.utc) < starts:
        return CANNOT_SIGN
    print(ends.isoformat())
    return 0


if __name__ == "__main__":
    sys.exit(main())
