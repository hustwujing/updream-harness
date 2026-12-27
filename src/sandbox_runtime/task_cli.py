from __future__ import annotations

from . import tool_io

import json,os,urllib.error,urllib.request


@tool_io.guarded("task")
def main(argv:list[str]|None=None)->int:
    parser=tool_io.Parser(prog="sandbox-task",
        description="Declare the structured outcome of one standalone task Turn")
    sub=parser.add_subparsers(dest="decision",required=True)
    complete=sub.add_parser("complete");complete.add_argument("--summary",required=True)
    complete.add_argument("--deliverable",action="append",default=[])
    complete.add_argument("--validation",action="append",default=[])
    continuation=sub.add_parser("continue");continuation.add_argument("--reason",required=True)
    continuation.add_argument("--next-step",required=True)
    action=sub.add_parser("action-required");action.add_argument("--reason",required=True)
    failure=sub.add_parser("fail");failure.add_argument("--reason",required=True)
    args=parser.parse_args(argv)
    if os.environ.get("HARNESS_TASK_MODE")!="1" or os.environ.get("HARNESS_CHILD_MODE")=="1":
        print(json.dumps({"error":"task_decision_requires_primary_task_mode"}));return 2
    value=vars(args);value["decision"]=value["decision"].replace("-","_")
    body=json.dumps(value,ensure_ascii=False,separators=(",",":")).encode()
    request=urllib.request.Request("http://127.0.0.1:8080/v1/task-decision",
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
