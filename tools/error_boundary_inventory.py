"""List review sites, not pass/fail verdicts. Never emit source text or exception values."""
import ast
import csv
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class Boundaries(ast.NodeVisitor):
    def __init__(self, path, writer):
        self.path = path.relative_to(ROOT).as_posix()
        self.writer = writer
        self.scope = []

    def record(self, node, kind, detail):
        self.writer.writerow((self.path, node.lineno, ".".join(self.scope), kind, detail))

    def visit_ClassDef(self, node):
        self.scope.append(node.name)
        self.generic_visit(node)
        self.scope.pop()

    def visit_FunctionDef(self, node):
        self.scope.append(node.name)
        for decorator in node.decorator_list:
            if isinstance(decorator, ast.Call) and isinstance(decorator.func, ast.Attribute):
                method = decorator.func.attr
                if method in {"get","post","put","patch","delete","websocket","api_route","exception_handler"}:
                    self.record(decorator, "route", method)
        self.generic_visit(node)
        self.scope.pop()

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_ExceptHandler(self, node):
        name = ast.unparse(node.type) if node.type else "bare"
        if name in {"bare", "Exception", "BaseException"}:
            self.record(node, "broad_except", type(node.body[-1]).__name__)
        self.generic_visit(node)

    def visit_Call(self, node):
        name = getattr(node.func, "attr", getattr(node.func, "id", ""))
        if name in {"HTTPException","ProviderResult","public_job_result","public_turn_failure",
                    "normalize_job_error","external_error_detail","public_exception_code",
                    "error_reference","public_error_reason","job_error_payload","PreAcceptFailure"}:
            self.record(node, "boundary", name)
        self.generic_visit(node)


if __name__ == "__main__":
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(("source","line","function","kind","indicator"))
    for path in sorted((ROOT / "src").rglob("*.py")):
        Boundaries(path, writer).visit(ast.parse(path.read_text(), filename=str(path)))
