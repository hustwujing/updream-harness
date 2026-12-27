from __future__ import annotations

from . import tool_io

import json
import urllib.request


BASE="http://127.0.0.1:8080/v1/workspace/files"


def call(path:str,value:dict)->dict:
    tool_io.writing()
    request=urllib.request.Request(BASE+path,data=json.dumps(value).encode(),method="POST",
        headers={"Content-Type":"application/json"})
    with urllib.request.urlopen(request,timeout=300) as response:
        headers=getattr(response,"headers",{})
        result=tool_io.receipt(response.read(),headers=headers)
        if path=="/allocate" and result["role"]!=value["role"]:
            tool_io.invalid_receipt(headers)
        if path=="/checkout" and result["source_path"]!=value["source"]:
            tool_io.invalid_receipt(headers)
        return result


@tool_io.guarded("file")
def main(argv:list[str]|None=None)->int:
    parser=tool_io.Parser(prog="sandbox-file",
        description="Allocate controlled workspace paths and publish one delivery")
    commands=parser.add_subparsers(dest="command",required=True)
    allocate=commands.add_parser("allocate")
    allocate.add_argument("--role",required=True,choices=["temporary","editable","delivery"])
    allocate.add_argument("--name",required=True)
    deliver=commands.add_parser("deliver")
    deliver.add_argument("--source",required=True)
    deliver.add_argument("--name",required=True)
    deliver.add_argument("--cleanup-source",action="store_true")
    checkout=commands.add_parser("checkout")
    checkout.add_argument("--source",required=True)
    checkout.add_argument("--role",choices=["editable"],default="editable")
    checkout.add_argument("--name",required=True)
    publish=commands.add_parser("publish")
    publish.add_argument("--source",required=True)
    args=parser.parse_args(argv)
    value=(call("/allocate",{"role":args.role,"name":args.name})
            if args.command=="allocate" else call("/checkout",{
                "source":args.source,"name":args.name}) if args.command=="checkout" else
            call("/publish",{"source":args.source}) if args.command=="publish" else
            call("/deliver",{"source":args.source,"name":args.name,
                "cleanup_source":args.cleanup_source}))
    print(json.dumps(value,ensure_ascii=False));return 0


if __name__=="__main__":raise SystemExit(main())
