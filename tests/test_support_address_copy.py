"""Both apps import the one support-address package. No build copies it."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = "shared/cuadrao_shared/support_contact.json"
PACKAGE_IMPORT = "@cuadrao/shared/support-contact.json"
APP = "w" + "eb"
SITE = "mark" + "eting"
READERS = {
    APP: "lib/support-email.ts",
    SITE: "lib/email/account-layout.ts",
}
GENERATORS = (
    "scripts/emails/sync-layout.mjs",
    "scripts/emails/sync-business-closed.ts",
    "scripts/emails/sync-business-invite.ts",
    "scripts/emails/sync-business-transfer.ts",
    "scripts/emails/sync-existing-account.ts",
)


def test_each_app_declares_the_shared_package() -> None:
    manifest = json.loads((ROOT / "shared" / "package.json").read_text(encoding="utf-8"))
    assert manifest["name"] == "@cuadrao/shared"
    assert manifest["exports"]["./support-contact.json"].endswith("support_contact.json")
    for app in READERS:
        package = json.loads((ROOT / app / "package.json").read_text(encoding="utf-8"))
        assert package["dependencies"]["@cuadrao/shared"] == "file:../shared"
        assert "link-shared-package.mjs" in package["scripts"]["postinstall"]


def test_apps_import_the_package_instead_of_a_build_copy() -> None:
    for app, reader in READERS.items():
        text = (ROOT / app / reader).read_text(encoding="utf-8")
        assert PACKAGE_IMPORT in text
        assert "support-contact.local.json" not in text
        package = json.loads((ROOT / app / "package.json").read_text(encoding="utf-8"))
        scripts = " ".join(package["scripts"].values())
        assert "copy-support-address" not in scripts
        assert not (ROOT / app / "scripts" / "copy-support-address.mjs").exists()


def _link_shared_package() -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["node", "shared/link-shared-package.mjs"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


def test_email_generators_check_without_the_copied_json(tmp_path: Path) -> None:
    site_package = ROOT.joinpath(SITE, "node_modules", "@cuadrao")
    if site_package.exists() or site_package.is_symlink():
        site_package.rename(tmp_path / "marketing-cuadrao")
    copies = []
    for app, relative in (
        (APP, "lib/support-contact.local.json"),
        (SITE, "lib/email/support-contact.local.json"),
    ):
        path = ROOT / app / relative
        if path.exists():
            dest = tmp_path / f"{app}-copy.json"
            path.rename(dest)
            copies.append((path, dest))
    try:
        linked = _link_shared_package()
        assert linked.returncode == 0, linked.stderr
        installed = ROOT.joinpath(APP, "node_modules", "@cuadrao", "shared")
        assert installed.is_symlink()
        assert installed.resolve() == (ROOT / "shared").resolve()
        if site_package.exists() or site_package.is_symlink():
            site_package.rename(tmp_path / "site-link")
        for generator in GENERATORS:
            checked = subprocess.run(
                ["bun", "--no-env-file", generator, "--check"],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            assert checked.returncode == 0, f"{generator}\n{checked.stderr}"
    finally:
        for path, dest in copies:
            dest.rename(path)
        restored = _link_shared_package()
        assert restored.returncode == 0, restored.stderr


def test_the_old_support_file_path_stays_in_history() -> None:
    old = "argus_display_contract/" + "support_contact.json"
    found = subprocess.run(
        ["git", "grep", "-l", "-I", "--fixed-strings", old],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert found.returncode in (0, 1), found.stderr
    live = [
        path
        for path in found.stdout.splitlines()
        if not path.startswith(("docs/archive/", "docs/reports/"))
    ]
    assert live == []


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
        "src/argus/domain/access_approval_email.generated.json",
        "src/argus/domain/existing_account_email.generated.json",
    }
