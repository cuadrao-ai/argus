"""Put every person's photo at the address its row names, in one pass (#2655).

Render runs this before each API deploy (``preDeployCommand`` in
``render.yaml``) with the service's own environment. A pass that fails, or
that leaves a photo it could not place, exits non-zero: Render cancels the
deploy and the last version keeps serving. A pass copies and keeps the old
objects; a pass with nothing left to copy removes them. The output is counts
and error kinds, never a person.
"""

from __future__ import annotations

import argparse
import sys
from typing import TYPE_CHECKING, Sequence

from loguru import logger
from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings

if __package__:
    from scripts.ops.destructive_database_target import (
        DestructiveDatabaseTargetError,
        announce_destructive_database_target,
        pin_destructive_database_target,
        resolve_destructive_database_target,
    )
else:
    from destructive_database_target import (  # type: ignore[no-redef]
        DestructiveDatabaseTargetError,
        announce_destructive_database_target,
        pin_destructive_database_target,
        resolve_destructive_database_target,
    )

if TYPE_CHECKING:
    from argus.domain.profile_images import ProfileImages


class _Database(BaseSettings):
    url: SecretStr = Field(validation_alias="DATABASE_URL")


def profile_images() -> ProfileImages:
    """The rows and the bucket the API service itself reads."""

    from argus.api.business_database import business_pool
    from argus.domain.profile_images import ProfileImages
    from argus.domain.profile_images.objects import SupabaseProfileImageObjects
    from argus.domain.profile_images.store import PostgresProfileImageStore
    from argus.domain.supabase_gateway import SupabaseGateway

    return ProfileImages(
        PostgresProfileImageStore(business_pool(_Database().url.get_secret_value())),
        SupabaseProfileImageObjects(SupabaseGateway.from_env().client.storage),
    )


def main(argv: Sequence[str] | None = None) -> int:
    from argus.log_sink import configure_logging

    configure_logging(sys.stderr)
    parser = argparse.ArgumentParser(
        description="Move person photos to the address their row names.",
    )
    parser.parse_args(argv)
    try:
        target = resolve_destructive_database_target()
    except DestructiveDatabaseTargetError as exc:
        parser.error(str(exc))
    pin_destructive_database_target(target)
    announce_destructive_database_target(target, stream=sys.stderr)

    try:
        done = profile_images().backfill_photo_addresses()
    except Exception as error:
        # The error's own text can carry a photo's address, which names a person.
        logger.error(
            "profile_photo_addresses_backfill_failed error={} cause={}",
            type(error).__name__,
            type(error.__cause__).__name__,
        )
        return 1
    if done.unresolved:
        logger.error("profile_photo_addresses_unresolved count={}", done.unresolved)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
