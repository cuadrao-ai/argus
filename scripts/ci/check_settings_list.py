from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from scripts.ci.settings_reads import SettingsReads, read_settings  # noqa: E402

LIST_PATH = "scripts/ops/settings_list.json"
KINDS = frozenset({"switch", "secret", "URL", "limit"})


class ListError(Exception):
    """The settings list cannot be read."""


@dataclass(frozen=True)
class Setting:
    name: str
    kind: str
    removal_issue: int | None


def load_list(path: Path) -> list[Setting]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ListError(f"Cannot read the settings list: {type(exc).__name__}") from None
    return load_text(text)


def load_text(text: str) -> list[Setting]:
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ListError(f"Cannot read the settings list: {type(exc).__name__}") from None
    if not isinstance(raw, dict) or not isinstance(raw.get("settings"), list):
        raise ListError("The settings list has no settings array.")
    settings: list[Setting] = []
    seen: set[str] = set()
    for item in raw["settings"]:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str) or not item["name"]:
            raise ListError("A settings list entry has no name.")
        name = item["name"]
        if name in seen:
            raise ListError(f"{name} is listed twice.")
        seen.add(name)
        kind = item.get("kind")
        if kind not in KINDS:
            raise ListError(f"{name} kind is not switch, secret, URL, or limit.")
        removal = item.get("removal_issue")
        if kind == "switch":
            if not isinstance(removal, int) or isinstance(removal, bool) or removal < 1:
                raise ListError(f"{name} is a switch with no removal issue.")
        elif removal is not None:
            raise ListError(f"{name} is not a switch and has a removal issue.")
        settings.append(
            Setting(
                name=name,
                kind=kind,
                removal_issue=removal if kind == "switch" else None,
            )
        )
    return settings


def compare(read: SettingsReads, settings: list[Setting]) -> list[str]:
    listed = {setting.name for setting in settings}
    failures: list[str] = []
    # Operator reads keep listed settings live, but CI metadata is not app config.
    for name in sorted(read.application - listed):
        failures.append(f"{name} is read and is not in the settings list.")
    for name in sorted(listed - (read.application | read.scripts)):
        failures.append(f"{name} is in the settings list and nothing reads it.")
    return failures


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check the settings list against code.")
    parser.add_argument("--root", type=Path, default=None)
    args = parser.parse_args(argv)
    root = args.root if args.root is not None else Path(__file__).resolve().parents[2]
    try:
        settings = load_list(root / LIST_PATH)
        failures = compare(read_settings(root), settings)
    except ListError as exc:
        print(exc, file=sys.stderr)
        return 1
    if failures:
        print("\n".join(failures), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
