import hashlib
import json
import time
import uuid
import hmac

from fastapi.testclient import TestClient
import httpx
from sqlalchemy import update
from types import SimpleNamespace

from sandbox_harness.common.configuration.config import Settings
from sandbox_harness.common.contracts.domain import EventKind, RuntimeEvent, TurnState
from sandbox_harness.common.db.domain_database import DomainDatabase, DomainIdentity
from sandbox_harness.common.db.internal_task_migration import TASK_TABLES, migrate_internal_tasks
from sandbox_harness.common.db.models import TurnRow, canonical_digest
from sandbox_harness.common.execution.internal_task_webhooks import deliver_internal_task_webhooks
from sandbox_harness.common.models.model_activity import ModelActivity
from sandbox_harness.common.security.internal_task_signing import canonical_query, sign_internal_task_request
from sandbox_harness.services.api.app import create_app


SECRET = "test-app-secret-with-at-least-32-bytes"
ROOT = "/internal/v1/tasks"


def test_task_signature_query_is_canonical():
    assert canonical_query(b"z=1&extern_user_id=user%20one&a=%2B") == (
        b"a=%2B&extern_user_id=user%20one&z=1")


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


def make_app(tmp_path):
    return create_app(Settings(data_root=tmp_path, database_url="sqlite+aiosqlite:///" + str(tmp_path / "core.db"),
        redis_url="", backend="fake", object_backend="local", model_catalog_discovery=False,
        internal_task_clients={"test-app": {"appkey": SECRET}}))


def test_signed_tasks_are_idempotent_isolated_and_polled(tmp_path):
    app = make_app(tmp_path)
    with TestClient(app) as client:
        assert client.get(ROOT, headers={"appid": "test-app", "appkey": SECRET}).status_code == 401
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
        assert client.get("/api/tasks").json()[0]["task_id"] == task_id
        projected=client.get(f"/api/tasks/{task_id}").json()
        assert projected["status"] == "QUEUED" and projected["controls"]["can_pause"]
        assert client.delete(f"/api/tasks/{task_id}").status_code == 409
        assert client.post(f"/api/tasks/{task_id}/cancel").status_code == 202
        deleted = client.delete(f"/api/tasks/{task_id}")
        assert deleted.status_code == 202, deleted.text
        assert client.get("/api/tasks").json() == []


def test_queued_task_can_pause_and_resume_once_under_the_same_id(tmp_path):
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


def test_webhook_is_signed_deduplicated_and_retried(tmp_path):
    settings = Settings(_env_file=None, data_root=tmp_path,
        database_url="sqlite+aiosqlite:///" + str(tmp_path / "webhook.db"), redis_url="",
        backend="fake", object_backend="local", model_catalog_discovery=False,
        internal_task_clients={"webhook-app": {"appkey": "a" * 32}},
        internal_task_webhooks={"webhook-app": {
            "webhook_url": "https://business.test/events", "webhook_secret": "w" * 32}})
    app = create_app(settings)
    store = app.state.store
    requests=[]

    def handler(request):
        requests.append(request)
        signature=hmac.new(("w"*32).encode(),request.headers["x-webhook-timestamp"].encode()+
            b"."+request.content,hashlib.sha256).hexdigest()
        assert hmac.compare_digest(signature,request.headers["x-webhook-signature"])
        return httpx.Response(503 if len(requests)==1 else 204)

    async def exercise():
        owner = await store.external_task_owner("webhook-app", "customer", create=True)
        profile = app.state.broker.catalog.resolve("codex", None, None)
        task_id = await store.reserve_internal_task(owner, "webhook-app", "webhook-idem",
            "d"*64, profile, "Webhook task")
        await store.record_internal_task_status(task_id, {"status":"ACTION_REQUIRED",
            "pending_actions":[{"version":"v1","action_id":"action-1"}]})
        transport=httpx.MockTransport(handler)
        await deliver_internal_task_webhooks(store, settings, transport=transport)
        assert len(requests)==1
        async with store.core.transaction() as db:
            from sandbox_harness.common.db.models import InternalTaskWebhookRow
            from sandbox_harness.common.contracts.domain import now
            await db.execute(update(InternalTaskWebhookRow).values(due_at=now()))
        await deliver_internal_task_webhooks(store, settings, transport=transport)
        await deliver_internal_task_webhooks(store, settings, transport=transport)
        assert len(requests)==2
        values=[json.loads(request.content) for request in requests]
        assert values[0]["event_id"]==values[1]["event_id"]
        assert values[1]["extern_user_id"]=="customer"

    with TestClient(app) as client:
        client.portal.call(exercise)
