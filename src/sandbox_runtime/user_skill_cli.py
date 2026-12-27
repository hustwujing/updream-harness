from __future__ import annotations

from . import tool_io

import ast,json,os,re,signal,subprocess,sys,urllib.error,urllib.request,zipfile
from pathlib import Path


def audit_skill(root_value:str)->dict:
    root=Path(root_value).resolve()
    if not root.is_dir():raise ValueError("user_skill_root_invalid")
    blockers=[];warnings=[]
    for path in sorted(root.rglob("*.py")):
        if path.is_symlink() or not path.is_file():continue
        relative=path.relative_to(root).as_posix()
        try:tree=ast.parse(path.read_text("utf-8"),filename=relative)
        except (UnicodeDecodeError,SyntaxError) as exc:
            blockers.append({"path":relative,"code":"python_syntax_invalid","line":getattr(exc,"lineno",0) or 0});continue
        imports={alias.name.split(".",1)[0] for node in ast.walk(tree)
            if isinstance(node,(ast.Import,ast.ImportFrom)) for alias in (
                node.names if isinstance(node,ast.Import) else [ast.alias(name=node.module or "")])}
        if imports&{"pip","ensurepip"}:
            blockers.append({"path":relative,"code":"runtime_package_install_forbidden","line":1})
        if imports&{"requests","httpx","urllib","socket","websockets"}:
            warnings.append({"path":relative,"code":"public_network_required","line":1})
        for node in ast.walk(tree):
            if isinstance(node,ast.Call):
                name=(node.func.id if isinstance(node.func,ast.Name) else
                    node.func.attr if isinstance(node.func,ast.Attribute) else "")
                if name in {"input","getpass"}:
                    blockers.append({"path":relative,"code":"interactive_input_unsupported",
                        "line":getattr(node,"lineno",0)})
                if name in {"getenv"} or (isinstance(node.func,ast.Attribute)
                        and isinstance(node.func.value,ast.Name) and node.func.value.id=="environ"):
                    warnings.append({"path":relative,"code":"environment_assumption",
                        "line":getattr(node,"lineno",0)})
            if (isinstance(node,ast.Subscript) and isinstance(node.value,ast.Attribute)
                    and isinstance(node.value.value,ast.Name) and node.value.value.id=="os"
                    and node.value.attr=="environ"):
                warnings.append({"path":relative,"code":"environment_assumption",
                    "line":getattr(node,"lineno",0)})
            if isinstance(node,ast.Constant) and isinstance(node.value,str) and re.match(
                    r"^(?:/home/|/Users/|[A-Za-z]:[\\/])",node.value):
                blockers.append({"path":relative,"code":"host_absolute_path",
                    "line":getattr(node,"lineno",0)})
    return {"compatible":not blockers,"blockers":blockers,"warnings":warnings}


def pack_skill(root_value:str,output_value:str)->dict:
    root=Path(root_value).resolve();output=Path(output_value).resolve();audit=audit_skill(str(root))
    if not audit["compatible"]:raise ValueError("user_skill_python_incompatible:"+
        ",".join(sorted({item["code"] for item in audit["blockers"]})))
    delivery=Path("/workspace/outputs").resolve()
    if not root.is_dir() or not output.is_relative_to(delivery) or not output.name.endswith(".skill.zip"):
        raise ValueError("user_skill_pack_path_invalid")
    files=[];total=0
    for path in sorted(root.rglob("*")):
        if path.is_symlink():raise ValueError("user_skill_pack_symlink_forbidden")
        if not path.is_file():continue
        relative=path.relative_to(root).as_posix()
        if any(part in {"",".",".."} or part.startswith(".") for part in Path(relative).parts):
            raise ValueError("user_skill_pack_path_invalid")
        size=path.stat().st_size;total+=size
        if len(files)>=100 or size>10*1024*1024 or total>50*1024*1024:
            raise ValueError("user_skill_pack_size_limit")
        if Path(relative).suffix.lower() in {".zip",".tar",".gz",".bz2",".xz",".whl"}:
            raise ValueError("user_skill_pack_nested_archive")
        files.append((relative,path))
    if not any(relative=="SKILL.md" for relative,_ in files):
        raise ValueError("user_skill_entry_missing")
    entry=(root/"SKILL.md").read_text("utf-8")
    if not re.match(r"^---\n(?=.*^name:\s*\S+)(?=.*^description:\s*\S+).*?\n---\n",
            entry,re.MULTILINE|re.DOTALL):raise ValueError("user_skill_frontmatter_invalid")
    output.parent.mkdir(parents=True,exist_ok=True);temporary=output.with_suffix(output.suffix+".tmp")
    with zipfile.ZipFile(temporary,"w",zipfile.ZIP_DEFLATED) as archive:
        for relative,path in files:
            info=zipfile.ZipInfo(relative,(1980,1,1,0,0,0));info.compress_type=zipfile.ZIP_DEFLATED
            info.external_attr=0o100444<<16;archive.writestr(info,path.read_bytes())
    temporary.replace(output)
    return {"path":str(output),"files":len(files),"unpacked_bytes":total,"audit":audit,
        "instruction":"Deliver this .skill.zip file; the user can add it to My Skills from its file card."}


def request(path:str,body:dict|None=None,*,timeout:int=30):
    encoded=(json.dumps(body,ensure_ascii=False,separators=(",",":")).encode()
        if body is not None else None)
    value=urllib.request.Request("http://127.0.0.1:8080"+path,data=encoded,
        method="POST" if body is not None else "GET",
        headers={"Content-Type":"application/json"} if body is not None else {})
    tool_io.writing(body is not None)
    with urllib.request.urlopen(value,timeout=timeout) as response:
        headers=getattr(response,"headers",{})
        result=tool_io.receipt(response.read(),headers=headers)
        if path.endswith("/use") and result["skill_id"]!=path.split("/")[-2]:
            tool_io.invalid_receipt(headers)
        return result


@tool_io.guarded("skill")
def main(argv:list[str]|None=None)->int:
    parser=tool_io.Parser(prog="sandbox-skill",
        description="Discover and activate owner-scoped frozen private Skills")
    sub=parser.add_subparsers(dest="command",required=True)
    sub.add_parser("list")
    audit=sub.add_parser("audit",help="Check Python files for sandbox compatibility")
    audit.add_argument("--root",required=True)
    pack=sub.add_parser("pack",help="Package a skill-creator folder as an installable delivery")
    pack.add_argument("--root",required=True);pack.add_argument("--output",required=True)
    use=sub.add_parser("use");use.add_argument("skill_id")
    for action,label in (("enable","enabling"),("disable","disabling"),("delete","deleting")):
        operation=sub.add_parser(action+"-request",
            help=f"Ask the owner to confirm {label} a private Skill")
        operation.add_argument("slug",help="Exact private Skill slug")
    run=sub.add_parser("run");run.add_argument("skill_id");run.add_argument("--script",required=True)
    run.add_argument("--timeout",type=int,default=300)
    args,extra=parser.parse_known_args(argv)
    tool_io.preflight(args)
    if args.command=="run" and not 1<=args.timeout<=3600:
        parser.error("--timeout must be between 1 and 3600 seconds")
    if args.command!="run" and extra:
        parser.error("unexpected arguments")
    try:
        if args.command=="audit":value=audit_skill(args.root)
        elif args.command=="pack":value=pack_skill(args.root,args.output)
        elif args.command=="list":value=request("/v1/user-skills")
        elif args.command.endswith("-request"):
            if not re.fullmatch(r"[a-z][a-z0-9-]{0,62}",args.slug):
                raise ValueError("user_skill_slug_invalid")
            action=args.command.removesuffix("-request")
            labels={"enable":"启用","disable":"禁用","delete":"删除"}
            decision=request("/v1/native-interactions",{
                "kind":"approval", "prompt":f"{labels[action]}我的个人 Skill「{args.slug}」？",
                "skill_action":action,"skill_slug":args.slug},timeout=86400)
            applied=decision.get("action")=="approve"
            value={"slug":args.slug,"action":action,"applied":applied,
                "status":action+"d" if applied else
                    "rejected" if decision.get("action")=="reject" else "unavailable"}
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
    except ValueError as exc:
        code=str(exc).partition(":")[0]
        if not re.fullmatch("user_skill_[a-z_]{1,64}",code):code="tool_input_invalid"
        raise tool_io.ToolFailure(code,phase="input_validation") from None


if __name__=="__main__":raise SystemExit(main())
