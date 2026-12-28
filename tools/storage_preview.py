"""Read-only inventory of managed CAS objects. No delete, expiry or mutation path."""
import argparse
import asyncio
from contextlib import AsyncExitStack
from datetime import datetime,timezone
import json
import os
from pathlib import Path
from types import SimpleNamespace

from dotenv import dotenv_values
from sqlalchemy.ext.asyncio import async_sessionmaker,create_async_engine
from sqlalchemy.pool import NullPool

from sandbox_harness.common.db.models import Base
from sandbox_harness.common.db.schema_conventions import apply_metadata_conventions
from sandbox_harness.common.storage.object_gc import authoritative_object_references
from sandbox_harness.common.storage.objects import S3ObjectStore


def inventory(objects,marked,now,grace):
    if not 60<=grace<=365*86400:
        raise ValueError('invalid_grace')
    groups={k:{'count':0,'bytes':0} for k in ('referenced','within_grace','candidate')}
    for item in objects:
        protected=item['object_ref'] in marked
        age=(now-item['modified_at']).total_seconds()
        group=groups['referenced' if protected else 'within_grace' if age<grace else 'candidate']
        group['count']+=1
        group['bytes']+=item['size']
    return groups


async def audit(path):
    apply_metadata_conventions(Base.metadata)
    env=dotenv_values(path,interpolate=False)
    def get(name):
        return env['SANDBOX_HARNESS_'+name]
    if get('OBJECT_BACKEND')!='s3':
        raise ValueError('expected_s3_inventory')
    for key in ('AWS_ACCESS_KEY_ID','AWS_SECRET_ACCESS_KEY','AWS_DEFAULT_REGION','AWS_SESSION_TOKEN'):
        if env.get(key):
            os.environ[key]=env[key]
    objects=S3ObjectStore(bucket=get('OBJECT_BUCKET'),prefix=get('OBJECT_PREFIX'),
        endpoint=get('OBJECT_ENDPOINT'),region=get('OBJECT_REGION'))
    grace=int(get('OBJECT_GC_GRACE_SECONDS'))
    async with AsyncExitStack() as stack:
        repos=SimpleNamespace()
        for area in ('accounts','core','media','sites'):
            url=get(area.upper()+'_DATABASE_URL').replace('postgresql://','postgresql+asyncpg://',1)
            engine=create_async_engine(url,poolclass=NullPool,connect_args={'server_settings':{
                'default_transaction_read_only':'on','statement_timeout':'10000','lock_timeout':'1000'}})
            stack.push_async_callback(engine.dispose)
            setattr(repos,area,SimpleNamespace(connections=async_sessionmaker(engine)))
        marked=await authoritative_object_references(repos)
        now=datetime.now(timezone.utc)
        groups=await asyncio.to_thread(inventory,objects.iter_objects(),marked,now,grace)
    return dict(as_of=now.isoformat(),grace_seconds=grace,dry_run=True,deleted=0,groups=groups)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--env-file',type=Path,required=True)
    try:
        print(json.dumps(asyncio.run(audit(parser.parse_args().env_file))))
    except Exception as exc:
        raise SystemExit('inventory_failed '+type(exc).__name__) from None
