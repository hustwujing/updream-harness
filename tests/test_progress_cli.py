import json

from sandbox_runtime import progress_cli,task_cli,user_skill_cli


class Response:
    def __enter__(self):return self
    def __exit__(self,*_):pass
    def read(self):return b'{"accepted":true,"replayed":false}'


def test_progress_cli_is_task_mode_only(monkeypatch,capsys):
    calls=[]
    monkeypatch.setattr(progress_cli.urllib.request,"urlopen",lambda request,timeout:
        calls.append((request,timeout)) or Response())
    monkeypatch.delenv("HARNESS_TASK_MODE",raising=False)
    assert progress_cli.main(["--code","working","--title","正在处理"])==2
    assert calls==[]
    monkeypatch.setenv("HARNESS_TASK_MODE","1")
    monkeypatch.setenv("HARNESS_CHILD_MODE","0")
    assert progress_cli.main(["--code","coordinating_subtasks","--title","正在协调并行任务",
        "--detail","脚本核验和视觉分镜正在并行处理"])==0
    body=json.loads(calls[0][0].data)
    assert body=={"code":"coordinating_subtasks","title":"正在协调并行任务",
        "detail":"脚本核验和视觉分镜正在并行处理"}
    assert '"accepted":true' in capsys.readouterr().out


def test_task_cli_requires_task_mode_and_posts_structured_decision(monkeypatch):
    calls=[]
    monkeypatch.setattr(task_cli.urllib.request,"urlopen",lambda request,timeout:
        calls.append((request,timeout)) or Response())
    monkeypatch.delenv("HARNESS_TASK_MODE",raising=False)
    assert task_cli.main(["continue","--reason","unfinished","--next-step","render"])==2
    monkeypatch.setenv("HARNESS_TASK_MODE","1");monkeypatch.setenv("HARNESS_CHILD_MODE","0")
    assert task_cli.main(["complete","--summary","done","--deliverable","film.mp4",
        "--validation","decodable"])==0
    assert json.loads(calls[0][0].data)=={"decision":"complete","summary":"done",
        "deliverable":["film.mp4"],"validation":["decodable"]}


def test_user_skill_cli_lists_uses_and_runs_frozen_script(monkeypatch,capsys):
    calls=[]
    monkeypatch.setattr(user_skill_cli,"request",lambda path,body=None:
        calls.append((path,body)) or ({"skills":[]} if body is None else {
            "root":"/tmp/private-skill","script":"/tmp/private.py",
            "skill_id":"a"*32,"slug":"private"}))
    monkeypatch.setattr(user_skill_cli.subprocess,"Popen",lambda *args,**kwargs:type("Process",(),{
        "wait":lambda self,timeout:0,"pid":123})())
    assert user_skill_cli.main(["list"])==0
    assert user_skill_cli.main(["use","a"*32])==0
    assert user_skill_cli.main(["run","a"*32,"--script","scripts/run.py","--","x"])==0
    assert calls[-1][1]=={"script":"scripts/run.py"}
    assert '"skills": []' in capsys.readouterr().out
