import json

import pytest

from sandbox_harness.common.configuration.config import Settings
from sandbox_harness.common.configuration.resources import resource_path
from sandbox_harness.common.contracts.domain import Harness
from sandbox_harness.common.execution.platform_components import build_platform_components


@pytest.mark.parametrize('execution_enabled',[True,False])
def test_broker_receives_system_skills_without_api_startup(tmp_path,execution_enabled):
    settings=Settings(_env_file=None,backend='fake',data_root=tmp_path)
    components=build_platform_components(settings,execution_enabled=execution_enabled)
    assert components.broker.catalog is components.catalog
    resolver=components.broker.catalog.profile_resolver
    assert resolver is not None
    manifest=json.loads(resource_path('runtime/skills/manifest.json').read_text())
    for harness in Harness:
        expected={row['id']:row['content_sha256'] for row in manifest['skills']
                  if harness.value in row['supported_harnesses']}
        assert expected
        assert {k:s.digest for k,s in resolver.skills.items()
                if harness.value in s.supported_harnesses}==expected


def test_worker_rejects_wrong_catalog_digest(tmp_path):
    settings=Settings(_env_file=None,backend='fake',data_root=tmp_path,
                      profile_catalog_digest='0'*64)
    with pytest.raises(ValueError,match='digest'):
        build_platform_components(settings,execution_enabled=True)


def test_worker_manifest_materializes_only_matching_signed_skills(tmp_path,monkeypatch):
    from sandbox_runtime.skills import destination_root,materialize_skills

    monkeypatch.delenv('SANDBOX_RUNTIME_BUNDLE_ROOT',raising=False)
    monkeypatch.setenv('SANDBOX_RUNTIME_SKILL_ROOT',str(resource_path('runtime/skills/manifest.json').parent))
    settings=Settings(_env_file=None,backend='fake',data_root=tmp_path)
    catalog=build_platform_components(settings,execution_enabled=True).broker.catalog
    for harness in Harness:
        names={k:s.digest for k,s in catalog.profile_resolver.skills.items()
               if harness.value in s.supported_harnesses}
        workspace=tmp_path/harness.value
        wrong={**names,next(iter(names)):'0'*64}
        with pytest.raises(ValueError,match='Skill digest grant'):
            materialize_skills(harness.value,workspace,sorted(names),wrong)
        result=materialize_skills(harness.value,workspace,sorted(names),names)
        root=destination_root(harness.value,workspace)
        assert result['skill_count']==len(names)
        for name in names:
            assert (root/name/'SKILL.md').is_file()
        materialize_skills(harness.value,workspace,[],{})
        assert not any((root/name).is_symlink() for name in names)
