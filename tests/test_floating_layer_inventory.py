"""The browser interaction table tracks new floating UI owners."""

from pathlib import Path

import pytest

from scripts.check_floating_layer_inventory import SPEC, problems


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
    owner = "web/components/NewLayer.tsx"
    write(tmp_path, SPEC, "const cases = [];")
    write(tmp_path, owner, tsx)
    assert problems(tmp_path) == [f"{owner}: floating UI missing from {SPEC} (add an owner case)"]

    write(tmp_path, SPEC, f'const cases = [{{ owner: "{owner}", markers: 1 }}];')
    assert problems(tmp_path) == []


def test_stale_owner_path_fails(tmp_path):
    owner = "web/components/DeletedLayer.tsx"
    write(tmp_path, SPEC, f'const cases = [{{ owner: "{owner}" }}];')
    assert problems(tmp_path) == [f"{owner}: stale owner path in {SPEC}"]


def test_named_existing_exceptions_do_not_exempt_new_neighbors(tmp_path):
    held = "web/components/settings/WhatsAppHeldFiles.tsx"
    other = "web/components/settings/NewPicker.tsx"
    write(tmp_path, SPEC, "const cases = [];")
    write(tmp_path, held, '<ul role="listbox" />')
    write(tmp_path, other, '<ul role="listbox" />')
    assert problems(tmp_path) == [f"{other}: floating UI missing from {SPEC} (add an owner case)"]

@pytest.mark.parametrize(
    ("path", "table", "legacy"),
    [
        ("web/components/settings/WhatsAppHeldFiles.tsx", "", True),
        ("web/components/ExistingCalendar.tsx", "const cases = [{ owner: %r, markers: 1 }];",
         False),
    ],
)
def test_existing_owner_does_not_cover_a_second_overlay(tmp_path, path, table, legacy):
    write(tmp_path, SPEC, table % path if table else "const cases = [];")
    original = '<ul role="listbox" />'
    write(tmp_path, path, original)
    assert problems(tmp_path) == []

    write(tmp_path, path, original + '<div role="dialog" />')
    assert problems(tmp_path) == [
        f"{path}: found 2 floating markers, allowed 1; "
        "add browser coverage for the new layer and declare its marker budget"
    ]
    if not legacy:
        write(tmp_path, SPEC, f'const cases = [{{ owner: "{path}", markers: 2 }}];')
        assert problems(tmp_path) == []


def test_an_owner_reference_does_not_replace_the_markers_budget(tmp_path):
    owner = "web/components/NewLayer.tsx"
    write(tmp_path, SPEC, f'const cases = [{{ owners: ["{owner}"] }}];')
    write(tmp_path, owner, '<div role="dialog" />')
    assert problems(tmp_path) == [
        f"{owner}: floating UI missing from {SPEC} (declare markers beside an owner row)"
    ]
