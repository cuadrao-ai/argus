"""Compare one hosted service's live settings with the manifest.

Staging is the default. ``--environment production`` compares the production
service of the same label with the manifest's production rules.

The token comes from the environment at run time. Output is names and
non-secret values. A secret is present or missing and is never printed.
The command does not write.
"""

from __future__ import annotations

import argparse
import re
import sys
from typing import Any, Callable

from loguru import logger
from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from scripts.ops.staging_env import (
    REPO_ROOT,
    SECRETISH_NAME,
    SECRETISH_VALUE,
    STAGING_IDS,
    ManifestError,
    RenderError,
    entries_for,
    load_manifest,
    read_live,
    rule_for,
    staging_entries,
    staging_services,
)

TOKEN_ENV = "RENDER_API_KEY"
# .github/argus-env.sh owns the production service ids, and the release audit
# reads the same names.
PRODUCTION_IDS_FILE = REPO_ROOT / ".github" / "argus-env.sh"
PRODUCTION_ID_NAMES = {
    "api": "ARGUS_PRIVATE_LAUNCH_API_SERVICE_ID",
    "web": "CUADRAO_PRIVATE_LAUNCH_APP_SERVICE_ID",
    "documents_worker": "CUADRAO_PRIVATE_LAUNCH_DOCUMENTS_WORKER_SERVICE_ID",
}


def production_service_id(label: str) -> str:
    try:
        text = PRODUCTION_IDS_FILE.read_text()
    except OSError as exc:
        raise ManifestError(
            f"cannot read the production service ids: {type(exc).__name__}"
        ) from None
    return production_service_id_in(text, label)


def production_service_id_in(text: str, label: str) -> str:
    """Read one production service id from the text of the ids file."""

    name = PRODUCTION_ID_NAMES[label]
    found = re.findall(rf'^{name}="(srv-[a-z0-9]+)"$', text, re.MULTILINE)
    if len(found) != 1:
        raise ManifestError(f"{name} needs exactly one service id")
    return found[0]


def production_target(service: dict[str, Any], service_id: str) -> dict[str, Any]:
    """The production rules of one service, in the shape ``compare`` reads."""

    entries: list[dict[str, Any]] = []
    not_set: list[dict[str, str]] = []
    for entry in entries_for(service, "production"):
        rule = rule_for(entry, "production", service)
        if rule.mode == "not_set":
            not_set.append({"name": entry["name"]})
            continue
        wanted = {"name": entry["name"], "kind": entry["kind"], "optional": rule.optional}
        if rule.mode == "value":
            wanted["value"] = rule.text
        entries.append(wanted)
    return {
        "service_id": service_id,
        "service_name": service["production"]["service_name"],
        "entries": entries,
        "remove": not_set,
        "hold": [],
    }


def compare(service: dict[str, Any], live: dict[str, str]) -> list[str]:
    """Lines of agreement and drift. A drift line starts with ``drift``."""

    lines: list[str] = []
    known: set[str] = set()
    for entry in staging_entries(service):
        name = entry["name"]
        known.add(name)
        secret = entry.get("kind") != "plain" or SECRETISH_NAME.search(name) is not None
        present = name in live
        if secret or "value" not in entry:
            if entry.get("optional") and not present:
                lines.append(f"ok {name} absent")
            elif present:
                lines.append(f"ok {name} present")
            else:
                lines.append(f"drift {name} missing")
            continue
        expected = str(entry["value"])
        if not present:
            lines.append(f"drift {name} expected={expected} actual=missing")
            continue
        actual = live[name]
        if actual == expected:
            lines.append(f"ok {name}={expected}")
        elif SECRETISH_VALUE.search(actual):
            lines.append(f"drift {name} expected={expected} actual=<redacted>")
        else:
            lines.append(f"drift {name} expected={expected} actual={actual}")
    for removal in service.get("remove", []):
        known.add(removal["name"])
        if removal["name"] in live:
            lines.append(f"drift {removal['name']} extra")
    for hold in service.get("hold", []):
        known.add(hold["name"])
    for name in sorted(set(live) - known):
        lines.append(f"drift {name} extra")
    return lines


def drifted(lines: list[str]) -> bool:
    return any(line.startswith("drift ") for line in lines)


def _write_report(line: str) -> None:
    sys.stdout.write(f"{line}\n")


def run(
    argv: list[str],
    client_factory: Callable[[str], Any] | None = None,
    out: Callable[[str], None] = _write_report,
) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("service", choices=list(STAGING_IDS))
    parser.add_argument(
        "--environment", choices=["staging", "production"], default="staging"
    )
    parser.add_argument("--token-env", default=TOKEN_ENV)
    args = parser.parse_args(argv)

    class TokenSettings(BaseSettings):
        model_config = SettingsConfigDict(case_sensitive=True, env_file=None)
        token: SecretStr = Field(default=SecretStr(""), validation_alias=args.token_env)

    token = TokenSettings().token.get_secret_value()
    if not token:
        logger.error("{} is not set", args.token_env)
        return 2
    try:
        manifest = load_manifest()
        if args.environment == "production":
            service = manifest["services"][args.service]
            target = production_target(service, production_service_id(args.service))
        else:
            service = target = staging_services(manifest)[args.service]
        client = (client_factory or _client)(token)
        live = read_live(client, target)
    except (RenderError, ManifestError):
        logger.error(
            "Could not compare {} settings. Check the manifest and read-only access.",
            args.environment,
        )
        return 2
    lines = compare(target, live)
    secrets = {token} | {
        live[entry["name"]]
        for entry in service["entries"]
        if entry.get("kind") != "plain" and live.get(entry["name"])
    }
    for line in lines:
        for secret in sorted(secrets, key=len, reverse=True):
            line = line.replace(secret, "<redacted>")
        out(line)
    return 1 if drifted(lines) else 0


def _client(token: str) -> Any:
    from scripts.ops.staging_env import HttpRenderClient

    return HttpRenderClient(token)


def main() -> int:
    return run(sys.argv[1:])


if __name__ == "__main__":
    raise SystemExit(main())
