"""Write the enumerated blocks in the saved message shape record.

The producers own the values. This script is the only writer of the marked
blocks in docs/message-shapes.md.
"""

from __future__ import annotations

import argparse
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs/message-shapes.md"
SCHEMAS = ROOT / "src/argus/api/schemas.py"


def _schemas() -> ast.Module:
    return ast.parse(SCHEMAS.read_text())


def message_fields() -> dict[str, bool]:
    cls = next(
        node
        for node in _schemas().body
        if isinstance(node, ast.ClassDef) and node.name == "Message"
    )
    fields: dict[str, bool] = {}
    for stmt in cls.body:
        if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
            fields[stmt.target.id] = stmt.value is None
    return fields


def message_roles() -> list[str]:
    for stmt in _schemas().body:
        if isinstance(stmt, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "MessageRole"
            for target in stmt.targets
        ):
            literal = stmt.value
            if not isinstance(literal, ast.Subscript):
                raise SystemExit("MessageRole is not a Literal subscription")
            members = literal.slice
            elements = members.elts if isinstance(members, ast.Tuple) else [members]
            if not all(
                isinstance(element, ast.Constant) and isinstance(element.value, str)
                for element in elements
            ):
                raise SystemExit("MessageRole member is not a string constant")
            return [element.value for element in elements]
    raise SystemExit(f"MessageRole missing in {SCHEMAS}")


def _bullet_block(items: list[str]) -> str:
    return "\n".join(f"- `{item}`" for item in items)


def _message_table(fields: dict[str, bool]) -> str:
    rows = [
        "| Field | Required |",
        "| --- | --- |",
        *[
            f"| `{name}` | {'yes' if required else 'no'} |"
            for name, required in fields.items()
        ],
    ]
    return "\n".join(rows)


def published_blocks() -> dict[str, str]:
    return {
        "message-fields": _message_table(message_fields()),
        "message-roles": _bullet_block(message_roles()),
    }


def render_document(text: str) -> str:
    for name, body in published_blocks().items():
        start = f"<!-- {name} -->"
        end = f"<!-- /{name} -->"
        if start not in text or end not in text:
            raise SystemExit(f"missing generated block {name} in the shape record")
        before, rest = text.split(start, 1)
        _previous, after = rest.split(end, 1)
        suffix = after.lstrip("\n")
        text = f"{before}{start}\n{body}\n{end}\n\n{suffix}"
    return text


def main() -> None:
    argparse.ArgumentParser(description=__doc__).parse_args()
    DOC.write_text(render_document(DOC.read_text()))


if __name__ == "__main__":
    main()
