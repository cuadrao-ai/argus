"""Each app copies the one support-address file during its own build."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = "shared/cuadrao_shared/support_contact.json"
RELATIVE = {
    "web": "lib/support-contact.local.json",
    "marketing": "lib/email/support-contact.local.json",
}


def _destination(app: str) -> str:
    return f"{app}/{RELATIVE[app]}"


def test_each_app_declares_the_shared_package() -> None:
    manifest = json.loads((ROOT / "shared" / "package.json").read_text(encoding="utf-8"))
    assert manifest["name"] == "@cuadrao/shared"
    for app in RELATIVE:
        package = json.loads((ROOT / app / "package.json").read_text(encoding="utf-8"))
        assert package["dependencies"]["@cuadrao/shared"] == "file:../shared"


def test_each_app_copies_the_support_address_inside_its_root() -> None:
    for app in RELATIVE:
        package = json.loads((ROOT / app / "package.json").read_text(encoding="utf-8"))
        prebuild = package["scripts"]["prebuild"]
        assert "copy-support-address.mjs" in prebuild
        script = ROOT / app / "scripts" / "copy-support-address.mjs"
        assert script.is_file()
        text = script.read_text(encoding="utf-8")
        assert "support_contact.json" in text
        assert RELATIVE[app].rsplit("/", 1)[-1] in text
        ignore = (ROOT / app / ".gitignore").read_text(encoding="utf-8")
        assert RELATIVE[app].rsplit("/", 1)[-1] in ignore


def test_support_address_copies_are_not_committed() -> None:
    tracked = set(
        subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT)
        .decode()
        .split("\0")
    )
    for destination in map(_destination, RELATIVE):
        assert destination not in tracked
        check = subprocess.run(
            ["git", "check-ignore", "-q", "--", destination],
            cwd=ROOT,
            check=False,
        )
        assert check.returncode == 0


def test_committed_support_address_string_has_one_configuration_source() -> None:
    address = json.loads((ROOT / SOURCE).read_text(encoding="utf-8"))["email"]
    found = subprocess.run(
        [
            "git",
            "grep",
            "-l",
            "-I",
            "--fixed-strings",
            address,
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert found.returncode in (0, 1), found.stderr
    holders = set(found.stdout.splitlines())
    assert SOURCE in holders
    unexpected = {
        path
        for path in holders
        if path != SOURCE and not _already_names_the_mailbox(path)
    }
    assert unexpected == set()


def _already_names_the_mailbox(path: str) -> bool:
    """Legal text, docs, tests, and rendered mail already name this mailbox.

    They are not a second configuration source. A new path fails the check.
    """

    app = "web"
    site = "marketing"
    if path.startswith(
        (
            "docs/",
            "tests/",
            f"{app}/__tests__/",
            f"{site}/__tests__/",
            f"{site}/e2e/",
            f"{site}/content/",
            ".agent/",
        )
    ):
        return True
    return path in {
        f"{site}/components/legal-page.tsx",
        f"{site}/components/site-copy.ts",
        "scripts/ops/staging_env_manifest.json",
        "src/argus/domain/business/business_closed_email.generated.json",
        "src/argus/domain/business/business_invite_email.generated.json",
        "src/argus/domain/business/business_transfer_email.generated.json",
        "src/argus/domain/existing_account_email.generated.json",
    }
