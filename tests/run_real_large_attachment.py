#!/usr/bin/env python3
"""Real Ali regression for bounded large-attachment materialization."""
import argparse,asyncio,hashlib,json,time,uuid
from pathlib import Path

import httpx


async def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--base-url",default="http://127.0.0.1:24767/")
    parser.add_argument("--report",required=True)
    parser.add_argument("--timeout",type=int,default=600)
    args=parser.parse_args();started=time.monotonic();thread_id=""
    pattern=hashlib.sha256(b"large-attachment-real-ali").digest()
    size=40*1024*1024+123
    payload=(pattern*((size+len(pattern)-1)//len(pattern)))[:size]
    digest=hashlib.sha256(payload).hexdigest()
    result={"passed":False,"case":"AT01","bytes":size,"sha256":digest}
    async with httpx.AsyncClient(base_url=args.base_url,timeout=None,trust_env=False) as client:
        try:
            username="attachment.real."+uuid.uuid4().hex[:10]
            response=await client.post("api/auth/register",json={"username":username,
                "password":"large attachment real password"});response.raise_for_status()
            uploaded=await client.post("api/uploads",params={"name":"large-input.bin",
                "mime":"application/octet-stream"},content=payload);uploaded.raise_for_status()
            catalog=(await client.get("api/catalog/harnesses")).json()
            codex=next(row for row in catalog if row["id"]=="codex")
            model=next(row["id"] for row in codex["models"] if row.get("available",True))
            created=await client.post("api/threads",json={"harness":"codex","model":model,
                "reasoning_level":"standard","title":"Large attachment real transfer"})
            created.raise_for_status();thread_id=created.json()["id"]
            turn=await client.post(f"api/threads/{thread_id}/turns",json={
                "message":("Compute SHA-256 of /workspace/inbox/large-input.bin with a local tool. "
                    f"Reply with exactly LARGE-ATTACHMENT-OK {size} {digest} and nothing else."),
                "attachments":[uploaded.json()],"idempotency_key":uuid.uuid4().hex,
                "delivery_mode":"queue"})
            turn.raise_for_status();turn_id=turn.json()["id"]
            deadline=time.monotonic()+args.timeout;terminal=None
            while time.monotonic()<deadline:
                rows=(await client.get(f"api/threads/{thread_id}/turns")).json()
                terminal=next(row for row in rows if row["id"]==turn_id)
                if terminal["state"] in {"COMPLETED","FAILED","CANCELLED"}:break
                await asyncio.sleep(.5)
            expected=f"LARGE-ATTACHMENT-OK {size} {digest}"
            items=(await client.get(f"api/threads/{thread_id}/items")).json()
            messages=[row["summary"].strip() for row in items
                if row["turn_id"]==turn_id and row["type"]=="agent_message"]
            if not terminal or terminal["state"]!="COMPLETED" or expected not in messages:
                raise AssertionError("large_attachment_real_transfer_failed")
            result.update(passed=True,thread_id=thread_id,turn_id=turn_id,
                runtime_code_bundle_digest=terminal["runtime_code_bundle_digest"],
                exact_digest_verified=True)
        except Exception as exc:
            result["reason"]=type(exc).__name__+":"+str(exc)[:300]
        finally:
            if thread_id:
                try:await client.delete(f"api/threads/{thread_id}")
                except Exception:pass
    result["elapsed_seconds"]=round(time.monotonic()-started,3)
    target=Path(args.report);target.parent.mkdir(parents=True,exist_ok=True)
    target.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n")
    print(json.dumps(result,ensure_ascii=False),flush=True)
    if not result["passed"]:raise SystemExit(2)


if __name__=="__main__":asyncio.run(main())
