"""Copy the words the Registros file uses from the web locales.

The locale owns the words. The server reads this generated copy from the shared
package so the file says what the screen says, and the web locale lint counts its
paths as read. Run with --check in CI to prove they agree.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from argus.domain.business.missing_reasons import REASONS
from argus.domain.business.reporting_columns import COLUMN_LABELS, CURRENCY_LABEL

ROOT = Path(__file__).resolve().parents[1]
LOCALES = ROOT / "web" / "public" / "locales"
LANGUAGES = ("es-419", "en")
TARGET = ROOT / "shared" / "cuadrao_shared" / "records_file_words.generated.json"
#: Columns and missing reasons own their locale paths.
PATHS = (
    *sorted(COLUMN_LABELS | {CURRENCY_LABEL}),
    *sorted({reason.words for reason in REASONS.values() if not reason.bandeja_only}),
    "business.dgii.option.category",
    "business.dgii.option.payment_method",
    "business.dossier.standing.missing",
    "business.export.filename",
    "business.export.form_no_aplica",
    "business.transactions.layout.overview.purchases",
    "business.transactions.layout.overview.sales",
    "business.transactions.layout.workflow.not_ready",
    "common.no",
    "common.yes",
)


def locale_words(language: str) -> dict[str, str | dict[str, str]]:
    locale = json.loads((LOCALES / language / "common.json").read_text(encoding="utf-8"))
    words = {}
    for path in PATHS:
        value = locale
        for part in path.split("."):
            value = value[part]
        words[path] = value
    return words


def build() -> str:
    words = {language: locale_words(language) for language in LANGUAGES}
    # A refused edit can name a reason the saved record does not yet have.
    words["reason_paths"] = {code: reason.words for code, reason in REASONS.items()}
    return json.dumps(words, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    expected = build()
    if parser.parse_args().check:
        if TARGET.read_text(encoding="utf-8") != expected:
            sys.stderr.write(f"{TARGET} is stale; run {Path(__file__).name}\n")
            return 1
        return 0
    TARGET.write_text(expected, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
