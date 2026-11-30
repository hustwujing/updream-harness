import json

from sandbox_runtime import file_cli


def test_file_cli_declares_roles_and_cleanup_intent(monkeypatch,capsys):
    calls=[]
    def call(path,value):calls.append((path,value));return {'path':'/workspace/example'}
    monkeypatch.setattr(file_cli,'call',call)
    assert file_cli.main(['allocate','--role','temporary','--name','frames'])==0
    assert json.loads(capsys.readouterr().out)=={'path':'/workspace/example'}
    assert calls.pop()==('/allocate',{'role':'temporary','name':'frames'})
    assert file_cli.main(['deliver','--source','/workspace/project/work/final.mp4',
        '--name','final.mp4','--cleanup-source'])==0
    assert calls.pop()==('/deliver',{'source':'/workspace/project/work/final.mp4',
        'name':'final.mp4','cleanup_source':True})
