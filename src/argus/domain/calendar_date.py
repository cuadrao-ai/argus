from __future__ import annotations

from datetime import date


def calendar_date(value: object) -> date:
    """``YYYY-MM-DD`` only: ``date.fromisoformat`` also reads ``20261231`` and
    ``2026-W53-4``."""
    if not isinstance(value, str):
        raise ValueError("Use YYYY-MM-DD")
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError("Use YYYY-MM-DD")
    return parsed
