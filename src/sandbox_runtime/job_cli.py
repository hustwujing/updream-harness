from __future__ import annotations

from . import tool_io, catalog_output, tool_guides

import base64
import hashlib
import json
import os
from pathlib import Path
from typing import Literal

import httpx
from pydantic import BaseModel,ConfigDict,Field,model_validator

from sandbox_harness.common.contracts.job_contracts import (JobGroupCreate)
from .state import capability_token_file


def _json_value(raw: str):
    stripped = raw.lstrip()
    if stripped.startswith(("{", "[")):
        source = raw
    else:
        path = Path(raw)
        source = path.read_text() if path.is_file() else raw
    return json.loads(source)


def _value(raw: str) -> dict:
    value = _json_value(raw)
    if not isinstance(value, dict):
        raise ValueError("JobGroup payload must be a JSON object")
    return value


def _job_headers(token:str)->dict[str,str]:
    try:
        raw=token.split('.')[1];raw+='='*(-len(raw)%4)
        claims=json.loads(base64.urlsafe_b64decode(raw))
    except (IndexError,ValueError,TypeError,json.JSONDecodeError):return {}
    if claims.get('scope')!='job':return {}
    mapping={'x-updream-thread-id':'thread_id','x-updream-turn-id':'turn_id',
        'x-updream-group-id':'group_id','x-updream-job-id':'job_id',
        'x-updream-job-generation':'generation','x-updream-source-sandbox':'source_identity',
        'x-updream-descriptor-id':'descriptor_id','x-updream-descriptor-version':'descriptor_version',
        'x-updream-descriptor-digest':'descriptor_digest','x-updream-child-profile-id':'child_profile_id',
        'x-updream-runtime-profile-id':'runtime_profile_id'}
    headers={key:str(claims.get(field,'')) for key,field in mapping.items()}
    headers.update({'x-updream-operation':'check',
        'x-updream-artifact-ids':json.dumps(claims.get('artifact_ids',[]),separators=(',',':')),
        'x-updream-skill-ids':json.dumps(claims.get('skill_ids',[]),separators=(',',':'))})
    return headers


class DelegationTaskSpec(BaseModel):
    model_config=ConfigDict(extra="forbid",frozen=True)
    id:str=Field(min_length=1,max_length=100,pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
    objective:str=Field(min_length=1,max_length=20_000)
    inputs:tuple[str,...]=Field(default=(),max_length=100)
    skill_ids:tuple[str,...]=Field(default=(),max_length=32)
    result_mode:Literal["text","artifacts","mixed"]="artifacts"
    output_disposition:Literal["candidate","workspace","delivery"]|None=None
    max_items:int=Field(default=100,ge=1,le=1000)
    mime_patterns:tuple[str,...]=Field(default=(),max_length=100)
    operation_ids:tuple[str,...]=Field(default=(),max_length=32)
    capability_ids:tuple[str,...]=Field(default=(),max_length=32)

    @model_validator(mode="after")
    def validate_output_contract(self):
        if self.result_mode=="text" and self.output_disposition is not None:
            raise ValueError("output_disposition is invalid for text result_mode")
        if self.result_mode!="text" and self.output_disposition is None:
            raise ValueError("output_disposition is required for artifact result_mode")
        return self


class DelegationGroupSpec(BaseModel):
    model_config=ConfigDict(extra="forbid",frozen=True)
    tasks:tuple[DelegationTaskSpec,...]=Field(min_length=1,max_length=32)
    idempotency_key:str=Field(default="",max_length=160)
    public_title:str=Field(default="",max_length=120)
    suppress_continuation:bool=False


PREPARE_EXAMPLE = {
    "thread_id": "0" * 32,
    "origin_turn_id": "0" * 32,
    "idempotency_key": "replace-with-group-key",
    "public_title": "Segment an image",
    "jobs": [{
        "local_job_id": "segment",
        "kind": "operation",
        "descriptor_id": "image.segment",
        "descriptor_version": "1",
        "descriptor_digest": "0" * 64,
        "idempotency_key": "replace-with-job-key",
        "parameters": {"prompt": "foreground object"},
        "input_artifacts": [{"artifact_id": "0" * 32, "artifact_role": "source"}],
        "expected_outputs": [
            {"artifact_role": role, "output_disposition": "workspace", "min_items": 1}
            for role in ("foreground", "mask", "segmentation_report")
        ],
    }],
}


DELEGATION_EXAMPLE={"tasks":[
    {"id":"task-a","objective":"Complete one independent result","inputs":[],
        "skill_ids":[],"result_mode":"text"},
    {"id":"task-b","objective":"Complete the other independent result","inputs":[],
        "skill_ids":[],"result_mode":"artifacts","output_disposition":"delivery"},
]}


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(",",":"),
        ensure_ascii=True).encode()).hexdigest()


def compile_delegation(value:dict,catalog:dict,environment:dict[str,str]|None=None)->dict:
    environment=environment or os.environ;spec=DelegationGroupSpec.model_validate(value)
    thread_id=environment.get("HARNESS_THREAD_ID","");turn_id=environment.get("HARNESS_TURN_ID","")
    harness=environment.get("HARNESS_KIND","");model=environment.get("HARNESS_MODEL","")
    if not thread_id or not turn_id or not harness or not model:
        raise ValueError("Runtime delegation identity is incomplete")
    profiles={item.get("id"):item for item in catalog.get("child_execution_profiles",[])}
    profile=profiles.get("child-general")
    if not profile or harness not in profile.get("supported_harnesses",[]):
        raise ValueError("child-general does not support the current Harness")
    template=profile.get("job_template")
    if not isinstance(template,dict):raise ValueError("Child Harness Job template is unavailable")
    skills={item.get("id"):item for item in catalog.get("skills",[])}
    operations={item.get('id') for item in catalog.get('operations',[])}
    capabilities={item.get('id') for item in catalog.get('capabilities',[])}
    allowed=set(profile.get("allowed_skill_ids",[]))
    artifacts={}
    for item in catalog.get("input_artifacts",[]):
        artifacts[item.get("artifact_id")]=item
        artifacts[item.get("project_path")]=item
    jobs=[]
    for task in spec.tasks:
        selected=[]
        for skill_id in dict.fromkeys(task.skill_ids):
            skill=skills.get(skill_id)
            if not skill:raise ValueError("Unknown frozen Skill: "+skill_id)
            if skill_id not in allowed:raise ValueError("Skill is outside child-general: "+skill_id)
            if harness not in skill.get("supported_harnesses",[]):
                raise ValueError("Skill does not support current Harness: "+skill_id)
            requirements=list(skill.get('required_capabilities') or [])
            origins=list((skill.get('network') or {}).get('origins') or skill.get('network_origins') or [])
            if not set(requirements)<=set(task.capability_ids) or skill.get('requires_gpu'):
                raise ValueError("Skill requirements are outside child-general: "+skill_id)
            selected.append(skill_id)
        bindings=[]
        unknown_operations=set(task.operation_ids)-operations
        unknown_capabilities=set(task.capability_ids)-capabilities
        if unknown_operations:raise ValueError('Unknown frozen Operation: '+sorted(unknown_operations)[0])
        if unknown_capabilities:raise ValueError('Unknown frozen Capability: '+sorted(unknown_capabilities)[0])
        for index,reference in enumerate(dict.fromkeys(task.inputs),1):
            artifact=artifacts.get(reference)
            if not artifact:raise ValueError("Input is not a frozen Turn Artifact: "+reference)
            bindings.append({"artifact_id":artifact["artifact_id"],"artifact_role":f"input_{index}"})
        outputs=[] if task.result_mode=="text" else [{
            "artifact_role":"child_deliverables","output_disposition":task.output_disposition,
            "min_items":1 if task.result_mode=="artifacts" else 0,
            "max_items":task.max_items,"mime_patterns":list(task.mime_patterns),
            "max_item_bytes":512*1024*1024,"max_total_bytes":2*1024*1024*1024}]
        task_value=task.model_dump(mode="json")
        jobs.append({**template,"local_job_id":task.id,
            "idempotency_key":"delegate-job-"+_digest({"turn":turn_id,"task":task_value})[:48],
            "parameters":{"harness":harness,"model":model,"objective":task.objective},
            "input_artifacts":bindings,"expected_outputs":outputs,"skill_ids":selected})
        if task.operation_ids or task.capability_ids:
            jobs[-1]['resource_requirements']={
                'required_operation_ids':list(task.operation_ids),
                'required_capability_ids':list(task.capability_ids)}
        required_origins=[]
        for skill_id in selected:
            skill=skills[skill_id];required_origins.extend(
                (skill.get('network') or {}).get('origins') or skill.get('network_origins') or [])
        if required_origins:jobs[-1]['network_origins']=list(dict.fromkeys(required_origins))
    normalized=spec.model_dump(mode="json")
    group={"thread_id":thread_id,"origin_turn_id":turn_id,
        "idempotency_key":spec.idempotency_key or "delegate-"+_digest({
            "turn":turn_id,"spec":normalized})[:48],"jobs":jobs,"authorization_snapshot":{},
        "suppress_continuation":spec.suppress_continuation,"public_title":spec.public_title}
    return JobGroupCreate.model_validate(group).model_dump(mode="json")


@tool_io.guarded("job")
def main(argv: list[str] | None = None) -> int:
    parser = tool_io.Parser(prog="sandbox-job")
    sub = parser.add_subparsers(dest="command", required=True)
    tool_guides.add_guide(sub, media=False)
    catalog=sub.add_parser("catalog", help="Show registered Operations, Capabilities, Skills and Child Profiles")
    catalog_output.options(catalog)
    prepare = sub.add_parser("prepare", help="Validate and submit one complete parallel JobGroup",
        epilog="Replace example IDs, keys and descriptor metadata using the current sandbox-job catalog.")
    mode = prepare.add_mutually_exclusive_group(required=True)
    mode.add_argument("--request", help="JSON object or path to a JSON file")
    mode.add_argument("--example", action="store_true", help="Print a local template with placeholder IDs and digest")
    mode.add_argument("--schema", action="store_true", help="Print the JobGroupCreate JSON Schema locally")
    prepare.add_argument("--validate",action="store_true",help="Check request without submission or quote")
    prepare.add_argument("--public-title",default="",help="Short user-visible name for this JobGroup")
    delegate = sub.add_parser("delegate", help="Compile compact independent Child Harness tasks",
        epilog=('Artifact outputs require output_disposition=candidate|workspace|delivery. '
            'Use delivery for final user-facing files.'))
    choice=delegate.add_mutually_exclusive_group(required=True)
    choice.add_argument("--request", help="Compact tasks JSON object or path to a JSON file")
    choice.add_argument("--example",action="store_true",help="Print one valid compact request")
    choice.add_argument("--schema",action="store_true",help="Print the compact request JSON Schema")
    delegate.add_argument("--validate",action="store_true",help="Check request without submission or quote")
    delegate.add_argument("--public-title",default="",help="Short user-visible name for this JobGroup")
    edit = sub.add_parser("edit", help="Replace the editable members of one JobGroupDraft")
    edit.add_argument("--draft-id", required=True)
    edit.add_argument("--expected-digest", required=True)
    edit.add_argument("--jobs", required=True, help="JSON array or path to a JSON file")
    for name in ("draft",):
        command = sub.add_parser(name)
        command.add_argument("--draft-id", required=True)
    group = sub.add_parser("group"); group.add_argument("--group-id", required=True)
    job = sub.add_parser("job"); job.add_argument("--job-id", required=True)
    for command in (job,group):
        modes=command.add_mutually_exclusive_group()
        modes.add_argument("--summary", action="store_true", help="Status and public failure reasons without full results")
        modes.add_argument("--auto", action="store_true",help="Summarize large receipts. Omit for full data.")
    group.add_argument("--offset", type=int, default=0, help="Continue group --summary from next_offset")
    inspect = sub.add_parser("inspect",help="Run the frozen artifact.inspect inline Operation")
    inspect.add_argument("--artifact-id",required=True)
    cancel_job = sub.add_parser("cancel-job"); cancel_job.add_argument("--job-id", required=True)
    cancel_group = sub.add_parser("cancel-group"); cancel_group.add_argument("--group-id", required=True)
    args = parser.parse_args(argv)
    if args.command=="guide":return tool_guides.show_guide(args)
    if args.command=="catalog":catalog_output.validate(parser,args)
    if args.command=="group" and (args.offset<0 or (args.offset and not args.summary)):
        parser.error("offset requires --summary and must be nonnegative")
    if args.command in {"prepare", "delegate"}:
        if args.example:
            example = PREPARE_EXAMPLE if args.command == "prepare" else DELEGATION_EXAMPLE
            print(json.dumps(example, ensure_ascii=False, indent=2))
            return 0
        if args.schema:
            spec = JobGroupCreate if args.command == "prepare" else DelegationGroupSpec
            print(json.dumps(spec.model_json_schema(), ensure_ascii=False, separators=(",", ":")))
            return 0
    if args.command=="inspect" and os.environ.get("HARNESS_CHILD_MODE")!="1":
        print(json.dumps({"error":"sandbox-job inspect is Job-only; use sandbox-artifact fetch "
            "to retrieve a reviewed Child Artifact"}))
        return 2
    base = os.environ.get("HARNESS_GATEWAY_URL", "").rstrip("/")
    token_file = capability_token_file()
    if not base or not token_file.is_file():
        print(json.dumps({"error": "Harness Gateway capability is not configured"}))
        return 2
    token=token_file.read_text().strip()
    headers = {"Authorization": "Bearer " + token,**_job_headers(token)}
    try:
        if args.command == "catalog":
            response = httpx.get(base + "/v1/execution/catalog", headers=headers, timeout=20)
            return catalog_output.output(response,args)
        elif args.command in {"prepare","delegate"}:
            if os.environ.get("HARNESS_CHILD_MODE") == "1" and args.command=="delegate":
                print(json.dumps({"error":"A Child Harness cannot delegate another JobGroup"}))
                return 2
            payload=_value(args.request)
            if args.command=="delegate":
                spec=DelegationGroupSpec.model_validate(payload)
                if len({task.id for task in spec.tasks})!=len(spec.tasks):
                    raise tool_io.ToolFailure("request_invalid",phase="input_validation",
                        guidance="Use a distinct id for each independent task in the same group.")
                catalog_response=httpx.get(base+"/v1/execution/catalog",headers=headers,timeout=20)
                payload=compile_delegation(payload,tool_io.checked(catalog_response))
            else:
                # Runtime initialization is the authority for the current Turn.
                # A resumed native Harness may repeat a prior Turn identity from
                # its transcript; never let that stale value escape the current
                # capability boundary.
                if thread_id:=os.environ.get("HARNESS_THREAD_ID",""):
                    payload["thread_id"]=thread_id
                if turn_id:=os.environ.get("HARNESS_TURN_ID",""):
                    payload["origin_turn_id"]=turn_id
            if args.public_title:
                payload["public_title"]=args.public_title
            group=JobGroupCreate.model_validate(payload)
            if args.validate:
                if args.command=="prepare":
                    frozen=tool_io.checked(httpx.get(base+"/v1/execution/catalog",headers=headers,timeout=20))
                    templates=[row["job_template"] for section in ("child_execution_profiles","operations","capabilities")
                               for row in frozen.get(section,[]) if row.get("job_template")]
                    inputs={row["artifact_id"] for row in frozen.get("input_artifacts",[])}
                    for job in group.jobs:
                        values=job.model_dump(mode="json")
                        if not any(all(values.get(k)==v for k,v in template.items()) for template in templates):
                            raise tool_io.ToolFailure("request_invalid",phase="input_validation",
                                guidance="Use an exact job_template from sandbox-job catalog.")
                        if any(item["artifact_id"] not in inputs for item in values["input_artifacts"]):
                            raise tool_io.ToolFailure("request_invalid",phase="input_validation",
                                guidance="Select input_artifacts from this Turn's catalog.")
                print(json.dumps({"valid":True,"submitted":False,"scope":"request_contract"}))
                return 0
            tool_io.writing()
            response = httpx.post(base + "/v1/job-group-drafts", headers=headers, json=payload, timeout=30)
        elif args.command == "edit":
            jobs_value = _json_value(args.jobs)
            jobs = (jobs_value.get("jobs")
                if isinstance(jobs_value, dict) and set(jobs_value) == {"jobs"} else jobs_value)
            if not isinstance(jobs, list):
                raise ValueError("--jobs must contain a JSON array or {\"jobs\": [...]} object")
            tool_io.writing()
            response = httpx.patch(base + f"/v1/job-group-drafts/{args.draft_id}", headers=headers,
                json={"expected_digest": args.expected_digest, "jobs": jobs}, timeout=30)
        elif args.command == "inspect":
            headers["x-updream-operation-id"]="artifact.inspect"
            response=httpx.get(base+"/v1/operations/artifact.inspect",headers=headers,
                params={"artifact_id":args.artifact_id},timeout=20)
        elif args.command == "draft":
            response = httpx.get(base + f"/v1/job-group-drafts/{args.draft_id}", headers=headers, timeout=20)
        elif args.command in {"group", "cancel-group"}:
            path = f"/v1/job-groups/{args.group_id}" + ("/cancel" if args.command == "cancel-group" else "")
            tool_io.writing(args.command.startswith("cancel-"))
            response = (httpx.post if args.command == "cancel-group" else httpx.get)(
                base + path, headers=headers, timeout=20)
        else:
            path = f"/v1/jobs/{args.job_id}" + ("/cancel" if args.command == "cancel-job" else "")
            tool_io.writing(args.command.startswith("cancel-"))
            response = (httpx.post if args.command == "cancel-job" else httpx.get)(
                base + path, headers=headers, timeout=20)
    except ValueError as exc:
        from pydantic import ValidationError
        if isinstance(exc,ValidationError):
            fields=[".".join(map(str,e["loc"])) for e in exc.errors(include_input=False,include_context=False)[:8]]
            parser.error("request_invalid: check "+", ".join(fields))
        parser.error("request_invalid: check JSON, required fields and catalog compatibility")
    def valid(row):
        if args.command in {"prepare","delegate"}:return tool_io.prepared_group(row)
        if args.command in {"job","cancel-job"}:return row.get("id")==args.job_id
        if args.command in {"edit","draft"}:return row.get("id")==args.draft_id
        if args.command=="group":
            return isinstance(row.get("group"),dict) and row["group"].get("id")==args.group_id
        if args.command=="cancel-group":return isinstance(row.get("jobs"),list)
        return True
    if args.command in {"job","group"} and (args.summary or
            (args.auto and len(response.text.encode())>catalog_output.SUMMARY_BYTES)):
        if not response.is_success:
            tool_io.reject(response.status_code,getattr(response,"headers",{}),response.text)
        value=tool_io.receipt(response.text,headers=getattr(response,"headers",{}))
        if not valid(value):
            tool_io.invalid_receipt()
        print(catalog_output.encode(catalog_output.status_summary(value,args.command,getattr(args,"offset",0))))
        return 0
    return tool_io.checked_output(response,validate=valid)


if __name__ == "__main__":
    raise SystemExit(main())
