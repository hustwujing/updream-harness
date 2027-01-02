"""Collect an authorized read through the existing job artifact publisher."""
from sandbox_harness.common.artifacts.artifact_gateway import ArtifactEmission,ArtifactGateway
from sandbox_harness.common.catalog.reference_client import ExportRequest,ReferenceClient,MemberSelection,ClipSelection,ClipRequest,ReferenceUnavailable
from sandbox_harness.common.catalog.reference_import import import_group
from sandbox_harness.common.contracts.job_contracts import JobState
from sandbox_harness.common.execution.job_adapters import (
    AdapterStatus,AdapterSubmission,BaseJobAdapter,PreAcceptFailure,SubmissionRecovery)


class ReferenceImportAdapter(BaseJobAdapter):
    selection_type=MemberSelection
    request_type=ExportRequest
    prefix='reference-'

    def __init__(self,settings,store,objects,*,client=None):
        self.store=store
        self.client=client or ReferenceClient.configured('job-worker')
        self.artifacts=ArtifactGateway(store,objects,settings.data_root/'tmp'/'reference-imports',
                                       maximum_bytes=settings.max_artifact_bytes)

    async def preflight(self,context):
        job=context.job
        selection=self.selection_type.model_validate(context.request.parameters)
        expected=import_group(job.thread_id,job.origin_turn_id,selection).jobs[0]
        if (not self.client.visible(job.owner_id) or context.request.adapter!=expected.adapter or context.request.expected_outputs!=expected.expected_outputs
                or context.request.descriptor_digest!=expected.descriptor_digest):
            raise PreAcceptFailure('reference_unavailable',retryable=False)

    async def submit(self,context):
        await self.preflight(context)
        return AdapterSubmission(external_execution_id=context.job.id,
                                 acceptance_receipt={'source_generation':context.generation},completed=True)

    async def recover_submission(self,context):
        return SubmissionRecovery(safe_to_retry=True)

    async def status(self,context,external_execution_id):
        if context.job.id!=external_execution_id:
            raise ValueError('reference_execution_mismatch')
        return AdapterStatus(terminal=True,state=JobState.SUCCEEDED)

    async def cancel(self,context,external_execution_id):
        return AdapterStatus(terminal=True,state=JobState.CANCELLED)

    async def collect(self,context,external_execution_id,status):
        if status.state!=JobState.SUCCEEDED:
            return status.result
        await self.status(context,external_execution_id)
        await self.preflight(context)
        job=context.job
        selection=self.selection_type.model_validate(context.request.parameters)
        request=self.request_type(**selection.model_dump(),owner_id=job.owner_id,thread_id=job.thread_id,
                              job_id=job.id,generation=context.generation)
        contract=context.request.expected_outputs[0]
        async with self.client.export(request,contract.max_item_bytes) as (member,chunks):
            emission=ArtifactEmission(job.id,context.generation,'reference',selection.member_id,0,
                self.prefix+selection.member_id[:16]+'.'+member.format,contract.output_disposition)
            artifact=await self.artifacts.emit(emission,chunks)
        collection=await self.store.finalize_job_artifact_collection(job.id,context.generation,'reference')
        return dict(artifacts=[artifact.model_dump(mode='json')],collections=[collection])


class VideoClipAdapter(ReferenceImportAdapter):
    selection_type=ClipSelection
    request_type=ClipRequest
    prefix='analysis-preview-silent-'

    async def preflight(self,context):
        if 'bilibili' not in self.client.switch.search_sources():
            raise PreAcceptFailure('reference_disabled',retryable=False)
        await super().preflight(context)

    async def collect(self,context,external_execution_id,status):
        from sandbox_harness.common.execution.job_adapters import ExternalJobFailure
        try:
            return await super().collect(context,external_execution_id,status)
        except ReferenceUnavailable as exc:
            code,message={
                'video_source_rejected':('provider_submission_rejected','视频来源拒绝取片'),
                'video_selection_changed':('provider_input_invalid','请核对分集、视频身份和选段'),
                'video_preview_too_large':('artifact_item_too_large','分析素材超过大小上限'),
                'video_preview_invalid':('provider_result_invalid','未能获得有效分析片段'),
            }.get(exc.args[0],('provider_output_unavailable','分析预览暂不可用'))
            raise ExternalJobFailure(message,
                error_code=code,failed_phase='collection',retryable=False,retry_class='none',
                side_effect_state='none') from None


class ResearchAdapter(BaseJobAdapter):
    """A single confirmed lookup. Recover only from the durable acceptance receipt."""
    def __init__(self,store,*,client=None):
        self.client=client or ReferenceClient.configured('job-worker')
        self.store=store

    async def reservation(self,context):
        entries=await self.store.get_budget_reservations_for_group(context.job.group_id)
        if len(entries)!=1 or entries[0].budget_key!='reference_queries' or entries[0].reserved!=1:
            raise PreAcceptFailure('reference_budget_missing',retryable=False)
        return entries[0]

    async def preflight(self,context):
        from sandbox_harness.common.catalog.reference_client import ResearchQuery
        from sandbox_harness.common.catalog.reference_import import import_catalog
        request=ResearchQuery.model_validate(context.request.parameters)
        if (not self.client.visible(context.job.owner_id) or request.source not in self.client.switch.search_sources()
                or context.request.descriptor_digest!=import_catalog().payload.operations[1].digest):
            raise PreAcceptFailure('reference_disabled',retryable=False)
        await self.reservation(context)

    async def submit(self,context):
        from sandbox_harness.common.catalog.reference_client import ResearchRequest, ReferenceUnavailable
        from sandbox_harness.common.execution.job_adapters import SubmissionOutcomeUnknown
        job=context.job
        request=ResearchRequest(**context.request.parameters,job_id=job.id,generation=context.generation,
                                owner_id=job.owner_id,thread_id=job.thread_id)
        if not self.client.visible(job.owner_id) or request.source not in self.client.switch.search_sources():
            raise PreAcceptFailure('reference_disabled',retryable=False)
        budget=await self.reservation(context)
        await self.store.consume_budget(budget.id,job_id=job.id,amount=1,idempotency_key='research-'+job.id)
        try:
            sources=await self.client.research(request)
        except ReferenceUnavailable as exc:
            if exc.args==('reference_result_incomplete',):
                # The service observed a terminal model receipt. Preserve the attempt on takeover.
                return AdapterSubmission(external_execution_id=job.id,
                    acceptance_receipt={'outcome':'incomplete'})
            refusal={'reference_source_rejected':'provider_submission_rejected',
                     'reference_source_limited':'provider_rate_limit_exhausted',
                     'reference_source_not_connected':'provider_endpoint_unavailable',
                     'reference_disabled':'provider_endpoint_unavailable'}.get(exc.args[0])
            if refusal:
                raise PreAcceptFailure(refusal,error_code=refusal,failed_phase='submission',
                                       retryable=False) from None
            raise SubmissionOutcomeUnknown('reference_research_unconfirmed') from None
        result={'sources':sources,'source':request.source}
        return AdapterSubmission(external_execution_id=job.id,acceptance_receipt={'result':result},
                                 completed=True,result=result)

    async def status(self,context,external_execution_id):
        if external_execution_id==context.job.id and context.previous_acceptance_receipt.get('outcome')=='incomplete':
            return AdapterStatus(True,JobState.FAILED,{'error_code':'provider_result_invalid'})
        if external_execution_id!=context.job.id or 'result' not in context.previous_acceptance_receipt:
            return AdapterStatus(terminal=True,state=JobState.UNKNOWN)
        return AdapterStatus(True,JobState.SUCCEEDED,context.previous_acceptance_receipt['result'])

    async def cancel(self,context,external_execution_id):
        return await self.status(context,external_execution_id)
