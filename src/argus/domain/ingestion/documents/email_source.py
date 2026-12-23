"""Offline RFC822 parsing. No SMTP, provider authenticity or sender authorization.

A caller already authenticated the owner and chose the scope. Headers never
choose the owner. The message body and its attachments become one document.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from email import policy
from email.feedparser import BufferedSubFile, BytesFeedParser
from email.message import EmailMessage

from argus.domain.ingestion.documents.models import DocumentExtractionError
from argus.domain.ingestion.documents.tabular import FLAT_MEDIA_TYPES, MAX_TEXT_BYTES
from argus.domain.ingestion.gmail.html_text import html_to_text

MAX_EMAIL_BYTES = 10 * 1024 * 1024
MAX_PARTS = 64
MAX_DEPTH = 8
MAX_ATTACHMENTS = 16
# What the parser itself may build before the readers count their parts.
MAX_PARSED_PARTS = 1024
MAX_PARSED_DEPTH = 32
MAX_PARSED_LINES = 1_000_000
MAX_HEADER_BYTES = 4 * 1024 * 1024
_MIN_HEADER_BYTES = 64
# These headers are read as values, which costs the square of their separators.
_VALUE_HEADERS = frozenset(
    {"content-type", "content-disposition", "content-transfer-encoding", "content-id"}
)
MAX_PARSED_HEADER_BYTES = 4096
MAX_VALUE_HEADERS_BYTES = 512 * 1024
MAX_SEPARATOR_WORK = 32_000_000
_SEPARATORS = re.compile(r"[^\w%=*'+-]", re.ASCII)
_CHUNK_BYTES = 64 * 1024
FORWARDED = "message/rfc822"
# What the standard library raises on a message that it cannot read.
UNREADABLE = (ValueError, TypeError, LookupError, RecursionError)
READABLE_ATTACHMENT_TYPES = frozenset(
    {"image/png", "image/jpeg", "application/pdf", *FLAT_MEDIA_TYPES}
)


@dataclass(frozen=True)
class EmailPart:
    part_id: str
    filename: str
    media_type: str
    content: bytes


@dataclass(frozen=True)
class SkippedPart:
    """A part the reader does not open: an inline logo, a signature, a calendar."""

    part_id: str
    filename: str
    media_type: str
    reason: str


@dataclass(frozen=True)
class EmailSource:
    text: str
    attachments: tuple[EmailPart, ...]
    skipped: tuple[SkippedPart, ...] = ()

    @property
    def readable(self) -> bool:
        return bool(self.text.strip()) or bool(self.attachments)


@dataclass
class _Spent:
    """What one parse has built so far, shared by the message and its parts."""

    parts: int = 1
    header_bytes: int = 0
    value_bytes: int = 0
    separator_work: int = 0


class _BoundedMessage(EmailMessage):
    """A message the parser cannot grow past the limits of one parse."""

    def __init__(self, policy: policy.EmailPolicy | None = None) -> None:
        super().__init__(policy)
        self._spent = _Spent()
        self._depth = 0
        self._values: dict[str, object] = {}

    def attach(self, payload: _BoundedMessage) -> None:
        payload._spent = self._spent
        payload._depth = self._depth + 1
        self._spent.parts += 1
        if self._spent.parts > MAX_PARSED_PARTS or payload._depth > MAX_PARSED_DEPTH:
            raise DocumentExtractionError("document_email_limit")
        super().attach(payload)

    def set_raw(self, name: str, value: str) -> None:
        spent = self._spent
        size = len(name) + len(":\r\n") + len(value)
        spent.header_bytes += max(size, _MIN_HEADER_BYTES)
        if name.lower() in _VALUE_HEADERS:
            spent.value_bytes += size
            if size > MAX_PARSED_HEADER_BYTES:
                raise DocumentExtractionError("document_email_limit")
            spent.separator_work += len(_SEPARATORS.findall(value)) ** 2
        if (
            spent.header_bytes > MAX_HEADER_BYTES
            or spent.value_bytes > MAX_VALUE_HEADERS_BYTES
            or spent.separator_work > MAX_SEPARATOR_WORK
        ):
            raise DocumentExtractionError("document_email_limit")
        super().set_raw(name, value)

    def get(self, name: str, failobj: object = None) -> object:
        """A header value, read once: the parser and the readers each ask again."""
        key = name.lower()
        if key not in self._values:
            value = super().get(name)
            if value is None:
                return failobj
            self._values[key] = value
        return self._values[key]

    def get_content_maintype(self) -> str:
        """The parser opens a part by its main type. The readers note a forwarded
        message and never open it, so its content stays one closed text."""
        if self.get_content_type() == FORWARDED:
            return "text"
        return super().get_content_maintype()


MESSAGE_POLICY = policy.default.clone(message_factory=_BoundedMessage)


class _CountedLines(BufferedSubFile):
    def __init__(self) -> None:
        super().__init__()
        self._pushed = 0

    def pushlines(self, lines: list[str]) -> None:
        self._pushed += len(lines)
        if self._pushed > MAX_PARSED_LINES:
            raise DocumentExtractionError("document_email_limit")
        super().pushlines(lines)


def read_message(content: bytes) -> EmailMessage:
    """The one parse of a received message, refused as soon as it passes a limit."""
    if len(content) > MAX_EMAIL_BYTES:
        raise DocumentExtractionError("document_email_limit")
    parser = BytesFeedParser(policy=MESSAGE_POLICY)
    # The parser hands each line it splits to this buffer.
    parser._input = _CountedLines()
    for start in range(0, len(content), _CHUNK_BYTES):
        parser.feed(content[start : start + _CHUNK_BYTES])
    return parser.close()


def parse_email(content: bytes) -> EmailSource:
    if not content:
        raise DocumentExtractionError("document_email_limit")
    try:
        message = read_message(content)
        if not message.keys():
            raise DocumentExtractionError("invalid_document")
        plain, html, attachments, skipped = [], [], [], []
        stack = [(message, "1", 0)]
        count, decoded = 0, 0
        while stack:
            part, part_id, depth = stack.pop()
            count += 1
            if count > MAX_PARTS or depth > MAX_DEPTH:
                raise DocumentExtractionError("document_email_limit")
            if part.defects:
                raise DocumentExtractionError("invalid_document")
            if part.get_content_type() == FORWARDED:
                # A forwarded message is noted, never opened: one email is one document.
                skipped.append(
                    SkippedPart(
                        part_id,
                        part.get_filename() or "message",
                        FORWARDED,
                        "unsupported",
                    )
                )
                continue
            if part.is_multipart():
                children = list(part.iter_parts())
                stack.extend(
                    (p, f"{part_id}.{i}", depth + 1)
                    for i, p in reversed(list(enumerate(children, 1)))
                )
                continue
            raw = part.get_payload(decode=True) or b""
            if part.defects:
                raise DocumentExtractionError("invalid_document")
            decoded += len(raw)
            if decoded > MAX_EMAIL_BYTES:
                raise DocumentExtractionError("document_email_limit")
            media = part.get_content_type()
            filename = part.get_filename()
            inline = part.get_content_disposition() == "inline" or bool(
                part.get("Content-ID")
            )
            if (
                filename
                or part.get_content_disposition() == "attachment"
                or media not in ("text/plain", "text/html")
            ):
                name = filename or "attachment"
                # Inline logos, signatures, calendars and other non-document
                # parts are noted, not read, and never cost a page.
                if media not in READABLE_ATTACHMENT_TYPES:
                    skipped.append(SkippedPart(part_id, name, media, "unsupported"))
                elif inline and media.startswith("image/"):
                    skipped.append(SkippedPart(part_id, name, media, "inline"))
                elif len(attachments) >= MAX_ATTACHMENTS:
                    raise DocumentExtractionError("document_email_limit")
                else:
                    attachments.append(EmailPart(part_id, name, media, raw))
            else:
                if len(raw) > MAX_TEXT_BYTES:
                    raise DocumentExtractionError("document_text_limit")
                charset = part.get_content_charset() or "utf-8"
                text = raw.decode(charset, errors="strict")
                (html if media == "text/html" else plain).append(text)
        # Plain text wins. HTML is converted only when it is all the message
        # has; html_to_text caps its own input and output.
        text = "\n".join(plain if plain else [html_to_text(piece) for piece in html])
        if len(text.encode("utf-8")) > MAX_TEXT_BYTES:
            raise DocumentExtractionError("document_text_limit")
        return EmailSource(text, tuple(attachments), tuple(skipped))
    except DocumentExtractionError:
        raise
    except UNREADABLE:
        raise DocumentExtractionError("invalid_document") from None
