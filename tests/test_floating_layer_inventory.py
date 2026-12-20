"""The browser interaction table tracks new floating UI owners."""

from pathlib import Path

import pytest

from scripts.check_floating_layer_inventory import SPEC, problems

COMPONENTS = Path("web") / "components"


def write(root: Path, path: str, content: str) -> None:
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content)


@pytest.mark.parametrize(
    "tsx",
    [
        '<div role="menu" />',
        '<div role={panel ? "dialog" : "region"} />',
        '<section popover="manual" />',
        'createPortal(<div />, document.body)',
        '<FloatingLayer open={open} />',
        '<div className="absolute top-full mt-2" />',
    ],
)
def test_new_layer_requires_a_browser_case(tmp_path, tsx):
    owner = (COMPONENTS / "NewLayer.tsx").as_posix()
    write(tmp_path, SPEC, "const cases = [];")
    write(tmp_path, owner, tsx)
    assert problems(tmp_path) == [f"{owner}: floating UI missing from {SPEC} (add an owner case)"]

    write(tmp_path, SPEC, f'const cases = [{{ owner: "{owner}", markers: 1 }}];')
    assert problems(tmp_path) == []


def test_stale_owner_path_fails(tmp_path):
    owner = (COMPONENTS / "DeletedLayer.tsx").as_posix()
    write(tmp_path, SPEC, f'const cases = [{{ owner: "{owner}" }}];')
    assert problems(tmp_path) == [f"{owner}: stale owner path in {SPEC}"]


def test_named_existing_exceptions_do_not_exempt_new_neighbors(tmp_path):
    held = (COMPONENTS / "settings/WhatsAppHeldFiles.tsx").as_posix()
    other = (COMPONENTS / "settings/NewPicker.tsx").as_posix()
    write(tmp_path, SPEC, "const cases = [];")
    write(tmp_path, held, '<ul role="listbox" />')
    write(tmp_path, other, '<ul role="listbox" />')
    assert problems(tmp_path) == [f"{other}: floating UI missing from {SPEC} (add an owner case)"]

@pytest.mark.parametrize(
    ("path", "table", "legacy"),
    [
        ((COMPONENTS / "settings/WhatsAppHeldFiles.tsx").as_posix(), "", True),
        ((COMPONENTS / "ExistingCalendar.tsx").as_posix(), "const cases = [{ owner: %r, markers: 1 }];",
         False),
    ],
)
def test_existing_owner_does_not_cover_a_second_overlay(tmp_path, path, table, legacy):
    write(tmp_path, SPEC, table % path if table else "const cases = [];")
    original = ('<ul role="listbox" className={cn("absolute", "top-full")} />'
                if legacy else '<ul role="listbox" />')
    write(tmp_path, path, original)
    assert problems(tmp_path) == []

    write(tmp_path, path, original + '<div role="dialog" />')
    assert problems(tmp_path) == [
        f"{path}: found {3 if legacy else 2} floating markers, allowed {2 if legacy else 1}; "
        "add browser coverage for the new layer and declare its marker budget"
    ]
    if not legacy:
        write(tmp_path, SPEC, f'const cases = [{{ owner: "{path}", markers: 2 }}];')
        assert problems(tmp_path) == []


def test_an_owner_reference_does_not_replace_the_markers_budget(tmp_path):
    owner = (COMPONENTS / "NewLayer.tsx").as_posix()
    write(tmp_path, SPEC, f'const cases = [{{ owners: ["{owner}"] }}];')
    write(tmp_path, owner, '<div role="dialog" />')
    assert problems(tmp_path) == [
        f"{owner}: floating UI missing from {SPEC} (declare markers beside an owner row)"
    ]


@pytest.mark.parametrize(
    ("suffix", "source"),
    [
        ("tsx", '<div className={`absolute top-full ${enabled ? "on" : ""}`} />'),
        ("tsx", '<div className={cn("top-full", open && "absolute")} />'),
        ("tsx", 'const ROLE = "dialog"; export const Layer = () => <div role={ROLE} />;'),
        ("ts", 'export const Layer = () => createElement("section", { role: "menu" });'),
        ("tsx", '<div aria-modal="true" className="fixed inset-0" />'),
    ],
    ids=["template", "cn", "role-constant", "typescript", "roleless-modal"],
)
def test_floating_layer_discovery_forms(tmp_path, suffix, source):
    owner = (Path("web") / "components" / f"NewSurface.{suffix}").as_posix()
    write(tmp_path, SPEC, "const cases = [];")
    write(tmp_path, owner, source)
    assert problems(tmp_path) == [f"{owner}: floating UI missing from {SPEC} (add an owner case)"]
