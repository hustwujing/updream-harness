import hashlib
import json
from types import SimpleNamespace
from pathlib import Path

import pytest
from pydantic import ValidationError

from sandbox_harness.common.catalog.catalog import (HarnessCatalog)
from sandbox_harness.common.catalog.job_catalog import (JobCatalog, OperationDescriptor)


ROOT = Path(__file__).resolve().parents[1]


def operation(**updates):
    value = {
        "id": "artifact.inspect", "version": "1", "digest": "a" * 64,
        "execution_mode": "inline", "timeout_seconds": 5,
        "parameter_schema": {"type": "object", "properties": {"artifact_id": {"type": "string"}}},
        "input_roles": ["source"], "output_roles": [], "required_capabilities": [],
        "network_origins": [], "resources": {"cpu": 1, "memory_mb": 128, "gpu": 0},
        "side_effects": False, "billable": False, "creates_artifacts": False,
        "retry_policy": {"max_pre_accept_attempts": 1},
        "cancellation_policy": {"supported": False},
        "reconciliation_policy": {"supported": False},
    }
    value.update(updates)
    return value


def test_inline_descriptor_rejects_durable_boundaries_and_reserved_fields():
    for update in (
        {"side_effects": True}, {"billable": True}, {"creates_artifacts": True},
        {"timeout_seconds": 31}, {"resources": {"cpu": 1, "memory_mb": 128, "gpu": 1}},
    ):
        with pytest.raises(ValidationError, match="inline"):
            OperationDescriptor.model_validate(operation(**update))
    with pytest.raises(ValidationError, match="reserved infrastructure field"):
        OperationDescriptor.model_validate(operation(parameter_schema={
            "type": "object", "properties": {"node_id": {"type": "string"}},
        }))


def test_catalog_verifies_digest_and_exact_descriptor_identity():
    payload = {"schema_version": 1, "operations": [operation()], "capabilities": []}
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(raw.encode()).hexdigest()
    catalog = JobCatalog.from_json(raw, expected_digest=digest)
    assert catalog.operation("artifact.inspect", "1", "a" * 64).execution_mode == "inline"
    with pytest.raises(ValueError, match="catalog digest"):
        JobCatalog.from_json(raw, expected_digest="b" * 64)
    with pytest.raises(KeyError, match="Unknown Operation Descriptor"):
        catalog.operation("artifact.inspect", "2", "a" * 64)


def test_execution_catalog_exposes_dynamic_availability_without_probe_details():
    payload={"schema_version":1,"operations":[operation(
        availability_probe="image_decompose")],"capabilities":[]}
    raw=json.dumps(payload,sort_keys=True,separators=(",",":"));digest=hashlib.sha256(raw.encode()).hexdigest()
    value=JobCatalog.from_json(raw,expected_digest=digest)
    public=HarnessCatalog(job_catalog=value,profile_resolver=SimpleNamespace(
        skills={},children={})).public_execution_metadata({'artifact.inspect':{
            'available':False,'reason':'connection_refused','generation':3,
            'checked_at':'2026-11-20T00:00:00+00:00'}})
    exposed=public['operations'][0]
    assert exposed['available'] is False and exposed['availability']['generation']==3
    assert 'availability_probe' not in exposed
    assert 'job_template' not in exposed


def test_durable_descriptor_requires_explicit_recovery_policies():
    with pytest.raises(ValidationError, match="durable"):
        OperationDescriptor.model_validate(operation(
            id="video.render", execution_mode="durable", creates_artifacts=True,
            retry_policy={}, cancellation_policy={}, reconciliation_policy={},
        ))
    descriptor = OperationDescriptor.model_validate(operation(
        id="video.render", execution_mode="durable", timeout_seconds=1800,
        creates_artifacts=True, output_roles=["video"],
        retry_policy={"max_pre_accept_attempts": 2},
        cancellation_policy={"supported": True},
        reconciliation_policy={"supported": True},
    ))
    assert descriptor.execution_mode == "durable"


def test_review_policy_is_structured_and_default_off():
    assert OperationDescriptor.model_validate(operation()).review_policy=='disabled'
    assert OperationDescriptor.model_validate(operation(review_policy='required')).review_policy=='required'
    with pytest.raises(ValidationError):
        OperationDescriptor.model_validate(operation(review_policy='infer_from_prompt'))


def test_example_job_catalog_is_parseable_and_digest_verified():
    raw=(ROOT/'deploy/job-catalog.example.json').read_text()
    value=JobCatalog.from_json(raw,expected_digest=hashlib.sha256(raw.encode()).hexdigest())
    assert {row.id for row in value.payload.operations}=={
        'artifact.inspect','media.render','audio.process','media.concat_sequence',
        'image.segment','audio.transcribe','image.decompose'}
    capability_ids={'image.generate','video.generate','video.edit','audio.generate',
        'model3d.generate','model3d.transform'}
    assert {row.id for row in value.payload.capabilities}==capability_ids
    capability_by_id={row.id:row for row in value.payload.capabilities}
    from sandbox_harness.services.job_worker.media_job_adapter import (CAPABILITY_SCOPES)
    assert set(CAPABILITY_SCOPES)==capability_ids
    assert capability_by_id['image.generate'].parameter_schema['properties']['kind']=={'const':'image'}
    assert capability_by_id['video.generate'].parameter_schema['properties']['generation_mode']['enum']==[
        'text_to_video','first_frame','last_frame','first_last_frame','multimodal_reference']
    assert capability_by_id['video.edit'].parameter_schema['properties']['generation_mode']['enum']==[
        'edit_video','extend_video']
    assert capability_by_id['audio.generate'].output_roles==('generated_audio',)
    assert capability_by_id['model3d.generate'].output_roles==('generated_models',)
    assert capability_by_id['model3d.transform'].parameter_schema['properties']['generation_mode']['enum']==[
        'texture_model','decimate_model','convert_model']
    audio=value.operation('audio.process','1','d'*64)
    recipe=audio.parameter_schema['properties']['recipe']
    assert audio.runtime_profile_id=='media-cpu' and set(audio.output_roles)=={
        'processed_audio','measurement_report'}
    assert recipe['properties']['target_lufs']['minimum']==-40
    public=HarnessCatalog(
        job_catalog=value,profile_resolver=SimpleNamespace(skills={},children={})).public_execution_metadata()
    exposed=next(row for row in public['operations'] if row['id']=='audio.process')
    assert exposed['parameter_schema']==audio.parameter_schema
    exposed_capabilities={row['id']:row for row in public['capabilities']}
    for row,kind in [(exposed,'operation'),(exposed_capabilities['image.generate'],'provider')]:
        assert row['job_template']==dict(kind=kind,adapter=row['id'],descriptor_id=row['id'],
            descriptor_version=row['version'],descriptor_digest=row['digest'])
    assert 'parameters.reference_bindings' in exposed_capabilities['image.generate']['reference_binding_rule']
    assert all(exposed_capabilities[identity]['guidance']==capability_by_id[identity].guidance
        and exposed_capabilities[identity]['guidance'] for identity in capability_ids)
    concat=value.operation('media.concat_sequence','1','e'*64)
    assert concat.input_roles==('source','music','subtitles') and concat.output_roles==(
        'rendered_media','compiler_report')
    assert 'original registered source video' in concat.guidance
    exposed_concat=next(row for row in public['operations'] if row['id']=='media.concat_sequence')
    assert exposed_concat['guidance']==concat.guidance
    render=value.operation('media.render','1','b'*64)
    assert 'contain semantics' in render.guidance and 'transparent' in render.guidance
    segment=value.operation('image.segment','1','1'*64)
    assert segment.input_roles==('source',) and set(segment.output_roles)=={
        'foreground','mask','segmentation_report'}
    assert segment.resources['gpu']==1 and segment.resources['gpu_memory_mb']==16384
    assert segment.creates_artifacts
    assert segment.retry_policy['max_pre_accept_attempts']==2
    assert all(value in segment.guidance for value in (
        'SAM3','model-native category','no_target_found','box','points','never repeat',
        'wordmark','media-processing'))
    transcribe=value.operation('audio.transcribe','1','2'*64)
    assert transcribe.input_roles==('source',) and set(transcribe.output_roles)=={
        'transcript_json','transcript_text','transcript_srt'}
    assert transcribe.resources['gpu']==0 and 'faster-whisper' in transcribe.guidance
    decompose=value.operation('image.decompose','1',
        'd830b2eaf9fd55ad2a7d0445a04c15689103eaa1ea755c02c35a5918acb51640')
    assert decompose.input_roles==('source',) and decompose.output_roles==('layer_package',)
    assert decompose.side_effects and not decompose.billable
    assert 'Qwen Layered' in decompose.guidance and 'ORA' in decompose.guidance


def test_runtime_instructions_route_controlled_operations_through_job_catalog():
    from sandbox_runtime.instructions import RUNTIME_INSTRUCTIONS

    from sandbox_runtime.tool_guides import GUIDES
    assert 'image.segment' in GUIDES['operations']
    assert 'audio.transcribe' in GUIDES['operations']
    assert 'sandbox-job catalog' in RUNTIME_INSTRUCTIONS
    assert 'sandbox-job delegate --request JSON' in RUNTIME_INSTRUCTIONS
    assert "must also be present in that task's frozen `inputs`" in RUNTIME_INSTRUCTIONS
    assert 'valid low-level `sandbox-job prepare` `input_artifacts`' in RUNTIME_INSTRUCTIONS
    assert 'do not copy the candidate into `/workspace/outputs`' in RUNTIME_INSTRUCTIONS
    assert 'each requested output filename has a matching MIME pattern' in RUNTIME_INSTRUCTIONS
    assert 'sandbox-media catalog' in GUIDES['media']
    assert 'ordinary Sandbox cannot see the host device' in RUNTIME_INSTRUCTIONS
    assert 'only confirmation channel' in GUIDES['jobs']
    assert 'Never duplicate or self-confirm it' in RUNTIME_INSTRUCTIONS
    assert 'A progress sentence is not execution' in RUNTIME_INSTRUCTIONS
    assert 'must not reopen an objective' in RUNTIME_INSTRUCTIONS
    assert 'finite set of contract-derived acceptance checks' in RUNTIME_INSTRUCTIONS
    assert 'public delivery manifest, not an evidence or scratch directory' in RUNTIME_INSTRUCTIONS
    assert 'correct a faulty verification script at most once' in RUNTIME_INSTRUCTIONS
    assert 'must not use Python/Pillow frame loops' in GUIDES['video']
    assert 'remove every undeclared file or directory from `/workspace/outputs`' in RUNTIME_INSTRUCTIONS
    assert 'must select the `media-processing` Skill' in GUIDES['jobs']
    assert 'artifact boundary is an execution-planning responsibility' in RUNTIME_INSTRUCTIONS
    assert "inherit the origin Turn's Harness, model, and reasoning effort" in RUNTIME_INSTRUCTIONS
    assert 'never choose, invent, or retry with another child model' in RUNTIME_INSTRUCTIONS


def test_public_child_profiles_expose_frozen_harness_job_template():
    raw=(ROOT/'deploy/job-catalog.example.json').read_text()
    value=JobCatalog.from_json(raw,expected_digest=hashlib.sha256(raw.encode()).hexdigest())
    child=SimpleNamespace(id='child-general',supported_harnesses=('codex','claude'),
        allowed_skill_ids=('writing-plans',),max_delegation_depth=1)
    public=HarnessCatalog(job_catalog=value,profile_resolver=SimpleNamespace(
        skills={},children={'child-general':child})).public_execution_metadata()
    profile=public['child_execution_profiles'][0];template=profile['job_template']
    assert template=={'kind':'harness','adapter':'child-harness',
        'descriptor_id':'delegate.harness','descriptor_version':'1','descriptor_digest':'d'*64,
        'child_profile_id':'child-general'}
    assert profile['allowed_skill_ids']==['writing-plans']
    assert profile['runtime_policy']=='inherit_origin_turn'
    assert profile['parameter_schema']['required']==['objective']
    assert set(profile['parameter_schema']['properties'])=={'objective'}
