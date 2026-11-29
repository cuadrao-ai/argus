"""The brand name has one source. Each app copies it during its own build."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = "shared/cuadrao_shared/brand.json"
DESCRIPTION = (
    "Estamos construyendo Cuadrao para reunir los gastos y documentos de tu negocio. "
    "Desde el recibo que llega hasta el registro que revisas y aceptas."
)


def test_brand_name_comes_from_the_shared_file() -> None:
    source = json.loads((ROOT / SOURCE).read_text(encoding="utf-8"))
    assert source == {"name": "Cuadrao"}
    app = ROOT.joinpath("web", "lib", "app-brand.ts").read_text(encoding="utf-8")
    assert "brand.local.json" in app
    assert "page-metadata.ts" not in app
    assert DESCRIPTION in app
    page = ROOT.joinpath(
        "marketing", "app", "[locale]", "[[...slug]]", "page.tsx"
    ).read_text(encoding="utf-8")
    assert 'siteName: "Cuadrao"' not in page
    assert 'applicationName: "Cuadrao"' not in page
    links = (ROOT / "scripts" / "cross_folder_links.json").read_text(encoding="utf-8")
    assert "Brand name and copied app description" not in links


def test_each_app_copies_the_brand_name_inside_its_root() -> None:
    for app in ("web", "marketing"):
        script = (ROOT / app / "scripts" / "copy-support-address.mjs").read_text(
            encoding="utf-8"
        )
        assert "brand.json" in script
        ignore = (ROOT / app / ".gitignore").read_text(encoding="utf-8")
        assert "brand.local.json" in ignore
        destination = f"{app}/lib/brand.local.json"
        tracked = set(
            subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT)
            .decode()
            .split("\0")
        )
        assert destination not in tracked
        ignored = subprocess.run(
            ["git", "check-ignore", "-q", "--", destination],
            cwd=ROOT,
            check=False,
        )
        assert ignored.returncode == 0
