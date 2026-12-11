"""Check or rebuild Business search rows from their saved projection."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from uuid import UUID

from psycopg import Connection


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=__doc__,
        prog="rebuild-business-search-index",
        allow_abbrev=False,
    )
    scope = parser.add_mutually_exclusive_group(required=True)
    scope.add_argument("--space", type=UUID, action="append", help="one Business ID")
    scope.add_argument("--all", action="store_true", help="all Businesses")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check-only", action="store_true", help="default; write nothing")
    mode.add_argument("--apply", action="store_true", help="rebuild these rows")
    return parser.parse_args(argv)


def run(connection: Connection, args: argparse.Namespace) -> int:
    from argus.domain.business import search_index

    with connection.transaction():
        if not args.apply:
            connection.execute("SET TRANSACTION READ ONLY")
            differing = search_index.drift(connection, args.space)
        else:
            written = search_index.rebuild(connection, args.space)
    if not args.apply:
        sys.stdout.write(
            f"check-only: business_search_index differing_rows={differing}\n"
        )
        return 1 if differing else 0
    sys.stdout.write(f"business_search_index rebuilt_rows={written}\n")
    return 0


if __name__ == "__main__":
    sys.stderr.write("Use rebuild-business-search-index in the Render operator job.\n")
    raise SystemExit(2)
