"""Opens one certificate file in a process of its own, and prints when it ends.
The standard input is the length of the password in two bytes, the password, the file."""

import sys
from datetime import datetime, timezone

from cryptography.hazmat.primitives.serialization import pkcs12

WRONG_PASSWORD, UNREADABLE, CANNOT_SIGN, EXPIRED = 10, 11, 12, 13


def main() -> int:
    size = int.from_bytes(sys.stdin.buffer.read(2), "big")
    password, file = sys.stdin.buffer.read(size), sys.stdin.buffer.read()
    try:
        key, certificate, _ = pkcs12.load_key_and_certificates(file, password)
        if key is None or certificate is None:
            return CANNOT_SIGN
        starts, ends = certificate.not_valid_before_utc, certificate.not_valid_after_utc
    except BaseException as error:  # A zero byte in the password makes it panic.
        return WRONG_PASSWORD if "password" in str(error) else UNREADABLE
    now = datetime.now(timezone.utc)
    if now < starts:
        return CANNOT_SIGN
    if ends < now:
        return EXPIRED
    print(ends.isoformat())
    return 0


if __name__ == "__main__":
    sys.exit(main())
