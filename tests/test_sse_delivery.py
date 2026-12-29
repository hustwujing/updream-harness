from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient
from sandbox_harness.services.api.app import create_app
from sandbox_harness.common.configuration.config import Settings
from sandbox_harness.common.contracts.domain import EventKind,TurnState


def test_terminal_replay_drains_without_wait_and_binds_exact_item(tmp_path,monkeypatch):
    app=create_app(Settings(data_root=tmp_path,database_url='sqlite+aiosqlite:///'+str(tmp_path/'core.db'),
        redis_url='',backend='fake',object_backend='local',model_catalog_discovery=False))
    store=app.state.store
    turn=SimpleNamespace(state=TurnState.COMPLETED)
    delta=SimpleNamespace(sequence=6,kind=EventKind.TEXT_DELTA,item_id='exact',
        payload={'sequence_start':12,'sequence_end':15,'text':'fragment'})
    rows=AsyncMock(side_effect=[[delta],[]])
    wait=AsyncMock(side_effect=AssertionError('must not block after terminal event'))
    with TestClient(app) as client:
        with monkeypatch.context() as m:
            m.setattr(store,'get_turn_for_owner',AsyncMock(return_value=turn))
            m.setattr(store,'get_turn',AsyncMock(return_value=turn))
            m.setattr(store,'events_after',rows)
            m.setattr(store.core,'events',SimpleNamespace(wait_turn_activity=wait))
            response=client.get('/api/turns/turn/events?after=2',headers={'Last-Event-ID':'5'})
            assert response.status_code==200
            assert '"item_id": "exact"' in response.text
            assert 'item_id' not in delta.payload
            assert [call.args[1] for call in rows.await_args_list]==[5,6]
            wait.assert_not_awaited()
