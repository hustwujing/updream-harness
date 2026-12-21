"""Validate the live branch register independently of the checkpoint test run."""
from collections import Counter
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


if __name__ == "__main__":
    counts = validate((EVIDENCE / "error-branches.md").read_text(encoding="utf-8"),
                      (EVIDENCE / "error-propagation-20261221.md").read_text(encoding="utf-8"))
    print(counts.total(), " ".join(f"{state}={counts[state]}" for state in STATES))
