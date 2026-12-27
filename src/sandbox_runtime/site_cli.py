from __future__ import annotations

from . import tool_io

import json
import os
from pathlib import Path
import hashlib

import httpx

from sandbox_harness.common.sites.site_bundle import (build_site_archive, normalize_site_slug)
from .state import capability_token_file


@tool_io.guarded("site")
def main(argv: list[str] | None = None) -> int:
    parser = tool_io.Parser(prog="sandbox-site")
    sub = parser.add_subparsers(dest="command", required=True)
    prepare = sub.add_parser("prepare", help="Validate a static site and create a deployment draft")
    prepare.add_argument("--source", required=True)
    prepare.add_argument("--name", required=True)
    prepare.add_argument("--slug", required=True)
    prepare.add_argument("--idempotency-key", default="")
    status = sub.add_parser("status", help="Read a deployment job")
    status.add_argument("--job-id", required=True)
    args = parser.parse_args(argv)
    base = os.environ.get("HARNESS_GATEWAY_URL", "").rstrip("/")
    if not base:
        print(json.dumps({"error":"HARNESS_GATEWAY_URL is not configured"}, ensure_ascii=False))
        return 2
    token = capability_token_file().read_text(encoding="utf-8").strip()
    headers = {"Authorization":"Bearer " + token}
    if args.command == "status":
        response = httpx.get(base + f"/v1/sites/jobs/{args.job_id}", headers=headers, timeout=20)
        return tool_io.checked_output(response,validate=lambda row:row.get("id")==args.job_id)
    source = Path(args.source).resolve()
    allowed = Path(os.environ.get("SANDBOX_SITE_OUTPUT_ROOT", "/workspace/outputs")).resolve()
    if source != allowed and allowed not in source.parents:
        parser.error("site source must be inside /workspace/outputs")
    if not 1 <= len(args.name.strip()) <= 120:
        parser.error("site name must contain 1-120 characters")
    try:
        slug = normalize_site_slug(args.slug)
        archive, files = build_site_archive(source)
    except ValueError as exc:
        parser.error(str(exc))
    identity=json.dumps([os.getenv("HARNESS_TURN_ID",""),args.name.strip(),slug,
        hashlib.sha256(archive).hexdigest()],separators=(",",":")).encode()
    params = {"name":args.name.strip(), "slug":slug,
        "idempotency_key":args.idempotency_key or "sandbox-site-" + hashlib.sha256(identity).hexdigest()}
    tool_io.writing()
    response = httpx.post(base + "/v1/sites/drafts", headers={**headers,
        "Content-Type":"application/x-tar"}, params=params, content=archive, timeout=120)
    if not response.is_success:tool_io.reject(response.status_code,response.headers,response.text)
    value=tool_io.receipt(response.text,headers=getattr(response,"headers",{}))
    if not value.get("id"):tool_io.invalid_receipt()
    value["validated_files"]=len(files)
    print(json.dumps(value,ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
