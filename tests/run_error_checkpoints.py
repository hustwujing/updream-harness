"""Run the pinned error propagation checks without contacting live providers."""
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "docs/test-evidence/error-propagation-20261221.md"


def main():
    text = REPORT.read_text(encoding="utf-8")
    baseline, matrix = text.split("## 58 项可执行复核", 1)
    expected = set(re.findall(r"^\| ([ABCDEGH]\d\d) \|", baseline, re.M))
    entries = re.findall(
        r"^\| ([ABCDEGH]\d\d) \| [^|]+ \| `(tests/test_\w+\.py::test_\w+)` \| (\d+) \|$",
        matrix, re.M)
    if len(expected) != 58 or len(entries) != len(expected) or {e[0] for e in entries} != expected:
        raise SystemExit("checkpoint_register_incomplete")
    tmp = ROOT / ".data/tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=tmp, prefix="error-check-") as work:
        report = Path(work) / "result.xml"
        result = subprocess.run([sys.executable, "-m", "pytest", "-q", "--tb=short",
            "--basetemp", str(Path(work) / "cases"), "--junitxml", str(report),
            *(node for _, node, _ in entries)], cwd=ROOT)
        if result.returncode:
            raise SystemExit(result.returncode)
        passed = {}
        for row in ET.parse(report).iter("testcase"):
            if any(row.find(status) is not None for status in ("error", "skipped", "failure")):
                continue
            module = row.attrib["classname"].split(".")[-1]
            key = f"tests/{module}.py::" + row.attrib["name"].split("[")[0]
            passed.setdefault(key, set()).add(row.attrib["name"])
        missing = [code for code, node, minimum in entries if len(passed.get(node, ())) < int(minimum)]
        if missing:
            raise SystemExit("missing passing checks: " + ", ".join(missing))
        print(f"{len(entries)} checkpoints verified")


if __name__ == "__main__":
    main()
