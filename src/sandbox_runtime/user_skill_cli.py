from __future__ import annotations

import argparse,json,os,signal,subprocess,sys,urllib.error,urllib.request


def request(path:str,body:dict|None=None):
    encoded=(json.dumps(body,ensure_ascii=False,separators=(",",":")).encode()
        if body is not None else None)
    value=urllib.request.Request("http://127.0.0.1:8080"+path,data=encoded,
        method="POST" if body is not None else "GET",
        headers={"Content-Type":"application/json"} if body is not None else {})
    with urllib.request.urlopen(value,timeout=30) as response:return json.loads(response.read())


def main(argv:list[str]|None=None)->int:
    parser=argparse.ArgumentParser(prog="sandbox-skill",
        description="Discover and activate owner-scoped frozen private Skills")
    sub=parser.add_subparsers(dest="command",required=True)
    sub.add_parser("list")
    use=sub.add_parser("use");use.add_argument("skill_id")
    run=sub.add_parser("run");run.add_argument("skill_id");run.add_argument("--script",required=True)
    run.add_argument("--timeout",type=int,default=300)
    args,extra=parser.parse_known_args(argv)
    if args.command=="run" and not 1<=args.timeout<=3600:
        parser.error("--timeout must be between 1 and 3600 seconds")
    try:
        if args.command=="list":value=request("/v1/user-skills")
        else:
            value=request(f"/v1/user-skills/{args.skill_id}/use",{
                "script":args.script if args.command=="run" else ""})
            if args.command=="run":
                bootstrap=("import runpy,sys;root=sys.argv[1];script=sys.argv[2];"
                    "sys.path.insert(0,root);sys.argv=[script,*sys.argv[3:]];"
                    "runpy.run_path(script,run_name='__main__')")
                command=[sys.executable,"-I","-c",bootstrap,value["root"],value["script"],
                    *([item for item in extra if item!="--"])]
                process=subprocess.Popen(command,cwd="/workspace/project",start_new_session=True)
                try:return process.wait(timeout=args.timeout)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid,signal.SIGKILL);process.wait()
                    print(json.dumps({"error":"user_skill_script_timeout"}),file=sys.stderr);return 124
        print(json.dumps(value,ensure_ascii=False,indent=2));return 0
    except urllib.error.HTTPError as exc:
        print(exc.read().decode(),file=sys.stderr);return 1


if __name__=="__main__":raise SystemExit(main())
