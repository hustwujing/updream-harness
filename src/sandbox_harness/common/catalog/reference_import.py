"""Private operation registration for an exact, confirmed library member."""
import hashlib
import json

from pydantic import Field
from sandbox_harness.common.catalog.job_catalog import JobCatalog, JobCatalogPayload, OperationDescriptor
from sandbox_harness.common.catalog.reference_client import ClipSelection, MemberSelection, ResearchQuery, ReferenceSelection, ReferenceUnavailable
from sandbox_harness.common.contracts.job_contracts import JobExpectedOutput, JobGroupCreate, JobRequest


class BrowserImport(MemberSelection):
    turn_id: str = Field(pattern=r"^[a-f0-9]{32}$")


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def import_catalog():
    descriptor=dict(id='reference.import',version='1',execution_mode='durable',timeout_seconds=240,
        parameter_schema=MemberSelection.model_json_schema(),output_roles=['reference'],
        side_effects=True,billable=False,creates_artifacts=True,
        retry_policy={'max_pre_accept_attempts':1,'max_collection_attempts':2,'deterministic':True},
        reconciliation_policy={'supported':True},cancellation_policy={'supported':True})
    op=OperationDescriptor(**descriptor,digest=digest(descriptor))
    discover=dict(id='reference.discover',version='1',execution_mode='durable',timeout_seconds=150,
        parameter_schema=ResearchQuery.model_json_schema(),side_effects=True,billable=True,creates_artifacts=False,
        retry_policy={'max_pre_accept_attempts':1,'max_collection_attempts':1,'deterministic':False},
        reconciliation_policy={'supported':False},cancellation_policy={'supported':False})
    research=OperationDescriptor(**discover,digest=digest(discover))
    preview={**descriptor,'id':'reference.clip','parameter_schema':ClipSelection.model_json_schema(),
        'retry_policy':{'max_pre_accept_attempts':1,'max_collection_attempts':1,'deterministic':True}}
    clip=OperationDescriptor(**preview,digest=digest(preview))
    payload=JobCatalogPayload(operations=(op,research,clip))
    return JobCatalog(payload,digest(payload.model_dump(mode='json')))


def import_group(thread_id,turn_id,selection:MemberSelection|ClipSelection):
    clip=isinstance(selection,ClipSelection)
    op=import_catalog().payload.operations[2 if clip else 0]
    values=selection.model_dump(include=set((ClipSelection if clip else MemberSelection).model_fields))
    key='reference-'+digest([thread_id,turn_id,values])
    contract=JobExpectedOutput(artifact_role='reference',output_disposition='workspace',
        min_items=1,max_items=1,mime_patterns=('image/png','image/jpeg','image/webp','video/mp4',
            'video/quicktime','video/webm','audio/wav','audio/mpeg','audio/mp4'))
    if clip:
        contract=JobExpectedOutput(artifact_role='reference',output_disposition='workspace',
            min_items=1,max_items=1,mime_patterns=('video/mp4',),max_item_bytes=24*1024**2,max_total_bytes=24*1024**2)
    request=JobRequest(local_job_id='material',adapter=op.id,descriptor_id=op.id,
        descriptor_version=op.version,descriptor_digest=op.digest,parameters=values,
        idempotency_key=key,expected_outputs=(contract,),kind='operation')
    return JobGroupCreate(thread_id=thread_id,origin_turn_id=turn_id,idempotency_key=key,
                          public_title='导入所选素材至当前项目',jobs=(request,))

async def prepare_import(reader,coordinator,owner,thread_id,turn_id,value,*,manual):
    selected=ReferenceSelection.model_validate(value.model_dump(include=set(ReferenceSelection.model_fields)))
    detail=await reader.resolve(owner,thread_id,selected)
    position=next((i for i,m in enumerate(detail['media'],1) if m['id']==value.member_id),None)
    if position is None:
        raise ReferenceUnavailable('reference_cursor_stale')
    label=' '.join(detail['title'].split())[:64]
    spec=import_group(thread_id,turn_id,value)
    spec=spec.model_copy(update={
        'idempotency_key':spec.idempotency_key+('-manual' if manual else '-agent'),
        'public_title':f'导入 {label} v{value.version} · 素材 {position}',
        'suppress_continuation':manual})
    return await coordinator.prepare_group(owner,spec)


async def prepare_research(store,reader,coordinator,owner,thread_id,turn_id,value):
    limit=reader.switch.reference_search_limit
    if value.source not in reader.switch.search_sources() or not reader.visible(owner):
        raise ReferenceUnavailable('reference_disabled')
    account=await store.reference_query_budget(owner,thread_id,limit=limit)
    op=import_catalog().payload.operations[1]
    key='research-'+value.request_id
    request=JobRequest(local_job_id='research',adapter=op.id,descriptor_id=op.id,
        descriptor_version=op.version,descriptor_digest=op.digest,parameters=value.model_dump(),
        idempotency_key=key,kind='operation')
    labels={'web':'联网检索','bilibili':'B 站视频','bilibili_opus':'B 站图文','moegirl':'萌娘百科',
            'bwiki':'BWiki','images':'图片线索',
            'bilibili_web':'B 站视频（网页索引）','bilibili_opus_web':'B 站图文（网页索引）',
            'douyin':'抖音视频（网页索引）','xiaohongshu':'小红书笔记（网页索引）'}
    title=labels[value.source]+' · '+' '.join(value.query.split())
    group=JobGroupCreate(thread_id=thread_id,origin_turn_id=turn_id,idempotency_key=key,
        public_title=title[:120].strip(),jobs=(request,),
        authorization_snapshot={'budget_reservations':[{'account_id':account.id,'amount':1}]})
    return await coordinator.prepare_group(owner,group)
