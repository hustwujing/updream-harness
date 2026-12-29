"""Read local JSONL exports only. Never output arbitrary log fields or messages."""
from __future__ import annotations

import argparse
from collections import Counter,defaultdict
import json
from pathlib import Path
import re

from sandbox_harness.common.contracts.errors import TURN_FAILURES,public_failure
from sandbox_harness.common.contracts.job_errors import JOB_ERROR_CONTRACTS
from sandbox_harness.common.models.model_errors import HINTS,field_path,request_reference,safe_marker

PROVIDERS={"ark","alibaba","minimax","happywan","pixverse","tripo","local-qwen-layered"}
GENERIC={"other","provider_submission_rejected","worker_error","worker_internal_error","provider_processing_failed","execution_failed",
         "harness_failed","request_failed","task_operation_failed","service_temporarily_unavailable"}
KEYS=("troubleshooting_id","request_id","turn_id","job_id","execution_id","model_request_id")
REFERENCE=re.compile(r"[0-9a-f]{32}")
SAFE=re.compile(r"[a-zA-Z0-9_.:-]{1,128}")


def rows(paths):
    for path in paths:
        with path.open(encoding="utf-8") as source:
            for line in source:
                if not line.strip():
                    continue
                value=json.loads(line)
                if not isinstance(value,dict):
                    raise ValueError("expected_object")
                yield value


def summary(receipts):
    """One current public failure per identity. Counts overlap by design."""
    buckets=defaultdict(Counter)
    seen=set()
    for row in receipts:
        code=row.get("error_code") or row.get("code")
        if not code:
            continue
        ref=row.get("troubleshooting_id")
        if ref and ref in seen:
            continue
        if ref:
            seen.add(ref)
        generic=code in GENERIC
        unknown=not generic and code not in JOB_ERROR_CONTRACTS and code not in TURN_FAILURES and (
            public_failure(code,"")[1]==public_failure("unregistered_failure","")[1])
        action=row.get("error_guidance") or row.get("error_action") or row.get("action")
        provider=row.get("provider")
        for key in ("all",provider if provider in PROVIDERS else "other"):
            buckets[key].update(total=1,unknown=int(unknown),generic=int(generic),
                missing_action=int(not isinstance(action,str) or not action.strip()),
                missing_reference=int(not ref),uncertain=int(row.get("side_effect_state")=="unknown"))
    result={}
    for key,counts in buckets.items():
        result[key]={**counts,"percent":{name:round(count*100/counts["total"],2)
            for name,count in counts.items() if name!="total"}}
    return result or {"all":{"total":0,"percent":{}}}


def links(record):
    attrs=record.get("attributes") or {}
    values={key:attrs.get("updream."+key) for key in KEYS}
    values["trace_id"]=record.get("trace_id")
    values["source_job_id"]=attrs.get("updream.source_job_id")
    return {("job_id" if key=="source_job_id" else key,value) for key,value in values.items()
            if isinstance(value,str) and SAFE.fullmatch(value) and value.strip("0")
            and value.lower() not in {"invalid-id","none","null","unknown","unreported","missing"}}


def correlate(paths,reference):
    """Walk typed IDs, never user/thread IDs or URL/time proximity."""
    if not REFERENCE.fullmatch(reference):
        raise ValueError("reference_invalid")
    known={(key,reference) for key in ("troubleshooting_id","request_id","trace_id")}
    limited=False
    for _ in range(6):
        found=set()
        for row in rows(paths):
            ids=links(row)
            if known & ids:
                found.update(ids-known)
                if len(found)+len(known)>4096:
                    limited=True
                    break
        if limited or not found:
            break
        known.update(found)
    else:
        limited=True
    counts=Counter()
    matches=[]
    attempts={}
    headers=defaultdict(set)
    trace_requests=defaultdict(set)
    incomplete_links=limited
    for line,row in enumerate(rows(paths),1):
        ids=links(row)
        if not known & ids:
            continue
        attrs=row.get("attributes",{})
        service=(row.get("resource") or {}).get("service.name","")
        counts[service if isinstance(service,str) and SAFE.fullmatch(service) else "other"]+=1
        # Keep exact model failures visible even when verbose runtime events
        # already exhausted the general timeline. Only join legacy IDs on a
        # unique trace, Turn and response status, never on time proximity.
        name=row.get("event_name","")
        request=attrs.get("updream.model_request_id")
        trace=row.get("trace_id")
        status=attrs.get("http.response.status_code")
        turn=attrs.get("updream.turn_id")
        upstream=request_reference(attrs.get("updream.upstream_request_id"))
        if (type(status) is int and 100<=status<=599 and isinstance(turn,str)
                and REFERENCE.fullmatch(turn)):
            key=(trace,turn,status) if (isinstance(trace,str) and REFERENCE.fullmatch(trace)
                and trace.strip("0")) else None
            if name=="upstream.response.headers" and key and upstream and (key in headers or len(headers)<4096):
                if len(headers[key])<2:headers[key].add(upstream)
            elif name=="upstream.response.headers" and key and upstream:
                incomplete_links=True
            if name=="model.failure.diagnosed" and isinstance(request,str) and REFERENCE.fullmatch(request):
                if len(attempts)>=128 and request not in attempts:
                    incomplete_links=True
                    limited=True
                else:
                    if key:trace_requests[key].add(request)
                    code=attrs.get("updream.error_code")
                    hint=attrs.get("updream.kind")
                    attempts[request]=(key,dict(diagnostic_hint=hint if isinstance(hint,str) and hint in HINTS else "",model_request_id=request,http_status=status,
                        error_code=code if isinstance(code,str) and code in TURN_FAILURES else "",
                        upstream_type=safe_marker(attrs.get("error.type")),
                        upstream_code=safe_marker(attrs.get("updream.reason")),
                        parameter=field_path(attrs.get("updream.source")),
                        upstream_request_id=upstream,
                        direct=attrs.get("updream.troubleshooting_id")==reference))
        if len(matches)>=500:
            limited=True
            continue
        name=row.get("event_name","")
        code=attrs.get("updream.error_code","")
        matches.append({"record":line,"service":service if isinstance(service,str) and SAFE.fullmatch(service) else "other",
            "event":name if isinstance(name,str) and SAFE.fullmatch(name) else "other",
            "code":code if code in JOB_ERROR_CONTRACTS or code in TURN_FAILURES else "",
            "by":sorted(key for key,_ in ids & known),"direct":any(value==reference for _,value in ids)})
    failures=[]
    for key,attempt in attempts.values():
        if (not attempt["upstream_request_id"] and key and len(headers[key])==1
                and len(trace_requests[key])==1 and not incomplete_links):
            attempt["upstream_request_id"]=next(iter(headers[key]))
        failures.append(attempt)
    return {"services":dict(counts),"limited":limited,"matches":matches,"model_failures":failures}


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files",type=Path,nargs="+")
    parser.add_argument("--reference")
    args=parser.parse_args()
    print(json.dumps(correlate(args.files,args.reference) if args.reference else summary(rows(args.files)),
                     sort_keys=True,ensure_ascii=False))
