"""Read-only, namespace scoped sandbox audit. Only aggregate counts leave this process."""
import asyncio
from collections import Counter
import json
import os
from pathlib import Path

import asyncpg
from dotenv import dotenv_values


LIVE = """
SELECT allocation_id, state, 'primary' kind,
 coalesce((handle_json #>> '{}')::text,'') handle, false terminal_job,
 state='DELETE_PENDING' AND next_attempt_at IS NOT NULL
 AND error_code='sandbox_creation_outcome_unknown' AS uncertain,
 extract(epoch FROM now()-created_at)::int age
FROM sandbox_ownership WHERE namespace=$1 AND provider=$2 AND state<>'RELEASED'
UNION ALL
SELECT a.allocation_id,a.state,'job',a.handle_json::text,j.terminal_at IS NOT NULL,
 a.state='UNKNOWN', extract(epoch FROM now()-coalesce(a.issued_at,a.created_at))::int
FROM sandbox_allocations a LEFT JOIN jobs j ON j.id=a.job_id
WHERE a.namespace=$1 AND a.provider=$2 AND a.state<>ALL($3::text[])
"""

SUMMARY = """
WITH primary_rows AS (
 SELECT * FROM sandbox_ownership WHERE namespace=$1 AND provider=$2
), allocations AS (
 SELECT * FROM sandbox_allocations WHERE namespace=$1 AND provider=$2
), attempts AS (
 SELECT a.*,r.state reservation_state FROM allocations a
 LEFT JOIN resource_reservations r ON r.job_id=a.job_id AND r.job_generation=a.job_generation
)
SELECT
 (SELECT count(*) FROM primary_rows WHERE state='RELEASED' AND
    (absent_confirmed_at IS NULL OR capacity_released_at IS NULL OR capacity_released_at<absent_confirmed_at)) bad_releases,
 (SELECT count(*) FROM primary_rows WHERE state='RELEASED' AND attempts>0
    AND updated_at>=now()-interval '7 days') primary_recovered_7d,
 (SELECT count(*) FROM primary_rows WHERE state='RETAINED' AND retained_until<now()) expired_retained,
 (SELECT count(*) FROM primary_rows WHERE state='CREATING' AND created_at<now()-interval '90 seconds') slow_primary,
 count(*) FILTER(WHERE state='ABSENT' AND updated_at>=now()-interval '7 days') confirmed_absent_7d,
 count(*) FILTER(WHERE created_at>=now()-interval '7 days') allocations_7d,
 count(*) FILTER(WHERE state<>ALL($3::text[]) AND (reservation_state IS NULL OR reservation_state='released')) unreserved_allocations,
 count(*) FILTER(WHERE state=ANY($3::text[]) AND reservation_state<>'released'
   AND updated_at<now()-interval '5 minutes') stale_reservations,
 (SELECT count(*) FROM (SELECT job_id FROM allocations WHERE state<>ALL($3::text[]) AND state<>'PENDING'
    GROUP BY job_id HAVING count(*)>1) overlap) overlapping_jobs,
 (SELECT count(*) FROM resource_reservations WHERE state<>'released') core_reservations,
 (SELECT count(*) FROM resource_reservations r JOIN jobs j ON j.id=r.job_id
    WHERE r.state<>'released' AND j.terminal_at<now()-interval '5 minutes') terminal_reservations,
 (SELECT count(*) FROM job_cleanups WHERE state<>'completed' AND created_at<now()-interval '5 minutes') slow_cleanups
FROM attempts
"""

REASONS = """
SELECT detail_json->>'reason' reason,count(*) n FROM sandbox_audit_events
WHERE action IN ('allocation.create.unknown','primary.create.unknown')
 AND created_at>=now()-interval '7 days' GROUP BY 1
"""
KNOWN = {'allocation_claim_expired'} | {
    prefix+kind for prefix in ('allocation_', 'primary_create_')
    for kind in ('timeout','transport','endpoint','interrupted','provider_unknown','provider_error','internal_error')
}


def compare(rows,inventory):
    observed=Counter((s.handle.allocation_id,s.handle.sandbox_id) for s in inventory)
    ids=Counter()
    for (key,_),n in observed.items():
        ids[key]+=n
    expected=set()
    pending=set()
    states=Counter()
    unknown=[]
    for row in rows:
        states[row['kind']+'.'+row['state']]+=1
        if row['uncertain']:
            unknown.append(row['age'])
        handle=json.loads(row['handle'] or '{}')
        if handle:
            expected.add((row['allocation_id'],handle['sandbox_id']))
        else:
            pending.add(row['allocation_id'])
    return dict(provider_objects=sum(ids.values()),ownership_states=dict(states),
        unknown_count=len(unknown),oldest_unknown_seconds=max(unknown,default=0),
        terminal_job_allocations=sum(bool(row['terminal_job']) for row in rows),
        unmatched_provider_objects=sum(n for pair,n in observed.items()
            if pair not in expected and pair[0] not in pending),
        missing_provider_handles=len(expected-set(observed)),
        duplicate_allocations=sum(n>1 for n in ids.values()))


async def report():
    from sandbox_harness.common.configuration.config import Settings
    from sandbox_harness.common.contracts.sandbox_contracts import SandboxScope
    from sandbox_harness.common.db.models import SandboxAllocationRow
    from sandbox_harness.common.sandbox.sandbox_factory import build_sandbox_backend

    settings=Settings()
    if settings.backend=='fake':
        raise ValueError('live_inventory_required')
    backend=build_sandbox_backend(settings)
    try:
        if not backend.capabilities.scoped_inventory:
            raise ValueError('scoped_inventory_required')
        inventory=await asyncio.wait_for(backend.list_owned(SandboxScope(settings.namespace)),30)
    finally:
        await backend.aclose()
    db=await asyncpg.connect(os.environ['SANDBOX_HARNESS_CORE_DATABASE_URL'].replace('+asyncpg',''),
        timeout=5,server_settings={'default_transaction_read_only':'on','statement_timeout':'5000',
                                   'application_name':'sandbox_health'})
    args=(settings.namespace,settings.backend,sorted(SandboxAllocationRow.ABSENT_STATES))
    try:
        async with db.transaction(readonly=True,isolation='repeatable_read'):
            rows=await db.fetch(LIVE,*args)
            counts=dict(await db.fetchrow(SUMMARY,*args))
            reasons=Counter()
            for row in await db.fetch(REASONS):
                reasons[row['reason'] if row['reason'] in KNOWN else 'other']+=row['n']
    finally:
        await db.close()
    counts.update(compare(rows,inventory))
    counts['uncertain_causes_7d']=dict(reasons)
    counts['alerts']=[name for name in ('bad_releases','stale_reservations','unreserved_allocations',
        'terminal_reservations','duplicate_allocations','unmatched_provider_objects',
        'missing_provider_handles','expired_retained','slow_primary','slow_cleanups') if counts[name]]
    if counts['oldest_unknown_seconds']>=settings.allocation_recovery_seconds:
        counts['alerts'].append('aged_unknown')
    return counts


if __name__=='__main__':
    try:
        os.environ.update({k:v for k,v in dotenv_values(Path('.data/config/platform.env'),
            interpolate=False).items() if k.startswith('SANDBOX_HARNESS_') and v is not None})
        print(json.dumps(asyncio.run(report()),sort_keys=True))
    except Exception:
        print(json.dumps({'alerts':['sandbox_reconciliation_unavailable']}))
        raise SystemExit(1)
