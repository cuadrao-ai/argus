"""Load the versioned Dominican directory into the reference table.

Source: ONE, División Territorial 2021, published December 30, 2021.
The appendix “Códigos por provincia” is dated July 2019; the volume's territorial
reference date is June 30, 2021. The appendix lists 32 first-level divisions and
158 municipalities.
https://www.one.gob.do/media/zsrmjfzp/divisi%C3%B3n-territorial-2021.pdf#page=507
https://www.iso.org/obp/ui/#iso:code:3166:DO

The two-digit province suffix matches the ONE province value in this snapshot.
Keep only DM=00 rows; M=00 denotes a province, otherwise concatenate P+M.
The operator loads after schema migration with a database owner connection.
"""

from __future__ import annotations

import os

import psycopg
from argus.domain.business.locations import LocationDirectory, bundled_locations
from loguru import logger
from psycopg import Connection


def load(db: Connection, directory: LocationDirectory) -> tuple[int, int]:
    provinces = directory.provinces
    codes = {p.code for p in provinces}
    municipalities = [(p.code, m) for p in provinces for m in p.municipalities]
    if (
        not directory.version
        or len(provinces) != 32
        or codes != {f"DO-{n:02d}" for n in range(1, 33)}
        or not all(p.municipalities for p in provinces)
        or len({m.code for _, m in municipalities}) != len(municipalities)
        or not all(m.code.startswith(p[3:]) for p, m in municipalities)
    ):
        raise ValueError("Invalid Dominican reference directory")
    rows = [
        *((p.code, None, p.name, directory.version) for p in provinces),
        *((m.code, p, m.name, directory.version) for p, m in municipalities),
    ]
    with db.transaction(), db.cursor() as cursor:
        # Serialize imports. Readers see all of the previous version or all of the next.
        cursor.execute(
            "lock table public.dominican_locations in share row exclusive mode"
        )
        cursor.execute("delete from public.dominican_locations")
        cursor.executemany(
            "insert into public.dominican_locations (code,parent_code,name,source_version)"
            " values (%s,%s,%s,%s)",
            rows,
        )
    return len(provinces), len(municipalities)


def main() -> None:
    with psycopg.connect(os.environ["DATABASE_URL"]) as db:
        provinces, municipalities = load(db, bundled_locations())
    logger.info("Loaded {} provinces and {} municipalities", provinces, municipalities)


if __name__ == "__main__":
    main()
