"""No application writer remains. Applied migration writers stay classified."""

from __future__ import annotations

import ast
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SCAN_ROOTS = ("src", "workflows")
WRITE_VERBS = {"update", "insert", "upsert", "delete"}


def _python_files() -> list[Path]:
    files: list[Path] = []
    for root in SCAN_ROOTS:
        files.extend(sorted((REPO / root).rglob("*.py")))
    return files


class _FunctionIndex(ast.NodeVisitor):
    """Maps every statement to its enclosing qualified function name."""

    def __init__(self) -> None:
        self.spans: list[tuple[int, int, str]] = []
        self._stack: list[str] = []

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self._stack.append(node.name)
        self.generic_visit(node)
        self._stack.pop()

    def _visit_function(self, node: ast.AST) -> None:
        self._stack.append(node.name)  # type: ignore[attr-defined]
        self.spans.append(
            (node.lineno, node.end_lineno or node.lineno, ".".join(self._stack))
        )
        self.generic_visit(node)
        self._stack.pop()

    visit_FunctionDef = _visit_function
    visit_AsyncFunctionDef = _visit_function

    def function_at(self, lineno: int) -> str:
        best = "<module>"
        best_size = None
        for start, end, name in self.spans:
            if start <= lineno <= end:
                size = end - start
                if best_size is None or size < best_size:
                    best, best_size = name, size
        return best


def _chain_facts(call: ast.Call) -> tuple[set[str], set[str]]:
    """Attribute names and table() string arguments along a builder chain."""
    attrs: set[str] = set()
    tables: set[str] = set()
    node: ast.AST = call
    while True:
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Attribute):
                attrs.add(func.attr)
                if func.attr == "table":
                    for arg in node.args:
                        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                            tables.add(arg.value)
                node = func.value
                continue
            break
        if isinstance(node, ast.Attribute):
            attrs.add(node.attr)
            node = node.value
            continue
        break
    return attrs, tables


def _module_sites(path: Path) -> list[tuple[str, str, str]]:
    source = path.read_text()
    tree = ast.parse(source)
    index = _FunctionIndex()
    index.visit(tree)
    rel = str(path.relative_to(REPO))
    sites: list[tuple[str, str, str]] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            attrs, tables = _chain_facts(node)
            if "backtest_jobs" in tables:
                verbs = attrs & WRITE_VERBS
                if verbs:
                    sites.append(
                        (rel, index.function_at(node.lineno), "postgrest-" + min(verbs))
                    )

    for offset, line in enumerate(source.splitlines(), start=1):
        if "update public.backtest_jobs" in line:
            sites.append((rel, index.function_at(offset), "sql-update"))
        if "insert into public.backtest_jobs" in line:
            sites.append((rel, index.function_at(offset), "sql-insert"))
    return sorted(set(sites))


def _requires(*needles: str, absent: tuple[str, ...] = ()):
    def check(function_source: str) -> None:
        for needle in needles:
            assert needle in function_source, f"gate marker missing: {needle!r}"
        for needle in absent:
            assert needle not in function_source, f"forbidden marker: {needle!r}"

    return check


def test_no_application_writes_backtest_jobs() -> None:
    assert [site for path in _python_files() for site in _module_sites(path)] == []


MIGRATIONS = REPO / "supabase"


def _recreated_backtest_writers_are_contained(source: str) -> None:
    writers = {}
    for definition in source.split("CREATE OR REPLACE FUNCTION ")[1:]:
        if (
            "update public.backtest_jobs" in definition
            or "insert into public.backtest_jobs" in definition
        ):
            signature, body = definition.split("AS $function$", 1)
            writers[signature.split("(", 1)[0]] = body.split("$function$;", 1)[0]
    assert set(writers) == {
        "public.admit_backtest_job",
        "public.finalize_direct_backtest_success",
    }
    EXPECTED_MIGRATION_WRITERS["20260722000002_atomic_backtest_admission.sql"](
        writers["public.admit_backtest_job"]
    )
    EXPECTED_MIGRATION_WRITERS["20260722000004_serialize_direct_success.sql"](
        writers["public.finalize_direct_backtest_success"]
    )


# Migration files that write backtest_jobs, with the containment proof
# for each. Migrations are append-only, so a new writer shows up as an
# unclassified filename and fails the walk.
EXPECTED_MIGRATION_WRITERS = {
    "20260722000002_atomic_backtest_admission.sql": _requires(
        "failure_code = 'direct_execution_abandoned'",
        absent=("result_run_id =", "status = 'succeeded'"),
    ),
    "20260722000003_replay_legacy_reservations.sql": _requires(
        "failure_code = 'direct_execution_abandoned'",
        absent=("result_run_id =", "status = 'succeeded'"),
    ),
    "20260722000004_serialize_direct_success.sql": _requires(
        "for update",
        "v_job.status <> 'running'",
    ),
    "20260724102309_add_guest_session_allowances.sql": _requires(
        "failure_code = 'direct_execution_abandoned'",
        absent=("result_run_id =", "status = 'succeeded'"),
    ),
    "20260724211312_guest_workspace_handoffs.sql": _requires(
        "set user_id = p_destination_user_id",
        absent=("result_run_id =",),
    ),
    "20260726185021_harden_guest_lifecycle_ownership.sql": _requires(
        "set user_id = p_destination_user_id",
        absent=("result_run_id =",),
    ),
    # Reclassifies the seeder's proof rows out of every conversation; it
    # touches scope and conversation only, never status or the result link.
    "20260905000000_workflow_proof_jobs_leave_conversations.sql": _requires(
        "set operation_scope = 'workflows.proof'",
        "conversation_id = null",
        "where launch_payload ->> 'created_by' = 'workflows.proof_cli'",
        absent=("result_run_id =", "status ="),
    ),
    "20261018040000_harden_definer_search_paths.sql": _recreated_backtest_writers_are_contained,
}


def test_every_migration_writer_is_classified_and_contained() -> None:
    writers: dict[str, str] = {}
    for path in sorted(MIGRATIONS.glob("migrations*/*.sql"), key=lambda path: path.name):
        # The baseline restates the archived writers; the #1890 schema diff proves it adds none.
        if path.name.endswith("_cuadrao_baseline.sql"):
            continue
        text = path.read_text()
        if (
            "update public.backtest_jobs" in text
            or "insert into public.backtest_jobs" in text
        ):
            writers[path.name] = text

    unexpected = sorted(set(writers) - set(EXPECTED_MIGRATION_WRITERS))
    missing = sorted(set(EXPECTED_MIGRATION_WRITERS) - set(writers))
    assert not unexpected, (
        f"New migration(s) write backtest_jobs: {unexpected}. Classify each "
        "here with the assertion that proves it cannot attach a result or "
        "revive a dead job outside the lifecycle statement."
    )
    assert not missing, f"Expected migration writer(s) missing: {missing}"

    for name, check in EXPECTED_MIGRATION_WRITERS.items():
        check(writers[name])
