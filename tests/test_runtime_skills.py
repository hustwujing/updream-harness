import ast
import io
import importlib.util
import json
from pathlib import Path
import tarfile
import subprocess
import sys

from fastapi.testclient import TestClient
import pytest

import sandbox_runtime.app as runtime_app
from sandbox_runtime.skills import (clear_materialized_user_skills,destination_root,
    materialize_skills,materialize_user_skills)


ROOT = Path(__file__).resolve().parents[1]


def test_skill_bundle_manifest_is_frozen_complete_and_licensed():
    spec=importlib.util.spec_from_file_location('runtime_skill_bundle',ROOT/'runtime/skill_bundle.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    expected=json.loads((ROOT/'runtime/skills/manifest.json').read_text())
    assert module.expanded()==expected
    assert len(expected['skills'])==35
    assert expected['retired_skills']==[]
    assert {'pptx','codex-ppt'}<={row['id'] for row in expected['skills']}
    assert {row['id'] for row in expected['skills']}=={
        path.parent.name for path in (ROOT/'runtime/skills').glob('*/SKILL.md')}
    for row in expected['skills']:
        directory=ROOT/'runtime/skills'/row['id']
        assert row['file_count']>0 and len(row['content_sha256'])==64
        assert (directory/row['entry']).is_file()
        if row['license']=='per-skill LICENSE.txt':assert (directory/'LICENSE.txt').is_file()
        elif row['license']=='MIT':assert (directory/'LICENSE').is_file()
        else:assert row['id']=='doc-coauthoring' and row['license']=='not declared upstream'
        assert row['summary'] and row['supported_harnesses']
        assert 'routing' not in row
        assert set(row['network'])=={'mode','origins'}
        assert 'delegation' not in row


def test_skill_source_code_dependencies_are_declared():
    spec=importlib.util.spec_from_file_location('runtime_skill_dependency_audit',
        ROOT/'runtime/skill_dependency_audit.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    assert module.audit()=={}


def test_skill_dependency_audit_detects_missing_python_module(tmp_path):
    spec=importlib.util.spec_from_file_location('runtime_skill_dependency_audit_missing',
        ROOT/'runtime/skill_dependency_audit.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    skill_root=tmp_path/'skills';skill=(skill_root/'sample');skill.mkdir(parents=True)
    (skill/'helper.py').write_text('import yaml\n')
    sources=tmp_path/'sources.json';sources.write_text(json.dumps({
        'dependency_profiles':{'minimal':{'commands':['python3'],
            'python_modules':[],'node_modules':[]}},
        'sources':[{'skills':[{'id':'sample','profile':'minimal'}]}],
    }))
    assert module.audit(sources,skill_root)=={'sample':{
        'commands':[],'python_modules':['yaml'],'node_modules':[]}}


def test_skill_metadata_registry_rejects_missing_and_extra_rows_or_fields(tmp_path):
    spec=importlib.util.spec_from_file_location('runtime_skill_bundle_metadata',ROOT/'runtime/skill_bundle.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    original=json.loads((ROOT/'runtime/skills/metadata.json').read_text())
    missing=json.loads(json.dumps(original));missing['skills'].pop('xlsx')
    path=tmp_path/'missing.json';path.write_text(json.dumps(missing))
    with pytest.raises((KeyError,ValueError),match='xlsx|coverage'):
        module.expanded(metadata_file=path)
    unexpected=json.loads(json.dumps(original))
    unexpected['skills']['xlsx']['delegation']={'supported':True}
    path=tmp_path/'unexpected.json';path.write_text(json.dumps(unexpected))
    with pytest.raises(ValueError,match='delegation|extra'):
        module.expanded(metadata_file=path)
    routed=json.loads(json.dumps(original))
    routed['skills']['brainstorming']['routing']={'intents':['plan']}
    path=tmp_path/'routing.json';path.write_text(json.dumps(routed))
    with pytest.raises(ValueError,match='routing|extra'):
        module.expanded(metadata_file=path)


def test_skill_smoke_matrix_covers_every_bundled_skill():
    tree=ast.parse((ROOT/'runtime/skill_smoke.py').read_text())
    assignment=next(node for node in tree.body
        if isinstance(node,ast.Assign) and any(isinstance(target,ast.Name)
            and target.id=='REQUIRED_FILES' for target in node.targets))
    matrix=ast.literal_eval(assignment.value)
    manifest=json.loads((ROOT/'runtime/skills/manifest.json').read_text())
    assert set(matrix)=={row['id'] for row in manifest['skills']}
    assert 'len(results["skills"]) == len(REQUIRED_FILES)' in (
        ROOT/'runtime/skill_smoke.py').read_text()


def test_presentation_skill_descriptions_are_mutually_exclusive():
    default=(ROOT/'runtime/skills/codex-ppt/SKILL.md').read_text()
    native=(ROOT/'runtime/skills/pptx/SKILL.md').read_text()
    editable=(ROOT/'runtime/skills/image-to-editable-ppt/SKILL.md').read_text()
    assert 'default presentation-creation workflow' in default
    assert 'did not explicitly require object-level editable' in default
    assert 'only when the user explicitly requests editable reconstruction' in editable
    assert 'do not use for a generic PDF-to-PPT' in editable
    assert 'object-level editability' in native and 'exact Chinese typography' in native
    assert 'full-slide image pages' in native and 'codex-ppt' in native
    assert 'separately editable' in native and 'OOXML validation' in native


def test_pptx_montage_helper_is_documented_and_builds_deterministic_grid(tmp_path):
    from PIL import Image
    helper=ROOT/'runtime/skills/pptx/scripts/create_montage.py'
    skill=(ROOT/'runtime/skills/pptx/SKILL.md').read_text()
    assert 'create_montage.py' in skill and 'ImageMagick' in skill
    source=tmp_path/'slides';source.mkdir()
    Image.new('RGB',(40,20),'red').save(source/'slide-10.png')
    Image.new('RGB',(40,20),'blue').save(source/'slide-2.png')
    first=tmp_path/'first.png';second=tmp_path/'second.png'
    command=[sys.executable,str(helper),'--input_dir',str(source),'--output_file']
    subprocess.run([*command,str(first),'--label_mode','filename'],check=True)
    subprocess.run([*command,str(second),'--label_mode','filename'],check=True)
    assert first.read_bytes()==second.read_bytes()
    with Image.open(first) as result:
        assert result.width>40 and result.height>20


def test_pptx_montage_helper_rejects_symlinks_and_non_images(tmp_path):
    from PIL import Image
    helper=ROOT/'runtime/skills/pptx/scripts/create_montage.py'
    source=tmp_path/'slides';source.mkdir()
    target=tmp_path/'target.png';Image.new('RGB',(10,10),'red').save(target)
    (source/'linked.png').symlink_to(target)
    rejected=subprocess.run([sys.executable,str(helper),'--input_dir',str(source),
        '--output_file',str(tmp_path/'linked-output.png')],text=True,capture_output=True)
    assert rejected.returncode!=0 and 'symlink' in rejected.stderr.lower()
    (source/'linked.png').unlink();(source/'not-image.png').write_text('not an image')
    rejected=subprocess.run([sys.executable,str(helper),'--input_dir',str(source),
        '--output_file',str(tmp_path/'bad-output.png')],text=True,capture_output=True)
    assert rejected.returncode!=0 and 'image' in rejected.stderr.lower()


def test_skills_materialize_for_each_native_harness_and_upgrade_managed_entries(tmp_path, monkeypatch):
    monkeypatch.setenv('SANDBOX_RUNTIME_SKILL_ROOT',str(ROOT/'runtime/skills'))
    all_ids=[row['id'] for row in json.loads((ROOT/'runtime/skills/manifest.json').read_text())['skills']]
    for harness in ('codex','claude','deepseek'):
        workspace=tmp_path/harness
        root=destination_root(harness,workspace);root.mkdir(parents=True)
        stale=root/'anatomy';stale.mkdir();(stale/'old.txt').write_text('old')
        (root/'custom-skill').mkdir()
        (root/'.image-bundle.json').write_text(json.dumps({'bundle_version':'old','skills':['anatomy','removed-skill']}))
        (root/'removed-skill').mkdir()
        result=materialize_skills(harness,workspace,all_ids)
        assert result['bundle_version']==json.loads((ROOT/'runtime/skills/manifest.json').read_text())['bundle_version'] and result['skill_count']==35
        assert (root/'anatomy').is_symlink() and (root/'anatomy/SKILL.md').is_file()
        assert not (root/'removed-skill').exists()
        assert (root/'custom-skill').is_dir()
        assert len(list(root.glob('*/SKILL.md')))==35


def test_private_skill_overlay_coexists_with_signed_global_bundle(tmp_path,monkeypatch):
    monkeypatch.setenv('SANDBOX_RUNTIME_SKILL_ROOT',str(ROOT/'runtime/skills'))
    for harness in ('codex','claude','deepseek'):
        workspace=tmp_path/harness;root=destination_root(harness,workspace)
        materialize_skills(harness,workspace,['anatomy'])
        source=workspace/'tmp/user-skills/config';private=source/("a"*32)
        private.mkdir(parents=True);(private/'SKILL.md').write_text('# private')
        result=materialize_user_skills(harness,workspace,source,[{"skill_id":"a"*32,
            "slug":"private","digest":"b"*64,"mode":"auto"}])
        assert result['skill_count']==1
        assert (root/'anatomy/SKILL.md').is_file()
        assert (root/'user--private/SKILL.md').read_text()=='# private'
        clear_materialized_user_skills(harness,workspace)
        assert (root/'anatomy/SKILL.md').is_file() and not (root/'user--private').exists()


def test_deferred_skill_install_replaces_checkpoint_copy_after_restore(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime_app,'RUN',tmp_path/'run')
    monkeypatch.setattr(runtime_app,'WORKSPACE',tmp_path/'workspace')
    monkeypatch.setattr(runtime_app,'OUTPUTS',tmp_path/'workspace/outputs')
    monkeypatch.setattr(runtime_app,'PERSISTENT',('project','state'))
    monkeypatch.setenv('SANDBOX_RUNTIME_SKILL_ROOT',str(ROOT/'runtime/skills'))
    archive=io.BytesIO()
    with tarfile.open(fileobj=archive,mode='w') as stream:
        body=b'old checkpoint copy'
        member=tarfile.TarInfo('state/codex/skills/anatomy/SKILL.md');member.size=len(body)
        stream.addfile(member,io.BytesIO(body))
    with TestClient(runtime_app.create_app()) as client:
        configured=client.post('/v1/configure',json={'capability_token':'x'*32,
            'gateway_url':'http://gateway:28600','harness':'codex','model':'model',
            'proxy_url':'http://172.31.0.1:28601','defer_skill_install':True,
            'skill_ids':['anatomy']})
        assert configured.status_code==200 and configured.json()['skills_deferred'] is True
        assert not (tmp_path/'workspace/state/codex/skills/anatomy').exists()
        restored=client.put('/v1/checkpoint',content=archive.getvalue())
        assert restored.status_code==200
    installed=tmp_path/'workspace/state/codex/skills/anatomy'
    assert installed.is_symlink()
    assert (installed/'SKILL.md').read_text()!=body.decode()


def test_deferred_restore_revokes_current_managed_skills_before_checkpoint(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime_app,'RUN',tmp_path/'run')
    monkeypatch.setattr(runtime_app,'WORKSPACE',tmp_path/'workspace')
    monkeypatch.setattr(runtime_app,'OUTPUTS',tmp_path/'workspace/outputs')
    monkeypatch.setattr(runtime_app,'PERSISTENT',('project','state'))
    monkeypatch.setenv('SANDBOX_RUNTIME_SKILL_ROOT',str(ROOT/'runtime/skills'))
    app=runtime_app.create_app()
    with TestClient(app) as client:
        assert client.post('/v1/configure',json={'capability_token':'x'*32,
            'gateway_url':'http://gateway:28600','harness':'codex','model':'model',
            'proxy_url':'http://172.31.0.1:28601','skill_ids':['anatomy']}).status_code==200
        installed=tmp_path/'workspace/state/codex/skills/anatomy'
        assert installed.is_symlink()
        deferred=client.post('/v1/configure',json={'capability_token':'x'*32,
            'gateway_url':'http://gateway:28600','harness':'codex','model':'model',
            'proxy_url':'http://172.31.0.1:28601','skill_ids':[],
            'defer_skill_install':True})
        assert deferred.status_code==200 and not installed.exists()


def test_checkpoint_restore_never_writes_through_materialized_skill_link(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime_app,'RUN',tmp_path/'run')
    monkeypatch.setattr(runtime_app,'WORKSPACE',tmp_path/'workspace')
    monkeypatch.setattr(runtime_app,'OUTPUTS',tmp_path/'workspace/outputs')
    monkeypatch.setattr(runtime_app,'PERSISTENT',('project','state'))
    monkeypatch.setenv('SANDBOX_RUNTIME_SKILL_ROOT',str(ROOT/'runtime/skills'))
    archive=io.BytesIO()
    with tarfile.open(fileobj=archive,mode='w') as stream:
        body=b'overwrite attempt';member=tarfile.TarInfo('state/codex/skills/anatomy/SKILL.md');member.size=len(body)
        stream.addfile(member,io.BytesIO(body))
    original=(ROOT/'runtime/skills/anatomy/SKILL.md').read_bytes()
    with TestClient(runtime_app.create_app()) as client:
        configured=client.post('/v1/configure',json={'capability_token':'x'*32,
            'gateway_url':'http://gateway:28600','harness':'codex','model':'model',
            'proxy_url':'http://172.31.0.1:28601','skill_ids':['anatomy']})
        assert configured.status_code==200
        restored=client.put('/v1/checkpoint',content=archive.getvalue())
        assert restored.status_code==400 and restored.json()['detail']=='checkpoint_archive_invalid'
    assert (ROOT/'runtime/skills/anatomy/SKILL.md').read_bytes()==original


def test_runtime_materializes_only_granted_skills_and_removes_revoked_managed_paths(tmp_path, monkeypatch):
    monkeypatch.setenv('SANDBOX_RUNTIME_SKILL_ROOT',str(ROOT/'runtime/skills'))
    workspace=tmp_path/'workspace'
    destination=destination_root('codex',workspace);destination.mkdir(parents=True)
    (destination/'custom-skill').mkdir()
    first=materialize_skills('codex',workspace,['anatomy','writing-plans'])
    assert first['skill_ids']==['anatomy','writing-plans']
    assert (destination/'anatomy').is_symlink() and (destination/'writing-plans').is_symlink()
    assert not (destination/'docx').exists()
    second=materialize_skills('codex',workspace,['writing-plans'])
    assert second['revoked_skill_ids']==['anatomy']
    assert not (destination/'anatomy').exists()
    assert (destination/'writing-plans').is_symlink()
    assert (destination/'custom-skill').is_dir()


def test_runtime_configure_reports_authoritative_capability_change(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime_app,'RUN',tmp_path/'run')
    monkeypatch.setattr(runtime_app,'WORKSPACE',tmp_path/'workspace')
    monkeypatch.setattr(runtime_app,'OUTPUTS',tmp_path/'workspace/outputs')
    monkeypatch.setenv('SANDBOX_RUNTIME_SKILL_ROOT',str(ROOT/'runtime/skills'))
    manifest=json.loads((ROOT/'runtime/skills/manifest.json').read_text())
    anatomy=next(row for row in manifest['skills'] if row['id']=='anatomy')
    with TestClient(runtime_app.create_app()) as client:
        first=client.post('/v1/configure',json={'capability_token':'x'*32,
            'gateway_url':'http://gateway:28600','harness':'codex','model':'model',
            'proxy_url':'http://172.31.0.1:28601','runtime_profile_id':'web-browser',
            'skill_ids':['anatomy'],'skill_digests':{'anatomy':anatomy['content_sha256']}})
        assert first.status_code==200
        assert first.json()['capability_change']['added_skill_ids']==['anatomy']
        second=client.post('/v1/configure',json={'capability_token':'x'*32,
            'gateway_url':'http://gateway:28600','harness':'codex','model':'model',
            'proxy_url':'http://172.31.0.1:28601','runtime_profile_id':'general-cpu',
            'skill_ids':[],'skill_digests':{}})
        frame=second.json()['capability_change']
        assert frame['previous_runtime_profile_id']=='web-browser'
        assert frame['runtime_profile_id']=='general-cpu'
        assert frame['revoked_skill_ids']==['anatomy']
        assert not (destination_root('codex',tmp_path/'workspace')/'anatomy').exists()


def test_runtime_image_declares_skill_dependencies_and_domestic_mirrors():
    foundation=(ROOT/'runtime/foundation.Dockerfile').read_text()
    base=(ROOT/'runtime/base.Dockerfile').read_text()
    for package in ('dvisvgm','graphviz','libcairo2','libpango-1.0-0','libpangocairo-1.0-0','libreoffice-core',
            'pandoc','poppler-utils','qpdf','tesseract-ocr','texlive-latex-base','texlive-latex-extra'):
        assert package in foundation
    for version in ('ARG REACT_VERSION=19.3.1','ARG DOCX_VERSION=9.15.3',
            'ARG PPTXGENJS_VERSION=4.0.1','ARG PNPM_VERSION=12.18.0'):
        assert version in foundation
    assert 'registry.npmmirror.com' in foundation
    assert 'runtime/vendor/drawio-amd64-${DRAWIO_VERSION}.deb' in foundation
    assert 'runtime/vendor/npm-prefix/lib/node_modules/' in foundation
    assert 'chmod -R a+rX /usr/local/lib/node_modules /usr/local/bin' in foundation
    assert 'DRAWIO_SHA256=' in foundation and 'sha256sum -c -' in foundation
    assert 'mirrors.cloud.aliyuncs.com' in base
    assert 'runtime/skill_bundle.py verify' not in base
    assert '"runtime" / "skills"' in (ROOT/'runtime/build_runtime_bundle.py').read_text()
    assert 'chmod -R a+rX runtime' in base
    assert 'ENTRYPOINT ["python", "-m", "sandbox_bootstrap.main"]' in base
    assert 'COPY runtime/skills' not in base
    assert (ROOT / "runtime/build_runtime_bundle.py").is_file()
    assert 'runtime/skill_smoke.py /usr/local/bin/sandbox-skill-smoke' in base
    assert 'runtime/drawio_wrapper.sh /usr/local/bin/drawio' in base


def test_web_artifact_skill_is_offline_and_profile_declares_complete_toolchain():
    skill=ROOT/'runtime/skills/web-artifacts-builder'
    scripts='\n'.join((skill/'scripts'/name).read_text() for name in (
        'init-artifact.sh','bundle-artifact.sh'))
    assert all((skill/'scripts'/name).stat().st_mode&0o111 for name in (
        'init-artifact.sh','bundle-artifact.sh'))
    for forbidden in ('pnpm create','pnpm install','pnpm add','npm install','npm view'):
        assert forbidden not in scripts
    assert 'npm root -g' in scripts and 'bundle-artifact.mjs' in scripts
    assert 'chmod -R u+rwX "$project"' in scripts
    assert (skill/'template/package.json').is_file()
    assert (skill/'scripts/bundle-artifact.mjs').is_file()
    sources=json.loads((ROOT/'runtime/skills/sources.json').read_text())
    dependencies=set(sources['dependency_profiles']['web']['node_modules'])
    required={'react','react-dom','typescript','esbuild','tailwindcss','postcss','autoprefixer',
        'lucide-react','class-variance-authority','tailwind-merge','@radix-ui/react-dialog'}
    assert required<=dependencies
    profiles=json.loads((ROOT/'deploy/profile-catalog.example.json').read_text())
    web=next(row for row in profiles['runtime_dependency_profiles'] if row['id']=='web-browser')
    assert dependencies<=set(web['node_modules'])
    image=(ROOT/'runtime/profiles/web-browser.Dockerfile').read_text()
    for package in required-{'typescript'}:
        assert package+'@' in image


def test_model_skill_revision_preserves_changes_without_exposing_manifest():
    rows=json.loads((ROOT/'runtime/skills/manifest.json').read_text())['skills']
    digests={row['id']:row['content_sha256'] for row in rows}
    first=next(iter(digests))
    previous={**digests,first:'0'*64}
    frame=dict(type='platform_capability_change',runtime_profile_id='primary-full-cpu',
               previous_runtime_profile_id='old',skill_ids=sorted(digests),skill_digests=digests,
               added_skill_ids=[],revoked_skill_ids=['old'])
    original=json.dumps(frame)
    projected=runtime_app._model_capability_frame(frame,previous)
    assert json.dumps(frame)==original
    assert projected['updated_skill_ids']==[first]
    assert 'skill_digests' not in projected
    assert all(projected[k]==v for k,v in frame.items() if k!='skill_digests')
    assert len(json.dumps(projected))<len(original)-2000
    reordered=dict(frame,skill_digests=dict(reversed(list(digests.items()))))
    assert runtime_app._model_capability_frame(reordered,previous)==projected
    changed=runtime_app._model_capability_frame(dict(frame,skill_digests=previous),previous)
    assert projected['skill_set_revision']!=changed['skill_set_revision']
    assert 'updated_skill_ids' not in changed
    for small in ({},{first:digests[first]}):
        request=dict(frame,skill_digests=small)
        assert runtime_app._model_capability_frame(request,previous)==request


def test_skill_smoke_isolates_probe_errors_and_omits_command_output():
    spec=importlib.util.spec_from_file_location('skill_smoke',ROOT/'runtime/skill_smoke.py')
    smoke=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(smoke)
    first,second={},{}
    with smoke.probe(first):
        raise subprocess.CalledProcessError(2,['private-command'],output='private-output')
    with smoke.probe(second):
        pass
    assert first=={'passed':False,'error':'CalledProcessError','error_code':'skill_command_failed','exit_code':2}
    assert second=={'passed':True}
    failed={}
    with smoke.probe(failed):
        raise subprocess.CalledProcessError(1,['hidden'],output='offline dependency unavailable: hidden')
    assert failed['error_code']=='offline_dependency_unavailable'
    assert 'hidden' not in json.dumps(failed)


def test_mounted_smoke_reports_missing_entries_without_aborting_other_checks(tmp_path,monkeypatch):
    spec=importlib.util.spec_from_file_location('skill_smoke',ROOT/'runtime/skill_smoke.py')
    smoke=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(smoke)
    def unavailable(*args,**kwargs):
        raise FileNotFoundError('hidden')
    monkeypatch.setattr(smoke,'run',unavailable)
    results={'skills':{},'artifacts':{}}
    smoke.audit(tmp_path/'missing',tmp_path,results)
    assert set(results['skills'])==set(smoke.REQUIRED_FILES)
    assert all(not row['passed'] for row in results['skills'].values())
    assert 'hidden' not in json.dumps(results)
