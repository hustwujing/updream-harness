from __future__ import annotations

from . import tool_io

import json
import os
import re
from pathlib import Path

import httpx

from .state import capability_token_file


@tool_io.guarded("artifact")
def main(argv: list[str] | None = None) -> int:
    parser=tool_io.Parser(prog='sandbox-artifact')
    commands=parser.add_subparsers(dest='command',required=True)
    emit=commands.add_parser('emit')
    emit.add_argument('--job-id',required=True);emit.add_argument('--generation',type=int,required=True)
    emit.add_argument('--path',required=True);emit.add_argument('--role',required=True)
    emit.add_argument('--item-key',required=True);emit.add_argument('--position',type=int,required=True)
    emit.add_argument('--filename',required=True)
    emit.add_argument('--disposition',choices=('candidate','workspace','delivery'),required=True)
    emit.add_argument('--mime',default='application/octet-stream')
    fetch=commands.add_parser('fetch')
    fetch.add_argument('--artifact-id',required=True)
    fetch.add_argument('--output',required=True)
    args=parser.parse_args(argv)
    if args.command=='fetch':
        output=Path(args.output)
        if output.is_dir() or not output.parent.is_dir():
            print(json.dumps({'error':'Artifact output must have an existing parent directory'}))
            return 2
        gateway=os.environ.get('HARNESS_GATEWAY_URL','').rstrip('/')
        token_file=capability_token_file()
        if not gateway or not token_file.is_file():
            print(json.dumps({'error':'Harness Gateway capability is not configured'}))
            return 2
        size,digest=tool_io.download(gateway+f'/v1/job-artifacts/{args.artifact_id}/content',
            {'Authorization':'Bearer '+token_file.read_text().strip()},output,timeout=3600)
        print(json.dumps({'artifact_id':args.artifact_id,'path':str(output),
            'size':size,'sha256':digest}))
        return 0
    tool_io.writing()
    runtime=os.environ.get('SANDBOX_RUNTIME_URL','http://127.0.0.1:8080').rstrip('/')
    response=httpx.post(runtime+'/v1/job-artifacts/stage',json={
        'job_id':args.job_id,'generation':args.generation,'path':args.path,
        'artifact_role':args.role,'item_key':args.item_key,'position':args.position,
        'filename':args.filename,'output_disposition':args.disposition,'mime':args.mime,
    },timeout=3600)
    return tool_io.checked_output(response,validate=lambda row:(
        row.get("job_id")==args.job_id and row.get("generation")==args.generation and
        re.fullmatch("[0-9a-f]{32}",str(row.get("artifact_id"))) and row.get("item_key")==args.item_key and
        row.get("position")==args.position and row.get("artifact_role")==args.role and
        row.get("output_disposition")==args.disposition and
        type(row.get("size")) is int and row["size"]>=0 and
        re.fullmatch("[0-9a-f]{64}",str(row.get("sha256"))) and
        row.get("object_ref")=="sha256:"+row["sha256"]))


if __name__=='__main__':raise SystemExit(main())
