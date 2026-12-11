"""Preview or force one pending deletion step from the Render operator job."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from datetime import datetime, timezone
from typing import Any

from psycopg import Connection


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    from argus.domain.account_deletion.service import FORCEABLE_STEPS

    parser = argparse.ArgumentParser(
        description=__doc__,
        prog="force-account-deletion-step",
        allow_abbrev=False,
    )
    parser.add_argument("--user-id", required=True)
    parser.add_argument("--step", required=True, choices=FORCEABLE_STEPS)
    parser.add_argument(
        "--reason", required=True, help="1-200 characters; no personal data."
    )
    parser.add_argument("--operator", required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check-only", action="store_true", help="preview; write nothing")
    mode.add_argument("--confirm", action="store_true", help="act on this one account")
    args = parser.parse_args(argv)
    if "@" in args.reason:
        parser.error("--reason must not contain personal data")
    from argus.domain.account_deletion.service import (
        AccountDeletionRejected,
        validate_force_request,
    )

    try:
        args.user_id, args.reason, args.operator = validate_force_request(
            args.user_id, args.step, args.reason, args.operator
        )
    except (AccountDeletionRejected, ValueError) as exc:
        parser.error(str(exc))
    return args


def _emit(record: dict) -> None:
    sys.stdout.write(json.dumps(record) + "\n")
    sys.stdout.flush()


def check(connection: Connection, args: argparse.Namespace) -> int:
    from argus.domain.account_deletion.service import (
        AccountDeletionRejected,
        force_step_plan,
    )

    try:
        with connection.transaction():
            connection.execute("SET TRANSACTION READ ONLY")
            _, plan = force_step_plan(
                connection,
                user_id=args.user_id,
                step=args.step,
                now=datetime.now(timezone.utc),
            )
    except AccountDeletionRejected as exc:
        _emit({"forced": False, "reason": str(exc)})
        return 1
    _emit(
        {**plan, "dry_run": True, "forced": False, "next": "re-run with --confirm to act"}
    )
    return 0


def apply(service: Any, args: argparse.Namespace) -> int:
    from argus.domain.account_deletion.service import (
        AccountDeletionIncomplete,
        AccountDeletionRejected,
    )

    try:
        report = service.force_complete_step(
            user_id=args.user_id,
            step=args.step,
            reason=args.reason,
            operator=args.operator,
            confirm=True,
        )
    except (AccountDeletionRejected, AccountDeletionIncomplete) as exc:
        _emit({"forced": False, "reason": str(exc)})
        return 1
    _emit(report)
    try:
        outcome = service.delete_account(user_id=args.user_id, origin="force")
    except AccountDeletionIncomplete as exc:
        _emit(
            {"forced": report["forced"], "status": "in_progress", "pending": exc.pending}
        )
        return 0
    _emit({"forced": report["forced"], "status": outcome.status})
    return 0


if __name__ == "__main__":
    sys.stderr.write("Use force-account-deletion-step in the Render operator job.\n")
    raise SystemExit(2)
