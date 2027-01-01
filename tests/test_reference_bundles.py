import json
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
                if not code:
                    assert (b'vela-reference' in archive.extractfile('instructions.txt').read())==enabled
                    assert (b'vela-reference' in archive.extractfile('runtime_guidance.txt').read())==enabled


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
                assert json.loads(result.stdout)==({'items':[]} if not rc else {'error_code':'reference_unavailable'})
                assert not result.stderr
            assert len(calls)==2 and calls[0][0]=='/v1/references/search'
            assert calls[0][1]['types']==['blueprint']
        finally:
            server.shutdown()
            thread.join(5)
