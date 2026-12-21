"""Emit review candidates only. A match does not imply an error."""
import ast
from collections import Counter
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def python_candidates(source):
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ExceptHandler):
            labels = []
            if node.type is None or any(isinstance(t, ast.Name) and t.id in {"Exception", "BaseException"}
                                        for t in ast.walk(node.type)):
                labels.append("broad")
            if all(isinstance(stmt, (ast.Pass, ast.Continue, ast.Break)) for stmt in node.body):
                labels.append("silent")
            for stmt in node.body:
                if isinstance(stmt, ast.Return) and (stmt.value is None or ast.unparse(stmt.value)
                        in {"None", "False", "''", "[]", "{}", "()"}):
                    labels.append("empty-return")
            if node.name and any(isinstance(t, ast.Call) and isinstance(t.func, ast.Name)
                    and t.func.id in {"str", "repr"} and t.args and isinstance(t.args[0], ast.Name)
                    and t.args[0].id == node.name for t in ast.walk(node)):
                labels.append("exception-text")
            if labels:
                yield node.lineno, ",".join(labels)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "suppress":
            yield node.lineno, "suppress"


def web_candidates(source):
    patterns = {
        "empty-catch": r"\bcatch\s*(?:\([^)]*\))?\s*\{\s*\}",
        "empty-promise-catch": r"\.catch\(\s*(?:\([^)]*\)|\w+)\s*=>\s*(?:\{\s*\}|null\b|false\b|\[\])",
        "response-check": r"!\s*\w+\.ok\b",
    }
    for label, pattern in patterns.items():
        for match in re.finditer(pattern, source):
            yield source.count("\n", 0, match.start()) + 1, label


def main():
    files = subprocess.check_output(["git", "ls-files", "-z", "src", "web/src"], cwd=ROOT).decode().split("\0")
    totals = Counter()
    for file in files:
        path = ROOT / file
        if ".test." in file or path.suffix not in {".py", ".js", ".jsx"} or not path.is_file():
            continue
        candidates = python_candidates if path.suffix == ".py" else web_candidates
        totals["files"] += 1
        for line, labels in sorted(candidates(path.read_text(encoding="utf-8"))):
            print(f"{file}:{line}\t{labels}")
            totals.update(labels.split(","))
            totals["candidates"] += 1
    print(dict(totals), file=sys.stderr)


if __name__ == "__main__":
    main()
