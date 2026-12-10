"""Delete sender rules when their saved connection is removed."""

from typing import Protocol


class SenderRepository(Protocol):
    def delete(self, *, connection_id: str) -> None: ...
