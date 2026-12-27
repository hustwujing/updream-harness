"""Aggregate bounded Runtime tool timings without collecting arguments or output."""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
import json
import math
from pathlib import Path

from sandbox_harness.common.contracts.tool_registry import ERRORS as _CLI_ERRORS, TOOLS as _CLI_TOOLS


def report(paths,since=None,*,turn_id=None):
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
                    if turn_id and attrs.get("updream.turn_id")!=turn_id:
                        continue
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
                groups[op]["duration_ms"]+=duration
                if state=="failed":
                    errors[op][code]+=1
                    groups[op]["failed_ms"]+=duration
                    streak=attrs.get("updream.tool_failure_streak")
                    if any(type(n) is int and n>=2 for n in (streak,attrs.get("updream.tool_recent_failures"))):
                        groups[op]["repeated_failures"]+=1
                        groups[op]["repeated_failure_ms"]+=duration
    result={}
    for op,counts in groups.items():
        values=sorted(samples[op])
        total=len(values)
        result[op]=dict(duration_ms=round(counts["duration_ms"],3),failed_ms=round(counts["failed_ms"],3),
            repeated_failures=counts["repeated_failures"],repeated_failure_ms=round(counts["repeated_failure_ms"],3),
            calls=total,failed=counts["failed"],interrupted=counts["interrupted"],
            failure_percent=round(100*counts["failed"]/total,2),
            p50_ms=values[math.ceil(total*.5)-1],p95_ms=values[math.ceil(total*.95)-1],
            errors=dict(errors[op]))
    return result


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--logs",type=Path,default=Path(".data/logs"))
    parser.add_argument("--since",type=datetime.fromisoformat,help="Start time in ISO 8601, default UTC")
    parser.add_argument("--turn",help="Limit to one Turn without printing identifiers")
    args=parser.parse_args()
    since=args.since
    if since and not since.tzinfo:since=since.replace(tzinfo=timezone.utc)
    print(json.dumps(report(args.logs.glob("*.jsonl"),since,turn_id=args.turn),sort_keys=True))
