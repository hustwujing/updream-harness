from __future__ import annotations

from . import tool_io

import argparse
import json
import os
import time
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

from .background_cli import BackgroundCLIError, call


def local_json(path: str) -> dict:
    request=Request("http://127.0.0.1:8080"+path,method="GET")
    with build_opener(ProxyHandler({})).open(request,timeout=10) as response:
        return tool_io.decode(response.read())


def wait_ready(port: int, timeout: float) -> None:
    deadline=time.monotonic()+timeout
    opener=build_opener(ProxyHandler({}))
    last="preview_not_ready"
    while time.monotonic()<deadline:
        try:
            with opener.open(f"http://127.0.0.1:{port}/",timeout=min(2,timeout)) as response:
                if 200<=response.status<400:break
                last=f"preview_http_{response.status}"
        except HTTPError as exc:last=f"preview_http_{exc.code}"
        except (URLError,OSError) as exc:last=type(exc).__name__
        time.sleep(.25)
    else:raise BackgroundCLIError({"code":"preview_readiness_failed",
        "message":"Preview did not return HTTP 2xx/3xx before the readiness deadline",
        "retryable":True,"allowed_actions":["inspect","restart"],"reason":last})
    ports=local_json("/v1/inspect/ports").get("items",[])
    listener=next((row for row in ports if int(row.get("port") or 0)==port),None)
    if not listener or str(listener.get("address") or "") not in {"0.0.0.0","::"}:
        raise BackgroundCLIError({"code":"preview_not_externally_bound",
            "message":"Preview must listen on 0.0.0.0 or :: for owner-scoped access",
            "retryable":False,"allowed_actions":["restart"]})


@tool_io.guarded("preview")
def main() -> None:
    parser=tool_io.Parser(description="Start a supervised owner-previewable service")
    commands=parser.add_subparsers(dest="command",required=True)
    start=commands.add_parser("start")
    start.add_argument("--name",required=True);start.add_argument("--port",type=int,required=True)
    start.add_argument("--cwd");start.add_argument("--replaces",default="")
    start.add_argument("--timeout",type=float,default=3600)
    start.add_argument("--ready-timeout",type=float,default=30)
    start.add_argument("argv",nargs=argparse.REMAINDER)
    stop=commands.add_parser("stop");stop.add_argument("job_id")
    status=commands.add_parser("status");status.add_argument("job_id")
    args=parser.parse_args();job=None
    try:
        if args.command=="start":
            argv=args.argv[1:] if args.argv[:1]==["--"] else args.argv
            if not argv:parser.error("start requires an argv after --")
            if not 1024<=args.port<=65535:parser.error("--port must be between 1024 and 65535")
            if not .1<=args.ready_timeout<=120:parser.error("--ready-timeout must be between 0.1 and 120")
            job=call("POST",value={"name":args.name,"argv":argv,
                "cwd":args.cwd or os.getcwd(),"replaces":args.replaces,
                "lifecycle":"service","preview_port":args.port,
                "timeout_seconds":args.timeout})
            if not job.get("id"):tool_io.invalid_receipt()
            try:wait_ready(args.port,args.ready_timeout)
            except BaseException as failure:
                try:
                    stopped=call("POST","/"+job["id"]+"/stop")
                    confirmed=stopped.get("status") in {"completed","cancelled","failed","timed_out","stopped","interrupted"}
                except Exception:
                    confirmed=False
                if isinstance(failure,(KeyboardInterrupt,SystemExit)):raise
                detail=(failure.value if isinstance(failure,BackgroundCLIError)
                        else {"code":"preview_readiness_failed"})
                raise BackgroundCLIError({**detail,"job_id":job["id"],"cleanup_confirmed":confirmed,
                    "allowed_actions":["restart"] if confirmed else ["status","stop"],
                    "retryable":False}) from None
            result={**job,"ready":True,"preview_available":True}
        elif args.command=="stop":result=call("POST","/"+args.job_id+"/stop")
        else:
            result=call("GET","/"+args.job_id)
            if result.get("id")!=args.job_id:tool_io.invalid_receipt()
        print(json.dumps(result,ensure_ascii=False))
    except BackgroundCLIError as exc:
        print(json.dumps(exc.value,ensure_ascii=False),file=os.sys.stderr)
        raise SystemExit(2) from None


if __name__=="__main__":main()
