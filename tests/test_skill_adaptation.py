"""Platform-specific guards for pinned system Skill entries."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

import pytest

from sandbox_harness.common.catalog.profiles import ProfileResolver, ProfileRequirements

ROOT=Path(__file__).resolve().parents[1]
SKILLS=ROOT/'runtime/skills'


def entry(name):
    return (SKILLS/name/'SKILL.md').read_text()


def test_no_obsolete_skill_handoffs_or_runtime_installer_recipes():
    for path in SKILLS.glob('*/SKILL.md'):
        text=path.read_text()
        assert not re.search(r'superpowers:[a-z-]+|<HARD-GATE>',text),path.parent.name
        assert not re.search(r'\b(?:pipx?|npm|pnpm|uv tool) install\b|\bnpx\s',text),path.parent.name
    assert 'already requested execution' in entry('writing-plans')
    assert 'Do not introduce a design-document approval' in ' '.join(entry('brainstorming').split())
    assert '--role temporary' in entry('media-processing')
    assert 'does not authorize sending images' in entry('image-to-editable-ppt')
    assert 'editppt config --' not in (SKILLS/'image-to-editable-ppt/references/cli-helper.md').read_text()


def test_on_demand_reference_routes_exist():
    for name,files in [('claude-api',['api-reference.md','python/claude-api/README.md','curl/examples.md']),
                       ('doc-and-modernize',['documentation.md','modernization.md'])]:
        text=entry(name)
        assert len(text.encode())<=2048
        for filename in files:
            assert filename in text and (SKILLS/name/filename).stat().st_size>200


def test_web_preflight_checks_every_dependency_before_writes(tmp_path):
    script=SKILLS/'web-artifacts-builder/scripts/init-artifact.sh'
    root=tmp_path/'deps'
    root.mkdir()
    npm=tmp_path/'npm'
    npm.write_text('#!/bin/sh\n[ "$*" = "root -g" ] || exit 1\nprintf "%s\\n" "$TEST_NPM_ROOT"\n')
    npm.chmod(0o755)
    env=dict(os.environ,PATH=str(tmp_path)+os.pathsep+os.environ['PATH'],TEST_NPM_ROOT=str(root))
    def invoke(arg):
        return subprocess.run(['bash',str(script),arg],cwd=tmp_path,env=env,
                              capture_output=True,text=True,timeout=10)
    for arg in ('--check','demo'):
        result=invoke(arg)
        assert result.returncode==3 and 'offline_dependency_unavailable' in result.stderr
        assert not (tmp_path/'demo').exists()
    package=json.loads((script.parents[1]/'template/package.json').read_text())
    for dep in package['dependencies']|package['devDependencies']:
        (root/dep).mkdir(parents=True)
        (root/dep/'package.json').write_text('{}')
    assert invoke('--check').returncode==0
    assert not (tmp_path/'demo').exists()
    assert invoke('demo').returncode==0
    assert invoke('demo').returncode==2
    assert (tmp_path/'demo/node_modules/react').resolve()==root/'react'


def test_all_signed_skill_harness_combinations_resolve():
    raw=(ROOT/'deploy/profile-catalog.example.json').read_text()
    manifest=json.loads((SKILLS/'manifest.json').read_text())
    resolver=ProfileResolver.from_json(raw,expected_digest=hashlib.sha256(raw.encode()).hexdigest(),
                                       skill_manifest=manifest,provider='opensandbox')
    for name,skill in resolver.skills.items():
        for harness in skill.supported_harnesses:
            for child in resolver.children:
                try:
                    chosen=resolver.resolve(harness,child,(name,),ProfileRequirements(),allow_fallback=True)
                except (ValueError,KeyError):
                    continue
                assert chosen.skill_digests=={name:skill.digest}
                if name=='web-artifacts-builder':
                    assert chosen.runtime_profile.id=='web-browser'
                break
            else:
                pytest.fail(f'unresolved: {name}/{harness}')


def test_live_gate_does_not_accept_unrelated_failures():
    from run_real_skill_release import check_matrix
    names=json.loads((SKILLS/'manifest.json').read_text())['skills']
    report={'harnesses':{'codex':len(names)}, 'skills':{r['id']:{
        'passed':True,'evidence':['entry_contract']} for r in names}}
    report['skills']['web-artifacts-builder'].update(passed=False,error_code='offline_dependency_unavailable')
    check_matrix(report)
    report['skills']['web-artifacts-builder']['error_code']='skill_command_failed'
    with pytest.raises(ValueError):
        check_matrix(report)
