"""Inventory SQL call sites without rendering any SQL text or parameter values."""
import ast
from collections import Counter
from pathlib import Path


def inventory(root):
    for source in sorted((root/'src').rglob('*.py')):
        tree = ast.parse(source.read_bytes(), filename=str(source))
        parents = {child:node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
        for node in ast.walk(tree):
            if not isinstance(node,ast.Call):
                continue
            name = ast.unparse(node.func).rsplit('.',1)[-1]
            if name not in ('execute','exec_driver_sql','executemany','scalar','scalars','get'):
                continue
            if name == 'get' and ast.unparse(node.func) not in ('db.get','session.get','connection.get'):
                continue
            cursor = node
            flags = set()
            while cursor in parents:
                cursor = parents[cursor]
                if isinstance(cursor, (ast.For,ast.AsyncFor,ast.While,ast.ListComp,ast.DictComp,ast.SetComp,ast.GeneratorExp)):
                    flags.add('loop')
                if isinstance(cursor, (ast.FunctionDef,ast.AsyncFunctionDef)):
                    break
            if node.args:
                calls = {ast.unparse(c.func).rsplit('.',1)[-1] for c in ast.walk(node.args[0])
                         if isinstance(c,ast.Call)}
                flags.update(calls & {'join','outerjoin','offset','count','text','limit','select'})
            yield str(source.relative_to(root)), node.lineno, getattr(cursor,'name','module'), name, sorted(flags)


if __name__ == '__main__':
    rows = list(inventory(Path(__file__).resolve().parents[1]))
    print('sites',len(rows),'files',len({r[0] for r in rows}),Counter(f for r in rows for f in r[-1]))
    for row in rows:
        print(*row)
