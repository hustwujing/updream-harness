from __future__ import annotations

import argparse
import json
from urllib.error import HTTPError,URLError
import urllib.request


BASE="http://127.0.0.1:8080/v1/workspace/files"


def call(path:str,value:dict)->dict:
    request=urllib.request.Request(BASE+path,data=json.dumps(value).encode(),method="POST",
        headers={"Content-Type":"application/json"})
    try:
        with urllib.request.urlopen(request,timeout=300) as response:
            return json.loads(response.read())
    except HTTPError as exc:
        try:detail=json.loads(exc.read()).get("detail")
        except (ValueError,TypeError):detail=None
        raise RuntimeError(str(detail or exc.reason or "sandbox-file request failed")) from None
    except URLError as exc:
        raise RuntimeError("sandbox-file Runtime unavailable: "+str(exc.reason)) from None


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
    args=parser.parse_args(argv)
    try:
        value=(call("/allocate",{"role":args.role,"name":args.name})
            if args.command=="allocate" else call("/deliver",{
                "source":args.source,"name":args.name,
                "cleanup_source":args.cleanup_source}))
    except RuntimeError as exc:
        print(json.dumps({"error":str(exc)},ensure_ascii=False));return 2
    print(json.dumps(value,ensure_ascii=False));return 0


if __name__=="__main__":raise SystemExit(main())
