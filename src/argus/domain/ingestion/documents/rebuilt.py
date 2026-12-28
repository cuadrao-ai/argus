"""Bounded image copies for authorized downloads and document preparation."""

from __future__ import annotations

import hashlib
import os
import selectors
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import Future
from datetime import datetime, timezone
from pathlib import Path
from signal import SIGXCPU
from typing import TYPE_CHECKING

import psutil
from loguru import logger

from argus.domain.ingestion.documents.config import SOURCE_MAX_BYTES
from argus.domain.ingestion.documents.failures import UNREADABLE_FILE
from argus.domain.ingestion.documents.models import (
    DocumentDraft,
    DocumentExtractionError,
)
from argus.domain.ingestion.documents.objects import SourceStorageUnavailable

if TYPE_CHECKING:
    from argus.domain.ingestion.documents.store import DocumentStore

MAX_PIXELS = 20_000_000
MAX_TEXT_BYTES = 200_000
MEMORY_LIMIT_BYTES = 536_870_912
# Linux holds the child to its address limit, so the parent's reading judges
# nothing there: around the child's start it can be the parent's own memory.
ADDRESS_LIMIT_HOLDS = sys.platform == "linux"
# CPU time is the file's own cost. A good photo needs far less, so reaching the
# limit judges the file.
IMAGE_CPU_SECONDS = 8
# Elapsed time is this server's load, so it judges nothing. Two rebuilds that
# share half a CPU still reach the CPU limit first.
IMAGE_WALL_SECONDS = 5 * IMAGE_CPU_SECONDS
# A document tool's limit, on CPU time and on elapsed time.
TOOL_SECONDS = 20
# Images this process rebuilds at once. The next one waits its turn.
REBUILDS_AT_ONCE = 2
_rebuilds = threading.BoundedSemaphore(REBUILDS_AT_ONCE)
_ensuring: dict[tuple[str, str], Future[tuple[str, bytes] | None]] = {}
_ensuring_guard = threading.Lock()
# Set limits in a fresh child, never preexec_fn in the threaded API process.
# When the instance runs out of memory the kernel must kill this child, not the API.
_RESOURCE_WRAPPER = f"""
import os, resource, sys
if sys.platform == "linux":
    resource.setrlimit(resource.RLIMIT_AS, ({MEMORY_LIMIT_BYTES}, {MEMORY_LIMIT_BYTES}))
    # A host that hands crash dumps to a program ignores RLIMIT_CORE.
    for name, value in (("oom_score_adj", "1000"), ("coredump_filter", "0")):
        try:
            with open("/proc/self/" + name, "w") as setting:
                setting.write(value)
        except OSError:
            pass
# With equal limits Linux sends a plain kill, never the CPU signal.
cpu = int(sys.argv[1])
resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu + 1))
resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
resource.setrlimit(resource.RLIMIT_FSIZE, (10485760, 10485760))
os.execvp(sys.argv[2], sys.argv[2:])
"""


# Standalone child code avoids importing the application before resource limits apply.
_IMAGE_REBUILD = """
import io, sys, warnings
from PIL import Image, ImageOps

source_path, target_path, media_type, maximum, mode = sys.argv[1:]
Image.MAX_IMAGE_PIXELS = int(maximum)
warnings.simplefilter("error", Image.DecompressionBombWarning)
try:
    with Image.open(source_path, formats=[{"image/png": "PNG", "image/jpeg": "JPEG"}[media_type]]) as source:
        pixels = source.width * source.height
        if mode != "pixels":
            # Best-effort diagnostics before decoding; never send source metadata.
            try:
                sys.stdout.write(str(pixels))
                sys.stdout.flush()
            except (OSError, MemoryError):
                pass
        if pixels > Image.MAX_IMAGE_PIXELS:
            sys.exit(10)
        if getattr(source, "n_frames", 1) != 1:
            sys.exit(12)
        if mode == "pixels":
            sys.stdout.write(str(pixels))
        else:
            source.load()
            ImageOps.exif_transpose(source, in_place=True)
            # Each full-size copy of a 12 MP photo costs 48 MB beside the API, so
            # only a transparent image is flattened on white. No source metadata.
            if source.has_transparency_data:
                oriented = source.convert("RGBA")
                background = Image.new("RGBA", oriented.size, "white")
                image = Image.alpha_composite(background, oriented).convert("RGB")
            else:
                image = source if source.mode == "RGB" else source.convert("RGB")
                image.info = {}
            image.thumbnail((1600, 1600))
            # Given a real file, the library reports no error for a short write.
            encoded = io.BytesIO()
            image.save(encoded, format="JPEG", quality=90)
            with open(target_path, "wb") as target:
                target.write(encoded.getvalue())
except (Image.DecompressionBombError, Image.DecompressionBombWarning):
    sys.exit(10)
except MemoryError:
    sys.exit(13)
except OSError as error:
    # Only the system sets errno: the imaging library's own errors carry none.
    sys.exit(14 if error.errno else 11)
except Exception:
    sys.exit(11)
"""
# The child's verdicts on a file. It ended on any other code without one.
_IMAGE_EXIT_CODES = {
    -SIGXCPU: ("invalid_document", "cpu"),
    10: ("invalid_document", "pixels"),
    11: ("invalid_document", "format"),
    12: ("unsupported_image_frames", "frames"),
    13: ("document_memory_limit", "memory"),
}


def rebuild_image(content: bytes, media_type: str) -> bytes:
    with _rebuilds:
        return _image_process(content, media_type, "rebuild")


def image_pixels(content: bytes, media_type: str) -> int:
    return int(_image_process(content, media_type, "pixels"))


def ensure_rebuilt_image(
    *,
    store: DocumentStore,
    user_id: str,
    connection_id: str,
    source_content: bytes | None = None,
) -> tuple[str, bytes] | None:
    """The image's one copy, built when missing, after authorization and outside
    caller locks. Calls for the same image share one build and its answer.
    When the reader already has the original, its bytes go through the same
    integrity checks as a fresh download.

    Callers must recheck authorization and source identity before serving bytes.
    The store owns deletion fences, integrity checks and duplicate-safe writes.
    """
    key = (user_id, connection_id)
    with _ensuring_guard:
        shared = _ensuring.get(key)
        if shared is None:
            mine = _ensuring[key] = Future()
    if shared is not None:
        return shared.result()
    try:
        copy = _ensure(store, user_id, connection_id, source_content)
    except BaseException as error:
        mine.set_exception(error)
        raise
    else:
        mine.set_result(copy)
        return copy
    finally:
        with _ensuring_guard:
            del _ensuring[key]


def _ensure(
    store: DocumentStore, user_id: str, connection_id: str, source_content: bytes | None
) -> tuple[str, bytes] | None:
    draft = store.draft(user_id=user_id, connection_id=connection_id)
    if draft is None or draft.media_type not in ("image/png", "image/jpeg"):
        return None
    if copy := store.rebuilt(user_id=user_id, connection_id=connection_id):
        return copy
    if draft.error_code in UNREADABLE_FILE:
        raise DocumentExtractionError(draft.error_code)
    if source_content is None:
        content = store.source(user_id=user_id, connection_id=connection_id)
    elif not draft.source_available:
        return None
    else:
        content = source_content
    if content is None:
        return None
    if hashlib.sha256(content).hexdigest() != draft.sha256:
        raise SourceStorageUnavailable("source_content_mismatch")
    if len(content) > SOURCE_MAX_BYTES:
        raise DocumentExtractionError("document_too_large")
    try:
        rebuilt = rebuild_image(content, draft.media_type)
    except DocumentExtractionError as error:
        if judged_the_file(error):
            keep_verdict(store, user_id, draft, error.code)
        raise
    current = store.draft(user_id=user_id, connection_id=connection_id)
    if current is None:
        return None
    if (current.sha256, current.media_type) != (draft.sha256, draft.media_type):
        raise SourceStorageUnavailable("source_content_mismatch")
    copy = ("image/jpeg", rebuilt)
    saved = store.save_rebuilt(
        user_id=user_id, connection_id=connection_id, content=rebuilt, media_type=copy[0]
    )
    return copy if saved else None


def judged_the_file(error: DocumentExtractionError) -> bool:
    """Whether the image itself is why it has no copy, not this server."""

    return (
        error.code in UNREADABLE_FILE
        and error.metadata.get("rejection_path") != "parent_memory_check"
    )


def keep_verdict(
    store: DocumentStore, user_id: str, draft: DocumentDraft, code: str
) -> None:
    from argus.domain.ingestion.documents.settling import settle_unread_file

    settle_unread_file(
        store, user_id=user_id, draft=draft, code=code, now=datetime.now(timezone.utc)
    )


def _image_process(content: bytes, media_type: str, mode: str) -> bytes:
    pixel_count = None
    try:
        with tempfile.TemporaryDirectory(prefix="argus-image-") as temporary:
            root = Path(temporary)
            source, rebuilt, dimensions = (
                root / "source",
                root / "rebuilt.jpg",
                root / "dimensions",
            )
            source.write_bytes(content)
            try:
                run_capped(
                    [
                        sys.executable,
                        "-c",
                        _IMAGE_REBUILD,
                        str(source),
                        str(rebuilt),
                        media_type,
                        str(MAX_PIXELS),
                        mode,
                    ],
                    dimensions,
                    image=True,
                )
            except DocumentExtractionError:
                try:
                    with dimensions.open("rb") as reported:
                        pixel_count = int(reported.read(32))
                except (OSError, ValueError):
                    pass  # The child may have failed before reporting dimensions.
                raise
            return (dimensions if mode == "pixels" else rebuilt).read_bytes()
    except DocumentExtractionError as exc:
        reason = str(
            exc.metadata.get(
                "reason",
                {
                    "document_memory_limit": "memory",
                    "document_preparation_timeout": "timeout",
                }.get(exc.code, "format"),
            )
        )
        signal = exc.metadata.get("signal", 0)
        alert = reason in {"memory", "timeout"} or bool(signal)
        rejection_path = exc.metadata.get("rejection_path", "parent_check")
        rss_bytes = exc.metadata.get("rss_bytes")
        exit_code = exc.metadata.get("exit_code")
        logger.bind(
            metric="document_image_rejected",
            reason=reason,
            value=1,
            signal=signal,
            alert=alert,
            rejection_path=rejection_path,
            rss_bytes=rss_bytes,
            memory_limit_bytes=MEMORY_LIMIT_BYTES,
            exit_code=exit_code,
            pixel_count=pixel_count,
        ).log(
            "ERROR" if alert else "WARNING",
            'document_image_rejected{{reason="{}"}} 1 signal={} alert={} '
            "rejection_path={} rss_bytes={} memory_limit_bytes={} exit_code={} pixel_count={}",
            reason,
            signal,
            alert,
            rejection_path,
            rss_bytes,
            MEMORY_LIMIT_BYTES,
            exit_code,
            pixel_count,
        )
        raise


def _interrupted(reason: str) -> DocumentExtractionError:
    error = DocumentExtractionError("document_preparation_interrupted", True)
    error.metadata["reason"] = reason
    return error


def capped_command(args: list[str], cpu_seconds: int) -> list[str]:
    """The command that runs ``args`` in a child under these limits."""
    return [sys.executable, "-c", _RESOURCE_WRAPPER, str(cpu_seconds), *args]


def run_capped(args: list[str], output: Path, *, image: bool = False) -> None:
    if not shutil.which(args[0]):
        raise DocumentExtractionError("document_tools_unavailable")
    cpu_seconds, wall_seconds = (
        (IMAGE_CPU_SECONDS, IMAGE_WALL_SECONDS) if image else (TOOL_SECONDS, TOOL_SECONDS)
    )
    try:
        with subprocess.Popen(
            capped_command(args, cpu_seconds),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env={"PATH": os.environ.get("PATH", ""), "LC_ALL": "C"},
        ) as process:
            assert process.stdout is not None
            monitored = psutil.Process(process.pid)
            deadline = time.monotonic() + wall_seconds
            size = 0
            rss_bytes = None
            rejection_path = "parent_check"
            try:
                with output.open("wb") as target, selectors.DefaultSelector() as reader:
                    reader.register(process.stdout, selectors.EVENT_READ)
                    while True:
                        try:
                            rss_bytes = monitored.memory_info().rss
                            if rss_bytes > MEMORY_LIMIT_BYTES and not ADDRESS_LIMIT_HOLDS:
                                rejection_path = "parent_memory_check"
                                raise DocumentExtractionError("document_memory_limit")
                        except psutil.NoSuchProcess:
                            pass
                        if time.monotonic() >= deadline:
                            raise DocumentExtractionError(
                                "document_preparation_timeout", True
                            )
                        if not reader.select(timeout=0.1):
                            continue
                        chunk = os.read(process.stdout.fileno(), 65536)
                        if not chunk:
                            break
                        size += len(chunk)
                        if size > MAX_TEXT_BYTES:
                            raise DocumentExtractionError("document_text_limit")
                        target.write(chunk)
                returncode = process.wait(timeout=max(0.01, deadline - time.monotonic()))
                rejection_path = "child_exit_code"
                if returncode:
                    if image:
                        verdict = _IMAGE_EXIT_CODES.get(returncode)
                    else:
                        verdict = ("invalid_document", "format") if returncode > 0 else None
                    if verdict is None:
                        # Killed by the kernel or the host, or stopped by the system,
                        # so the file was never judged: the read can try again.
                        error = _interrupted("killed" if returncode < 0 else "system")
                    else:
                        error = DocumentExtractionError(verdict[0])
                        error.metadata["reason"] = verdict[1]
                    if returncode < 0:
                        error.metadata["signal"] = -returncode
                    raise error
            except DocumentExtractionError as error:
                # Capture the check, before cleanup can kill a still-running child.
                error.metadata.update(
                    rejection_path=rejection_path,
                    rss_bytes=rss_bytes,
                    exit_code=process.poll(),
                )
                raise
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait()
    except FileNotFoundError:
        raise DocumentExtractionError("document_tools_unavailable") from None
    except subprocess.TimeoutExpired:
        raise DocumentExtractionError("document_preparation_timeout", True) from None
    except OSError:
        raise _interrupted("system") from None
