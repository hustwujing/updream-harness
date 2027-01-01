import json
import os
from pathlib import Path
import subprocess
import sys


def test_deepseek_runner_reuses_one_session_for_multiple_inputs(tmp_path):
    package = tmp_path / "deepseek_harness"; package.mkdir()
    package.joinpath("__init__.py").write_text("""from types import SimpleNamespace
class Session:
    def __init__(self,id):self.id=id
    def run(self,text,on_notification=None):
        if on_notification:on_notification(SimpleNamespace(model_dump=lambda mode='json':{'method':'session.event','payload':{'sessionId':self.id,'event':{'type':'message','data':{'text':text}}}}))
        return SimpleNamespace(final_response='reply:'+text,finish_reason='completed')
class DeepSeekHarness:
    def __init__(self,**kwargs):self.session=None
    def start(self):pass
    def start_session(self,id):self.session=Session(id);return self.session
    def resume_session(self,id):self.session=Session(id);return self.session
    def close(self):pass
""")
    environment = {**os.environ, "PYTHONPATH": str(tmp_path) + os.pathsep + str(Path(__file__).resolve().parents[1] / "src"),
        "DSH_HOME": str(tmp_path / "dsh"), "DEEPSEEK_BASE_URL": "http://gateway", "DEEPSEEK_API_KEY": "test",
        "DEEPSEEK_REASONING_EFFORT": "high"}
    commands = "".join(json.dumps({"type":"input","id":str(index),"message":text}) + "\n"
        for index,text in enumerate(("first","second"),1))
    result = subprocess.run([sys.executable, "-m", "sandbox_runtime.deepseek_runner", "--model", "model"],
        input=commands, text=True, capture_output=True, env=environment, timeout=5)
    assert result.returncode == 0, result.stderr
    rows = [json.loads(line) for line in result.stdout.splitlines()]
    replies = [row["text"] for row in rows if row.get("type") == "assistant_delta"]
    assert len(replies) == 2 and replies[0].endswith("User request:\nfirst")
    assert replies[1].endswith("User request:\nsecond")
    assert all(row.count("Platform security rules:")==1 for row in replies)
    assert "latest corrections" in replies[1]
    assert "sandbox-media commit" in replies[0] and "sandbox-media commit" not in replies[1]
    assert "Platform security rules:" in replies[0] and "Platform security rules:" in replies[1]
    assert all(row["snapshot"] is True for row in rows if row.get("type") == "assistant_delta")
    assert [row["input_ids"] for row in rows if row.get("type") == "harness.input.completed"] == [["1"], ["2"]]
    assert len({row["thread_id"] for row in rows if row.get("thread_id")}) == 1


def test_deepseek_resumed_session_reinjects_compact_security_instructions(tmp_path):
    package=tmp_path/'deepseek_harness';package.mkdir()
    package.joinpath('__init__.py').write_text("""from types import SimpleNamespace
class Session:
    def run(self,text,on_notification=None):return SimpleNamespace(final_response=text,finish_reason='completed')
class DeepSeekHarness:
    def __init__(self,**kwargs):pass
    def start(self):pass
    def start_session(self,id):raise AssertionError('must resume')
    def resume_session(self,id):return Session()
    def close(self):pass
""")
    environment={**os.environ,'PYTHONPATH':str(tmp_path)+os.pathsep+str(Path(__file__).resolve().parents[1]/'src'),
        'DSH_HOME':str(tmp_path/'dsh'),'DEEPSEEK_BASE_URL':'http://gateway',
        'DEEPSEEK_API_KEY':'test','DEEPSEEK_REASONING_EFFORT':'high'}
    result=subprocess.run([sys.executable,'-m','sandbox_runtime.deepseek_runner','--model','model',
        '--session-id','saved-session'],input=json.dumps({'type':'input','id':'resume','message':'继续'})+'\n',
        text=True,capture_output=True,env=environment,timeout=5)
    assert result.returncode==0,result.stderr
    reply=next(row['text'] for row in map(json.loads,result.stdout.splitlines())
        if row.get('type')=='assistant_delta')
    assert reply.endswith('User request:\n继续')
    assert 'Platform security rules:' in reply
    assert 'Primary orchestration:' not in reply and 'latest corrections' in reply


def test_deepseek_runner_emits_explicit_failed_completion_before_exit(tmp_path):
    package=tmp_path/'deepseek_harness';package.mkdir()
    package.joinpath('__init__.py').write_text("""from types import SimpleNamespace
class Session:
    def run(self,text,on_notification=None):return SimpleNamespace(final_response='partial',finish_reason='error')
class DeepSeekHarness:
    def __init__(self,**kwargs):pass
    def start(self):pass
    def start_session(self,id):return Session()
    def resume_session(self,id):return Session()
    def close(self):pass
""")
    environment={**os.environ,'PYTHONPATH':str(tmp_path)+os.pathsep+str(Path(__file__).resolve().parents[1]/'src'),
        'DSH_HOME':str(tmp_path/'dsh'),'DEEPSEEK_BASE_URL':'http://gateway',
        'DEEPSEEK_API_KEY':'test','DEEPSEEK_REASONING_EFFORT':'high'}
    result=subprocess.run([sys.executable,'-m','sandbox_runtime.deepseek_runner','--model','model'],
        input=json.dumps({'type':'input','id':'failed-input','message':'work'})+'\n',text=True,
        capture_output=True,env=environment,timeout=5)
    assert result.returncode==0,result.stderr
    rows=[json.loads(line) for line in result.stdout.splitlines()]
    completed=next(row for row in rows if row.get('type')=='harness.input.completed')
    assert completed=={'type':'harness.input.completed','input_ids':['failed-input'],
        'thread_id':next(row['thread_id'] for row in rows if row.get('type')=='thread.started'),
        'status':'failed','error_code':'harness_failed',
        'error_detail':'DeepSeek Harness finished with error'}


def test_flash_compaction_patch_is_session_local_and_model_scoped(monkeypatch, tmp_path):
    from types import SimpleNamespace
    import importlib
    monkeypatch.setitem(sys.modules, "deepseek_harness", SimpleNamespace(DeepSeekHarness=object))
    runner = importlib.import_module("sandbox_runtime.deepseek_runner")
    seen = []
    def capture(args, patches):
        if args.model.endswith("-local"):
            assert patches == ()
            return
        assert len(patches) == 1
        path = Path(patches[0])
        seen.append(path)
        assert json.loads(path.read_text()) == [{"id": "compaction-basic", "config": {
            "modelPolicies": [{"provider": "deepseek-official", "model": args.model,
                               "thresholdRatio": 0.16, "retainTokens": 48000}]}}]
    monkeypatch.setattr(runner, "run_session", capture)
    for model, session in [("deepseek-v4.1-flash", ""), ("deepseek-v4.1-flash", "saved"),
                           ("deepseek-v4.1-flash-local", "")]:
        monkeypatch.setattr(sys, "argv", ["runner", "--model", model, "--session-id", session])
        runner.main()
    assert len(seen) == 2 and all(not path.exists() for path in seen)
