import json
import sys

import pytest

from sandbox_runtime import preview_cli
from sandbox_runtime.background_cli import BackgroundCLIError


def test_preview_cli_starts_declared_service_and_reports_ready(monkeypatch,capsys,tmp_path):
    calls=[]
    def call(method,path="",value=None):
        calls.append((method,path,value));return {"id":"a"*32,"status":"running",
            "lifecycle":"service","preview_port":4173}
    monkeypatch.setattr(preview_cli,"call",call)
    monkeypatch.setattr(preview_cli,"wait_ready",lambda port,timeout:calls.append(
        ("READY",str(port),timeout)))
    monkeypatch.setattr(sys,"argv",["sandbox-preview","start","--name","site",
        "--port","4173","--cwd",str(tmp_path),"--","python3","server.py"])
    preview_cli.main();result=json.loads(capsys.readouterr().out)
    payload=calls[0][2]
    assert payload["lifecycle"]=="service" and payload["preview_port"]==4173
    assert payload["argv"]==["python3","server.py"]
    assert result["ready"] is True and result["preview_available"] is True
    assert "local_url" not in result


def test_preview_cli_stops_service_when_readiness_fails(monkeypatch,capsys,tmp_path):
    calls=[]
    def call(method,path="",value=None):
        calls.append((method,path,value));return {"id":"b"*32,"status":"running"}
    monkeypatch.setattr(preview_cli,"call",call)
    monkeypatch.setattr(preview_cli,"wait_ready",lambda *args:(_ for _ in ()).throw(
        BackgroundCLIError({"code":"preview_readiness_failed"})))
    monkeypatch.setattr(sys,"argv",["sandbox-preview","start","--name","site",
        "--port","4173","--cwd",str(tmp_path),"--","python3","server.py"])
    with pytest.raises(SystemExit) as exc:preview_cli.main()
    assert exc.value.code==2
    assert calls[-1][:2]==("POST","/"+"b"*32+"/stop")
    assert json.loads(capsys.readouterr().err)["code"]=="preview_readiness_failed"
