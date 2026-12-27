"""Aggregate bounded Runtime tool timings without collecting arguments or output."""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
import json
import math
from pathlib import Path

from sandbox_harness.common.observability.observability import _CLI_ERRORS, _CLI_TOOLS


def report(paths,since=None):
    groups=defaultdict(Counter)
    errors=defaultdict(Counter)
    samples=defaultdict(list)
    seen=set()
    for path in paths:
        with path.open("rb") as source:
            for line in source:
                if b"runtime.tool.finished" not in line:
                    continue
                try:
                    row=json.loads(line)
                    if row.get("signal")!="log" or row.get("event_name")!="runtime.tool.finished":
                        continue
                    if since and datetime.fromisoformat(row["timestamp"])<since:
                        continue
                    attrs=row["attributes"]
                    identity=attrs.get("updream.source_event_id") or row.get("event_id")
                    if identity:
                        if identity in seen:continue
                        seen.add(identity)
                    op=attrs.get("updream.operation")
                    if op not in _CLI_TOOLS:op="native"
                    state=attrs["updream.outcome"]
                    duration=float(attrs["updream.duration_ms"])
                    if not math.isfinite(duration) or duration<0 or state not in ("failed","success","interrupted"):
                        continue
                    code=attrs.get("updream.error_code")
                    if not isinstance(code,str) or code not in _CLI_ERRORS:code="unclassified"
                except (KeyError,TypeError,ValueError,AttributeError):
                    continue
                groups[op][state]+=1
                samples[op].append(duration)
                if state=="failed":errors[op][code]+=1
    result={}
    for op,counts in groups.items():
        values=sorted(samples[op])
        total=len(values)
        result[op]=dict(calls=total,failed=counts["failed"],interrupted=counts["interrupted"],
            failure_percent=round(100*counts["failed"]/total,2),
            p50_ms=values[math.ceil(total*.5)-1],p95_ms=values[math.ceil(total*.95)-1],
            errors=dict(errors[op]))
    return result


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--logs",type=Path,default=Path(".data/logs"))
    parser.add_argument("--since",type=datetime.fromisoformat,help="Start time in ISO 8601, default UTC")
    args=parser.parse_args()
    since=args.since
    if since and not since.tzinfo:since=since.replace(tzinfo=timezone.utc)
    print(json.dumps(report(args.logs.glob("*.jsonl"),since),sort_keys=True))
