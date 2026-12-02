from __future__ import annotations

import argparse
import json
from urllib.error import HTTPError,URLError
import urllib.request


BASE="http://127.0.0.1:8080/v1/workspace/files"


class FileCLIError(RuntimeError):
    def __init__(self,value:dict):self.value=value;super().__init__(str(value.get("code") or "sandbox_file_failed"))


def call(path:str,value:dict)->dict:
    request=urllib.request.Request(BASE+path,data=json.dumps(value).encode(),method="POST",
        headers={"Content-Type":"application/json"})
    try:
        with urllib.request.urlopen(request,timeout=300) as response:
            return json.loads(response.read())
    except HTTPError as exc:
        try:detail=json.loads(exc.read()).get("detail")
        except (ValueError,TypeError):detail=None
        if isinstance(detail,dict) and isinstance(detail.get("code"),str):
            raise FileCLIError({"code":detail["code"],
                "reason":str(detail.get("reason") or "Project File operation failed")[:500],
                "retryable":detail.get("retryable") is True}) from None
        raise FileCLIError({"code":"sandbox_file_request_failed",
            "reason":"The sandbox Runtime rejected the file operation","retryable":False}) from None
    except URLError:
        raise FileCLIError({"code":"sandbox_file_runtime_unavailable",
            "reason":"The sandbox Runtime is temporarily unreachable","retryable":True}) from None


def main(argv:list[str]|None=None)->int:
    parser=argparse.ArgumentParser(prog="sandbox-file",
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
    try:
        value=(call("/allocate",{"role":args.role,"name":args.name})
            if args.command=="allocate" else call("/checkout",{
                "source":args.source,"name":args.name}) if args.command=="checkout" else
            call("/publish",{"source":args.source}) if args.command=="publish" else
            call("/deliver",{"source":args.source,"name":args.name,
                "cleanup_source":args.cleanup_source}))
    except FileCLIError as exc:
        print(json.dumps({"error":exc.value},ensure_ascii=False));return 2
    print(json.dumps(value,ensure_ascii=False));return 0


if __name__=="__main__":raise SystemExit(main())
