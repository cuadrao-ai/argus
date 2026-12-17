import pytest
from argus.domain.business.receipts import record_title


@pytest.mark.parametrize(
    ("counterparty", "filename", "title", "is_file"),
    [
        (None, "a" * 64 + ".pdf", "a" * 64 + ".pdf", True),
        ("same.pdf", "same.pdf", "same.pdf", False),
        ("", "short.pdf", "short.pdf", True),
        (None, None, None, False),
    ],
)
def test_record_title_carries_its_actual_source(counterparty, filename, title, is_file):
    assert record_title(counterparty, filename) == {
        "title": title,
        "title_is_file_name": is_file,
    }
