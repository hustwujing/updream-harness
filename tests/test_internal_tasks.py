import hashlib
import json
import time
import uuid
from datetime import timedelta
from fastapi.testclient import TestClient
from sqlalchemy import update
from types import SimpleNamespace

from sandbox_harness.common.configuration.config import Settings
from sandbox_harness.common.contracts.domain import EventKind, MediaDraftCreate, RuntimeEvent, TurnState, now
from sandbox_harness.common.db.domain_database import DomainDatabase, DomainIdentity
from sandbox_harness.common.db.internal_task_migration import TASK_TABLES, migrate_internal_tasks
from sandbox_harness.common.db.models import (ArtifactRow,InternalTaskRow,TaskProjectionDirtyRow,
    ThreadRow,TurnRow,canonical_digest)
from sandbox_harness.common.db.task_projection_migration import migrate_task_projections
from sandbox_harness.common.models.model_activity import ModelActivity
from sandbox_harness.common.security.internal_task_signing import canonical_query, sign_internal_task_request
from sandbox_harness.services.api.app import create_app
from sandbox_harness.common.execution.task_projection_cache import projection_policy_digest
from sandbox_harness.common.execution.task_projection_cache import TaskProjectionCacheUnavailable
from sandbox_harness.common.execution.internal_task_view import task_work_summary
from sandbox_harness.common.execution.task_projection import bounded_projection
from sandbox_harness.services.task_projector.task_projector import TaskProjector, process_concurrency


SECRET = "test-app-secret-with-at-least-32-bytes"
ROOT = "/internal/v1/tasks"


def test_task_signature_query_is_canonical():
    assert canonical_query(b"z=1&extern_user_id=user%20one&a=%2B") == (
        b"a=%2B&extern_user_id=user%20one&z=1")


def test_unresolved_work_is_distinct_from_failed_and_running():
    draft=SimpleNamespace(id="draft",kind="video",turn_id="turn")
    media=SimpleNamespace(draft_id="draft",status="unknown")
    job=SimpleNamespace(group_id="group",kind=SimpleNamespace(value="provider"),
        state=SimpleNamespace(value="UNKNOWN"),group_public_title="")
    work=task_work_summary([draft],{},[media],[job],[],[],[])
    assert work["unknown"]==2 and work["failed"]==work["active"]==0
    assert [group["state"] for group in work["groups"]]==["unknown","unknown"]


def test_task_work_summary_projects_site_confirmation_and_progress():
    draft=SimpleNamespace(project_id="site-project",status="awaiting_confirmation")
    waiting=task_work_summary([],{},[],[],[draft],[],[])
    assert waiting["waiting_confirmation"]==1
    assert waiting["groups"][0]["state"]=="waiting_confirmation"
    job=SimpleNamespace(project_id="site-project",status="running",phase="uploading",progress=45)
    running=task_work_summary([],{},[],[],[draft],[job],[])
    assert running["active"]==1
    assert running["groups"][0]["state"]=="collecting"
    assert running["groups"][0]["progress"]==45
    child=SimpleNamespace(group_id="group-one",state=SimpleNamespace(value="RUNNING"),
        kind=SimpleNamespace(value="harness"),group_public_title="脚本事实核验")
    child_summary=task_work_summary([],{},[],[child],[],[],[])
    assert child_summary["groups"][0]["label"]=="脚本事实核验"


def test_task_projection_bounds_work_groups_without_changing_aggregate_counts():
    settings=Settings(_env_file=None,backend="fake")
    groups=[{"id":f"group:{index}","type":"subtask","label":"并行任务",
        "state":"running","total":1,"completed":0,"failed":0,"cancelled":0,
        "waiting_confirmation":0,"active":1,"items":{"subtask":1}}
        for index in range(20)]
    value={"status":"RUNNING","pending_actions":[],"progress":{"recent_steps":[]},
        "work_summary":{"total":20,"completed":0,"active":20,
            "waiting_confirmation":0,"failed":0,"cancelled":0,"groups":groups}}
    projected=bounded_projection(value,settings,generation=1,
        policy_digest=projection_policy_digest(settings))
    assert projected["work_summary"]["total"]==20
    assert len(projected["work_summary"]["groups"])==12


def headers(target, *, method="GET", body=b"", stamp=None, content_type=None):
    path, _, query = target.partition("?")
    appid = "test-app"
    timestamp = str(int(time.time()) if stamp is None else stamp)
    nonce = uuid.uuid4().hex
    digest = hashlib.sha256(body).hexdigest()
    content_type = content_type if content_type is not None else "application/json" if body else ""
    signature = sign_internal_task_request(SECRET, appid=appid, timestamp=timestamp,
        nonce=nonce, method=method, path=path.encode(), query=query.encode(),
        content_type=content_type, body_sha256=digest)
    return {"appid": appid, "timestamp": timestamp, "nonce": nonce, "content-sha256": digest,
            "sign": signature, **({"content-type": content_type} if content_type else {})}


def make_app(tmp_path, *, settings_update=None, cache=None):
    settings=Settings(data_root=tmp_path, database_url="sqlite+aiosqlite:///" + str(tmp_path / "core.db"),
        redis_url="", backend="fake", object_backend="local", model_catalog_discovery=False,
        internal_task_clients={"test-app": {"appkey": SECRET}}, **(settings_update or {}))
    return create_app(settings,task_projection_cache_override=cache)


class FakeProjectionCache:
    def __init__(self, policy_digest):
        self.policy_digest=policy_digest;self.values={};self.statuses={}
    async def initialize(self):pass
    async def close(self):pass
    async def read(self,owner_id,task_id,known_generation=None):
        value=self.values.get((owner_id,task_id))
        if not value:return None
        if value["state"]=="pending":return dict(value)
        if known_generation==value["generation"]:
            return {"state":"not_modified","generation":known_generation}
        return {"state":"ready","generation":value["generation"],"body":value["body"]}
    async def read_statuses(self,owner_id,task_ids):
        result={}
        for task_id in task_ids:
            value=self.values.get((owner_id,task_id))
            if value and value.get("state")=="ready":
                result[task_id]={"status":value["body"].get("status",""),
                    "generation":value["generation"],"updated_at":value["body"].get("updated_at")}
            elif (status:=self.statuses.get((owner_id,task_id))):result[task_id]=dict(status)
        return result
    async def mark_pending(self,owner_id,task_id,generation):
        self.values.setdefault((owner_id,task_id),{"state":"pending","generation":generation})
    async def write(self,owner_id,task_id,generation,body,ttl):
        current=self.values.get((owner_id,task_id),{}).get("generation",-1)
        if current>generation:return False
        self.values[(owner_id,task_id)]={"state":"ready","generation":generation,"body":body}
        self.statuses[(owner_id,task_id)]={"status":body.get("status",""),
            "generation":generation,"updated_at":body.get("updated_at")}
        return True
    async def delete(self,owner_id,task_id):
        self.values.pop((owner_id,task_id),None);self.statuses.pop((owner_id,task_id),None)


class UnavailableProjectionCache(FakeProjectionCache):
    async def read(self,*args,**kwargs):
        raise TaskProjectionCacheUnavailable("controlled_outage")
    async def read_statuses(self,*args,**kwargs):
        raise TaskProjectionCacheUnavailable("controlled_outage")


def test_signed_tasks_are_idempotent_isolated_and_polled(tmp_path):
    app = make_app(tmp_path)
    with TestClient(app) as client:
        assert client.get(ROOT, headers={"appid": "test-app", "appkey": SECRET}).status_code == 401
        expired=client.get(ROOT,headers=headers(ROOT,stamp=int(time.time())-86400))
        assert expired.status_code==401 and expired.json()["detail"]=="task_signature_expired"
        upload_body=b"signed attachment"
        upload_path=ROOT+"/uploads?extern_user_id=customer&mime=text%2Fplain&name=input.txt"
        uploaded=client.post(upload_path,content=upload_body,headers=headers(
            upload_path,method="POST",body=upload_body,content_type="text/plain"))
        assert uploaded.status_code==201,uploaded.text
        body = json.dumps({"message": "Run this fixture", "idempotency_key": "idem-test-1",
                           "extern_user_id": "customer", "attachments":[uploaded.json()]}).encode()
        unsigned_user = json.dumps({"message": "Run this fixture", "idempotency_key": "idem-test-1"}).encode()
        assert client.post(ROOT, content=unsigned_user,
                           headers=headers(ROOT, method="POST", body=unsigned_user)).status_code == 422
        signed = headers(ROOT, method="POST", body=body)
        created = client.post(ROOT, content=body, headers=signed)
        assert created.status_code == 202, created.text
        task_id = created.json()["task_id"]
        assert client.post(ROOT, content=body, headers=signed).status_code == 401
        assert client.post(ROOT, content=body, headers=headers(ROOT, method="POST", body=body)).json() == created.json()
        changed = body.replace(b"fixture", b"changed")
        assert client.post(ROOT, content=changed, headers=headers(ROOT, method="POST", body=body)).status_code == 401
        assert client.post(ROOT, content=changed, headers=headers(ROOT, method="POST", body=changed)).status_code == 409

        path = ROOT + "/" + task_id
        original = path + "?extern_user_id=customer"
        another = path + "?extern_user_id=other"
        assert client.get(another, headers=headers(original)).status_code == 401
        assert client.get(another, headers=headers(another)).status_code == 404
        result = client.get(original, headers=headers(original))
        assert result.status_code == 200, result.text
        assert result.json()["status"] == "QUEUED"
        assert result.json()["queue"] == {"position": 1, "priority": 1, "scope": "priority_tier"}
        replayable_get=headers(original)
        assert client.get(original,headers=replayable_get).status_code==200
        assert client.get(original,headers=replayable_get).status_code==200
        assert client.get(original, headers=headers(original, stamp=int(time.time()) - 301)).status_code == 401
        cancel = path + "/cancel?extern_user_id=customer"
        assert client.post(cancel, headers=headers(cancel, method="POST")).status_code == 202
        assert client.get(original, headers=headers(original)).json()["status"] == "CANCELLED"


def test_browser_tasks_use_existing_session_and_stay_out_of_chat_list(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        client.get("/api/session")
        response = client.post("/api/tasks", json={"message": "Browser task", "idempotency_key": "browser-task-1"})
        assert response.status_code == 202, response.text
        assert client.get("/api/threads").json() == []
        task_id = response.json()["task_id"]
        listed=client.get("/api/tasks").json()
        assert listed["items"][0]["task_id"] == task_id
        assert listed["items"][0]["status"]=="QUEUED" and not listed["has_more"]
        projected=client.get(f"/api/tasks/{task_id}").json()
        assert projected["status"] == "QUEUED" and projected["controls"]["can_pause"]
        graph=client.get(f"/api/tasks/{task_id}/execution-graph")
        assert graph.status_code==200
        assert any(node["type"]=="primary_harness" for node in graph.json()["nodes"])
        assert client.delete(f"/api/tasks/{task_id}").status_code == 409
        assert client.post(f"/api/tasks/{task_id}/cancel").status_code == 202
        deleted = client.delete(f"/api/tasks/{task_id}")
        assert deleted.status_code == 202, deleted.text
        assert client.get("/api/tasks").json()["items"] == []


def test_task_title_is_explicit_or_truncated_with_ellipsis(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        long_message="长"*80
        fallback_id=client.post("/api/tasks",json={"message":long_message,
            "idempotency_key":"fallback-task-title"}).json()["task_id"]
        explicit_id=client.post("/api/tasks",json={"message":"Detailed task requirement",
            "title":"  对外任务标题  ","idempotency_key":"explicit-task-title"}).json()["task_id"]
        rows={row["task_id"]:row for row in client.get("/api/tasks").json()["items"]}
        assert rows[fallback_id]["title"]=="长"*72+"…"
        assert rows[explicit_id]["title"]=="对外任务标题"
        invalid=client.post("/api/tasks",json={"message":"Invalid title",
            "title":"x"*81,"idempotency_key":"invalid-task-title"})
        assert invalid.status_code==422


def test_b_side_priority_is_a_per_task_override_with_app_limit(tmp_path):
    app=make_app(tmp_path);store=app.state.store
    async def saved_priority(task_id):
        async with store.core.connections() as db:return (await db.get(ThreadRow,task_id)).priority
    with TestClient(app) as client:
        body=json.dumps({"message":"Premium task","priority":3,
            "extern_user_id":"premium-user","idempotency_key":"premium-priority-task"}).encode()
        created=client.post(ROOT,content=body,headers=headers(ROOT,method="POST",body=body))
        assert created.status_code==202
        task_id=created.json()["task_id"]
        path=f"{ROOT}/{task_id}?extern_user_id=premium-user"
        projected=client.get(path,headers=headers(path)).json()
        assert projected["queue"]=={"position":1,"priority":3,"scope":"priority_tier"}
        thread=client.portal.call(store.core.get_thread,task_id)
        assert client.portal.call(saved_priority,task_id)==3
        assert client.portal.call(store.core.get_owner_turn_priority,thread.owner_id)==1
        invalid=json.dumps({"message":"Too high","priority":4,
            "extern_user_id":"premium-user","idempotency_key":"invalid-priority-task"}).encode()
        response=client.post(ROOT,content=invalid,headers=headers(ROOT,method="POST",body=invalid))
        assert response.status_code==422


def test_b_side_owner_queue_cap_is_authoritative_and_idempotent(tmp_path):
    app=make_app(tmp_path,settings_update={"internal_task_queue_owner_limit":1})
    with TestClient(app) as client:
        first=json.dumps({"message":"First","extern_user_id":"bounded-user",
            "idempotency_key":"bounded-first"}).encode()
        created=client.post(ROOT,content=first,headers=headers(ROOT,method="POST",body=first))
        assert created.status_code==202
        replay=client.post(ROOT,content=first,headers=headers(ROOT,method="POST",body=first))
        assert replay.status_code==202 and replay.json()==created.json()
        second=json.dumps({"message":"Second","extern_user_id":"bounded-user",
            "idempotency_key":"bounded-second"}).encode()
        rejected=client.post(ROOT,content=second,headers=headers(ROOT,method="POST",body=second))
        assert rejected.status_code==409


def test_task_presentation_preview_is_owner_checked_and_converted(tmp_path,monkeypatch):
    app=make_app(tmp_path);store=app.state.store
    monkeypatch.setattr("sandbox_harness.services.api.app.presentation_pdf",
        lambda data,**kwargs:b"%PDF-task-preview")

    async def attach(task_id,turn_id):
        data=b"pptx-fixture";reference,digest=app.state.objects.put(data)
        async with store.core.transaction() as db:
            db.add(ArtifactRow(id="f"*32,turn_id=turn_id,path="deck.pptx",sha256=digest,
                size=len(data),mime="application/vnd.openxmlformats-officedocument.presentationml.presentation",
                object_ref=reference,partial=False,created_at=now()))

    with TestClient(app) as client:
        task_id=client.post("/api/tasks",json={"message":"Preview deck",
            "idempotency_key":"task-presentation-preview"}).json()["task_id"]
        turn=client.portal.call(store.core.list_turns,task_id)[0]
        client.portal.call(attach,task_id,turn.id)
        response=client.get(f"/api/tasks/{task_id}/artifacts/{'f'*32}/preview")
        assert response.status_code==200 and response.content==b"%PDF-task-preview"
        assert response.headers["content-type"].startswith("application/pdf")


def test_task_list_uses_keyset_pagination_and_bounded_status_batches(tmp_path):
    settings_update={"task_projection_enabled":True,"task_projection_processes":1,
        "task_projection_global_concurrency":1}
    settings=Settings(_env_file=None,backend="fake",**settings_update)
    cache=FakeProjectionCache(projection_policy_digest(settings))
    app=make_app(tmp_path,settings_update=settings_update,cache=cache);store=app.state.store
    with TestClient(app) as client:
        ids=[]
        for index in range(3):
            ids.append(client.post("/api/tasks",json={"message":f"Task {index}",
                "idempotency_key":f"paginated-task-{index}"}).json()["task_id"])
        first=client.get("/api/tasks?limit=2").json()
        assert len(first["items"])==2 and first["has_more"] and first["next_cursor"]
        second=client.get("/api/tasks?limit=2&cursor="+first["next_cursor"]).json()
        assert len(second["items"])==1 and not second["has_more"]
        assert {row["task_id"] for row in first["items"]+second["items"]}==set(ids)
        assert client.get("/api/tasks?cursor=invalid").status_code==422
        invalid=client.get("/api/tasks?limit=private-marker")
        assert invalid.status_code==422 and invalid.json()["detail"]=="task_list_limit_invalid"
        claim=client.portal.call(lambda:store.core.claim_internal_task_projections(
            "projector",limit=3,lease_seconds=30))[0]
        projector=TaskProjector(store,cache,app.state.settings,process_index=0,owner="projector")
        client.portal.call(projector._project,claim)
        statuses=client.get("/api/tasks/statuses?ids="+claim["task_id"]).json()["statuses"]
        assert statuses[claim["task_id"]]["status"]=="QUEUED"
        assert client.get("/api/tasks/statuses?ids=bad").status_code==422


def test_queued_task_can_pause_and_resume_once_under_the_same_id(tmp_path,monkeypatch):
    app = make_app(tmp_path)
    with TestClient(app) as client:
        response = client.post("/api/tasks", json={"message": "Pause test", "idempotency_key": "browser-pause"})
        assert response.status_code == 202
        task_id = response.json()["task_id"]
        path = f"/api/tasks/{task_id}"
        assert client.post(path + "/pause").status_code == 202
        paused = client.get(path).json()
        assert paused["status"] == "PAUSED"
        action = {"pause_generation": paused["pause_generation"]}
        with monkeypatch.context() as patch:
            from unittest.mock import AsyncMock
            patch.setattr(app.state.store,"list_pause_participants",AsyncMock(return_value=[]))
            refused=client.post(path+"/resume",json=action)
            assert refused.status_code==409 and refused.json()["detail"]=="task_resume_checkpoint_unavailable"
        assert client.get(path).json()["status"]=="PAUSED"
        resumed = client.post(path + "/resume", json=action)
        assert resumed.status_code == 202, resumed.text
        assert client.post(path + "/resume", json=action).status_code == 202
        assert client.get(path).json()["status"] == "QUEUED"


def test_task_does_not_report_paused_before_turn_checkpoint_commit(tmp_path):
    app=make_app(tmp_path);store=app.state.store
    with TestClient(app) as client:
        task_id=client.post("/api/tasks",json={
            "message":"Pause race","idempotency_key":"pause-race"}).json()["task_id"]
        assert client.post(f"/api/tasks/{task_id}/pause").status_code==202
        turn=client.portal.call(store.core.list_turns,task_id)[0]
        async def regress():
            async with store.core.transaction() as db:
                row=await db.get(TurnRow,turn.id,with_for_update=True)
                row.state=TurnState.RUNNING.value;row.runtime_execution_id="execution"
        client.portal.call(regress)
        value=client.get(f"/api/tasks/{task_id}").json()
        assert value["status"]=="PAUSING" and not value["controls"]["can_resume"]


def test_direct_audio_case_creates_worker_job_without_primary_execution(tmp_path):
    app = make_app(tmp_path)
    with TestClient(app) as client:
        client.get("/api/session")
        attachment = client.post("/api/uploads?name=tone.wav&mime=audio/wav", content=b"wav fixture").json()
        value = {"message": "Normalize tone.wav", "idempotency_key": "direct-audio-1",
            "attachments": [attachment], "input_roles": {"tone.wav": "source"},
            "operation": {"local_job_id": "audio", "kind": "operation", "descriptor_id": "audio.process",
                "descriptor_version": "1", "descriptor_digest": "d" * 64, "idempotency_key": "direct-audio-1",
                "parameters": {"recipe": {"operation": "audio.process", "input_role": "source",
                    "format": "mp3", "gain_db": 3, "output_filename": "processed-tone.mp3"}},
                "expected_outputs": [
                    {"artifact_role": "processed_audio", "output_disposition": "delivery", "min_items": 1},
                    {"artifact_role": "measurement_report", "output_disposition": "delivery", "min_items": 1},
                ]}}
        response = client.post("/api/tasks", json=value)
        assert response.status_code == 202, response.text
        task_id = response.json()["task_id"]
        assert client.post("/api/tasks", json=value).json() == response.json()
        assert client.portal.call(app.state.store.core.recoverable_turns) == []
        jobs = client.portal.call(app.state.store.core.list_jobs_for_thread, task_id)
        assert len(jobs) == 1 and jobs[0].kind.value == "operation"
        projected=client.get(f"/api/tasks/{task_id}").json()
        assert projected["status"] == "QUEUED" and not projected["controls"]["can_pause"]
        assert projected["progress"]["recent_steps"][0]["kind"] == "job"
        assert projected["work_summary"]["total"]==1
        assert projected["work_summary"]["groups"][0] | {"id":"ignored"} == {
            "id":"ignored","type":"operation","label":"固定任务","state":"queued",
            "total":1,"completed":0,"failed":0,"cancelled":0,
            "waiting_confirmation":0,"active":1,"items":{"operation":1}}


def test_task_question_is_versioned_and_response_is_idempotent(tmp_path):
    app=make_app(tmp_path);store=app.state.store

    async def ask(task_id,turn_id):
        async with store.core.transaction() as db:
            turn=await db.get(TurnRow,turn_id,with_for_update=True)
            turn.runtime_execution_id="execution";turn.state=TurnState.AWAITING_USER.value
        await store.persist_runtime_event(task_id,turn_id,RuntimeEvent(kind=EventKind.WAITING_USER,
            payload={"interaction_id":"native-question","interaction_kind":"question",
                "prompt":"选择处理方式","questions":[{"id":"mode","question":"处理方式",
                    "options":["快速","精细"]}]}),"execution")

    with TestClient(app) as client:
        task_id=client.post("/api/tasks",json={"message":"Ask me", "idempotency_key":"question-task"}).json()["task_id"]
        turn=client.portal.call(store.core.list_turns,task_id)[0]
        client.portal.call(ask,task_id,turn.id)
        value=client.get(f"/api/tasks/{task_id}").json();action=value["pending_actions"][0]
        assert value["status"]=="ACTION_REQUIRED" and action["questions"][0]["options"]==["快速","精细"]
        payload={"version":action["version"],"action":"answer","answers":{"mode":"精细"},
            "idempotency_key":"question-answer-key"}
        path=f"/api/tasks/{task_id}/actions/{action['action_id']}/respond"
        assert client.post(path,json=payload).status_code==202
        assert client.post(path,json=payload).status_code==202
        pending=client.get(f"/api/tasks/{task_id}").json()
        assert pending["status"]=="ACTION_REQUIRED" and pending["pending_actions"][0]["status"]=="responding"
        assert client.post(path,json={**payload,"version":"0"*64}).status_code==409


def test_task_public_activity_is_structured_and_does_not_become_transcript(tmp_path):
    app=make_app(tmp_path);store=app.state.store

    async def publish(task_id,turn_id):
        async with store.core.transaction() as db:
            turn=await db.get(TurnRow,turn_id,with_for_update=True)
            turn.runtime_execution_id="execution";turn.state=TurnState.RUNNING.value
        await store.persist_runtime_event(task_id,turn_id,RuntimeEvent(
            kind=EventKind.PUBLIC_ACTIVITY,payload={"code":"coordinating_subtasks",
                "title":"正在协调并行任务","detail":"脚本核验和视觉分镜正在并行处理"}),"execution")

    with TestClient(app) as client:
        task_id=client.post("/api/tasks",json={"message":"Coordinate work",
            "idempotency_key":"public-activity-task"}).json()["task_id"]
        turn=client.portal.call(store.core.list_turns,task_id)[0]
        client.portal.call(publish,task_id,turn.id)
        value=client.get(f"/api/tasks/{task_id}").json()
        assert value["public_activity"] | {"updated_at":"ignored"} == {
            "code":"coordinating_subtasks","title":"正在协调并行任务",
            "detail":"脚本核验和视觉分镜正在并行处理","updated_at":"ignored"}
        assert client.portal.call(store.internal_task_items,task_id,["agent_message"],10)==[]


def test_active_continuation_overrides_stale_action_required_completion(tmp_path):
    app=make_app(tmp_path);store=app.state.store
    with TestClient(app) as client:
        task_id=client.post("/api/tasks",json={"message":"Continue after confirmation",
            "idempotency_key":"stale-action-required"}).json()["task_id"]
        turn=client.portal.call(store.core.list_turns,task_id)[0]
        async def activate():
            async with store.core.transaction() as db:
                task=await db.get(InternalTaskRow,task_id,with_for_update=True)
                current=await db.get(TurnRow,turn.id,with_for_update=True)
                task.completion_state="ACTION_REQUIRED"
                current.state=TurnState.RUNNING.value
        client.portal.call(activate)
        value=client.get(f"/api/tasks/{task_id}").json()
        assert value["pending_actions"]==[] and value["status"]=="RUNNING"


def test_task_projection_never_exposes_an_in_progress_agent_sentence(tmp_path):
    app=make_app(tmp_path);store=app.state.store

    async def publish(task_id,turn_id):
        async with store.core.transaction() as db:
            turn=await db.get(TurnRow,turn_id,with_for_update=True)
            turn.runtime_execution_id="execution";turn.state=TurnState.RUNNING.value
        await store.persist_runtime_event(task_id,turn_id,RuntimeEvent(
            kind=EventKind.TEXT_DELTA,payload={"text":"第一句完整说明。"}),"execution")
        await store.persist_runtime_event(task_id,turn_id,RuntimeEvent(
            kind=EventKind.TOOL_STARTED,payload={"name":"commandExecution",
                "tool_use_id":"tool-one"}),"execution")
        await store.persist_runtime_event(task_id,turn_id,RuntimeEvent(
            kind=EventKind.TEXT_DELTA,payload={"text":"这只是半"}),"execution")

    with TestClient(app) as client:
        task_id=client.post("/api/tasks",json={"message":"Project complete messages only",
            "idempotency_key":"completed-message-task"}).json()["task_id"]
        turn=client.portal.call(store.core.list_turns,task_id)[0]
        client.portal.call(publish,task_id,turn.id)
        progress=client.get(f"/api/tasks/{task_id}").json()["progress"]
        assert progress["latest_message"]["text"]=="第一句完整说明。"
        assert "这只是半" not in json.dumps(progress,ensure_ascii=False)


def test_task_media_confirmation_is_hidden_until_commit_and_confirmed_as_one_batch(tmp_path):
    app=make_app(tmp_path);store=app.state.store

    async def prepare(task_id):
        turn=(await store.core.list_turns(task_id))[0]
        owner=(await store.core.get_thread(task_id)).owner_id
        spec=SimpleNamespace(provider="test",adapter="test",execution="async",
            cancellation="unsupported")
        values=[
            MediaDraftCreate(kind="video",model="sed2",turn_id=turn.id,
                generation_mode="text_to_video",parameters={"prompt":"product film","duration":12,
                    "resolution":"1080p","aspect_ratio":"16:9","generate_audio":False},
                idempotency_key="task-batch-video"),
            MediaDraftCreate(kind="audio",model="speech-2.8-turbo",turn_id=turn.id,
                generation_mode="text_to_audio",parameters={"text":"hello","audio_format":"mp3"},
                idempotency_key="task-batch-audio"),
        ]
        for value in values:
            await store.create_media_draft(owner,task_id,value,
                expires_at=now()+timedelta(minutes=10),provider_spec=spec)
        return turn,owner

    with TestClient(app) as client:
        task_id=client.post("/api/tasks",json={"message":"Prepare one media batch",
            "idempotency_key":"task-media-batch"}).json()["task_id"]
        turn,owner=client.portal.call(prepare,task_id)
        unsealed=client.get(f"/api/tasks/{task_id}").json()
        assert unsealed["pending_actions"]==[]
        assert unsealed["work_summary"]=={
            "total":2,"completed":0,"active":2,"waiting_confirmation":0,
            "failed":0,"cancelled":0,"groups":[{
                "id":"media:"+turn.id,"type":"media","label":"内容生成",
                "state":"preparing","total":2,"completed":0,"failed":0,
                "cancelled":0,"waiting_confirmation":0,"active":2,
                "items":{"video":1,"audio":1}}]}
        client.portal.call(store.seal_media_batch,turn.id,task_id,owner)
        async def finish_primary_at_confirmation_boundary():
            async with store.core.transaction() as db:
                task=await db.get(InternalTaskRow,task_id,with_for_update=True)
                current=await db.get(TurnRow,turn.id,with_for_update=True)
                task.completion_state="ACTION_REQUIRED"
                current.state=TurnState.AWAITING_USER.value
        client.portal.call(finish_primary_at_confirmation_boundary)
        sealed=client.get(f"/api/tasks/{task_id}").json()
        assert sealed["status"]=="ACTION_REQUIRED"
        assert sealed["work_summary"]["waiting_confirmation"]==2
        assert sealed["work_summary"]["groups"][0]["state"]=="waiting_confirmation"
        assert len(sealed["pending_actions"])==1
        action=sealed["pending_actions"][0]
        assert action["kind"]=="media_batch"
        assert action["details"]=={"item_count":2,"video_count":1,"audio_count":1}
        detail=client.get(f"/api/tasks/{task_id}/actions/{action['action_id']}",params={
            "version":action["version"]})
        assert detail.status_code==200
        body=detail.json();assert body["version"]==action["version"] and len(body["items"])==2
        items={value["kind"]:value for value in body["items"]}
        assert items["video"]["parameters"]["prompt"]=="product film"
        assert items["audio"]["parameters"]["text"]=="hello"
        assert client.get(f"/api/tasks/{task_id}/actions/{action['action_id']}",params={
            "version":"0"*64}).status_code==409
        response=client.post(f"/api/tasks/{task_id}/actions/{action['action_id']}/respond",json={
            "version":action["version"],"action":"approve","answers":{},
            "idempotency_key":"task-media-batch-confirm"})
        assert response.status_code==202,response.text
        drafts=client.portal.call(store.list_media_drafts_for_turn,turn.id,owner)
        assert {draft.status for draft in drafts}=={"confirmed"}
        assert len(client.portal.call(store.list_media_jobs,task_id,owner))==2
        confirmed_task=client.get(f"/api/tasks/{task_id}").json()
        assert confirmed_task["status"]=="RUNNING"
        confirmed=confirmed_task["work_summary"]
        assert confirmed["active"]==2 and confirmed["groups"][0]["state"]=="queued"


def test_task_runtime_events_commit_without_redis_publication(tmp_path):
    app = make_app(tmp_path)
    store = app.state.store

    class EventBus:
        def __init__(self):
            self.events = []

        async def publish(self, event):
            self.events.append(event)

        async def publish_live(self, *args):
            self.events.append(args)

    async def receive(task_id, turn_id):
        bus = EventBus()
        store.core.events = bus
        try:
            await store.persist_runtime_event(task_id, turn_id,
                RuntimeEvent(kind=EventKind.TEXT_DELTA, payload={"text": "durable answer"}), "execution")
            await store.persist_runtime_event(task_id, turn_id,
                RuntimeEvent(kind=EventKind.STEP_FINISHED, payload={
                    "name": "Input completed", "input_completed": True}), "execution")
            await store.persist_runtime_event(task_id, turn_id,
                RuntimeEvent(kind=EventKind.TEXT_DELTA, payload={"text": ""}), "execution")
            activity = ModelActivity(store, SimpleNamespace(thread_id=task_id, turn_id=turn_id,
                model="test-model", job_id="", harness="codex"))
            await activity.start()
            await store.persist_runtime_event(task_id, turn_id,
                RuntimeEvent(kind=EventKind.TOOL_STARTED, payload={
                    "name": "commandExecution", "detail": "PRIVATE_TOOL_ARGUMENT"}), "execution")
            assert not activity.publish_live_progress
            activity._queue_live_character_progress()
            assert activity.live_character_task is None
            assert bus.events == []
            assert any(event.payload.get("text") == "durable answer"
                       for event in await store.events_after(turn_id, 0))
        finally:
            store.core.events = None

    with TestClient(app) as client:
        task_id = client.post("/api/tasks", json={
            "message": "Persist progress", "idempotency_key": "durability-1"}).json()["task_id"]
        turn = client.portal.call(store.core.list_turns, task_id)[0]
        client.portal.call(receive, task_id, turn.id)
        progress = client.get(f"/api/tasks/{task_id}").json()["progress"]
        assert progress["latest_message"]["text"] == "durable answer"
        assert {step["kind"] for step in progress["recent_steps"]} == {"model", "tool"}
        assert progress["last_activity_at"]
        assert "PRIVATE_TOOL_ARGUMENT" not in json.dumps(progress)


def test_task_completion_requires_all_declared_durable_deliverables(tmp_path):
    app=make_app(tmp_path);store=app.state.store
    with TestClient(app) as client:
        task_id=client.post("/api/tasks",json={"message":"render film",
            "idempotency_key":"completion-contract-1","deliverables":["film.mp4"]}).json()["task_id"]
        turn=client.portal.call(store.core.list_turns,task_id)[0]
        async def settle(payload):return await store.core.settle_internal_task_turn(
            turn.id,"complete",payload,continuation_limit=8)
        first=client.portal.call(settle,{"summary":"done","deliverable":["film.mp4"]})
        assert first["outcome"]=="continue" and first["receipt"]["missing"]==["film.mp4"]
        follower_id=first["continuation_turn_id"]
        async def add_artifact():
            timestamp=now()
            async with store.core.transaction() as db:
                db.add(ArtifactRow(id=uuid.uuid4().hex,turn_id=follower_id,path="film.mp4",
                    sha256="a"*64,size=1,mime="video/mp4",object_ref="sha256:"+"a"*64,
                    partial=False,created_at=timestamp,updated_at=timestamp))
        client.portal.call(add_artifact)
        async def settle_follower():return await store.core.settle_internal_task_turn(
            follower_id,"complete",{"summary":"done","deliverable":["film.mp4"],
                "validation":["decodable"]},continuation_limit=8)
        second=client.portal.call(settle_follower)
        assert second["outcome"]=="complete"
        async def completion_state():
            async with store.core.connections() as db:return await db.get(InternalTaskRow,task_id)
        assert client.portal.call(completion_state).completion_state=="SUCCEEDED"


async def test_internal_task_migration_preserves_prior_core_schema(tmp_path):
    database_url = "sqlite+aiosqlite:///" + str(tmp_path / "migration.db")
    database = DomainDatabase("core", database_url)
    await database.initialize()
    previous = {name: value for name, value in database.shape.items() if name not in TASK_TABLES}
    previous["turns"] = {**previous["turns"], "columns": {
        name: value for name, value in previous["turns"]["columns"].items() if name != "task_mode"}}
    try:
        async with database.engine.begin() as db:
            for name in TASK_TABLES:
                await db.run_sync(database.tables[name].drop)
            await db.exec_driver_sql("ALTER TABLE turns DROP COLUMN task_mode")
            await db.execute(update(DomainIdentity.__table__).values(schema_digest=canonical_digest(previous)))
        assert await migrate_internal_tasks(database_url)
        assert not await migrate_internal_tasks(database_url)
        await database.initialize()
    finally:
        await database.close()


async def test_task_projection_migration_upgrades_existing_task_schema(tmp_path):
    database_url = "sqlite+aiosqlite:///" + str(tmp_path / "projection-migration.db")
    database = DomainDatabase("core", database_url)
    await database.initialize()
    previous = {name:value for name,value in database.shape.items()
                if name != "task_projection_dirty"}
    previous["internal_tasks"] = {**previous["internal_tasks"], "columns": {
        name:value for name,value in previous["internal_tasks"]["columns"].items()
        if name != "projection_generation"}}
    try:
        async with database.engine.begin() as db:
            await db.run_sync(database.tables["task_projection_dirty"].drop)
            await db.exec_driver_sql("ALTER TABLE internal_tasks DROP COLUMN projection_generation")
            await db.execute(update(DomainIdentity.__table__).values(
                schema_digest=canonical_digest(previous)))
        assert await migrate_task_projections(database_url)
        assert not await migrate_task_projections(database_url)
        await database.initialize()
    finally:
        await database.close()


def test_task_projection_dirty_generation_fences_stale_completion(tmp_path):
    app=make_app(tmp_path);store=app.state.store
    with TestClient(app) as client:
        task_id=client.post("/api/tasks",json={
            "message":"Projection race","idempotency_key":"projection-race"}).json()["task_id"]
        first=client.portal.call(lambda:store.core.claim_internal_task_projections(
            "worker-a",limit=1,lease_seconds=30))[0]
        assert first["generation"]==2 and first["urgency"]==0
        generation=client.portal.call(lambda:store.core.mark_internal_task_projection(
            task_id,urgency=1,delay_milliseconds=800))
        assert generation==3
        assert client.portal.call(lambda:store.core.finish_internal_task_projection(
            task_id,first["claim_id"],2,completed=True))=="updated"
        second=client.portal.call(lambda:store.core.claim_internal_task_projections(
            "worker-b",limit=1,lease_seconds=30))[0]
        assert second["generation"]==3
        assert client.portal.call(lambda:store.core.finish_internal_task_projection(
            task_id,second["claim_id"],3,completed=True))=="completed"
        assert client.portal.call(lambda:store.core.claim_internal_task_projections(
            "worker-c",limit=1,lease_seconds=30))==[]


def test_task_retention_selects_only_terminal_rows_past_status_cutoff(tmp_path):
    app=make_app(tmp_path);store=app.state.store
    with TestClient(app) as client:
        old=client.post("/api/tasks",json={"message":"old","idempotency_key":"retention-old"}).json()["task_id"]
        fresh=client.post("/api/tasks",json={"message":"fresh","idempotency_key":"retention-fresh"}).json()["task_id"]
        async def age():
            async with store.core.transaction() as db:
                first=await db.get(InternalTaskRow,old)
                first.projected_status="SUCCEEDED";first.finished_at=now()-timedelta(days=31)
                second=await db.get(InternalTaskRow,fresh)
                second.projected_status="SUCCEEDED";second.finished_at=now()-timedelta(days=1)
        client.portal.call(age)
        rows=client.portal.call(store.core.internal_task_retention_candidates,
            {"SUCCEEDED":now()-timedelta(days=30)},100)
        assert {row["task_id"] for row in rows}=={old}


def test_task_projection_process_concurrency_is_exactly_distributed():
    assert [process_concurrency(4,32,index) for index in range(4)]==[8,8,8,8]
    assert [process_concurrency(4,34,index) for index in range(4)]==[9,9,8,8]


def test_signed_task_projection_is_pending_cached_and_conditional(tmp_path):
    settings_update={"task_projection_enabled":True,"task_projection_processes":1,
        "task_projection_global_concurrency":1}
    settings=Settings(_env_file=None,backend="fake",**settings_update)
    cache=FakeProjectionCache(projection_policy_digest(settings))
    app=make_app(tmp_path,settings_update=settings_update,cache=cache);store=app.state.store
    with TestClient(app) as client:
        body=json.dumps({"message":"Cached task","idempotency_key":"cache-idem-1",
            "extern_user_id":"customer"}).encode()
        created=client.post(ROOT,content=body,headers=headers(ROOT,method="POST",body=body))
        task_id=created.json()["task_id"]
        path=f"{ROOT}/{task_id}?extern_user_id=customer"
        pending=client.get(path,headers=headers(path))
        assert pending.status_code==202 and pending.json()["status"]=="PROJECTION_PENDING"
        claim=client.portal.call(lambda:store.core.claim_internal_task_projections(
            "projector",limit=1,lease_seconds=30))[0]
        projector=TaskProjector(store,cache,app.state.settings,process_index=0,owner="projector")
        client.portal.call(projector._project,claim)
        current=client.get(path,headers=headers(path))
        assert current.status_code==200 and current.json()["status"]=="QUEUED"
        etag=current.headers["etag"]
        unchanged=client.get(path,headers={**headers(path),"if-none-match":etag})
        assert unchanged.status_code==304


def test_task_list_status_survives_full_terminal_projection_expiry(tmp_path):
    settings_update={"task_projection_enabled":True,"task_projection_processes":1,
        "task_projection_global_concurrency":1}
    settings=Settings(_env_file=None,backend="fake",**settings_update)
    cache=FakeProjectionCache(projection_policy_digest(settings))
    app=make_app(tmp_path,settings_update=settings_update,cache=cache);store=app.state.store
    with TestClient(app) as client:
        task_id=client.post("/api/tasks",json={"message":"Terminal summary",
            "idempotency_key":"terminal-summary"}).json()["task_id"]
        owner=client.portal.call(store.core.get_thread,task_id).owner_id
        cache.statuses[(owner,task_id)]={"status":"SUCCEEDED","generation":9,
            "updated_at":"2026-12-07T10:00:00Z"}
        cache.values.pop((owner,task_id),None)
        value=client.get(f"/api/tasks/statuses?ids={task_id}").json()
        assert value["statuses"][task_id]==cache.statuses[(owner,task_id)]


def test_projection_redis_outage_returns_503_without_pg_dirty_write(tmp_path):
    settings=Settings(_env_file=None,backend="fake",task_projection_enabled=True,
        task_projection_processes=1,task_projection_global_concurrency=1)
    cache=UnavailableProjectionCache(projection_policy_digest(settings))
    app=make_app(tmp_path,settings_update={"task_projection_enabled":True,
        "task_projection_processes":1,"task_projection_global_concurrency":1},cache=cache)
    store=app.state.store
    with TestClient(app) as client:
        task_id=client.post("/api/tasks",json={"message":"Redis outage",
            "idempotency_key":"projection-outage"}).json()["task_id"]
        before=client.portal.call(store.core.task_projection_source,task_id)["generation"]
        for _ in range(3):
            response=client.get(f"/api/tasks/{task_id}")
            assert response.status_code==503 and response.headers["retry-after"]=="2"
        after=client.portal.call(store.core.task_projection_source,task_id)["generation"]
        assert after==before


def test_projection_updates_waiting_confirmation_and_cancel_states(tmp_path):
    settings_update={"task_projection_enabled":True,"task_projection_processes":1,
        "task_projection_global_concurrency":1}
    settings=Settings(_env_file=None,backend="fake",**settings_update)
    cache=FakeProjectionCache(projection_policy_digest(settings))
    app=make_app(tmp_path,settings_update=settings_update,cache=cache);store=app.state.store
    async def project_next():
        claim=(await store.core.claim_internal_task_projections(
            "projector",limit=1,lease_seconds=30))[0]
        await TaskProjector(store,cache,app.state.settings,
            process_index=0,owner="projector")._project(claim)
    async def ask(task_id,turn_id):
        async with store.core.transaction() as db:
            turn=await db.get(TurnRow,turn_id,with_for_update=True)
            turn.runtime_execution_id="execution";turn.state=TurnState.AWAITING_USER.value
        await store.persist_runtime_event(task_id,turn_id,RuntimeEvent(kind=EventKind.WAITING_USER,
            payload={"interaction_id":"projection-question","interaction_kind":"approval",
                "prompt":"确认继续"}),"execution")
    with TestClient(app) as client:
        task_id=client.post("/api/tasks",json={"message":"Confirm projection",
            "idempotency_key":"confirm-projection"}).json()["task_id"]
        client.portal.call(project_next)
        turn=client.portal.call(store.core.list_turns,task_id)[0]
        client.portal.call(ask,task_id,turn.id)
        client.portal.call(project_next)
        value=client.get(f"/api/tasks/{task_id}").json()
        assert value["status"]=="ACTION_REQUIRED"
        assert value["pending_actions"][0]["summary"]=="确认继续"
        assert client.post(f"/api/tasks/{task_id}/cancel").status_code==202
        client.portal.call(project_next)
        cancelled=client.get(f"/api/tasks/{task_id}").json()
        assert cancelled["status"] in {"CANCELLING","CANCELLED"}
        assert cancelled["pending_actions"]==[]


def test_cancel_task_with_uncancellable_media_still_stops_primary(tmp_path,monkeypatch):
    from unittest.mock import AsyncMock
    import importlib
    api_module=importlib.import_module("sandbox_harness.services.api.app")
    app=make_app(tmp_path)
    with TestClient(app,raise_server_exceptions=False) as client:
        client.get("/api/session")
        response=client.post("/api/tasks",json={"message":"fixture","idempotency_key":"cancel-media-fixture"})
        task_id=response.json()["task_id"]
        monkeypatch.setattr(api_module,"internal_task_view",AsyncMock(return_value={"status":"RUNNING"}))
        media=[SimpleNamespace(id="external",status="running",execution_mode="async",cancellation_mode="unsupported")]
        monkeypatch.setattr(app.state.store,"list_media_jobs",AsyncMock(return_value=media))
        cancel_media=AsyncMock(side_effect=RuntimeError("media_cancel_not_supported"))
        monkeypatch.setattr(app.state.store,"request_media_cancel",cancel_media)
        cancel_primary=AsyncMock()
        monkeypatch.setattr(app.state.broker,"cancel",cancel_primary)
        result=client.post(f"/api/tasks/{task_id}/cancel")
        assert result.status_code==202 and result.json()["accepted"]
        cancel_media.assert_not_awaited()
        cancel_primary.assert_awaited_once()


def test_task_guide_python_example(tmp_path, monkeypatch):
    import io
    import runpy
    from pathlib import Path
    from urllib.parse import urlsplit

    example = runpy.run_path(str(Path(__file__).parents[1] / "web/src/vela_tasks.py"))
    monkeypatch.setenv("VELA_BASE_URL", "https://example.com/vela")
    monkeypatch.setenv("VELA_APPID", "test-app")
    monkeypatch.setenv("VELA_APPKEY", SECRET)
    user = {"extern_user_id": "用户 + 42"}
    with TestClient(make_app(tmp_path)) as client:
        def send(req, timeout):
            url = urlsplit(req.full_url)
            assert url.path.startswith("/vela/internal/v1/tasks")
            assert not req.has_header("Appkey")
            response = client.request(req.get_method(), url.path.removeprefix("/vela") + "?" + url.query,
                                      headers=dict(req.header_items()), content=req.data)
            response.raise_for_status()
            stream = io.BytesIO(response.content)
            stream.status, stream.headers = response.status_code, response.headers
            return stream

        call = example["request"]
        monkeypatch.setitem(call.__globals__, "build_opener", lambda handler: SimpleNamespace(open=send))
        assert call("GET", "/catalog", params=user)[2]["max_priority"] >= 1
        payload = {**user, "idempotency_key": "demo-order-0001", "message": "用一句话说明什么是幂等性。"}
        code, _, task = call("POST", payload=payload)
        assert code == 202 and call("POST", payload=payload)[2] == task
        assert call("GET", "/" + task["task_id"], params=user)[2]["status"] == "QUEUED"


def test_signed_repeat_upload_is_bound_to_external_owner(tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        data = b"repeat fixture"
        path = ROOT+"/uploads?extern_user_id=first&name=demo.txt"
        receipt = client.post(path,content=data,headers=headers(path,method="POST",body=data)).json()
        def check(action,owner):
            target = (ROOT+"/uploads/"+action+"?extern_user_id="+owner+"&name=other.txt&reuse=1"
                      +"&size="+str(len(data))+"&digest="+hashlib.sha256(data).hexdigest())
            return client.post(target,headers=headers(target,method="POST")).json()
        assert check("prepare","first") == {"reusable":True}
        assert check("complete","second") == {"reusable":False}
        assert check("complete","first") == {**receipt,"name":"other.txt"}


def test_everyone_distinguishes_browser_tasks_from_signed_principals(tmp_path, monkeypatch):
    from sandbox_harness.common.configuration.reference_switch import ReferenceSwitch

    app = make_app(tmp_path)
    flag = tmp_path / "audience"
    flag.write_text("everyone")
    gate = ReferenceSwitch(reference_enabled=True, reference_switch_file=flag,
        reference_code_digest="c"*64, reference_content_digest="d"*64,
        reference_skill_digests={"vela-"+name: "e"*64 for name in (
            "cast", "reference", "research", "shot-plan", "template", "cut-review", "screenwriting")})
    out = []
    with TestClient(app) as client:
        broker = app.state.broker
        monkeypatch.setattr(broker, "reference_switch", gate)
        submit = broker.submit

        async def observed(*args, **kwargs):
            turn = await submit(*args, **kwargs)
            out.append(turn.runtime_bundle_digest)
            return turn

        monkeypatch.setattr(broker, "submit", observed)
        client.get("/api/session")
        created = client.post("/api/tasks", json={"message": "Guest", "idempotency_key": "guest-reference"})
        assert created.status_code == 202 and out[-1] == gate.reference_content_digest
        body = json.dumps({"message": "Internal task", "extern_user_id": "external",
                           "idempotency_key": "signed-reference"}).encode()
        response = client.post(ROOT, content=body, headers=headers(ROOT, method="POST", body=body))
        assert response.status_code == 202 and len(out) == 2
        assert out[-1] == broker.settings.runtime_bundle_digest
        assert out[-1] != gate.reference_content_digest
