"""Validate the live branch register independently of the checkpoint test run."""
import argparse
import ast
from collections import Counter
from functools import lru_cache
import xml.etree.ElementTree as ET
from pathlib import Path
import re

EVIDENCE = Path(__file__).resolve().parents[1] / "docs/test-evidence"
STATES = ("待审", "局部验证", "已复现", "修复后复验", "阻塞", "已关闭")


def validate(register, baseline):
    checkpoints = set(re.findall(r"^\| ([ABCDEGH]\d{2}) \|", baseline, re.M))
    if len(checkpoints) != 58:
        raise ValueError("Unexpected baseline checkpoint count")
    seen = set()
    counts = Counter()
    for line in register.splitlines():
        if not line.startswith("|") or line.startswith(("| 编号 |", "| --- |")):
            continue
        key, entry, scenario, state, evidence = (part.strip() for part in line.strip("|").split("|"))
        if not re.fullmatch(r"[A-Z]\d{2}(?:\.\d{2})+", key) or key in seen:
            raise ValueError(f"Duplicate or invalid branch {key}")
        if not entry or not scenario or state not in STATES:
            raise ValueError(f"Incomplete row {key}")
        if state != "待审":
            anchor = "R-" + key.replace(".", "-")
            if f"(#{anchor.lower()})" not in evidence or f"### {anchor}" not in register.splitlines():
                raise ValueError(f"Missing evidence for {key}")
        seen.add(key)
        counts[state] += 1
    required = {f"{code}.{i:02d}" for code in checkpoints for i in range(1, 5)}
    missing = required - seen
    missing.update(key.rsplit(".", 1)[0] for key in seen
                   if key.count(".") > 1 and key.rsplit(".", 1)[0] not in seen)
    if missing:
        raise ValueError(f"Missing branches {sorted(missing)}")
    return counts


@lru_cache(maxsize=None)
def test_functions(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return {node.name for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}


def verify_entries(register, junit=()):
    """Check the named test exists. With XML require a passing case in the supplied run."""
    passed = set()
    for report in junit:
        for row in ET.parse(report).iter("testcase"):
            if any(row.find(tag) is not None for tag in ("failure", "error", "skipped")):
                continue
            module = row.attrib["classname"].split(".")[-1]
            passed.add(f"tests/{module}.py::" + row.attrib["name"].split("[")[0])
    sections = re.split(r"(?m)^### R-", register)[1:]
    entries = {}
    for section in sections:
        title, _, body = section.partition("\n")
        branches = re.findall(r"主要入口为 `([^`]+)`", body)
        if len(branches) == 1:
            entries[title.replace("-", ".")] = branches[0]
    for key in re.findall(r"(?m)^\| ([A-Z]\d{2}(?:\.\d{2})+) .*?\| 已关闭 \|", register):
        target = entries.get(key, "")
        if not re.fullmatch(r"tests/(?:test_\w+\.py::test_\w+|browser_\w+\.cjs)", target):
            raise ValueError(f"Invalid test entry for {key}")
        file, _, name = target.partition("::")
        path = EVIDENCE.parents[1] / file
        if not path.is_file() or (name and name not in test_functions(path)):
            raise ValueError(f"Missing test for {key}: {target}")
        if name and junit and target not in passed:
            raise ValueError(f"No passing result for {key}: {target}")
    return entries


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--junit", nargs="+", type=Path, default=[])
    args = parser.parse_args()
    register = (EVIDENCE / "error-branches.md").read_text(encoding="utf-8")
    counts = validate(register, (EVIDENCE / "error-propagation-20261221.md").read_text(encoding="utf-8"))
    entries = verify_entries(register, args.junit)
    print(counts.total(), " ".join(f"{state}={counts[state]}" for state in STATES))
    print(f"{len(entries)} branch references, {len(set(entries.values()))} distinct entries")
