from __future__ import annotations

import argparse
import json
import os
import urllib.error
import urllib.request


def main(argv:list[str]|None=None)->int:
    parser=argparse.ArgumentParser(prog="sandbox-progress",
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
    try:
        with urllib.request.urlopen(request,timeout=20) as response:
            print(response.read().decode())
            return 0
    except urllib.error.HTTPError as exc:
        print(exc.read().decode())
        return 1


if __name__=="__main__":raise SystemExit(main())
