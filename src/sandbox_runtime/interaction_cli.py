from __future__ import annotations

from . import tool_io

import json
import urllib.request


@tool_io.guarded("interact")
def main() -> None:
    parser = tool_io.Parser(description="Request an answer or approval from the current user")
    parser.add_argument("kind", choices=["question", "approval"])
    parser.add_argument("--prompt", required=True)
    parser.add_argument("--question", action="append", default=[], help="id=question text")
    parser.add_argument("--option", action="append", default=[])
    args = parser.parse_args()
    questions = []
    for value in args.question:
        identity, separator, text = value.partition("=")
        if not separator or not identity or not text:
            parser.error("--question must use id=question text")
        questions.append({"id": identity, "question": text, "options": args.option})
    body = json.dumps({"kind": args.kind, "prompt": args.prompt,
        "questions": questions, "options": args.option}).encode()
    request = urllib.request.Request("http://127.0.0.1:8080/v1/native-interactions",
        data=body, method="POST", headers={"Content-Type": "application/json"})
    tool_io.writing()
    with urllib.request.urlopen(request, timeout=86400) as response:
        raw=response.read()
        value=tool_io.receipt(raw,headers=getattr(response,"headers",{}))
        if "interaction_id" not in value or not value.get("action"):
            tool_io.invalid_receipt(getattr(response,"headers",{}))
        print(raw.decode())


if __name__ == "__main__":
    main()
