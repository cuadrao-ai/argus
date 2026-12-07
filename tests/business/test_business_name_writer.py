import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPACES = r'(?:"?public"?\.)?"?spaces"?'
NAME_WRITE = re.compile(
    rf"\bupdate\s+{SPACES}\s+set\s+(?:(?!\bwhere\b|\breturning\b|\bfrom\b).)*?\bname\s*="
    rf"|\binsert\s+into\s+{SPACES}\s*\([^)]*\bname\b",
    re.IGNORECASE | re.DOTALL,
)


def _sql(tree: ast.AST) -> list[ast.Constant]:
    return [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and NAME_WRITE.search(node.value)
    ]


def test_only_write_business_name_writes_a_business_name():
    writes = {}
    for folder in ("src", "scripts", "workflows"):
        for path in (ROOT / folder).rglob("*.py"):
            if found := _sql(ast.parse(path.read_text(encoding="utf-8"))):
                writes[path.relative_to(ROOT).as_posix()] = len(found)
    for path in (ROOT / "supabase/migrations").glob("*.sql"):
        if found := NAME_WRITE.findall(path.read_text(encoding="utf-8")):
            writes[path.relative_to(ROOT).as_posix()] = len(found)
    owner = "src/argus/domain/business/spaces.py"
    assert writes == {owner: 2}, "a second writer of public.spaces.name"
    tree = ast.parse((ROOT / owner).read_text(encoding="utf-8"))
    writers = {
        function.name
        for write in _sql(tree)
        for function in ast.walk(tree)
        if isinstance(function, ast.FunctionDef)
        and any(node is write for node in ast.walk(function))
    }
    assert writers == {"write_business_name", "insert_business"}
