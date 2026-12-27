"""Conservative inventory. Inspect candidates before classifying a defect."""
import ast
from pathlib import Path


class Scan(ast.NodeVisitor):
    def __init__(self):
        self.scope = None
        self.findings = []

    def visit_AsyncFunctionDef(self, node):
        previous = self.scope
        self.scope = node.name
        self.generic_visit(node)
        self.scope = previous

    def visit_FunctionDef(self, node):
        previous = self.scope
        self.scope = None
        self.generic_visit(node)
        self.scope = previous

    def visit_Lambda(self, node):
        # A callback may run in a worker thread.
        pass

    def visit_Call(self, node):
        if self.scope:
            name = ast.unparse(node.func)
            if name in {'time.sleep', 'subprocess.run', 'subprocess.check_output',
                        'subprocess.check_call', 'requests.get', 'requests.post', 'os.system'}:
                self.findings.append((node.lineno, self.scope, 'blocking', name))
            if name.endswith('.events_after') and len(node.args) < 3 and not any(
                    k.arg == 'limit' for k in node.keywords):
                self.findings.append((node.lineno, self.scope, 'unbounded replay', 'events_after'))
        self.generic_visit(node)


def inventory(root):
    files = sorted((root/'src').rglob('*.py'))
    findings = []
    for path in files:
        scanner = Scan()
        scanner.visit(ast.parse(path.read_bytes(), filename=str(path)))
        findings.extend((str(path.relative_to(root)), *row) for row in scanner.findings)
    return len(files), findings


if __name__ == '__main__':
    count, rows = inventory(Path(__file__).resolve().parents[1])
    print('Python files:', count, 'review candidates:', len(rows))
    for finding in rows:
        print(*finding)
