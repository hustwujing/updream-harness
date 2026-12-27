from __future__ import annotations

from . import tool_io

import json
import os
from pathlib import Path

import httpx

from .state import capability_token_file


@tool_io.guarded("review")
def main(argv: list[str] | None = None) -> int:
    parser=tool_io.Parser(prog="sandbox-review")
    parser.add_argument("--request",required=True,help="JSON object or path")
    args=parser.parse_args(argv);raw=args.request
    if raw.lstrip().startswith(("{","[")):source=raw
    else:
        path=Path(raw);source=path.read_text() if path.is_file() else raw
    value=json.loads(source)
    if not isinstance(value,dict):parser.error("Review request must be an object")
    if os.environ.get("HARNESS_CHILD_MODE")=="1":
        print(json.dumps({"error":"A Child Harness cannot create a Reviewer"}));return 2
    if (not isinstance(value.get("artifact_ids"),list) or not 1<=len(value["artifact_ids"])<=100
            or not isinstance(value.get("rubric"),str) or not 1<=len(value["rubric"])<=20000
            or not isinstance(value.get("idempotency_key"),str) or not 8<=len(value["idempotency_key"])<=160):
        raise tool_io.ToolFailure("request_invalid",phase="input_validation",
            guidance="Provide artifact_ids, rubric and an 8-160 character idempotency_key.")
    value.setdefault("harness",os.environ.get("HARNESS_KIND",""))
    value.setdefault("model",os.environ.get("HARNESS_MODEL",""))
    base=os.environ.get("HARNESS_GATEWAY_URL","").rstrip("/")
    token=capability_token_file()
    if not base or not token.is_file():
        print(json.dumps({"error":"Harness Gateway capability is not configured"}));return 2
    tool_io.writing()
    response=httpx.post(base+"/v1/reviews",headers={"Authorization":"Bearer "+token.read_text().strip()},
        json=value,timeout=30)
    return tool_io.checked_output(response,validate=tool_io.prepared_group)


if __name__=="__main__":raise SystemExit(main())
