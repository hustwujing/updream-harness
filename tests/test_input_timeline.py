"""A live steer separates replies without losing already published, uncommitted text."""
import asyncio
import os
from types import SimpleNamespace

from sandbox_harness.common.configuration.config import Settings
from sandbox_harness.common.contracts.domain import EventKind, RuntimeEvent, TurnInputCreate, TurnState
from sandbox_harness.common.execution.turn_broker import Broker
from test_job_continuation import setup


async def test_live_steers_split_buffered_output_and_replay(tmp_path):
    store, _, thread, turn = await setup(tmp_path, active_origin=True,
                                         database_url=os.getenv('PARALLEL_TEST_POSTGRES_URL'))
    frames = asyncio.Queue()
    published = asyncio.Queue()
    delivered, acknowledgements = [], []

    class Bus:
        async def publish(self, event):
            pass

        async def publish_live(self, scope, identity, value):
            await published.put(value)

    class Runtime:
        async def append_input(self, sandbox, **kwargs):
            delivered.append(kwargs['input_id'])
            return 'native_stream'

        async def acknowledge_execution(self, sandbox, execution_id, sequence):
            acknowledgements.append(sequence)

    async def stream():
        while (frame := await frames.get()) is not None:
            yield frame

    def text(sequence, body, *, start=False):
        payload = {'text': body}
        if start:
            payload['message_start'] = True
        return RuntimeEvent(kind=EventKind.TEXT_DELTA, runtime_sequence=sequence, payload=payload)

    async def history():
        return await store.items_after(thread.id, owner_id='owner', latest=True, compact=True)

    broker = Broker(Settings(data_root=tmp_path, backend='fake', gateway_signing_key='k'*32,
                             stream_live_publish_seconds=.05, stream_persist_seconds=60),
                    store, None, None, Runtime(), None)
    sandbox = object()
    worker = broker.instance_id
    execution = 'execution'
    claim = await store.claim_turn(turn.id, worker, 60)
    gen = claim.recovery_generation
    broker.leases[turn.id] = gen
    broker.active_sandboxes[turn.id] = sandbox
    await store.set_turn_state(turn.id, TurnState.RUNNING)
    await store.start_runtime_execution(turn.id, execution, worker, gen, input_id=turn.id)
    store.events = Bus()
    reader = asyncio.create_task(broker._consume_runtime_stream(stream(), thread_id=thread.id,
        turn_id=turn.id, execution_id=execution, sandbox=sandbox))
    try:
        async with asyncio.timeout(10):
            async def see(sequence):
                while True:
                    live = await published.get()
                    if live['sequence_end'] >= sequence:
                        return live['item_id']

            await frames.put(text(1, 'Before ', start=True))
            await frames.put(text(2, 'the '))
            first = await see(2)
            assert (await history())[-1].summary == 'Before '
            for n in (1, 2):
                value = TurnInputCreate(message=f'correction {n}', idempotency_key=f'correction-key-{n}')
                pending, created = await store.create_turn_input(turn.id, value, 'owner')
                assert created and await broker.try_deliver_input(pending)
                assert not (await store.create_turn_input(turn.id, value, 'owner'))[1]
                assert (await history())[-1].payload['input_status'] == 'delivered'
            # The next chunk is still the same sentence, despite two live inputs.
            await frames.put(text(3, 'end.'))
            assert await see(3) == first
            await frames.put(text(4, 'New ', start=True))
            second = await see(4)
            assert second != first
            rows = await history()
            assert rows[1].summary == 'Before the end.' and rows[1].status == 'completed'
            assert rows[-1].summary == 'New ' and rows[-1].status == 'in_progress'
            await frames.put(text(5, 'answer'))
            assert await see(5) == second
            await frames.put(None)
            await reader
            assert acknowledgements[-1] == 5
            # Replaying a segment-start receipt cannot split or duplicate a reply.
            replay = await store.persist_runtime_event(thread.id, turn.id, text(4, 'New ', start=True),
                execution, lease_owner=worker, recovery_generation=gen)
            assert replay.item_id == second
            rows = await history()
            assert [item.summary for item in rows] == [
                'start', 'Before the end.', 'correction 1', 'correction 2', 'New answer']
            assert len({item.id for item in rows}) == 5
            assert {item.turn_id for item in rows} == {turn.id}
            assert delivered == [rows[2].payload['input_id'], rows[3].payload['input_id']]
    finally:
        reader.cancel()
        await asyncio.gather(reader, return_exceptions=True)
        store.events = None
        await store.close()
