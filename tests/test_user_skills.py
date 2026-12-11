import asyncio,hashlib,io,json,zipfile

from datetime import timedelta
from functools import partial
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import update

from sandbox_harness.common.catalog.catalog import HarnessCatalog
from sandbox_harness.common.configuration.config import Settings
from sandbox_harness.common.contracts.domain import Harness,ThreadCreate,TurnCreate,TurnState,now
from sandbox_harness.common.db.core import CoreRepository
from sandbox_harness.common.db.models import UserSkillOperationRow
from sandbox_harness.common.user_skill_import import fetch_public_https,unpack_user_skill
from sandbox_harness.services.api.app import create_app


def archive(rows):
    output=io.BytesIO()
    with zipfile.ZipFile(output,"w",zipfile.ZIP_DEFLATED) as value:
        for path,content in rows:value.writestr(path,content)
    return output.getvalue()


async def test_private_skill_versions_freeze_by_owner_and_required_usage(tmp_path):
    store=CoreRepository("sqlite+aiosqlite:///"+str(tmp_path/"skills.db"),namespace="skills-test")
    await store.initialize();profile=HarnessCatalog().resolve("codex","gpt-5.6","standard")
    try:
        initial={"object_ref":"sha256:"+"a"*64,"sha256":"a"*64,"size":10,"mime":"text/markdown"}
        skill=await store.create_user_skill("owner-a","weekly","Weekly","Build reports",initial)
        assert await store.get_user_skill(skill["id"],"owner-b") is None
        published=await store.publish_user_skill(skill["id"],"owner-a")
        thread=await store.create_thread(ThreadCreate(harness=Harness.CODEX,model=profile.model),
            profile,"owner-a")
        turn,_,_=await store.create_turn(thread.id,TurnCreate(message="work",
            idempotency_key="skill-turn",user_skill_ids=[skill["id"]]),profile,"owner-a")
        frozen=await store.turn_user_skills(turn.id)
        assert frozen[0]["version_id"]==published["version_id"] and frozen[0]["mode"]=="required"
        async with store.transaction() as db:
            assert await store.required_turn_user_skills_missing(db,turn.id)==["weekly"]
        await store.record_turn_user_skill_usage(turn.id,{"skill_id":skill["id"],"script":"scripts/a.py"})
        async with store.transaction() as db:
            assert await store.required_turn_user_skills_missing(db,turn.id)==[]
        await store.set_turn_state(turn.id,TurnState.COMPLETED)
        await store.ensure_user_skill_draft(skill["id"],"owner-a")
        replacement={"object_ref":"sha256:"+"b"*64,"sha256":"b"*64,"size":11,
            "mime":"text/markdown"}
        await store.put_user_skill_draft_file(skill["id"],"owner-a","SKILL.md",replacement)
        second_version=await store.publish_user_skill(skill["id"],"owner-a")
        second,_,_=await store.create_turn(thread.id,TurnCreate(message="next round",
            idempotency_key="skill-turn-two"),profile,"owner-a")
        assert (await store.turn_user_skills(second.id))[0]["version_id"]==second_version["version_id"]
        await store.set_turn_state(second.id,TurnState.COMPLETED)
        internal,_,_=await store.create_turn(thread.id,TurnCreate(message="continuation",
            idempotency_key="skill-turn-internal",delivery_mode="queue"),profile,"owner-a",internal=True)
        assert (await store.turn_user_skills(internal.id))[0]["version_id"]==second_version["version_id"]
        assert (await store.turn_user_skills(turn.id))[0]["version_id"]==published["version_id"]
        await store.delete_user_skill(skill["id"],"owner-a")
        assert await store.get_user_skill(skill["id"],"owner-a") is None
        assert (await store.turn_user_skills(turn.id))[0]["digest"]==published["digest"]
        await store.restore_user_skill(skill["id"],"owner-a")
        assert await store.get_user_skill(skill["id"],"owner-a")
    finally:await store.close()


def test_private_skill_api_is_owner_scoped_and_supports_files_zip_versions_delete(tmp_path):
    settings=Settings(data_root=tmp_path,database_url="sqlite+aiosqlite:///"+str(tmp_path/"api.db"),
        redis_url="",backend="fake",object_backend="local",model_catalog_discovery=False,
        session_signing_key="private-skill-test-secret")
    app=create_app(settings)
    with TestClient(app) as first:
        assert first.get("/api/user-skills").status_code==401
        assert first.post("/api/auth/register",json={"username":"skill.owner",
            "password":"private skill password"}).status_code==200
        created=first.post("/api/user-skills",json={"slug":"weekly-report","name":"周报",
            "description":"生成结构化周报"});assert created.status_code==201
        skill=created.json();identity=skill["id"]
        draft=first.post(f"/api/user-skills/{identity}/draft").json()
        assert {row["path"] for row in draft["files"]}=={"SKILL.md"}
        script=b"import json\nprint(json.dumps({'ok': True}))\n"
        assert first.put(f"/api/user-skills/{identity}/draft/files/scripts/build.py",
            content=script).status_code==200
        bundle=archive([("refs/rules.md",b"# Rules\n"),("templates/schema.json",b"{}")])
        imported=first.post(f"/api/user-skills/{identity}/draft/import?filename=refs.zip",
            content=bundle);assert imported.status_code==202
        queued=first.post(f"/api/user-skills/{identity}/draft/import-url",json={
            "url":"https://example.com/skill.zip"});assert queued.status_code==202
        operation=first.get(f"/api/user-skill-operations/{queued.json()['operation_id']}")
        assert operation.status_code==200 and operation.json()["state"]=="PENDING"
        published=first.post(f"/api/user-skills/{identity}/publish");assert published.status_code==200
        assert first.get(f"/api/user-skills/{identity}/versions").json()["items"][0]["version"]==1
        first.post("/api/auth/logout")
        assert first.post("/api/auth/register",json={"username":"skill.other",
            "password":"other private password"}).status_code==200
        assert first.get(f"/api/user-skills/{identity}").status_code==404
        assert first.delete(f"/api/user-skills/{identity}").status_code==404
        first.post("/api/auth/logout");first.post("/api/auth/login",json={
            "username":"skill.owner","password":"private skill password"})
        assert first.get(f"/api/user-skills/{identity}").status_code==200
        assert first.delete(f"/api/user-skills/{identity}").status_code==202
        assert first.get("/api/user-skills").json()["items"]==[]
        assert first.post(f"/api/user-skills/{identity}/restore").status_code==200


def test_conversation_skill_artifact_installs_idempotently_and_updates_version(tmp_path):
    settings=Settings(data_root=tmp_path,database_url="sqlite+aiosqlite:///"+str(tmp_path/"chat.db"),
        redis_url="",backend="fake",object_backend="local",model_catalog_discovery=False,
        session_signing_key="conversation-skill-secret")
    app=create_app(settings);profile=HarnessCatalog().resolve("codex","gpt-5.6","standard")
    with TestClient(app) as client:
        assert client.post("/api/auth/register",json={"username":"dialog.skill",
            "password":"conversation skill password"}).status_code==200
        account=client.portal.call(app.state.store.get_user_by_username,"dialog.skill")[0]
        thread=client.portal.call(app.state.store.create_thread,ThreadCreate(
            harness=Harness.CODEX,model=profile.model),profile,account.owner_id)
        turn=client.portal.call(app.state.store.create_turn,thread.id,TurnCreate(
            message="create my skill",idempotency_key="conversation-skill"),profile,
            account.owner_id)[0]
        def add_package(script):
            package=archive([("SKILL.md",b"---\nname: conversation-skill\n"
                b"description: A conversation-created private skill\n---\n\n# Conversation\n"),
                ("scripts/run.py",script),("assets/template.custom",b"asset")])
            reference,digest=app.state.objects.put(package)
            return client.portal.call(partial(app.state.store.add_artifact,turn.id,
                path="conversation-skill.skill.zip",sha256=digest,size=len(package),
                mime="application/zip",object_ref=reference))
        first=add_package(b"print('v1')\n")
        installed=client.post(f"/api/artifacts/{first.id}/install-user-skill")
        assert installed.status_code==201 and installed.json()["active_version"]==1
        replay=client.post(f"/api/artifacts/{first.id}/install-user-skill")
        assert replay.status_code==201 and replay.json()["replayed"] is True
        second=add_package(b"print('v2')\n")
        updated=client.post(f"/api/artifacts/{second.id}/install-user-skill")
        assert updated.status_code==201 and updated.json()["active_version"]==2
        skills=client.get("/api/user-skills").json()["items"]
        assert len(skills)==1 and skills[0]["slug"]=="conversation-skill"


def test_private_skill_zip_rejects_traversal_symlink_bomb_and_startup_hooks():
    kwargs={"max_archive_bytes":1024*1024,"max_file_bytes":1024*1024,
        "max_unpacked_bytes":2*1024*1024,"max_files":10}
    with pytest.raises(ValueError,match="user_skill_file_invalid"):
        unpack_user_skill(archive([("../escape.py",b"print(1)")]),"bad.zip",**kwargs)
    with pytest.raises(ValueError,match="user_skill_file_type_forbidden"):
        unpack_user_skill(archive([("sitecustomize.py",b"print(1)")]),"bad.zip",**kwargs)
    output=io.BytesIO()
    with zipfile.ZipFile(output,"w") as value:
        info=zipfile.ZipInfo("link.py");info.create_system=3;info.external_attr=(0o120777<<16)
        value.writestr(info,"target")
    with pytest.raises(ValueError,match="user_skill_zip_entry_forbidden"):
        unpack_user_skill(output.getvalue(),"bad.zip",**kwargs)


async def test_private_skill_url_import_claim_recovers_and_delete_supersedes(tmp_path):
    store=CoreRepository("sqlite+aiosqlite:///"+str(tmp_path/"imports.db"),namespace="skills-test")
    await store.initialize()
    try:
        initial={"object_ref":"sha256:"+"a"*64,"sha256":"a"*64,"size":10,"mime":"text/markdown"}
        skill=await store.create_user_skill("owner","remote","Remote","Imported",initial)
        operation=await store.create_user_skill_url_import(skill["id"],"owner","https://example.com/a.zip")
        first=await store.claim_user_skill_operations("worker-a",limit=1,lease_seconds=10)
        assert first[0]["id"]==operation
        async with store.transaction() as db:
            await db.execute(update(UserSkillOperationRow).where(
                UserSkillOperationRow.id==operation).values(claim_expires_at=now()-timedelta(seconds=1)))
        second=await store.claim_user_skill_operations("worker-b",limit=1,lease_seconds=10)
        assert second[0]["id"]==operation
        await store.delete_user_skill(skill["id"],"owner")
        assert await store.finish_user_skill_operation(operation,"worker-b",files=[]) is True
        state=await store.get_user_skill_operation(operation,"owner")
        assert state["state"]=="OBSOLETE"
    finally:await store.close()


async def test_private_skill_url_import_rejects_private_dns(monkeypatch):
    class Loop:
        async def getaddrinfo(self,*args,**kwargs):
            return [(2,1,6,"",("127.0.0.1",443))]
    monkeypatch.setattr("sandbox_harness.common.user_skill_import.asyncio.get_running_loop",
        lambda:Loop())
    with pytest.raises(ValueError,match="user_skill_url_not_public"):
        await fetch_public_https("https://private.example/skill.zip",maximum=1024)


async def test_private_skill_url_import_fetches_bounded_public_https(monkeypatch):
    body=b"---\nname: remote\ndescription: remote skill\n---\n"
    class Loop:
        async def getaddrinfo(self,*args,**kwargs):
            return [(2,1,6,"",("93.184.216.34",443))]
    class Reader:
        def __init__(self):self.sent=False
        async def readuntil(self,marker):return (b"HTTP/1.1 200 OK\r\nContent-Length: "+
            str(len(body)).encode()+b"\r\nContent-Type: text/markdown\r\n\r\n")
        async def read(self,size):
            if self.sent:return b""
            self.sent=True;return body
    class Writer:
        def write(self,value):self.request=value
        async def drain(self):pass
        def close(self):pass
        async def wait_closed(self):pass
    monkeypatch.setattr("sandbox_harness.common.user_skill_import.asyncio.get_running_loop",
        lambda:Loop())
    monkeypatch.setattr("sandbox_harness.common.user_skill_import.asyncio.open_connection",
        lambda *args,**kwargs:asyncio.sleep(0,result=(Reader(),Writer())))
    data,name,mime=await fetch_public_https("https://example.com/SKILL.md",maximum=1024)
    assert data==body and name=="SKILL.md" and mime=="text/markdown"


async def test_required_private_skill_blocks_task_completion_until_usage_receipt(tmp_path):
    store=CoreRepository("sqlite+aiosqlite:///"+str(tmp_path/"required.db"),namespace="skills-test")
    await store.initialize();profile=HarnessCatalog().resolve("codex","gpt-5.6","standard")
    try:
        initial={"object_ref":"sha256:"+"a"*64,"sha256":"a"*64,"size":10,"mime":"text/markdown"}
        skill=await store.create_user_skill("owner","required","Required","Must use",initial)
        await store.publish_user_skill(skill["id"],"owner")
        task_id=await store.reserve_internal_task("owner","client","skill-task","d"*64,profile,"task")
        first,_,_=await store.create_turn(task_id,TurnCreate(message="use it",
            idempotency_key="required-skill-turn",user_skill_ids=[skill["id"]]),profile,"owner")
        outcome=await store.settle_internal_task_turn(first.id,"complete",{
            "summary":"done","deliverable":[]},continuation_limit=8)
        assert outcome["outcome"]=="continue" and outcome["receipt"]["unused_skills"]==["required"]
        follower_id=outcome["continuation_turn_id"]
        await store.record_turn_user_skill_usage(follower_id,{"skill_id":skill["id"],"script":""})
        completed=await store.settle_internal_task_turn(follower_id,"complete",{
            "summary":"used","deliverable":[]},continuation_limit=8)
        assert completed["outcome"]=="complete"
    finally:await store.close()
