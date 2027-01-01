"""Require each floating UI owner to join the browser interaction table."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = "web/e2e/floating-layers.spec.ts"
ROLE = r"(?:alertdialog|combobox|dialog|listbox|menu|tooltip)"
CANDIDATE = re.compile(
    rf"""\brole\s*(?:=|:)\s*(?:["']{ROLE}["']|\{{[^}}\n]*["']{ROLE}["'])"""
    r"""|\brole\s*=\s*\{\s*[A-Z_$][A-Z0-9_$]*\s*\}"""
    r"""|(?<!\[)\baria-modal\s*[:=]\s*(?:["']true["']|\{\s*true\s*\}|true\b)"""
    r"""|\bpopover\s*=|\bshowPopover\s*\(|\bcreatePortal\s*\("""
    r"""|</?(?:FloatingLayer|Popover|DropdownMenu)(?:\.|\b)"""
)
CLASS_VALUE = re.compile(r"""\bclassName\s*[:=]\s*(?=[{"'`])""")
CLASS_TOKEN = re.compile(
    r"""(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')|`(?:\\.|[^`\\])*`|[{}]""",
    re.DOTALL,
)
ABSOLUTE = re.compile(r"(?<![\w-])absolute(?![\w-])")
FULL_EDGE = re.compile(r"(?<![\w-])(?:top|bottom)-full(?![\w-])")

SINGLE_OWNER = re.compile(r"""\bowner\s*:\s*["'](web/[^"'\n]+)["'](?:\s*,\s*markers\s*:\s*(\d+))?""")
MANY_OWNERS = re.compile(r"\bowners\s*:\s*\[([^\]]*)\]", re.DOTALL)
PATH = re.compile(r"""["'](web/[^"'\n]+)["']""")

# Existing surfaces with independent layers are tracked explicitly until migrated.
# Non-floating exceptions use a portal for docking/decoration or a role for in-flow content.
EXCEPTIONS = {
    **{
        f"web/app/design-workspace/{owner}.tsx": (count, "Design-only preview")
        for owner, count in (
            ("AccessRolePicker", 4),
            ("CreateBusinessPreview", 2),
            ("InvitationPreviewModal", 2),
            ("WorkspaceSetupPreview", 3),
        )
    },
    "web/components/business-app/BusinessPanel.tsx": (1, "Moves one mounted record between its frames, not a floating layer"),
    "web/components/business-app/ReceiptUploadIsland.tsx": (1, "Finds an existing dialog; no new layer"),
    "web/components/business-app/foundation/ToastViewport.tsx": (1, "Result deck, not an interactive overlay"),
    "web/components/business-app/record-tray.tsx": (2, "Docks ordinary content in an existing drawer"),
    "web/components/business-app/transacciones/RecordsExportPanel.tsx": (2, "Uses the existing dialog shell"),
    "web/components/sidebar/profileMenuPlacement.ts": (1, "Placement classes for the profile menu"),
    "web/components/ui/useFloatingLayer.ts": (1, "Native top-layer primitive, covered through its callers"),
    "web/components/ui/withViewportPortal.tsx": (1, "Transport for existing sheets/dialogs, not an overlay"),
}

# Independent anchored layers deferred by the migration limit and existing
# shell instances. Each entry names the surface a follow-up must exercise.
LEGACY = {
    "web/components/business-app/ActionMenu.tsx": (2, "Generic anchored action menu"),
    "web/components/business-app/BusinessInvitationForm.tsx": (2, "Invitation dialog"),
    "web/components/business-app/BusinessMonthClosePanel.tsx": (2, "Month-close fiscal list"),
    "web/components/business-app/BusinessPeriodControl.tsx": (2, "Custom period popover"),
    "web/components/business-app/BusinessSwitcher.tsx": (3, "Business menu and phone sheet"),
    "web/components/business-app/MonthCurrencyMenu.tsx": (2, "Monthly currency list"),
    "web/components/business-app/ReceiptImageZoom.tsx": (1, "Full-screen document viewer"),
    "web/components/business-app/foundation/BusinessNotifications.tsx": (3, "Bell and filter menu"),
    "web/components/business-app/foundation/FilterPanel.tsx": (2, "Detached filter editor"),
    "web/components/business-app/invoicing/InvoiceCustomerField.tsx": (2, "Invoice customer suggestions"),
    "web/components/business-app/recepcion/ReceptionAddMenu.tsx": (2, "Inbox add menu"),
    "web/components/business-app/transacciones/RecordsPreviewPopover.tsx": (2, "Detached Registros preview"),
    "web/components/business-app/transacciones/RecordsToolbar.tsx": (2, "Registros controls and views menu"),
    "web/components/business-app/transacciones/RecordsViewsPreview.tsx": (1, "Saved views nested menu"),
    "web/components/business-app/transacciones/TransaccionesPanel.tsx": (2, "Registros density menu"),
    "web/components/feedback/FeedbackDialog.tsx": (2, "Feedback dialog and suggestion list"),
    "web/components/settings/SettingsWindow.tsx": (6, "Settings menu, window and sheet"),
    "web/components/settings/WhatsAppHeldFiles.tsx": (2, "Held-file Business list"),
    "web/components/sidebar/BusinessSearchPalette.tsx": (2, "Search palette dialog"),
    "web/components/sidebar/BusinessSidebar.tsx": (1, "Sidebar rail overlay"),
    "web/components/sidebar/KeyboardShortcutsOverlay.tsx": (2, "Shortcut guide dialog"),
    "web/components/sidebar/ProfileDetailsDialog.tsx": (2, "Account details dialog"),
    "web/components/sidebar/ProfileMenu.tsx": (1, "Account menu and sheet"),
    "web/components/sidebar/SidebarDrawer.tsx": (2, "Sidebar sheet"),
    "web/components/ui/AdaptivePanel.tsx": (2, "Adaptive drawer and modal shell"),
    "web/components/ui/BottomSheet.tsx": (2, "Sheet shell"),
    "web/components/ui/CenteredDialog.tsx": (2, "Centered dialog shell"),
    "web/components/ui/ConfirmDialog.tsx": (2, "Confirmation shell"),
    "web/components/ui/Tooltip.tsx": (2, "Pointer-transparent tooltip"),
}


def marker_count(source: str) -> int:
    """Count declaration signals, including anchored CSS class expressions."""
    total = len(CANDIDATE.findall(source))
    for attribute in CLASS_VALUE.finditer(source):
        depth = 0
        absolute = full_edge = False
        for token in CLASS_TOKEN.finditer(source, attribute.end()):
            value = token.group()
            if value == "{":
                depth += 1
            elif value == "}":
                depth -= 1
            else:
                absolute |= bool(ABSOLUTE.search(value))
                full_edge |= bool(FULL_EDGE.search(value))
            if depth <= 0:
                break
        total += absolute and full_edge
    return total


def scan(root: Path) -> dict[str, int]:
    return {
        path.relative_to(root).as_posix(): count
        for folder in ("web/app", "web/components", "web/lib")
        for path in (root / folder).rglob("*.ts*")
        if path.suffix in {".ts", ".tsx"} and (count := marker_count(path.read_text()))
    }


def problems(root: Path) -> list[str]:
    spec = root / SPEC
    if not spec.is_file():
        return [f"{SPEC}: missing browser interaction table"]
    source = spec.read_text()
    rows = SINGLE_OWNER.findall(source)
    covered = {path for path, _ in rows}
    covered.update(path for group in MANY_OWNERS.findall(source) for path in PATH.findall(group))
    covered_budget = {path: int(value) for path, value in rows if value}
    budgets = {path: count for path, (count, _) in (EXCEPTIONS | LEGACY).items()}
    budgets.update(covered_budget)
    found = []
    for path, count in sorted(scan(root).items()):
        if path not in budgets:
            detail = (
                "declare markers beside an owner row"
                if path in covered else "add an owner case"
            )
            found.append(f"{path}: floating UI missing from {SPEC} ({detail})")
        elif count > budgets[path]:
            found.append(
                f"{path}: found {count} floating markers, allowed {budgets[path]}; "
                "add browser coverage for the new layer and declare its marker budget"
            )
    found.extend(
        f"{path}: stale owner path in {SPEC}" for path in sorted(covered)
        if not (root / path).is_file()
    )
    return found


def main() -> int:
    found = problems(ROOT)
    print("\n".join(found) if found else "Floating layer inventory is covered.")
    return int(bool(found))


if __name__ == "__main__":
    raise SystemExit(main())
