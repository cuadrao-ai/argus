from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from scripts.ci.settings_reads import read_settings  # noqa: E402

LIST_PATH = "scripts/ops/settings_list.json"
KINDS = frozenset({"switch", "secret", "URL", "limit"})
ON = frozenset({"1", "true", "yes", "on"})
NEW_FLAG = "new-flag"


class ListError(Exception):
    """The settings list or the pull request event cannot be read."""


@dataclass(frozen=True)
class Rule:
    kind: str
    value: str | None = None
    copy_from: str | None = None


@dataclass(frozen=True)
class Setting:
    name: str
    aliases: tuple[str, ...]
    kind: str
    staging: Rule
    production: Rule
    removal_issue: int | None


def _rule(raw: object, label: str) -> Rule:
    if not isinstance(raw, dict) or not raw:
        raise ListError(f"{label} is missing a rule.")
    kind = raw.get("rule")
    if not isinstance(kind, str) or not kind.strip():
        raise ListError(f"{label} is missing a rule.")
    value = raw.get("value")
    if value is not None and not isinstance(value, (str, bool, int)):
        raise ListError(f"{label} has a value that is not a string.")
    text = None if value is None else str(value).lower() if isinstance(value, bool) else str(value)
    copy_from = raw.get("copy_from")
    if copy_from is not None and not isinstance(copy_from, str):
        raise ListError(f"{label} has a copy_from that is not a string.")
    return Rule(kind=kind, value=text, copy_from=copy_from)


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
        aliases = item.get("aliases", [])
        if not isinstance(aliases, list) or not all(isinstance(alias, str) and alias for alias in aliases):
            raise ListError(f"{name} has aliases that are not names.")
        kind = item.get("kind")
        if kind not in KINDS:
            raise ListError(f"{name} kind is not switch, secret, URL, or limit.")
        for listed in (name, *aliases):
            if listed in seen:
                raise ListError(f"{listed} is listed twice.")
            seen.add(listed)
        removal = item.get("removal_issue")
        if kind == "switch":
            if not isinstance(removal, int) or isinstance(removal, bool) or removal < 1:
                raise ListError(f"{name} is a switch with no removal issue.")
        elif removal is not None:
            raise ListError(f"{name} is not a switch and has a removal issue.")
        try:
            staging = _rule(item.get("staging"), f"{name} staging")
            production = _rule(item.get("production"), f"{name} production")
        except ListError as exc:
            if kind == "switch" and "production" in str(exc):
                raise ListError(f"{name} is a switch with no production rule.") from None
            raise
        settings.append(
            Setting(
                name=name,
                aliases=tuple(aliases),
                kind=kind,
                staging=staging,
                production=production,
                removal_issue=removal if kind == "switch" else None,
            )
        )
    return settings


def _on(rule: Rule) -> bool:
    return rule.kind == "value" and isinstance(rule.value, str) and rule.value.strip().lower() in ON


def compare(
    read: set[str],
    settings: list[Setting],
    *,
    base_switches: int | None,
    labels: frozenset[str],
) -> tuple[list[str], list[str]]:
    """Failures and warnings. ``base_switches`` is None when there is no base list."""

    listed: dict[str, Setting] = {}
    for setting in settings:
        listed[setting.name] = setting
        for alias in setting.aliases:
            listed[alias] = setting
    failures: list[str] = []
    for name in sorted(read - listed.keys()):
        failures.append(f"{name} is read and is not in the settings list.")
    for name in sorted(set(listed) - read):
        failures.append(f"{name} is in the settings list and nothing reads it.")
    warnings: list[str] = []
    switches = 0
    for setting in settings:
        if setting.kind != "switch":
            continue
        switches += 1
        if _on(setting.staging) and _on(setting.production):
            warnings.append(
                f"{setting.name} is on in staging and production. "
                "Its removal issue should delete it."
            )
    if base_switches is not None and switches > base_switches and NEW_FLAG not in labels:
        failures.append(
            f"Switch count rose from {base_switches} to {switches} "
            "without the new-flag label."
        )
    return failures, warnings


def _event() -> dict[str, object] | None:
    raw_path = os.environ.get("GITHUB_EVENT_PATH", "").strip()
    if not raw_path:
        return None
    try:
        payload = json.loads(Path(raw_path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ListError(f"Cannot read the pull request event: {type(exc).__name__}") from None
    if not isinstance(payload, dict):
        raise ListError("The event has no pull request.")
    return payload


def _labels(event: dict[str, object] | None) -> frozenset[str]:
    if event is None:
        return frozenset()
    request = event.get("pull_request")
    if not isinstance(request, dict):
        return frozenset()
    raw = request.get("labels") or []
    if not isinstance(raw, list):
        raise ListError("The event labels are not a list.")
    names: set[str] = set()
    for item in raw:
        if isinstance(item, dict) and isinstance(item.get("name"), str) and item["name"]:
            names.add(item["name"])
    return frozenset(names)


def _pull_request(event: dict[str, object] | None) -> bool:
    return isinstance(event, dict) and isinstance(event.get("pull_request"), dict)


def _base_text(root: Path, sha: str) -> str | None:
    commit = subprocess.run(
        ["git", "cat-file", "-e", f"{sha}^{{commit}}"],
        cwd=root,
        capture_output=True,
    )
    if commit.returncode != 0:
        raise ListError("Cannot read the base commit.")
    shown = subprocess.run(
        ["git", "show", f"{sha}:{LIST_PATH}"],
        cwd=root,
        capture_output=True,
    )
    if shown.returncode != 0:
        return None
    return shown.stdout.decode("utf-8")


def _switch_count(settings: list[Setting]) -> int:
    return sum(1 for setting in settings if setting.kind == "switch")


def base_switches(root: Path, base_list: Path | None) -> int | None:
    """How many switches the base has. None when this list is new."""

    if base_list is not None:
        return _switch_count(load_list(base_list))
    event = _event()
    if not _pull_request(event):
        return None
    sha = os.environ.get("PR_BASE_SHA", "").strip()
    if not sha:
        raise ListError("Cannot read the base commit.")
    text = _base_text(root, sha)
    if text is None:
        return None
    return _switch_count(load_text(text))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check the settings list against code.")
    parser.add_argument("--root", type=Path, default=None)
    parser.add_argument("--base-list", type=Path, default=None)
    args = parser.parse_args(argv)
    root = args.root if args.root is not None else Path(__file__).resolve().parents[2]
    try:
        settings = load_list(root / LIST_PATH)
        event = _event()
        failures, warnings = compare(
            set(read_settings(root)),
            settings,
            base_switches=base_switches(root, args.base_list),
            labels=_labels(event),
        )
    except ListError as exc:
        print(exc, file=sys.stderr)
        return 1
    for warning in warnings:
        print(f"::warning::{warning}")
    if failures:
        print("\n".join(failures), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
