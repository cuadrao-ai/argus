from pathlib import Path

import yaml

from scripts.publish_message_shapes import render_document

ROOT = Path(__file__).resolve().parents[1]


def test_saved_message_shape_record_matches_the_storage_model() -> None:
    document = (ROOT / "docs/message-shapes.md").read_text()
    assert render_document(document) == document


def test_retired_transcript_has_no_published_response_model() -> None:
    document = yaml.safe_load((ROOT / "docs/api/openapi.yaml").read_text())
    assert "Message" not in document["components"]["schemas"]
    assert "PaginatedMessages" not in document["components"]["schemas"]
