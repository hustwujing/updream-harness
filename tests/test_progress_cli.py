import json
from pathlib import Path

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


def test_user_skill_state_requests_wait_for_owner_approval(monkeypatch,capsys):
    calls=[]
    def request(path,body=None,*,timeout=30):
        calls.append((path,body,timeout))
        return {"interaction_id":"runtime-delete","action":"approve"}
    monkeypatch.setattr(user_skill_cli,"request",request)
    for action,label in (("enable","启用"),("disable","禁用"),("delete","删除")):
        assert user_skill_cli.main([action+"-request","research-helper"])==0
        result=json.loads(capsys.readouterr().out)
        assert result=={"slug":"research-helper","action":action,"applied":True,
            "status":action+"d"}
        assert calls[-1]==("/v1/native-interactions",{
            "kind":"approval","prompt":f"{label}我的个人 Skill「research-helper」？",
            "skill_action":action,"skill_slug":"research-helper"},86400)


def test_user_skill_cli_audits_and_packs_conversation_skill(tmp_path,monkeypatch):
    root=tmp_path/"skill";root.mkdir();(root/"scripts").mkdir();(root/"assets").mkdir()
    (root/"SKILL.md").write_text("---\nname: dialog-skill\ndescription: dialog test\n---\n")
    (root/"scripts/run.py").write_text("from pathlib import Path\nprint(Path.cwd())\n")
    (root/"assets/template.custom").write_bytes(b"asset")
    delivery=tmp_path/"outputs";delivery.mkdir();output=delivery/"dialog-skill.skill.zip"
    monkeypatch.setattr(user_skill_cli,"Path",lambda value:Path(str(value).replace(
        "/workspace/outputs",str(delivery))) if str(value).startswith("/workspace/outputs") else Path(value))
    assert user_skill_cli.audit_skill(str(root))["compatible"]
    value=user_skill_cli.pack_skill(str(root),str(output))
    assert value["files"]==3 and output.is_file()


def test_user_skill_cli_rejects_unadapted_python(tmp_path):
    root=tmp_path/"skill";root.mkdir();(root/"scripts").mkdir()
    (root/"SKILL.md").write_text("---\nname: bad-skill\ndescription: bad test\n---\n")
    (root/"scripts/run.py").write_text("name=input('name')\nopen('/home/me/output.txt','w')\n")
    audit=user_skill_cli.audit_skill(str(root))
    assert not audit["compatible"]
    assert {item["code"] for item in audit["blockers"]}=={
        "interactive_input_unsupported","host_absolute_path"}
