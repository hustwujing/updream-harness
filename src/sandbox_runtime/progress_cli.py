from __future__ import annotations

from . import tool_io

import json
import os
import urllib.error
import urllib.request


@tool_io.guarded("progress")
def main(argv:list[str]|None=None)->int:
    parser=tool_io.Parser(prog="sandbox-progress",
        description="Publish one bounded user-visible activity for a standalone task")
    parser.add_argument("--code",required=True)
    parser.add_argument("--title",required=True)
    parser.add_argument("--detail",default="")
    args=parser.parse_args(argv)
    if os.environ.get("HARNESS_TASK_MODE")!="1" or os.environ.get("HARNESS_CHILD_MODE")=="1":
        print(json.dumps({"error":"public_activity_requires_primary_task_mode"}))
        return 2
    body=json.dumps({"code":args.code,"title":args.title,"detail":args.detail},
        ensure_ascii=False,separators=(",",":")).encode()
    request=urllib.request.Request("http://127.0.0.1:8080/v1/public-activity",
        data=body,method="POST",headers={"Content-Type":"application/json"})
    tool_io.writing()
    with urllib.request.urlopen(request,timeout=20) as response:
        raw=response.read()
        headers=getattr(response,"headers",{})
        value=tool_io.receipt(raw,headers=headers)
        if value.get("accepted") is not True or type(value.get("replayed")) is not bool:
            tool_io.invalid_receipt(headers)
        print(raw.decode())
        return 0


if __name__=="__main__":raise SystemExit(main())
