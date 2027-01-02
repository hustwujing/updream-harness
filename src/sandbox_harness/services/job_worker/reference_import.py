"""Collect an authorized read through the existing job artifact publisher."""
from sandbox_harness.common.artifacts.artifact_gateway import ArtifactEmission,ArtifactGateway
from sandbox_harness.common.catalog.reference_client import ExportRequest,ReferenceClient,MemberSelection,ClipSelection,ClipRequest,ReferenceUnavailable
from sandbox_harness.common.catalog.reference_import import import_group
from sandbox_harness.common.contracts.job_contracts import JobState
from sandbox_harness.common.execution.job_adapters import (
    AdapterStatus,AdapterSubmission,BaseJobAdapter,ExternalJobFailure,PreAcceptFailure,SubmissionRecovery)


def rejected(code, phase="authorization"):
    return PreAcceptFailure(code, error_code=code, failed_phase=phase, retryable=False)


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
        if not self.client.visible(job.owner_id):
            raise rejected('reference_source_disabled')
        if (context.request.adapter!=expected.adapter or context.request.expected_outputs!=expected.expected_outputs
                or context.request.descriptor_digest!=expected.descriptor_digest):
            raise rejected('reference_invalid_request', 'input_validation')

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
        try:
            return await self._collect(context, external_execution_id, status)
        except PreAcceptFailure as exc:
            raise ExternalJobFailure(exc.error_code, error_code=exc.error_code,
                failed_phase=exc.failed_phase, retryable=False, side_effect_state='accepted') from None
        except ReferenceUnavailable as exc:
            reason = exc.args[0] if exc.args else ''
            code = {
                'reference_disabled':'reference_source_disabled',
                'reference_scope_denied':'reference_source_disabled',
                'reference_cursor_stale':'reference_cursor_stale',
                'reference_invalid_receipt':'reference_invalid_receipt',
                'video_source_rejected':'reference_video_rejected',
                'video_selection_changed':'reference_video_changed',
                'video_preview_too_large':'reference_video_too_large',
                'video_preview_invalid':'reference_video_invalid',
            }.get(reason, 'reference_video_unavailable' if self.selection_type is ClipSelection
                  else 'reference_export_unavailable')
            # Only transport loss during collection can re-read the original handle.
            retry = reason == 'reference_export_unavailable' and self.selection_type is MemberSelection
            raise ExternalJobFailure(code, error_code=code, failed_phase='collection',
                retryable=retry, retry_class='collect_same_execution' if retry else 'none',
                side_effect_state='completed') from None

    async def _collect(self,context,external_execution_id,status):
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
            raise rejected('reference_source_disabled')
        await super().preflight(context)


class ResearchAdapter(BaseJobAdapter):
    """A single confirmed lookup. Recover only from the durable acceptance receipt."""
    def __init__(self,store,*,client=None):
        self.client=client or ReferenceClient.configured('job-worker')
        self.store=store

    async def reservation(self,context):
        entries=await self.store.get_budget_reservations_for_group(context.job.group_id)
        if len(entries)!=1 or entries[0].budget_key!='reference_queries' or entries[0].reserved!=1:
            raise rejected('reference_reservation_missing', 'capacity')
        return entries[0]

    async def preflight(self,context):
        from sandbox_harness.common.catalog.reference_client import ResearchQuery
        from sandbox_harness.common.catalog.reference_import import import_catalog
        request=ResearchQuery.model_validate(context.request.parameters)
        if not self.client.visible(context.job.owner_id) or request.source not in self.client.switch.search_sources():
            raise rejected('reference_source_disabled')
        if context.request.descriptor_digest != import_catalog().payload.operations[1].digest:
            raise rejected('reference_invalid_request', 'input_validation')
        await self.reservation(context)

    async def submit(self,context):
        from sandbox_harness.common.catalog.reference_client import ResearchRequest, ReferenceUnavailable
        from sandbox_harness.common.execution.job_adapters import SubmissionOutcomeUnknown
        job=context.job
        request=ResearchRequest(**context.request.parameters,job_id=job.id,generation=context.generation,
                                owner_id=job.owner_id,thread_id=job.thread_id)
        if not self.client.visible(job.owner_id) or request.source not in self.client.switch.search_sources():
            raise rejected('reference_source_disabled')
        budget=await self.reservation(context)
        await self.store.consume_budget(budget.id,job_id=job.id,amount=1,idempotency_key='research-'+job.id)
        try:
            sources=await self.client.research(request)
        except ReferenceUnavailable as exc:
            reason = exc.args[0] if exc.args else ''
            outcome = {'reference_result_incomplete': 'incomplete',
                       'reference_source_failed': 'failed'}.get(reason)
            if outcome:
                # The service observed a terminal receipt. Preserve the attempt on takeover.
                return AdapterSubmission(external_execution_id=job.id,
                    acceptance_receipt={'outcome': outcome})
            refusal = {
                'reference_source_rejected':'reference_source_rejected',
                'reference_source_limited':'reference_rate_limited',
                'reference_source_not_connected':'reference_source_not_connected',
                'reference_disabled':'reference_source_disabled',
            }.get(reason)
            if refusal:
                raise rejected(refusal, 'submission') from None
            raise SubmissionOutcomeUnknown('reference_research_unconfirmed') from None
        result={'sources':sources,'source':request.source}
        return AdapterSubmission(external_execution_id=job.id,acceptance_receipt={'result':result},
                                 completed=True,result=result)

    async def status(self,context,external_execution_id):
        outcome = context.previous_acceptance_receipt.get('outcome')
        if external_execution_id == context.job.id and outcome in ('incomplete', 'failed'):
            code = 'reference_result_incomplete' if outcome == 'incomplete' else 'reference_source_failed'
            return AdapterStatus(True, JobState.FAILED, {'error_code': code, 'side_effect_state': 'accepted'})
        if external_execution_id!=context.job.id or 'result' not in context.previous_acceptance_receipt:
            return AdapterStatus(terminal=True,state=JobState.UNKNOWN)
        return AdapterStatus(True,JobState.SUCCEEDED,context.previous_acceptance_receipt['result'])

    async def cancel(self,context,external_execution_id):
        return await self.status(context,external_execution_id)
