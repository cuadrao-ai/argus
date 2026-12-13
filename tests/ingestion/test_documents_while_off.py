"""Queued document preparation waits while extraction is off."""

import asyncio
import os

import pytest
from argus.domain.ingestion.documents.jobs import sweep_forever


@pytest.mark.asyncio
async def test_the_preparation_sweep_waits_while_extraction_is_off(monkeypatch):
    """A queued draft is neither dispatched nor failed while extraction is off."""

    sweeps: list[str] = []

    class Jobs:
        def sweep(self) -> None:
            sweeps.append(os.environ["ARGUS_DOCUMENT_EXTRACTION_ENABLED"])

    for flag in ("false", "true"):
        monkeypatch.setenv("ARGUS_DOCUMENT_EXTRACTION_ENABLED", flag)
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(sweep_forever(Jobs(), 0.01), 0.1)
    assert set(sweeps) == {"true"}
