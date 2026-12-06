"""Check or rebuild the Business search index from its projection.

Postgres triggers keep the index current, so this is a repair tool: run it
with ``--check`` to count rows that differ, and without it to write one
Business's rows again, or every Business's. A rebuild holds the index's
writers back until it commits. Running it twice leaves the same rows.

    python scripts/ops/rebuild_business_search_index.py \
        --database-url-env MY_DATABASE_URL --check --all
"""

from __future__ import annotations

import argparse
import os
import sys

import psycopg
from argus.domain.business import search_index
from loguru import logger


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="rebuild_business_search_index")
    parser.add_argument(
        "--database-url-env",
        required=True,
        help="name of the environment variable that holds the database URL",
    )
    scope = parser.add_mutually_exclusive_group(required=True)
    scope.add_argument("--space", action="append", help="a Business space id")
    scope.add_argument("--all", action="store_true", help="every Business")
    parser.add_argument(
        "--check", action="store_true", help="count differing rows and write nothing"
    )
    args = parser.parse_args(argv)
    url = os.environ.get(args.database_url_env, "").strip()
    if not url:
        logger.error("{} is not set", args.database_url_env)
        return 2
    spaces = None if args.all else args.space
    with psycopg.connect(url) as connection:
        if args.check:
            differing = search_index.drift(connection, spaces)
            logger.info("business_search_index differing_rows={}", differing)
            return 1 if differing else 0
        written = search_index.rebuild(connection, spaces)
        logger.info("business_search_index rebuilt rows={}", written)
    return 0


if __name__ == "__main__":
    sys.exit(main())
