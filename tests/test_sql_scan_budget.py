"""Opt-in, temporary PostgreSQL tables only. Use check_engineering_standards.py --postgres."""
import json
import os
from contextlib import asynccontextmanager

import pytest
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.schema import CreateTable

from sandbox_harness.common.db.events import EventsTransactions
from sandbox_harness.common.db.models import EventRow


def check_plan(node, limit):
    assert node['Node Type'] not in {'Seq Scan', 'Sort', 'Incremental Sort'}, node['Node Type']
    examined = sum(node.get(k, 0) for k in (
        'Actual Rows', 'Rows Removed by Filter', 'Rows Removed by Index Recheck'))
    assert examined * node['Actual Loops'] <= limit
    for child in node.get('Plans', []):
        check_plan(child, limit)


def test_scan_guard_rejects_hidden_work():
    with pytest.raises(AssertionError):
        check_plan({'Node Type':'Seq Scan', 'Actual Rows':0, 'Actual Loops':1}, 1000)
    with pytest.raises(AssertionError):
        check_plan({'Node Type':'Index Scan', 'Actual Rows':1, 'Actual Loops':2,
                    'Rows Removed by Filter':9999}, 1000)


@pytest.mark.skipif(not os.getenv('ENGINEERING_PG_SOCKET'), reason='requires disposable local PostgreSQL')
async def test_event_replay_scan_budget():
    from sqlalchemy.engine import URL
    engine = create_async_engine(URL.create('postgresql+asyncpg', username='postgres',
        database='postgres', query={'host':os.environ['ENGINEERING_PG_SOCKET']}))
    try:
        async with engine.begin() as conn:
            await conn.execute(text("SET LOCAL statement_timeout = '10s'"))
            await conn.execute(text("SET LOCAL search_path = pg_temp"))
            ddl = str(CreateTable(EventRow.__table__).compile(dialect=engine.dialect))
            await conn.exec_driver_sql(ddl.replace('CREATE TABLE', 'CREATE TEMP TABLE', 1))
            await conn.exec_driver_sql("""
                INSERT INTO pg_temp.events (turn_id, sequence, kind, item_id, payload_json, created_at)
                SELECT t, n, 'text_delta', '', '{}', now()
                FROM generate_series(1,20000) n CROSS JOIN (VALUES ('a'),('b')) turns(t)
            """)
            await conn.exec_driver_sql('ANALYZE pg_temp.events')

            class Reader(EventsTransactions):
                @asynccontextmanager
                async def connections(self):
                    async with AsyncSession(bind=conn) as session:
                        yield session

            calls = []
            def record(_conn, _cursor, sql, args, _context, _many):
                calls.append((sql, args))

            for cursor, limit, expected in [(0,1000,1000),(19997,10,3),(20000,10,0)]:
                event.listen(conn.sync_connection, 'before_cursor_execute', record)
                try:
                    rows = await Reader().events_after('a', cursor, limit)
                finally:
                    event.remove(conn.sync_connection, 'before_cursor_execute', record)
                assert [r.sequence for r in rows] == list(range(cursor+1, cursor+1+expected))
                assert all(r.turn_id == 'a' for r in rows)
                assert len(calls) == 1
                sql, args = calls.pop()
                raw = (await conn.exec_driver_sql(
                    'EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) ' + sql, args)).scalar_one()
                plan = (json.loads(raw) if isinstance(raw, str) else raw)[0]['Plan']
                check_plan(plan, limit)
                print('event replay', cursor, expected, plan['Plans'][0]['Node Type'],
                      'local blocks', plan['Local Hit Blocks'] + plan['Local Read Blocks'])
    finally:
        await engine.dispose()


@pytest.mark.skipif(not os.getenv('ENGINEERING_PG_SOCKET'), reason='requires disposable local PostgreSQL')
async def test_thread_summary_history_budget():
    from sqlalchemy.engine import URL
    from sandbox_harness.common.db.threads import ThreadsTransactions
    from sandbox_harness.common.db.views import ViewsTransactions
    from sandbox_harness.common.db.models import ThreadRow, TurnOrderRow

    engine = create_async_engine(URL.create('postgresql+asyncpg', username='postgres',
        database='postgres', query={'host':os.environ['ENGINEERING_PG_SOCKET']}))
    try:
        async with engine.begin() as conn:
            await conn.execute(text("SET LOCAL statement_timeout = '10s'"))
            await conn.execute(text("SET LOCAL search_path = pg_temp"))
            for model in (ThreadRow, TurnOrderRow):
                ddl = str(CreateTable(model.__table__).compile(dialect=engine.dialect))
                await conn.exec_driver_sql(ddl.replace('CREATE TABLE','CREATE TEMP TABLE',1))
            await conn.exec_driver_sql("""CREATE TEMP TABLE turns (
                id varchar(32) primary key, thread_id varchar(32), state varchar(24), updated_at timestamptz)""")
            await conn.exec_driver_sql("""INSERT INTO threads
                (id,owner_id,harness,model,reasoning_level,reasoning_effort,title,checkpoint_ref,
                 native_thread_id,active_turn_id,last_read_turn_id,next_item_sequence,created_at,updated_at)
                SELECT t,'owner','codex','model','standard','medium','test','','','','',0,now(),now()
                FROM (VALUES ('a'),('b'),('empty')) v(t)""")
            await conn.exec_driver_sql("""INSERT INTO turn_order
                SELECT t || n,t,n,now() FROM generate_series(1,20000) n CROSS JOIN (VALUES ('a'),('b')) v(t)""")
            await conn.exec_driver_sql("""INSERT INTO turns
                SELECT turn_id,thread_id,'COMPLETED',now() FROM turn_order""")
            for table in ('threads','turn_order','turns'):
                await conn.exec_driver_sql('ANALYZE pg_temp.' + table)

            class Reader(ThreadsTransactions, ViewsTransactions):
                @asynccontextmanager
                async def connections(self):
                    async with AsyncSession(bind=conn) as session:
                        yield session

            calls = []
            def record(_conn, _cursor, sql, args, _context, _many):
                calls.append((sql,args))
            event.listen(conn.sync_connection, 'before_cursor_execute', record)
            try:
                rows = await Reader().list_thread_summaries('owner')
            finally:
                event.remove(conn.sync_connection,'before_cursor_execute',record)
            assert [r['latest_turn_id'] for r in rows] == ['a20000','b20000','']
            assert len(calls) == 1
            sql, args = calls[0]
            raw = (await conn.exec_driver_sql(
                'EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) ' + sql, args)).scalar_one()
            plan = (json.loads(raw) if isinstance(raw,str) else raw)[0]['Plan']
            def nodes(node):
                yield node
                for child in node.get('Plans',[]):
                    yield from nodes(child)
            history = [n for n in nodes(plan) if n.get('Relation Name') in ('turn_order','turns')]
            assert {n['Relation Name'] for n in history} == {'turn_order','turns'}
            for node in history:
                check_plan(node, len(rows))
            print('thread summary', len(rows), 'local blocks', plan['Local Hit Blocks']+plan['Local Read Blocks'])
    finally:
        await engine.dispose()
