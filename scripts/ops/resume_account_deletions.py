"""Plan or resume pending account deletions from the Render operator job."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from datetime import datetime, timezone
from typing import Any

from psycopg import Connection


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=__doc__,
        prog="resume-account-deletions",
        allow_abbrev=False,
    )
    parser.add_argument("--limit", type=int, default=25, choices=range(1, 101))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check-only", action="store_true", help="default; write nothing")
    mode.add_argument("--apply", action="store_true", help="resume the eligible work")
    return parser.parse_args(argv)


def check(connection: Connection, *, limit: int) -> int:
    from argus.domain.account_deletion.service import resume_candidates
    from argus.domain.business.close_mail import purge_reminder_candidates
    from argus.domain.business.purge import purge_candidates

    with connection.transaction():
        connection.execute("SET TRANSACTION READ ONLY")
        now = datetime.now(timezone.utc)
        plan = {
            "check_only": True,
            "would_resume_accounts": len(
                resume_candidates(connection, now=now, limit=limit)
            ),
            "would_attempt_business_purges": len(
                purge_candidates(connection, limit=limit)
            ),
            "businesses_in_reminder_window": len(purge_reminder_candidates(connection)),
        }
    sys.stdout.write(json.dumps(plan, sort_keys=True) + "\n")
    return 0


def apply(service: Any, *, limit: int) -> int:
    result = service.resume_pending(limit=limit)
    sys.stdout.write(json.dumps(result, sort_keys=True) + "\n")
    return 1 if result["failed"] else 0


if __name__ == "__main__":
    sys.stderr.write("Use resume-account-deletions in the Render operator job.\n")
    raise SystemExit(2)
