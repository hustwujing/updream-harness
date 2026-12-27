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
          "requires_gpu","supported_generation_modes","project_path","mime","size")


def options(parser, *, media=False):
    parser.add_argument("--summary",action="store_true",help="Bounded discovery page, without schemas")
    parser.add_argument("--offset",type=int,default=0,help="Continue a summary at next_offset")
    if media:
        parser.add_argument("--model",dest="selected_id",help="Full contract for this model")
        parser.set_defaults(section="models")
    else:
        parser.add_argument("--section",choices=tuple(SECTIONS))
        parser.add_argument("--id",dest="selected_id",help="One exact ID in --section")


def validate(parser,args):
    if args.offset<0 or (args.offset and not args.summary):
        parser.error("--offset requires --summary and a nonnegative offset")
    if args.selected_id is not None and (not args.section or args.summary or not args.selected_id.strip()):
        parser.error("exact lookup requires a section and cannot use --summary")


def encode(value):
    return json.dumps(value,ensure_ascii=False,separators=(",",":"))


def project(value, *, section=None, selected_id=None, summary=False, offset=0):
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
            for field in FIELDS:
                if field in row and len(encode(row[field]).encode())<=256:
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
    if not args.summary and args.selected_id is None and args.section in (None,"models"):
        return tool_io.checked_output(response)
    value=tool_io.checked(response)
    if args.section=="models" and "models" not in value:tool_io.invalid_receipt()
    if args.section!="models" and "capabilities" not in value:tool_io.invalid_receipt()
    print(encode(project(value,section=args.section,selected_id=args.selected_id,
                         summary=args.summary,offset=args.offset)))
    return 0
