from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path

from sandbox_harness.common.providers.contracts import ReferenceVideoDimensions, ReferenceVideoTooLong
from sandbox_harness.common.contracts.job_contracts import (JobKind, JobRequest)
from sandbox_harness.common.catalog.media_references import (inspect_reference)


CAPABILITY_SCOPES={
    'image.generate':('image',frozenset({'text_to_image','reference_image'})),
    'video.generate':('video',frozenset({
        'text_to_video','first_frame','last_frame','first_last_frame','multimodal_reference'})),
    'video.edit':('video',frozenset({'edit_video','extend_video'})),
    'audio.generate':('audio',frozenset({'text_to_audio','reference_voice'})),
    'model3d.generate':('model3d',frozenset({
        'text_to_model','image_to_model','multiview_to_model'})),
    'model3d.transform':('model3d',frozenset({
        'texture_model','decimate_model','convert_model'})),
}


class ProviderPreflightError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__('provider_preflight_invalid_' + code)


@dataclass(frozen=True)
class ProviderValidation:
    spec:object
    references:list[dict]
    kind:str
    model:str
    generation_mode:str
    parameters:dict


class ProviderPreflight:
    def __init__(self,store,objects,catalog,*,maximum_reference_bytes:int=200*1024*1024):
        self.store=store;self.objects=objects;self.catalog=catalog
        self.maximum_reference_bytes=maximum_reference_bytes

    async def _references(self,request:JobRequest)->list[dict]:
        bindings=request.parameters.get('reference_bindings',{})
        if not isinstance(bindings,dict) or set(bindings)!={
                item.artifact_id for item in request.input_artifacts}:
            raise ProviderPreflightError('reference_bindings_mismatch')
        values=[]
        for item in request.input_artifacts:
            artifact=await self.store.get_artifact(item.artifact_id)
            if not artifact:raise ProviderPreflightError('reference_artifact_not_found')
            binding=bindings[item.artifact_id]
            if not isinstance(binding,dict):raise ProviderPreflightError('reference_binding_invalid')
            role=str(binding.get('role',''));usage=str(binding.get('usage',''))
            try:
                data=await asyncio.to_thread(self.objects.get,artifact.object_ref,
                    maximum=self.maximum_reference_bytes)
                metadata=await asyncio.to_thread(inspect_reference,data,role,artifact.path)
            except (OSError,KeyError,ValueError):
                raise ProviderPreflightError('reference_media_invalid') from None
            values.append({'artifact_id':artifact.id,'path':artifact.path,'version':1,
                'sha256':artifact.sha256,'size':artifact.size,'mime':metadata['mime'],
                'kind':metadata['mime'].split('/',1)[0],'object_ref':artifact.object_ref,
                'role':role,'usage':usage,'width':metadata.get('width'),'height':metadata.get('height'),
                'duration_seconds':metadata.get('duration_seconds'),'fps':metadata.get('fps'),
                'codec':metadata.get('codec',''),'audio_codec':metadata.get('audio_codec','')})
        return values

    async def inspect(self,request:JobRequest)->ProviderValidation:
        parameters=request.parameters;kind=str(parameters.get('kind',''))
        model=str(parameters.get('model',''));mode=str(parameters.get('generation_mode',''))
        provider_parameters=parameters.get('parameters',{})
        if not kind or not model or not isinstance(provider_parameters,dict):
            raise ProviderPreflightError('parameters_invalid')
        scope=CAPABILITY_SCOPES.get(request.descriptor_id)
        if (request.kind!=JobKind.PROVIDER or not scope or kind!=scope[0]
                or mode not in scope[1] or request.adapter!=request.descriptor_id):
            raise ProviderPreflightError('capability_scope_invalid')
        try:
            spec=self.catalog.resolve(kind,model);references=await self._references(request)
            self.catalog.validate_parameters(kind,model,provider_parameters,
                generation_mode=mode,references=references)
        except (ProviderPreflightError, ReferenceVideoDimensions, ReferenceVideoTooLong):raise
        except (KeyError,ValueError):raise ProviderPreflightError('model_input_invalid') from None
        return ProviderValidation(spec,references,kind,model,mode,provider_parameters)

    async def validate(self,request:JobRequest)->None:
        if request.kind==JobKind.PROVIDER:await self.inspect(request)


# Direct edges between declared stages only. Never infer dependencies from prompts.
REFERENCE_KINDS = {
    'reference_audio': 'audio', 'reference_video': 'video',
    **dict.fromkeys(('first_frame', 'last_frame', 'reference_image', 'front_view',
                     'left_view', 'back_view', 'right_view'), 'image'),
}


def validate_downstream(catalog, source_kind: str, steps: list[dict], source_parameters: dict) -> None:
    """Check declared linear handoffs without uploading references or calling a Provider."""
    if not isinstance(steps, list) or len(steps) > 8:
        raise ProviderPreflightError('downstream_plan_invalid')
    for step in steps:
        if not isinstance(step, dict) or set(step) != {'kind','model','generation_mode','role','parameters'}:
            raise ProviderPreflightError('downstream_step_invalid')
        if not all(isinstance(step[k], str) and 0 < len(step[k]) <= 160
                   for k in ('kind','model','generation_mode','role')) or not isinstance(step['parameters'], dict):
            raise ProviderPreflightError('downstream_step_invalid')
        role, mode = step['role'], step['generation_mode']
        if REFERENCE_KINDS.get(role) != source_kind:
            raise ProviderPreflightError('downstream_reference_kind_mismatch')
        try:
            spec = catalog.resolve(step['kind'], step['model'])
        except KeyError:
            raise ProviderPreflightError('downstream_model_unavailable') from None
        metadata = spec.public(catalog.contracts)
        if metadata.get('reference_inputs_available') is False:
            raise ProviderPreflightError('downstream_references_unavailable')
        schema = metadata['parameter_schema']
        contract = schema.get('generation_modes', {}).get(mode)
        if mode not in spec.supported_generation_modes or not isinstance(contract,dict):
            raise ProviderPreflightError('downstream_mode_unverified')
        if role not in contract.get('roles', ()):
            raise ProviderPreflightError('downstream_role_mismatch')
        check = getattr(catalog.contracts.resolve(spec.adapter), 'validate_declared_reference', None)
        if check:
            try:
                check(role, source_parameters)
            except ValueError:
                raise ProviderPreflightError('downstream_reference_incompatible') from None
        params = step['parameters']
        try:
            catalog.validate_parameter_shape(spec.kind, spec.model, params, generation_mode=mode)
        except (ValueError, TypeError, KeyError):
            raise ProviderPreflightError('downstream_parameters_invalid') from None
        if (any(k not in params for k in contract.get('required_parameters', ()))
                or any(k in params and params[k] != v for k,v in contract.get('fixed_parameters', {}).items())):
            raise ProviderPreflightError('downstream_parameters_invalid')
        duration = source_parameters.get('duration')
        maximum = schema.get('limits', {}).get('max_reference_video_duration_seconds')
        if (source_kind == 'video' and isinstance(duration, (int,float))
                and isinstance(maximum, (int,float)) and duration > maximum):
            raise ProviderPreflightError('downstream_duration_exceeded')
        source_kind, source_parameters = spec.kind, params
