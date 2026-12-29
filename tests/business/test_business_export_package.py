import csv
import hashlib
import io
import json
from datetime import date
from uuid import UUID

import pytest
from argus.domain.business import export

from tests.business.test_business_export import ACTIVITY, SOURCE, activity, unpack
from tests.business.test_business_export import DRAFT as DRAFT_ID
from tests.dgii.test_packet import practice_records


class _ExportWorld:
    """A synthetic database and storage boundary for the real export entry point."""

    def __init__(self, monkeypatch):
        from copy import deepcopy
        from types import SimpleNamespace
        from unittest.mock import MagicMock

        from argus.domain.business import authority, transactions
        from argus.domain.business.contracts.facts import BusinessResolution
        from argus.domain.ingestion.documents import rebuilt, store_postgres
        from argus.domain.recording import canonical_groups, money_reads

        self.deepcopy = deepcopy
        self.context = SimpleNamespace(
            owner_id="owner",
            actor=SimpleNamespace(space_id="space"),
            grant_id="grant",
            scope=object(),
        )
        self.authority = SimpleNamespace(pool=MagicMock())
        self.db = self.authority.pool.connection.return_value.__enter__.return_value
        self.cursor = self.db.cursor.return_value.__enter__.return_value
        self.cursor.execute.side_effect = self.query
        self.result = []
        self.cursor.fetchall.side_effect = lambda: deepcopy(self.result)
        self.cursor.fetchone.side_effect = lambda: deepcopy(self.result[0]) if self.result else None
        self.db.execute.return_value.fetchone.return_value = (1,)
        self.calls = []
        self.grants = 0
        self.locks = 0
        self.on_read = lambda path: None
        self.on_lock = lambda: None
        self.objects = SimpleNamespace(get=self.get)
        self.storage = {}
        self.sources = {}
        self.fiscal = practice_records()[0]
        self.activity = activity(amount=self.fiscal.amount)
        self.resolution = {
            "accepted_edit_version": 1,
            "business": BusinessResolution(
                facts=self.fiscal.facts,
                dgii=self.fiscal.declaration,
            ).model_dump(mode="json"),
        }
        self.period = export.ExportPeriod(date(2026, 10, 1), date(2026, 10, 31))
        monkeypatch.setattr(authority, "authorize", self.authorize)
        monkeypatch.setattr(transactions, "lock_owner", self.lock)
        monkeypatch.setattr(
            canonical_groups, "load",
            lambda *args, **kwargs: canonical_groups.ResolvedGroups([], {}, {}, {}),
        )
        monkeypatch.setattr(
            money_reads, "current_activities", lambda *_: (deepcopy(self.activity),)
        )
        # The fixture already holds an image's prepared copy. The older export
        # asks the image owner for that copy before it builds the archive.
        monkeypatch.setattr(rebuilt, "ensure_rebuilt_image", lambda **_: None)
        monkeypatch.setattr(
            store_postgres.PostgresDocumentStore, "rebuilt",
            lambda _, **key: self.rebuilt(key["connection_id"]),
        )

    def authorize(self, *_):
        from types import SimpleNamespace

        self.grants += 1
        return SimpleNamespace(context=self.context, require=lambda capability: None)

    def lock(self, *_):
        self.locks += 1
        self.on_lock()

    def get(self, path):
        self.calls.append(path)
        content = self.storage.get(path)
        self.on_read(path)
        return content

    def rebuilt(self, connection_id):
        row = next(r for r in self.sources.values() if str(r["connection_id"]) == connection_id)
        return row["rebuilt_media_type"], self.get(row["rebuilt_path"])

    def source(self, n, media_type, content, *, rebuilt=None, missing=False):
        identifier, connection = UUID(int=100+n), UUID(int=200+n)
        digest = hashlib.sha256(content).hexdigest()
        path = f"sealed/owner/{digest}"
        row = {
            "id": identifier, "kind": "attachment", "text_content": None,
            "connection_id": connection, "live_connection": connection,
            "draft": {"filename": f"file-{n}", "sha256": digest, "media_type": media_type},
            "draft_ids": [DRAFT_ID], "activity_ids": [ACTIVITY],
            "original_sha256": digest, "original_media_type": media_type,
            "source_path": path, "source_sha256": digest, "source_size_bytes": len(content),
            "legacy_size": None, "legacy_bytes": None, "legacy_sha256": None,
            "rebuilt_path": None, "rebuilt_media_type": None,
            "rebuilt_sha256": None, "rebuilt_size_bytes": None,
        }
        if not missing:
            self.storage[path] = content
        if rebuilt is not None:
            rebuilt_path = f"rebuilt/owner/{digest}"
            row.update(
                rebuilt_path=rebuilt_path, rebuilt_media_type="image/jpeg",
                rebuilt_sha256=hashlib.sha256(rebuilt).hexdigest(),
                rebuilt_size_bytes=len(rebuilt),
            )
            self.storage[rebuilt_path] = rebuilt
        self.sources[identifier] = row
        return identifier, path

    def note(self, n, content):
        identifier = UUID(int=100+n)
        self.sources[identifier] = {
            "id": identifier, "kind": "message", "text_content": content,
            "connection_id": None, "live_connection": None, "draft": None,
            "draft_ids": [DRAFT_ID], "activity_ids": [ACTIVITY], "source_sha256": None,
        }
        return identifier

    def correct(self):
        self.resolution["accepted_edit_version"] += 1
        self.activity.update(
            revision=self.activity["revision"] + 1, amount="999.00", amount_minor=99900
        )

    def mark(self, personal, inclusion):
        facts = self.resolution["business"]["facts"]
        facts["business_share"] = {
            "state": "known", "value": {"kind": "none" if personal else "all"},
            "origin": "member_set", "source_ids": [str(SOURCE)],
        }
        if inclusion is not None:
            facts["fiscal"]["include_606"] = {
                "state": "known", "value": inclusion, "origin": "member_set",
                "source_ids": [str(SOURCE)],
            }

    def query(self, sql, params=()):
        sql = " ".join(sql.split())
        if sql.startswith("select count(*)"):
            result = [{"count": 1}]
        elif sql.startswith("select id,version,state,activity_id,resolution"):
            result = [{
                "id": DRAFT_ID, "version": 2, "state": "accepted",
                "activity_id": ACTIVITY, "resolution": self.resolution,
            }]
        elif "array_agg(distinct l.draft_id)" in sql:
            result = list(self.sources.values())[:params[-1]]
        elif sql.startswith("select id,current_revision"):
            result = [{"id": ACTIVITY, "current_revision": self.activity["revision"]}]
        elif "state='accepted'" in sql and "select id," in sql:
            result = [{
                "id": DRAFT_ID, "version": self.resolution["accepted_edit_version"],
                "resolution": self.resolution,
            }]
        elif sql.startswith("select name,business_rnc"):
            result = [{"name": "Taller Ensayo", "business_rnc": "199990013"}]
        elif sql.startswith("select e.id,e.activity_id,v.version"):
            result = [{
                "id": DRAFT_ID, "activity_id": ACTIVITY, "business": self.resolution["business"],
                "version": self.resolution["accepted_edit_version"],
                "after_facts": self.fiscal.facts.model_dump(mode="json"),
                "after_dgii": self.fiscal.declaration.model_dump(mode="json"),
            }]
        elif "from public.business_document_settlements" in sql or "dgii_rnc_lookup" in sql:
            result = []
        elif "from public.financial_document_extractions d" in sql:
            if "s.id=any" in sql:
                result = [self.sources[key] for key in params[0] if key in self.sources]
            else:
                result = [self.sources[params[1]]] if params[1] in self.sources else []
        else:
            raise AssertionError(f"Unexpected query: {sql}")
        self.result = self.deepcopy(result)

    def download(self):
        return export.export_package(self.authority, self.context, self.period, self.objects)


@pytest.fixture
def export_world(monkeypatch):
    return _ExportWorld(monkeypatch)


def test_correction_during_download_reuses_unchanged_originals(export_world):
    world = export_world
    first, first_path = world.source(1, "application/pdf", b"%PDF-synthetic")
    second, second_path = world.source(2, "application/xml", b"<synthetic/>")
    world.on_read = lambda path: world.correct() if len(world.calls) == 1 else None
    files = unpack(world.download().content)
    assert json.loads(files["manifest.json"])["records"][0]["amount"] == "999.00"
    assert files[f"originals/{first}.pdf"] == b"%PDF-synthetic"
    assert files[f"originals/{second}.xml"] == b"<synthetic/>"
    assert world.calls == [first_path, second_path]


@pytest.mark.parametrize("changed", ["digest", "path", "media"])
def test_correction_with_a_changed_pointer_downloads_only_the_new_bytes(export_world, changed):
    world = export_world
    first, first_path = world.source(1, "application/pdf", b"%PDF-old")
    second, second_path = world.source(2, "application/xml", b"<unchanged/>")
    next_content = b"%PDF-new" if changed == "digest" else b"%PDF-old"
    next_type = "application/xml" if changed == "media" else "application/pdf"
    digest = hashlib.sha256(next_content).hexdigest()
    next_path = f"owner/{UUID(int=201)}/{digest}" if changed == "path" else f"sealed/owner/{digest}"

    def change(path):
        if len(world.calls) == 1:
            world.source(1, next_type, next_content)
            world.sources[first]["source_path"] = next_path
            world.storage[next_path] = next_content
            world.correct()

    world.on_read = change
    files = unpack(world.download().content)
    extension = "xml" if changed == "media" else "pdf"
    assert files[f"originals/{first}.{extension}"] == next_content
    if changed == "media":
        assert f"originals/{first}.pdf" not in files
    assert files[f"originals/{second}.xml"] == b"<unchanged/>"
    assert world.calls == [first_path, second_path, next_path]


def test_a_second_correction_still_refuses_the_package(export_world):
    from argus.domain.business.authority import ActionError

    world = export_world
    _, path = world.source(1, "application/pdf", b"%PDF-synthetic")
    world.on_read = lambda _: world.correct() if len(world.calls) == 1 else None
    world.on_lock = lambda: world.correct() if world.locks == 2 else None
    with pytest.raises(ActionError, match="stale_version"):
        world.download()
    assert world.locks == 2
    assert world.calls == [path]


@pytest.mark.parametrize("change", ["personal", "include_606"])
def test_marks_during_download_agree_in_the_sheet_and_dgii(export_world, change):
    world = export_world
    _, path = world.source(1, "application/pdf", b"%PDF-synthetic")
    if change == "include_606":
        world.mark(True, True)
    world.on_read = lambda _: world.mark(True, False if change == "include_606" else None) if len(world.calls) == 1 else None
    files = unpack(world.download().content)
    manifest = json.loads(files["manifest.json"])
    [row] = manifest["records"]
    [fiscal] = manifest["dgii"]["reconciliation"]
    assert (row["personal"], row["include_606"]) == ("yes", "no" if change == "include_606" else "")
    assert (fiscal["disposition"], fiscal["reason"]) == ("excluded", "personal")
    assert len(list(csv.DictReader(io.StringIO(files["records.csv"].decode("utf-8-sig"))))) == 0
    assert len(list(csv.DictReader(io.StringIO(files["personal.csv"].decode("utf-8-sig"))))) == 1
    assert world.calls == [path]


def test_over_source_limit_does_not_download_any_file(export_world, monkeypatch):
    world = export_world
    for n in range(3):
        world.source(n, "application/pdf", f"%PDF-{n}".encode())
    monkeypatch.setattr(export, "MAX_SOURCES", 2)
    with pytest.raises(export.ExportLimit, match="export_source_limit"):
        world.download()
    assert world.calls == []


def test_grant_checks_do_not_grow_per_file(export_world):
    world = export_world
    world.source(1, "application/pdf", b"%PDF-first")
    world.download()
    first = world.grants
    world.grants = 0
    for n in range(2, 6):
        world.source(n, "application/pdf", f"%PDF-{n}".encode())
    files = unpack(world.download().content)
    assert len(json.loads(files["manifest.json"])["sources"]) == 5
    assert world.grants == first == 4


def _mixed_sources(world):
    import base64
    from pathlib import Path

    pdf = (Path(__file__).parents[1] / "document_extraction_fixtures/statement-dop.pdf").read_bytes()
    png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGMQVDIGAACuAGcVHqFfAAAAAElFTkSuQmCC"
    )
    jpeg = base64.b64decode(
        "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAgGBgcGBQgHBwcJCQgKDBQNDAsLDBkSEw8UHRofHh0aHBwgJC4nICIsIxwcKDcp"
        "LDAxNDQ0Hyc5PTgyPC4zNDL/2wBDAQkJCQwLDBgNDRgyIRwhMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIy"
        "MjIyMjIyMjIyMjIyMjL/wAARCAABAAEDASIAAhEBAxEB/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAA"
        "AgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3ODk6"
        "Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXG"
        "x8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QAHwEAAwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREA"
        "AgECBAQDBAcFBAQAAQJ3AAECAxEEBSExBhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5"
        "OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOEhYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPE"
        "xcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwDx6iiiuo5j/9k="
    )
    world.source(1, "application/pdf", pdf)
    world.source(2, "image/png", png, rebuilt=jpeg)
    world.source(3, "application/xml", b"<synthetic/>")
    world.note(4, "A synthetic note")
    world.source(5, "application/pdf", b"%PDF-missing", missing=True)


def test_mixed_handover_keeps_the_exact_original_entries(export_world):
    world = export_world
    _mixed_sources(world)
    files = unpack(world.download().content)
    manifest = json.loads(files["manifest.json"])
    expected = [
        (101, "attachment", "file-1", "application/pdf", "pdf",
         "e0d90e2e9872986b4b4619185ce3831ea5becd70cd96262cce43f6f285bcbd0b", 1716),
        (102, "attachment", "file-2", "image/jpeg", "jpg",
         "b07a3c05f1da14de133822539829e09c05ee132dfdbf9014007d08633644dde4", 632),
        (103, "attachment", "file-3", "application/xml", "xml",
         "f379da08cfdfee02ce46babf1f01e8fb6ec369cd72859c9af098616b9749b1f3", 12),
        (104, "message", None, None, "txt",
         "766c9462394c97f5822269ee36a72aa40688d738579eaf7dd088d1934aee3021", 16),
        (105, "attachment", "file-5", "application/pdf", None, None, None),
    ]
    entries = []
    for n, kind, name, media, suffix, digest, size in expected:
        identifier = str(UUID(int=n))
        path = f"originals/{identifier}.{suffix}" if suffix else None
        entry = {
            "source_id": identifier, "draft_ids": [str(DRAFT_ID)],
            "activity_ids": [str(ACTIVITY)], "kind": kind,
            "original_filename": name, "media_type": media, "file": path,
            "sha256": digest, "availability": "included" if suffix else "unavailable",
        }
        if size is not None:
            entry["size_bytes"] = size
            assert hashlib.sha256(files[path]).hexdigest() == digest
        entries.append(entry)
    assert manifest["sources"] == entries
    assert not manifest["evidence_complete"]
    assert set(files) == {
        *(entry["file"] for entry in entries if entry["file"]),
        "records.csv", "personal.csv", "records.xlsx", "unresolved.csv", "manifest.json",
    }
    for path, digest in manifest["files"].items():
        assert hashlib.sha256(files[path]).hexdigest() == digest
