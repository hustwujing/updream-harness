import json
import re
from pathlib import Path
import subprocess
import sys
import tarfile

import pytest
from sandbox_runtime.skills import materialize_skills,destination_root
from sandbox_runtime.runtime_bundle import activate_runtime_bundle

SKILLS={'vela-reference','vela-template','vela-cast','vela-research','vela-shot-plan','vela-screenwriting','vela-cut-review'}
ROOT=Path(__file__).resolve().parents[1]


@pytest.fixture(scope='module')
def variants(tmp_path_factory):
    work=tmp_path_factory.mktemp('reference-bundles')
    key=work/'test.pem'
    subprocess.run(['openssl','genpkey','-algorithm','ED25519','-out',str(key)],check=True)
    values={}
    for code in (False,True):
        builder='build_runtime_code_bundle.py' if code else 'build_runtime_bundle.py'
        for enabled in (False,True):
            result=subprocess.check_output([sys.executable,'-B',str(ROOT/'runtime'/builder),
                '--signing-key',str(key),'--output-dir',str(work),*(['--with-reference'] if enabled else [])])
            values[code,enabled]=json.loads(result)
    return values


def test_tool_and_skill_only_in_opt_in(variants):
    for code in (False,True):
        for enabled in (False,True):
            with tarfile.open(variants[code,enabled]['path']) as archive:
                path='site-packages/sandbox_runtime/reference_cli.py' if code else 'skills/vela-reference/SKILL.md'
                assert (path in archive.getnames())==enabled
                if code:
                    assert ('site-packages/sandbox_runtime/reference_frames.py' in archive.getnames())==enabled
                    assert ('site-packages/sandbox_runtime/reference_links.py' in archive.getnames())==enabled
                    assert ("site-packages/sandbox_runtime/reference_posts.py" in archive.getnames())==enabled
                    assert ("site-packages/sandbox_runtime/reference_images.py" in archive.getnames())==enabled
                if not code:
                    assert ('skills/vela-research/references/video.md' in archive.getnames())==enabled
                    if enabled:
                        manifest=json.load(archive.extractfile('skills/manifest.json'))
                        skill=next(r for r in manifest['skills'] if r['id']=='vela-research')
                        assert {'PIL','av'}<=set(skill['dependencies']['python_modules'])
                    assert (b'vela-reference' in archive.extractfile('instructions.txt').read())==enabled
                    assert (b'vela-reference' in archive.extractfile('runtime_guidance.txt').read())==enabled


def test_signed_reference_guidance_separates_refusals_from_catalog_hits(variants):
    with tarfile.open(variants[False, False]["path"]) as off, tarfile.open(variants[False, True]["path"]) as on:
        for name in ("instructions.txt", "runtime_guidance.txt"):
            text = on.extractfile(name).read().decode()
            for rule in ("catalog matches, imported files, your own generation limits and Provider decisions",
                         "only with an explicit receipt from that service for this request",
                         "Do not infer copyright or permission"):
                assert text.count(rule) == 1
                assert rule.encode() not in off.extractfile(name).read()
        skill = on.extractfile("skills/vela-reference/SKILL.md").read().decode()
        assert "还没有向生成服务提交请求" in skill
        assert "不为验证猜测提交生成任务" in skill
        assert on.extractfile("security_instructions.txt").read() == off.extractfile("security_instructions.txt").read()


def test_optional_skill_descriptions_and_documents(variants):
    from run_real_reference_behavior import candidate_documents

    with tarfile.open(variants[False, False]['path']) as off, tarfile.open(variants[False, True]['path']) as on:
        catalog = json.load(on.extractfile('skills/manifest.json'))
        entries = {s['id']: s for s in catalog['skills']}
        for slug in SKILLS:
            documents, digest = candidate_documents(ROOT / 'runtime/reference/skills' / slug)
            assert digest == entries[slug]['content_sha256']
            assert len(documents) == entries[slug]['file_count']
            for name, content in documents.items():
                path = f'skills/{slug}/{name}'
                assert path not in off.getnames()
                assert content == on.extractfile(path).read()
            linked = set(re.findall(rb'\]\((references/[^)]+\.md)\)', documents['SKILL.md']))
            assert {target.decode() for target in linked} == set(documents) - {'SKILL.md'}
            for prompt in ('instructions.txt', 'runtime_guidance.txt'):
                assert entries[slug]['summary'].encode() in on.extractfile(prompt).read()
                assert slug.encode() not in off.extractfile(prompt).read()
                assert entries[slug]['summary'].encode() not in off.extractfile(prompt).read()


@pytest.mark.parametrize('harness',['codex','claude','deepseek'])
def test_reference_skill_removed_on_reconfigure(variants,harness,tmp_path,monkeypatch):
    monkeypatch.setenv('SANDBOX_RUNTIME_BUNDLE_ROOT','')
    for enabled in (False,True,False):
        info=variants[False,enabled]
        activate_runtime_bundle(Path(info['path']).read_bytes(),info['sha256'],tmp_path/'run')
        expected=info.get('reference_skill_digests',{})
        assert set(expected)==(SKILLS if enabled else set())
        materialize_skills(harness,tmp_path,list(expected),expected)
        for name in SKILLS:
            path=destination_root(harness,tmp_path)/name
            assert path.is_symlink()==enabled
            assert (path/'SKILL.md').exists()==enabled


def test_reference_grant_matches_frozen_pair(variants,tmp_path):
    from sandbox_harness.common.configuration.reference_switch import ReferenceSwitch
    flag=tmp_path/'flag'
    flag.write_text('on')
    code=variants[True,True]['sha256']
    content=variants[False,True]['sha256']
    normal=(variants[True,False]['sha256'],variants[False,False]['sha256'])
    gate=ReferenceSwitch(reference_enabled=True,reference_switch_file=flag,reference_owners='owner',
        reference_code_digest=code,reference_content_digest=content,
        reference_skill_digests=variants[False,True]['reference_skill_digests'])
    assert gate.select('owner',*normal)==(code,content)
    assert gate.select('other',*normal)==normal
    assert gate.grant('owner',*normal)=={}
    assert set(gate.grant('owner',code,content))==SKILLS
    with pytest.raises(ValueError):
        gate.grant('owner',code,normal[1])
    flag.write_text('off')
    assert gate.select('owner',*normal)==normal
    with pytest.raises(ValueError):
        gate.grant('owner',code,content)


def test_optional_cli_from_activated_code(variants,tmp_path,monkeypatch):
    from sandbox_bootstrap import supervisor
    import os
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    monkeypatch.setattr(supervisor,'DEPENDENCY_LOCK',ROOT/'runtime/requirements-runtime.txt')
    bundle=variants[True,True]
    supervisor.activate_code_bundle(Path(bundle['path']).read_bytes(),bundle['sha256'],state_dir=tmp_path)
    calls=[]
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):
            pass
        def do_POST(self):
            calls.append((self.path,json.loads(self.rfile.read(int(self.headers['Content-Length'])))))
            self.send_response(200 if len(calls)==1 else 503)
            self.end_headers()
            self.wfile.write(b'{"items":[]}' if len(calls)==1 else b'private upstream diagnostic')
    cap=tmp_path/'token'
    cap.write_text('fixture')
    with HTTPServer(('127.0.0.1',0),Handler) as server:
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        try:
            env=dict(os.environ,PYTHONPATH=str(tmp_path/'code-releases/current/site-packages'),
                     HARNESS_GATEWAY_URL=f'http://127.0.0.1:{server.server_port}',
                     HARNESS_CAPABILITY_TOKEN_FILE=str(cap))
            for rc in [0,1]:
                result=subprocess.run([sys.executable,'-m','sandbox_runtime.reference_cli','--query','office',
                    '--type','blueprint'],capture_output=True,timeout=10,cwd=tmp_path,env=env)
                assert result.returncode==rc,result.stderr
                receipt = json.loads(result.stdout)
                if rc:
                    assert receipt['error_code']=='reference_unavailable'
                    assert receipt['side_effect_state']=='none' and receipt['action']
                    assert 'private' not in result.stdout.decode()
                else:
                    assert receipt=={'items':[]}
                assert not result.stderr
            assert len(calls)==2 and calls[0][0]=='/v1/references/search'
            assert calls[0][1]['types']==['blueprint']
        finally:
            server.shutdown()
            thread.join(5)


@pytest.mark.parametrize('harness',['codex','claude','deepseek'])
async def test_turn_switch_does_not_resume_optional_context(tmp_path,variants,monkeypatch,harness):
    import asyncio
    from test_broker import (Runtime,Store,Broker,Settings,ObjectStore,FakeSandboxBackend,SandboxPool,
        HarnessCatalog,Harness,ThreadCreate,TurnCreate,TurnState)
    flag=tmp_path/'reference-switch'
    cfg={'ENABLED':'true','SWITCH_FILE':str(flag),'OWNERS':'a'*64,
         'CODE_DIGEST':variants[True,True]['sha256'],'CONTENT_DIGEST':variants[False,True]['sha256'],
         'SKILL_DIGESTS':json.dumps(variants[False,True]['reference_skill_digests'])}
    for name,value in cfg.items():
        monkeypatch.setenv('SANDBOX_HARNESS_REFERENCE_'+name,value)
    seen=[]
    injected=[]
    class Observed(Runtime):
        async def inject(self,sandbox,**kwargs):
            injected.append(set(kwargs['skill_ids']) & SKILLS)
        async def run(self,*args,**kwargs):
            seen.append(kwargs['native_thread_id'])
            async for event in super().run(*args,**kwargs):
                yield event
    settings=Settings(data_root=tmp_path,database_url='sqlite+aiosqlite:///'+str(tmp_path/'jobs.db'),
        backend='fake',gateway_signing_key='k'*32,gateway_url='http://127.0.0.1:9',session_keepalive_seconds=0)
    store=Store(settings.database_url)
    await store.initialize()
    catalog=HarnessCatalog()
    pool=SandboxPool(FakeSandboxBackend(),{h:'' for h in Harness},{h:0 for h in Harness})
    broker=Broker(settings,store,ObjectStore(tmp_path/'objects'),pool,Observed(),catalog)
    try:
        profile=catalog.resolve(harness,None,'standard')
        thread=await store.create_thread(ThreadCreate(harness=Harness(harness),model=profile.model,
            reasoning_level='standard',title='Test'),profile,'a'*64)
        turns=[]
        for i,state in enumerate(['on','on','off','off']+['authenticated']*4+['off']):
            flag.write_text(state)
            # A public network setting is not evidence of an account session.
            turn=await broker.submit(thread.id,TurnCreate(message='test',idempotency_key=f'switch-test-{i}'),
                network_access='public', account_owner='a'*64 if i==5 else '',
                internal=i>=6, reference_origin=turns[5] if i in (6,8) else turns[4] if i==7 else None)
            turns.append(turn)
            async with asyncio.timeout(10):
                while turn.id in broker.tasks:
                    await asyncio.sleep(.02)
            assert (await store.get_turn(turn.id)).state==TurnState.COMPLETED
        assert injected==[SKILLS,SKILLS,set(),set(),set(),SKILLS,SKILLS,set(),set()]
        assert seen[:4]==['','native-1','','native-1']
        assert seen[7]==''
    finally:
        await broker.close()
        await store.close()


def test_guest_grant_is_withdrawn_at_authenticated_boundary(variants, tmp_path):
    from sandbox_harness.common.configuration.reference_switch import ReferenceSwitch

    flag = tmp_path / 'gate'
    code = variants[True, True]['sha256']
    content = variants[False, True]['sha256']
    normal = (variants[True, False]['sha256'], variants[False, False]['sha256'])
    gate = ReferenceSwitch(reference_enabled=True, reference_switch_file=flag,
                           reference_code_digest=code, reference_content_digest=content,
                           reference_skill_digests=variants[False, True]['reference_skill_digests'])
    flag.write_text('everyone')
    assert gate.select('internal', *normal) == normal
    assert gate.select('guest', *normal, browser_owner='guest') == (code, content)
    assert set(gate.grant('guest', code, content, restricted=True)) == SKILLS
    flag.write_text('authenticated')
    assert gate.select('guest', *normal, browser_owner='guest') == normal
    with pytest.raises(ValueError, match='reference_bundle_unavailable'):
        gate.grant('guest', code, content, restricted=True)
    assert set(gate.grant('member', code, content)) == SKILLS


def test_creative_entry_routes_only_in_optional_bundle(variants):
    with tarfile.open(variants[False, False]["path"]) as off, tarfile.open(variants[False, True]["path"]) as on:
        for path in ("instructions.txt","runtime_guidance.txt"):
            text=on.extractfile(path).read().decode()
            for clue in ("拍某个作品","当前阶段","只有封面"):
                assert clue in text
                assert clue.encode() not in off.extractfile(path).read()
        reference=on.extractfile("skills/vela-reference/SKILL.md").read().decode()
        assert "同一轮" in reference and "只试拍" in reference
        assert "--media video" in on.extractfile("skills/vela-research/SKILL.md").read().decode()
        assert on.extractfile("security_instructions.txt").read()==off.extractfile("security_instructions.txt").read()
