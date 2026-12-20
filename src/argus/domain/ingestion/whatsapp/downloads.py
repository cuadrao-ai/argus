"""The sealed media fields needed between webhook acceptance and capture."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta

from argus.domain.ingestion.secrets import SecretBox
from argus.domain.ingestion.whatsapp.payload import MediaMessage

MAX_DOWNLOAD_ATTEMPTS = 100
DOWNLOAD_DUE = (
    "download_envelope is not null and download_due_at<=%s"
    " and (claim_until is null or claim_until<=%s)"
)


@dataclass(frozen=True)
class OwedDownload:
    key: bytes
    sender: bytes
    owner: str
    lease: datetime
    attempts: int
    exhausted: bool
    sealed: bytes = field(repr=False)
    acknowledgement_only: bool = False
    arrival_sequence: int = 0


class DownloadCodec:
    def __init__(self, box: SecretBox) -> None:
        self.box = box

    def seal(
        self, key: bytes, message: MediaMessage, link_id: str, *, include_media: bool = True
    ) -> bytes:
        if not include_media:
            message = MediaMessage(message.id, message.sender, message.sent_at, "", "", "")
        payload = {
            **asdict(message),
            "sent_at": message.sent_at.isoformat(),
            "link_id": link_id,
        }
        return self.box.seal(
            json.dumps(payload), source="whatsapp-download", connection_id=key.hex()
        )

    def open(self, work: OwedDownload) -> tuple[MediaMessage, str]:
        plain = self.box.open(
            work.sealed, source="whatsapp-download", connection_id=work.key.hex()
        )
        payload = json.loads(plain)
        link_id = payload.pop("link_id")
        payload["sent_at"] = datetime.fromisoformat(payload["sent_at"])
        return MediaMessage(**payload), link_id


def retry_after(now: datetime, attempts: int) -> datetime:
    return now + timedelta(seconds=min(30 * 2 ** min(attempts - 1, 5), 15 * 60))
