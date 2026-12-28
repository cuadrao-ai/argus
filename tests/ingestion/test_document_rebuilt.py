import hashlib
import io
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from argus.domain.ingestion.documents import rebuilt
from argus.domain.ingestion.documents.models import (
    DocumentDraft,
    DocumentExtractionError,
)
from argus.domain.ingestion.documents.objects import SourceStorageUnavailable
from loguru import logger
from PIL import Image, ImageOps


def image_bytes(image_format="PNG", *, frames=1):
    output = io.BytesIO()
    image = Image.new("RGB", (32, 24), "white")
    options = {}
    if frames > 1:
        options = {"save_all": True, "append_images": [Image.new("RGB", image.size)]}
    image.save(output, format=image_format, **options)
    return output.getvalue()


def source_store(content=None, media_type="image/png"):
    content = image_bytes() if content is None else content
    now = datetime.now(timezone.utc)
    draft = DocumentDraft(
        connection_id="receipt",
        filename="source",
        media_type=media_type,
        sha256=hashlib.sha256(content).hexdigest(),
        size_bytes=len(content),
        created_at=now,
        updated_at=now,
    )
    return Mock(
        draft=Mock(return_value=draft),
        source=Mock(return_value=content),
        rebuilt=Mock(return_value=None),
        save_rebuilt=Mock(return_value=True),
    )


@pytest.fixture
def verdicts(monkeypatch):
    """The verdicts kept, whose settling ``test_document_storage_names`` proves."""
    kept = Mock()
    monkeypatch.setattr(rebuilt, "keep_verdict", kept)
    return kept


def ensure(store, **kwargs):
    return rebuilt.ensure_rebuilt_image(
        store=store, user_id="owner", connection_id="receipt", **kwargs
    )


@pytest.mark.parametrize(
    "image_format,media_type", [("PNG", "image/png"), ("JPEG", "image/jpeg")]
)
def test_missing_image_copy_is_built_without_parent_decoding(
    monkeypatch, image_format, media_type
):
    content = image_bytes(image_format)
    store = source_store(content, media_type)
    real_open = Image.open
    monkeypatch.setattr(
        Image, "open", lambda *a, **k: pytest.fail("parent decoded source")
    )
    copy = ensure(store)
    saved = store.save_rebuilt.call_args.kwargs
    assert copy == (saved["media_type"], saved["content"])
    assert saved["user_id"] == "owner"
    assert saved["connection_id"] == "receipt"
    assert saved["media_type"] == "image/jpeg"
    with real_open(io.BytesIO(saved["content"]), formats=["JPEG"]) as image:
        assert image.size == (32, 24)
        assert image.mode == "RGB"
    assert store.source.return_value == content
    store.rebuilt.return_value = copy
    assert ensure(store) == copy
    assert store.save_rebuilt.call_count == 1
    assert store.source.call_count == 1


@pytest.mark.parametrize(
    "media_type",
    [
        "application/pdf",
        "text/plain",
        "text/csv",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "application/xml",
        "message/rfc822",
    ],
)
def test_nonimage_is_not_read_or_rebuilt(media_type):
    store = source_store(b"original bytes", media_type)
    ensure(store)
    store.source.assert_not_called()
    store.rebuilt.assert_not_called()
    store.save_rebuilt.assert_not_called()


@pytest.mark.parametrize("missing", ["draft", "source"])
def test_missing_source_is_noop(missing):
    store = source_store()
    getattr(store, missing).return_value = None
    ensure(store)
    store.save_rebuilt.assert_not_called()


@pytest.mark.parametrize("reuse", [False, True])
def test_deletion_during_build_cannot_restore_source(reuse):
    store = source_store()
    content = store.source.return_value
    store.draft.side_effect = [store.draft.return_value, None]
    assert ensure(store, **({"source_content": content} if reuse else {})) is None
    store.save_rebuilt.assert_not_called()


@pytest.mark.parametrize("reuse", [False, True])
def test_source_identity_change_during_build_is_rejected(reuse):
    store = source_store()
    content = store.source.return_value
    store.draft.side_effect = [
        store.draft.return_value,
        SimpleNamespace(sha256="changed", media_type="image/png"),
    ]
    with pytest.raises(SourceStorageUnavailable):
        ensure(store, **({"source_content": content} if reuse else {}))
    store.save_rebuilt.assert_not_called()


@pytest.mark.parametrize("reuse", [False, True])
def test_original_integrity_failure_does_not_build(monkeypatch, reuse):
    store = source_store()
    store.source.return_value = b"changed source"
    decode = Mock()
    monkeypatch.setattr(rebuilt, "rebuild_image", decode)
    with pytest.raises(SourceStorageUnavailable):
        ensure(store, **({"source_content": b"changed source"} if reuse else {}))
    decode.assert_not_called()
    store.save_rebuilt.assert_not_called()


@pytest.mark.parametrize("reason", ["size", "verdict", "unavailable"])
def test_supplied_original_keeps_the_rebuild_refusals(monkeypatch, reason):
    store = source_store()
    content = store.source.return_value
    decode = Mock()
    monkeypatch.setattr(rebuilt, "rebuild_image", decode)
    if reason == "size":
        monkeypatch.setattr(rebuilt, "SOURCE_MAX_BYTES", len(content) - 1)
        with pytest.raises(DocumentExtractionError, match="document_too_large"):
            ensure(store, source_content=content)
    elif reason == "verdict":
        store.draft.return_value = store.draft.return_value.model_copy(
            update={"error_code": "invalid_document"}
        )
        with pytest.raises(DocumentExtractionError, match="invalid_document"):
            ensure(store, source_content=content)
    else:
        store.draft.return_value = store.draft.return_value.model_copy(
            update={"source_available": False}
        )
        assert ensure(store, source_content=content) is None
    store.source.assert_not_called()
    decode.assert_not_called()
    store.save_rebuilt.assert_not_called()


@pytest.mark.parametrize(
    "failure", [False, SourceStorageUnavailable("storage unavailable")]
)
def test_store_deletion_fence_or_failure_is_preserved(failure):
    store = source_store()
    if failure is False:
        store.save_rebuilt.return_value = False
        assert ensure(store) is None
    else:
        store.save_rebuilt.side_effect = failure
        with pytest.raises(SourceStorageUnavailable):
            ensure(store)
    assert store.save_rebuilt.call_count == 1


@pytest.mark.parametrize(
    "content,media_type,code",
    [
        (image_bytes(), "image/jpeg", "invalid_document"),
        (image_bytes(frames=2), "image/png", "unsupported_image_frames"),
        (b"invalid", "image/png", "invalid_document"),
    ],
)
def test_invalid_image_never_saves_a_copy(verdicts, content, media_type, code):
    store = source_store(content, media_type)
    with pytest.raises(DocumentExtractionError, match=code):
        ensure(store)
    store.save_rebuilt.assert_not_called()
    verdicts.assert_called_once_with(store, "owner", store.draft(), code)


@pytest.mark.parametrize("width,height", [(6000, 5000), (20000, 20000)])
def test_pixel_limit_rejects_in_child_before_parent_allocation(
    monkeypatch, verdicts, width, height
):
    import struct
    import zlib

    import psutil

    content = bytearray(image_bytes())
    content[16:24] = struct.pack(">II", width, height)
    content[29:33] = struct.pack(">I", zlib.crc32(content[12:29]))
    store = source_store(bytes(content))
    monkeypatch.setattr(
        Image, "open", lambda *a, **k: pytest.fail("parent decoded source")
    )
    before = psutil.Process().memory_info().rss
    with pytest.raises(DocumentExtractionError, match="invalid_document"):
        ensure(store)
    assert psutil.Process().memory_info().rss - before < 4 * 1024 * 1024
    store.save_rebuilt.assert_not_called()


def test_producer_child_has_resource_limits_and_no_provider_key(monkeypatch):
    monkeypatch.setenv("CUADRAO_OPENROUTER_API_KEY_DEV", "must-not-reach-child")
    monkeypatch.setattr(
        rebuilt,
        "_IMAGE_REBUILD",
        """
import os, resource, sys
assert resource.getrlimit(resource.RLIMIT_CPU)[0] == 8
assert resource.getrlimit(resource.RLIMIT_FSIZE) == (10485760, 10485760)
if sys.platform == "linux":
    assert resource.getrlimit(resource.RLIMIT_AS) == (536870912, 536870912)
assert "CUADRAO_OPENROUTER_API_KEY_DEV" not in os.environ
sys.stdout.write("1")
""",
    )
    assert rebuilt.image_pixels(image_bytes(), "image/png") == 1


def picture(size=(2000, 1500)):
    ramp = Image.linear_gradient("L").resize(size)
    return Image.merge(
        "RGB",
        (
            ramp,
            ramp.transpose(Image.Transpose.FLIP_LEFT_RIGHT),
            ramp.transpose(Image.Transpose.FLIP_TOP_BOTTOM),
        ),
    )


def encoded(image, image_format, **options):
    output = io.BytesIO()
    image.save(output, format=image_format, **options)
    return output.getvalue()


def flattened_on_white(content):
    with Image.open(io.BytesIO(content)) as source:
        source.load()
        oriented = ImageOps.exif_transpose(source).convert("RGBA")
        white = Image.new("RGBA", oriented.size, "white")
        image = Image.alpha_composite(white, oriented).convert("RGB")
    image.thumbnail((1600, 1600))
    return encoded(image, "JPEG", quality=90)


def rotated_with_comment():
    exif = Image.Exif()
    exif[0x0112] = 6
    return encoded(
        picture(), "JPEG", exif=exif.tobytes(), comment=b"source note", quality=88
    )


def translucent():
    image = picture().convert("RGBA")
    image.putalpha(Image.linear_gradient("L").resize(image.size))
    return encoded(image, "PNG")


def keyed(mode):
    """A PNG whose tRNS key is a colour the picture paints, with no alpha band."""
    image = picture().convert(mode)
    return encoded(image, "PNG", transparency=image.getpixel((0, 0)))


@pytest.mark.parametrize(
    "content,media_type",
    [
        (rotated_with_comment(), "image/jpeg"),
        (encoded(picture().convert("L"), "JPEG"), "image/jpeg"),
        (encoded(picture().convert("CMYK"), "JPEG"), "image/jpeg"),
        (encoded(picture(), "PNG"), "image/png"),
        (translucent(), "image/png"),
        (keyed("P"), "image/png"),
        (keyed("L"), "image/png"),
        (keyed("RGB"), "image/png"),
    ],
    ids=[
        "rotated-comment-jpeg",
        "gray-jpeg",
        "cmyk-jpeg",
        "png",
        "alpha-png",
        "palette-trns-png",
        "gray-trns-png",
        "rgb-trns-png",
    ],
)
def test_rebuilt_copy_is_the_upright_image_flattened_on_white(content, media_type):
    assert rebuilt.rebuild_image(content, media_type) == flattened_on_white(content)


@pytest.mark.parametrize(
    "rejection_path,rss,exit_code,pixel_count",
    [
        ("child_exit_code", 30_000_000, 13, 768),
        ("parent_memory_check", 536_870_913, None, None),
        ("parent_memory_check", 536_870_913, None, 768),
    ],
)
def test_memory_rejection_logs_diagnostics_without_changing_failure(
    monkeypatch, tmp_path, rejection_path, rss, exit_code, pixel_count
):
    content = image_bytes()
    monkeypatch.setattr(rebuilt, "ADDRESS_LIMIT_HOLDS", False)
    monkeypatch.setattr(rebuilt.tempfile, "tempdir", str(tmp_path))
    # Keep the real header read and force the failure at the decode boundary.
    replacement = (
        "raise MemoryError()"
        if rejection_path == "child_exit_code"
        else "__import__('time').sleep(60)"
    )
    monkeypatch.setattr(
        rebuilt,
        "_IMAGE_REBUILD",
        rebuilt._IMAGE_REBUILD.replace("source.load()", replacement),
    )

    dimensions_reported = False
    read = rebuilt.os.read

    def track_dimensions(*args):
        nonlocal dimensions_reported
        chunk = read(*args)
        if chunk == b"768":
            dimensions_reported = True
        return chunk

    monkeypatch.setattr(rebuilt.os, "read", track_dimensions)

    def memory_info():
        if rejection_path == "parent_memory_check" and pixel_count is not None:
            if not dimensions_reported:
                return SimpleNamespace(rss=30_000_000)
        return SimpleNamespace(rss=rss)

    monkeypatch.setattr(
        rebuilt.psutil,
        "Process",
        lambda pid: SimpleNamespace(memory_info=memory_info),
    )
    monkeypatch.setattr(
        Image, "open", lambda *a, **k: pytest.fail("parent decoded source")
    )
    records = []
    sink = logger.add(lambda message: records.append(message.record))
    try:
        with pytest.raises(DocumentExtractionError) as failure:
            rebuilt.rebuild_image(content, "image/png")
    finally:
        logger.remove(sink)

    assert failure.value.code == "document_memory_limit"
    assert failure.value.retryable is False
    assert not list(tmp_path.iterdir())
    rejected = [
        r for r in records if r["extra"].get("metric") == "document_image_rejected"
    ]
    assert len(rejected) == 1
    assert rejected[0]["level"].name == "ERROR"
    assert rejected[0]["extra"] == {
        "metric": "document_image_rejected",
        "reason": "memory",
        "value": 1,
        "signal": 0,
        "alert": True,
        "rejection_path": rejection_path,
        "rss_bytes": rss,
        "memory_limit_bytes": 536_870_912,
        "exit_code": exit_code,
        "pixel_count": pixel_count,
    }
    message = rejected[0]["message"]
    assert 'document_image_rejected{reason="memory"} 1 signal=0 alert=True' in message
    for field, value in rejected[0]["extra"].items():
        if field in {
            "rejection_path",
            "rss_bytes",
            "memory_limit_bytes",
            "exit_code",
            "pixel_count",
        }:
            assert f"{field}={value}" in message
    assert str(tmp_path) not in message
    assert "source" not in message
    assert "rebuilt.jpg" not in message


def test_images_opened_together_wait_their_turn_and_all_arrive(monkeypatch):
    guard, running, peak = threading.Lock(), [], []

    def child(args, output, *, image=False):
        with guard:
            running.append(1)
            peak.append(len(running))
        time.sleep(0.05)
        rebuilt.Path(args[4]).write_bytes(b"copy")
        with guard:
            running.pop()

    monkeypatch.setattr(rebuilt, "run_capped", child)
    with ThreadPoolExecutor(8) as people:
        copies = list(
            people.map(lambda _: rebuilt.rebuild_image(b"image", "image/png"), range(8))
        )
    assert copies == [b"copy"] * 8
    assert max(peak) == rebuilt.REBUILDS_AT_ONCE


def test_a_failed_rebuild_gives_its_turn_back():
    for _ in range(rebuilt.REBUILDS_AT_ONCE + 1):
        with pytest.raises(DocumentExtractionError, match="invalid_document"):
            rebuilt.rebuild_image(b"invalid", "image/png")
    assert rebuilt.rebuild_image(image_bytes(), "image/png").startswith(b"\xff\xd8")
