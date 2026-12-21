import hashlib
import json
from pathlib import Path

import pytest

from sandbox_harness.common.catalog.profiles import (ChildExecutionProfile, ProviderRelease, ProfileRequirements, ProfileResolver, RuntimeDependencyProfile, SkillDescriptor)


ROOT = Path(__file__).resolve().parents[1]


def releases(values):
    return {"opensandbox":{harness:{"ref":f"registry/{harness}@sha256:{digest}",
        "revision":"sha256:"+digest,"artifact_digest":digest}
        for harness,digest in values.items()}}


def resolver() -> ProfileResolver:
    skills = [
        SkillDescriptor(id="writing", version="1", digest="a" * 64,
            supported_harnesses=("codex", "claude", "deepseek"),
            summary="Writing",
            commands=("python3",), python_modules=(), node_modules=(),
            required_capabilities=(), network_origins=(), requires_gpu=False),
        SkillDescriptor(id="slides", version="1", digest="b" * 64,
            supported_harnesses=("codex", "claude"),summary="Slides",
            network_mode="required",commands=("libreoffice",),
            python_modules=("pptx",), node_modules=("pptxgenjs",),
            required_capabilities=("image.generate",), network_origins=("images",),
            requires_gpu=False),
    ]
    children = [ChildExecutionProfile(
        id="child-general", supported_harnesses=("codex", "claude", "deepseek"),
        allowed_skill_ids=("writing", "slides"), allowed_capability_ids=("image.generate",),
        allowed_operation_ids=("artifact.inspect",), allowed_network_origins=("images",),
        max_delegation_depth=1, fallback_profile_ids=("primary-full-cpu",),
    )]
    profiles = [
        RuntimeDependencyProfile(id="general-cpu", supported_harnesses=("codex", "claude", "deepseek"),
            provider_releases=releases({"codex": "c" * 64, "claude": "d" * 64, "deepseek": "e" * 64}),
            commands=("python3",), python_modules=(), node_modules=(),
            dependency_capabilities=(), network_origins=(), gpu=False, priority=10),
        RuntimeDependencyProfile(id="office", supported_harnesses=("codex", "claude"),
            provider_releases=releases({"codex": "f" * 64, "claude": "1" * 64}),
            commands=("python3", "libreoffice"), python_modules=("pptx",),
            node_modules=("pptxgenjs",), dependency_capabilities=("image.generate",),
            network_origins=("images",), gpu=False, priority=20),
        RuntimeDependencyProfile(id="primary-full-cpu", supported_harnesses=("codex", "claude", "deepseek"),
            provider_releases=releases({"codex": "2" * 64, "claude": "3" * 64, "deepseek": "4" * 64}),
            commands=("python3", "libreoffice", "node"), python_modules=("pptx",),
            node_modules=("pptxgenjs",), dependency_capabilities=("image.generate",),
            network_origins=("images",), gpu=False, priority=100),
    ]
    return ProfileResolver(children=children, runtimes=profiles, skills=skills,
        provider="opensandbox")


def test_resolver_unions_skill_dependencies_and_selects_minimal_profile():
    result = resolver().resolve("codex", "child-general", ("writing", "slides"), ProfileRequirements())
    assert result.runtime_profile.id == "office"
    assert result.required_capability_ids == ("image.generate",)
    assert result.network_origins == ("images",)
    assert result.skill_digests == {"slides": "b" * 64, "writing": "a" * 64}


def test_resolver_rejects_unknown_unauthorized_and_unsupported_combinations():
    value = resolver()
    with pytest.raises(KeyError, match="Unknown Skill"):
        value.resolve("codex", "child-general", ("missing",), ProfileRequirements())
    with pytest.raises(ValueError, match="does not support Harness"):
        value.resolve("deepseek", "child-general", ("slides",), ProfileRequirements())
    with pytest.raises(ValueError, match="not authorized"):
        value.resolve("codex", "child-general", ("writing",),
            ProfileRequirements(required_capability_ids=("video.generate",)))


def test_profile_change_requires_explicit_handoff_but_skill_change_does_not():
    value = resolver()
    same = value.resolve("codex", "child-general", ("writing",), ProfileRequirements(),
        current_runtime_profile_id="general-cpu")
    assert not same.handoff_required
    changed = value.resolve("codex", "child-general", ("slides",), ProfileRequirements(),
        current_runtime_profile_id="general-cpu")
    assert changed.runtime_profile.id == "office" and changed.handoff_required


def test_profile_fallback_must_be_explicitly_authorized():
    value = resolver()
    with pytest.raises(ValueError, match="No RuntimeDependencyProfile"):
        value.resolve("deepseek", "child-general", ("writing",),
            ProfileRequirements(commands=("node",)), allow_fallback=False)
    result = value.resolve("deepseek", "child-general", ("writing",),
        ProfileRequirements(commands=("node",)), allow_fallback=True)
    assert result.runtime_profile.id == "primary-full-cpu"


def test_resolver_selects_the_active_provider_release():
    original=resolver();base=original.runtimes["general-cpu"]
    aliyun={harness:ProviderRelease(ref="template-"+harness,revision="build-1",
        artifact_digest=release.artifact_digest)
        for harness,release in base.provider_releases["opensandbox"].items()}
    runtime=base.model_copy(update={"provider_releases":{
        **base.provider_releases,"aliyun":aliyun}})
    value=ProfileResolver(children=list(original.children.values()),runtimes=[runtime],
        skills=list(original.skills.values()),provider="aliyun")
    resolved=value.resolve("codex","child-general",("writing",),ProfileRequirements())
    assert resolved.provider_release.ref=="template-codex"
    assert resolved.provider_release.revision=="build-1"


def test_provider_release_identity_does_not_require_an_oci_reference():
    original=resolver();base=original.runtimes["general-cpu"]
    release=ProviderRelease(ref="template-codex",revision="runtime-config-v2",
        artifact_digest="c"*64)
    runtime=base.model_copy(update={"provider_releases":{
        **base.provider_releases,"aliyun":{"codex":release,
            "claude":ProviderRelease(ref="template-claude",revision="runtime-config-v2",
                artifact_digest="d"*64),
            "deepseek":ProviderRelease(ref="template-deepseek",revision="runtime-config-v2",
                artifact_digest="e"*64)}}})
    value=ProfileResolver(children=list(original.children.values()),runtimes=[runtime],
        skills=list(original.skills.values()),provider="aliyun")
    assert value.provider_release("general-cpu","codex",provider_ref="template-codex",
        artifact_digest="c"*64)==release
    with pytest.raises(ValueError,match="identity mismatch"):
        value.provider_release("general-cpu","codex",provider_ref="different-template",
            artifact_digest="c"*64)


def test_example_profile_catalog_is_digest_verified_and_covers_initial_profiles():
    raw=(ROOT/'deploy/profile-catalog.example.json').read_text()
    payload=json.loads(raw)
    assert payload['schema_version']==2
    assert all('provider_releases' in row and 'image_refs' not in row and 'image_digests' not in row
        for row in payload['runtime_dependency_profiles'])
    digest=hashlib.sha256(raw.encode()).hexdigest()
    manifest=json.loads((ROOT/'runtime/skills/manifest.json').read_text())
    value=ProfileResolver.from_json(raw,expected_digest=digest,skill_manifest=manifest,
        provider="opensandbox")
    assert {'primary-full-cpu','general-cpu','media-cpu','office','web-browser','data-analysis'} <= set(value.runtimes)
    assert set(value.skills)=={row['id'] for row in manifest['skills']}
    capabilities={'image.generate','video.generate','video.edit','audio.generate',
        'model3d.generate','model3d.transform'}
    assert set(value.children['child-general'].allowed_capability_ids)==capabilities
    assert set(value.runtimes['primary-full-cpu'].dependency_capabilities)==capabilities
    assert set(value.children['child-general'].allowed_network_origins)=={
        'image-provider','video-provider','audio-provider','model3d-provider'}
    media=value.resolve('claude','child-general',('media-processing',),ProfileRequirements())
    assert media.runtime_profile.id=='media-cpu'
    with pytest.raises(ValueError,match='profile catalog digest'):
        ProfileResolver.from_json(raw,expected_digest='0'*64,skill_manifest=manifest,
            provider="opensandbox")


def test_every_skill_resolves_for_every_declared_harness():
    raw=(ROOT/'deploy/profile-catalog.example.json').read_text()
    manifest=json.loads((ROOT/'runtime/skills/manifest.json').read_text())
    value=ProfileResolver.from_json(raw,expected_digest=hashlib.sha256(raw.encode()).hexdigest(),
        skill_manifest=manifest,provider="opensandbox")
    for skill in manifest['skills']:
        for harness in skill['supported_harnesses']:
            resolved=value.resolve(harness,'child-general',(skill['id'],),ProfileRequirements(),
                allow_fallback=True)
            assert skill['id'] in resolved.skill_ids


@pytest.mark.parametrize("harness", ["codex","claude","deepseek"])
def test_child_skill_combinations_are_resolvable_without_exposing_images(harness):
    from sandbox_harness.common.catalog.profiles import NoCompatibleRuntime
    raw=(ROOT/'deploy/profile-catalog.example.json').read_text()
    profiles=ProfileResolver.from_json(raw, expected_digest=hashlib.sha256(raw.encode()).hexdigest(),
        skill_manifest=json.loads((ROOT/'runtime/skills/manifest.json').read_text()), provider='opensandbox')
    groups=profiles.compatible_skill_sets('child-general',harness)
    pair=('frontend-design','media-processing')
    for group in groups:
        assert profiles.resolve(harness,'child-general',group,ProfileRequirements(),allow_fallback=True)
        assert set(group) <= set(profiles.children['child-general'].allowed_skill_ids)
    for skill in pair:
        assert any(skill in group for group in groups)
    assert not any(set(pair)<=set(group) for group in groups)
    with pytest.raises(NoCompatibleRuntime):
        profiles.resolve(harness,'child-general',pair,ProfileRequirements(),allow_fallback=True)
    from itertools import combinations
    for selection in combinations(profiles.children['child-general'].allowed_skill_ids,2):
        compatible=any(set(selection)<=set(group) for group in groups)
        try:
            profiles.resolve(harness,'child-general',selection,ProfileRequirements(),allow_fallback=True)
        except (ValueError,KeyError):
            assert not compatible
        else:
            assert compatible
