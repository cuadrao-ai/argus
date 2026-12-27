"""Document extraction settings.

``CUADRAO_DOCUMENT_EXTRACTION_ENABLED`` (or the older ``ARGUS_`` name) uses the same true-value set as the
other default-off surfaces. Anything else, including a blank or unrecognized
value, leaves extraction off. A setting that cannot be read leaves the
document surface off and is logged; it never raises into ingestion startup
or a document route.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Annotated

from loguru import logger
from pydantic import BeforeValidator, Field, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

from argus.api.financial_accounts import TRUE_VALUES
from argus.domain.document_geometry import MAX_DOCUMENT_PAGES
from argus.domain.ingestion.connections import DEFAULT_LEASE
from argus.llm.openrouter import openrouter_profile_for_task
from argus.settings_names import setting_aliases, setting_value

# The bucket in 20261008100000 repeats both, checked by a real-Postgres test.
SOURCE_MAX_BYTES = 10 * 1024 * 1024
# Each accepted source type and the suffix its download is named with.
SOURCE_MEDIA_TYPES = {
    "application/pdf": "pdf",
    "image/jpeg": "jpg",
    "image/png": "png",
    "text/plain": "txt",
    "text/csv": "csv",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "xlsx",
    "application/xml": "xml",
    "text/xml": "xml",
    "message/rfc822": "eml",
}
# A 300-file batch fits in one minute with room for retries.
_UPLOADS_PER_MINUTE = 360
# The web sends four files at once; the rest is room for a second tab.
_UPLOADS_IN_FLIGHT = 6
# Files one process saves at once, from every person and channel. Each save
# holds a worker thread.
CAPTURES_AT_ONCE = 4
_RECOGNIZED_OFF = frozenset({"0", "false", "no", "off"})
_warned_flags: set[str] = set()
_warned_invalid = False


def enabled_flag(value: object) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    return str(value).strip().lower() in TRUE_VALUES


class DocumentExtractionSettings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore", populate_by_name=True)
    enabled: Annotated[bool, BeforeValidator(enabled_flag)] = Field(
        default=False, validation_alias=setting_aliases("DOCUMENT_EXTRACTION_ENABLED")
    )
    max_bytes: int = Field(
        default=SOURCE_MAX_BYTES,
        ge=1,
        le=SOURCE_MAX_BYTES,
        validation_alias=setting_aliases("DOCUMENT_EXTRACTION_MAX_BYTES"),
    )
    max_pages: int = Field(
        default=MAX_DOCUMENT_PAGES,
        ge=1,
        le=MAX_DOCUMENT_PAGES,
        validation_alias=setting_aliases("DOCUMENT_EXTRACTION_MAX_PAGES"),
    )
    # Web uploads one person may start in a minute. Uploading is cheap; the
    # Business read budget guards the reads.
    uploads_per_minute: int = Field(
        default=_UPLOADS_PER_MINUTE,
        ge=1,
        le=600,
        validation_alias=setting_aliases("DOCUMENT_UPLOADS_PER_MINUTE"),
    )
    # Web uploads one person may have in flight at once; the next waits a second.
    # Each one holds its bytes in API memory until it is saved.
    uploads_in_flight: int = Field(
        default=_UPLOADS_IN_FLIGHT,
        ge=1,
        le=64,
        validation_alias=setting_aliases("DOCUMENT_UPLOADS_IN_FLIGHT"),
    )


def captures_at_once(pool_connections: int) -> int:
    """Saves at once over a store that borrows from a pool this big. A save
    holds one connection while its bytes go to storage, so one stays free for
    every other request, and one save always runs."""

    return max(1, min(CAPTURES_AT_ONCE, pool_connections - 1))


def _disabled_document_extraction_settings() -> DocumentExtractionSettings:
    return DocumentExtractionSettings.model_construct(
        enabled=False,
        max_bytes=SOURCE_MAX_BYTES,
        max_pages=MAX_DOCUMENT_PAGES,
        uploads_per_minute=_UPLOADS_PER_MINUTE,
        uploads_in_flight=_UPLOADS_IN_FLIGHT,
    )


def _warn_unusable_flag() -> None:
    raw = setting_value("DOCUMENT_EXTRACTION_ENABLED")
    if raw is None:
        return
    normalized = raw.strip().lower()
    if normalized in TRUE_VALUES or normalized in _RECOGNIZED_OFF:
        return
    if normalized in _warned_flags:
        return
    _warned_flags.add(normalized)
    logger.warning(
        "Document extraction flag is blank or unrecognized; document surface stays off"
    )


def load_document_extraction_settings() -> DocumentExtractionSettings:
    """Read document settings, or a disabled snapshot when they cannot be read."""

    global _warned_invalid
    _warn_unusable_flag()
    try:
        return DocumentExtractionSettings()
    except ValidationError:
        if not _warned_invalid:
            _warned_invalid = True
            logger.warning(
                "Document extraction settings are invalid; document surface stays off",
                failure_mode="ValidationError",
            )
        return _disabled_document_extraction_settings()


# Provider calls one take of a read may make: the first, and one more when
# ``failures.read_once_more`` says the provider gave up on it.
PROVIDER_CALLS_PER_READ = 2
# Provider calls one read may make across every take, the two above included.
# A read that still fails then goes to Necesitan atención.
MAX_PROVIDER_CALLS = 4
# A read still waiting in the queue this long after it was asked for (the
# upload, for the read an upload starts) goes to Necesitan atención, whatever
# held it there: a retry's wait, the open breaker or a stopped worker.
READ_DEADLINE_SECONDS = 6 * 60 * 60.0
# The wait before the next take starts at this and grows by RETRY_FACTOR for
# each call the read already made. Half of each wait is random.
RETRY_BASE_SECONDS = 15.0
RETRY_FACTOR = 4
# The waits of one read never add up to more than this.
RETRY_MAX_WAIT_SECONDS = 600.0
# This many provider failures inside ``call_seconds`` pause every send for the
# cooldown. Then one read probes the provider.
BREAKER_FAILURES = 5
BREAKER_COOLDOWN_SECONDS = 300.0
# Local work around the provider calls: decoding, the budget charge, the saves.
_READ_LOCAL_SECONDS = 30.0
# How long a read cancelled at the end of a drain gets to release its lease.
CANCEL_SECONDS = 5.0
# The pause between two tries to write down what the provider answered while
# the database cannot answer. A try already waits for a free connection.
ANSWER_RETRY_SECONDS = 1.0


def call_timeout_seconds() -> float:
    """How long one provider call may take. The ``document_extraction`` profile
    in ``llm/openrouter_tasks.py`` owns it; every wait below derives from it."""
    return float(openrouter_profile_for_task("document_extraction").timeout_seconds)


def call_seconds() -> float:
    """One provider call at its timeout, plus the local work around it. The
    lease a call renews, a stopping worker's drain and the breaker's failure
    window each last at least this long, so none ends a call that is still
    inside its timeout."""
    return call_timeout_seconds() + _READ_LOCAL_SECONDS


def read_seconds() -> float:
    """The longest one take can last: every provider call at its timeout, plus
    the local work around them."""
    return PROVIDER_CALLS_PER_READ * call_timeout_seconds() + _READ_LOCAL_SECONDS


def call_lease() -> timedelta:
    """The lease each provider call renews."""
    return max(DEFAULT_LEASE, timedelta(seconds=call_seconds()))


class DocumentJobSettings(BaseSettings):
    """The one read path: every read waits on its row until a puller takes it.
    Nothing here can turn that off."""

    model_config = SettingsConfigDict(extra="ignore", populate_by_name=True)
    sweep_seconds: float = Field(
        default=30.0,
        gt=0,
        le=3600,
        validation_alias=setting_aliases("DOCUMENT_JOBS_SWEEP_SECONDS"),
    )
    idle_poll_seconds: float = Field(
        default=5.0,
        ge=1,
        validation_alias=setting_aliases("DOCUMENT_JOBS_IDLE_POLL_SECONDS"),
    )
    # Reads at once across every document worker.
    max_reads: int = Field(
        default=3,
        ge=1,
        le=32,
        validation_alias=setting_aliases("DOCUMENT_JOBS_MAX_READS"),
    )
    # Covers the provider call a read is on in a stopping worker. The host's
    # shutdown window (300 s at most) cannot hold a second call: a read whose
    # call times out during the drain is cancelled, and the next sweep runs it
    # again.
    drain_seconds: float = Field(
        default_factory=call_seconds,
        gt=0,
        le=300,
        validation_alias=setting_aliases("DOCUMENT_JOBS_DRAIN_SECONDS"),
    )
    # How often the worker's upkeep runs the document purges in one pass:
    # documents past their days in Eliminados and held WhatsApp files nobody
    # assigned. This default is the one place the cadence lives. 0 turns both off.
    purge_every_seconds: float = Field(
        default=86400.0,
        ge=0,
        le=86400,
        validation_alias=setting_aliases("DOCUMENT_PURGE_EVERY_SECONDS"),
    )


def load_document_job_settings() -> DocumentJobSettings:
    """Read job settings, or the defaults when they cannot be read."""

    try:
        return DocumentJobSettings()
    except ValidationError:
        logger.warning(
            "Document job settings are invalid; the defaults apply",
            failure_mode="ValidationError",
        )
        return DocumentJobSettings.model_construct(
            sweep_seconds=30.0, max_reads=3, drain_seconds=call_seconds()
        )
