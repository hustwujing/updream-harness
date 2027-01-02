"""Optional small discovery responses; full receipts stay available verbatim."""
from __future__ import annotations

import json
from itertools import zip_longest

from . import tool_io

SUMMARY_BYTES = 8192
SECTIONS = {
    "operations":"id", "capabilities":"id", "skills":"id",
    "child_execution_profiles":"id", "input_artifacts":"artifact_id", "media_models":"model",
}
FIELDS = ("kind","execution_mode","available","billable","side_effects","supported_harnesses",
          "requires_gpu","supported_generation_modes","project_path","mime","size","selection_hint")


def options(parser, *, media=False):
    modes=parser.add_mutually_exclusive_group()
    modes.add_argument("--summary",action="store_true",help="Bounded discovery page, without schemas")
    modes.add_argument("--auto",action="store_true",help="Summarize large lists. Omit for the original receipt.")
    parser.add_argument("--offset",type=int,default=0,help="Continue a summary at next_offset")
    parser.add_argument("--fields", help="Comma-separated summary fields (id is always included): "+",".join(FIELDS))
    if media:
        parser.add_argument("--model",dest="selected_id",help="Full contract for this model")
        parser.set_defaults(section="models")
    else:
        parser.add_argument("--section",choices=tuple(SECTIONS))
        parser.add_argument("--id",dest="selected_id",help="One exact ID in --section")


def validate(parser,args):
    if args.fields is not None:
        fields=args.fields.split(",")
        if not args.summary or not set(fields)<=set(FIELDS)|{"id"}:
            parser.error("fields require --summary and supported field names")
        args.fields=tuple(k for k in FIELDS if k in fields)
    if args.offset<0 or (args.offset and not args.summary):
        parser.error("--offset requires --summary and a nonnegative offset")
    if args.selected_id is not None and (not args.section or args.summary or not args.selected_id.strip()):
        parser.error("exact lookup requires a section and cannot use --summary")


def encode(value):
    return json.dumps(value,ensure_ascii=False,separators=(",",":"))


def project(value, *, section=None, selected_id=None, summary=False, offset=0, fields=None):
    sections={"models":"model"} if section=="models" else SECTIONS
    groups={}
    for key,identity in sections.items():
        if section and key!=section:continue
        rows=value.get(key,[])
        if not isinstance(rows,list) or any(not isinstance(r,dict) or not isinstance(r.get(identity),str)
                                            or not r[identity] for r in rows):
            tool_io.invalid_receipt()
        groups[key]=rows
    if not summary:
        rows=groups[section]
        if selected_id is not None:
            rows=[r for r in rows if r[sections[section]]==selected_id]
            if not rows:
                raise tool_io.ToolFailure("tool_not_found",phase="status",
                    guidance="Check the current Turn catalog summary for an authorized ID.")
        return {section:rows}
    # Interleave sections so a long list of inputs cannot hide other tools.
    counts={key:len(rows) for key,rows in groups.items()}
    total=sum(counts.values())
    if offset>total:raise tool_io.ToolFailure("tool_input_invalid",phase="input_validation")
    result={"summary":True,"counts":counts,"offset":offset,"next_offset":None,"items":[]}
    remaining=SUMMARY_BYTES-len(encode(result).encode())-len(str(total))
    index=0
    for batch in zip_longest(*groups.values()):
        for key,row in zip(groups,batch):
            if row is None:continue
            index+=1
            if index<=offset:continue
            item={"section":key,"id":row[sections[key]]}
            for field in (FIELDS if fields is None else fields):
                if field=="selection_hint":
                    guidance=row.get("guidance")
                    if key in ("models","media_models") and isinstance(guidance,dict):
                        hint=guidance.get("summary")
                        if isinstance(hint,str) and hint.strip() and len(encode(hint).encode())<=256:
                            item[field]=hint
                elif field in row and len(encode(row[field]).encode())<=256:
                    item[field]=row[field]
            size=len(encode(item).encode())+1
            if size>remaining:
                if not result["items"]:tool_io.invalid_receipt()
                result["next_offset"]=index-1
                return result
            result["items"].append(item)
            remaining-=size
    return result


def output(response,args):
    auto=args.auto and args.selected_id is None
    if not args.summary and args.selected_id is None and args.section in (None,"models") and (
            not auto or len(response.text.encode())<=SUMMARY_BYTES):
        return tool_io.checked_output(response)
    value=tool_io.checked(response)
    if args.section=="models" and "models" not in value:tool_io.invalid_receipt()
    if args.section!="models" and "capabilities" not in value:tool_io.invalid_receipt()
    section=args.section
    if auto and section not in (None,"models"):
        full=project(value,section=section)
        if len(encode(full).encode())<=SUMMARY_BYTES:
            print(encode(full))
            return 0
    print(encode(project(value,section=section,selected_id=args.selected_id,
                         summary=args.summary or auto,offset=args.offset,fields=args.fields)))
    return 0


def _status(row):
    if not isinstance(row,dict) or not all(isinstance(row.get(k),str) and row[k] for k in ("id","state")):
        tool_io.invalid_receipt()
    item={key:row[key] for key in ("id","local_job_id","state","cancel_requested","kind","member_count")
          if key in row and type(row[key]) in (bool,int,str)}
    result=row.get("result",{})
    if not isinstance(result,dict):
        tool_io.invalid_receipt()
    if result:
        item["result_available"]=True
        for key in ("error_code","failed_phase","retryable","retry_class","side_effect_state","troubleshooting_id",
                    "error_message","error_guidance","error_reason"):
            if key in result and type(result[key]) in (bool,str):
                item[key]=result[key]
    return item


def status_summary(value,command,offset=0):
    if command=="job":
        result={"summary":True,"job":_status(value)}
        if len(encode(result).encode())>SUMMARY_BYTES:
            tool_io.invalid_receipt()
        return result
    jobs=value["jobs"]
    if not 0<=offset<=len(jobs):
        raise tool_io.ToolFailure("tool_input_invalid",phase="input_validation")
    result={"summary":True,"group":_status(value["group"]),"jobs":[],"offset":offset,
            "count":len(jobs),"next_offset":None}
    remaining=SUMMARY_BYTES-len(encode(result).encode())-len(str(len(jobs)))
    if remaining<0:
        tool_io.invalid_receipt()
    for i in range(offset,len(jobs)):
        item=_status(jobs[i])
        size=len(encode(item).encode())+1
        if size>remaining:
            if not result["jobs"]:
                tool_io.invalid_receipt()
            result["next_offset"]=i
            break
        result["jobs"].append(item)
        remaining-=size
    return result
