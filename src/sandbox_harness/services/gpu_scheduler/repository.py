from __future__ import annotations

import json
import math
import asyncio
from datetime import datetime,timedelta,timezone

from sqlalchemy import DateTime,Integer,String,Text,UniqueConstraint,inspect,select,text
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlalchemy.orm import DeclarativeBase,Mapped,mapped_column

from sandbox_harness.common.contracts.domain import identifier
from sandbox_harness.common.contracts.gpu_scheduler import (
    GPUNodeInventory,GPUReservationRequest,GPUReservationView,GPUSchedulerPolicy)
from sandbox_harness.common.db.domain_database import _table_shape,_type_shape,database_engine
from sandbox_harness.common.db.models import SCHEMA_INITIALIZATION_LOCK_ID,canonical_digest
from sandbox_harness.common.db.schema_conventions import apply_metadata_conventions


def now()->datetime:return datetime.now(timezone.utc)
def aware(value:datetime)->datetime:return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


class GPUBase(DeclarativeBase):pass


class GPUSchemaIdentity(GPUBase):
    __tablename__='gpu_schema_identity'
    id:Mapped[int]=mapped_column(Integer,primary_key=True)
    version:Mapped[int]=mapped_column(Integer)
    schema_digest:Mapped[str]=mapped_column(String(64))


class GPUSchemaMigration(GPUBase):
    __tablename__='gpu_schema_migrations'
    digest:Mapped[str]=mapped_column(String(64),primary_key=True)
    version:Mapped[int]=mapped_column(Integer)
    description:Mapped[str]=mapped_column(String(200))
    applied_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now)


class GPUNodeRow(GPUBase):
    __tablename__='gpu_nodes'
    id:Mapped[str]=mapped_column(String(160),primary_key=True)
    generation:Mapped[int]=mapped_column(Integer)
    inventory_json:Mapped[str]=mapped_column(Text)
    heartbeat_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),index=True)
    created_at:Mapped[datetime]=mapped_column(DateTime(timezone=True))
    updated_at:Mapped[datetime]=mapped_column(DateTime(timezone=True))


class GPUReservationRow(GPUBase):
    __tablename__='gpu_reservations'
    __table_args__=(UniqueConstraint('idempotency_key'),)
    id:Mapped[str]=mapped_column(String(32),primary_key=True)
    idempotency_key:Mapped[str]=mapped_column(String(200),index=True)
    owner_service:Mapped[str]=mapped_column(String(64),index=True)
    owner_id:Mapped[str]=mapped_column(String(160),index=True)
    job_id:Mapped[str]=mapped_column(String(160),index=True)
    job_generation:Mapped[int]=mapped_column(Integer)
    model_key:Mapped[str]=mapped_column(String(100),index=True)
    request_json:Mapped[str]=mapped_column(Text)
    request_digest:Mapped[str]=mapped_column(String(64))
    policy_digest:Mapped[str]=mapped_column(String(64))
    node_id:Mapped[str]=mapped_column(String(160),index=True)
    node_generation:Mapped[int]=mapped_column(Integer)
    gpu_uuids_json:Mapped[str]=mapped_column(Text)
    gpu_indices_json:Mapped[str]=mapped_column(Text)
    state:Mapped[str]=mapped_column(String(24),index=True)
    expires_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),index=True)
    released_at:Mapped[datetime|None]=mapped_column(DateTime(timezone=True),nullable=True)
    created_at:Mapped[datetime]=mapped_column(DateTime(timezone=True))
    updated_at:Mapped[datetime]=mapped_column(DateTime(timezone=True))


class GPURepository:
    schema_version=2

    def __init__(self,database_url:str):
        apply_metadata_conventions(GPUBase.metadata)
        self.engine=database_engine(database_url, "gpu", "gpu-scheduler")
        self.connections=async_sessionmaker(self.engine,expire_on_commit=False)
        self.reserve_lock=asyncio.Lock()
        self.tables=dict(GPUBase.metadata.tables)
        self.shape={name:_table_shape(table,self.engine.dialect.name)
            for name,table in self.tables.items()}
        self.schema_digest=canonical_digest(self.shape)

    def _check_shape(self,connection,expected_shape=None):
        expected_shape=expected_shape or self.shape;inspector=inspect(connection)
        if set(inspector.get_table_names())!=set(expected_shape):
            raise RuntimeError('gpu_database_schema_mismatch')
        for name,expected in expected_shape.items():
            primary=set(inspector.get_pk_constraint(name)['constrained_columns'])
            columns={value['name']:(_type_shape(value['type'],connection.dialect.name),
                bool(value['nullable']),value['name'] in primary)
                for value in inspector.get_columns(name)}
            indexes=sorted((value['name'],tuple(value['column_names']),bool(value['unique']))
                for value in inspector.get_indexes(name) if not value.get('duplicates_constraint'))
            unique=sorted(tuple(value['column_names'])
                for value in inspector.get_unique_constraints(name))
            actual={'columns':columns,'indexes':indexes,'unique':unique}
            if 'checks' in expected:
                actual['checks']=sorted(value['name'] for value in inspector.get_check_constraints(name))
            if actual!=expected:raise RuntimeError('gpu_database_schema_mismatch')

    async def initialize(self)->None:
        async with self.engine.begin() as connection:
            if connection.dialect.name=='postgresql':
                await connection.execute(text('SELECT pg_advisory_xact_lock(:id)'),
                    {'id':SCHEMA_INITIALIZATION_LOCK_ID})
            elif connection.dialect.name=='sqlite':await connection.exec_driver_sql('BEGIN IMMEDIATE')
            existing=await connection.run_sync(lambda value:set(inspect(value).get_table_names()))
            if existing:
                if GPUSchemaIdentity.__tablename__ not in existing:
                    raise RuntimeError('gpu_database_unversioned')
                identity=(await connection.execute(select(GPUSchemaIdentity.__table__))).mappings().all()
                if (len(identity)!=1 or identity[0]['version']!=self.schema_version
                        or identity[0]['schema_digest']!=self.schema_digest):
                    raise RuntimeError('gpu_database_schema_mismatch')
                await connection.run_sync(self._check_shape);return
            await connection.run_sync(GPUBase.metadata.create_all)
            await connection.execute(GPUSchemaIdentity.__table__.insert().values(
                id=1,version=self.schema_version,schema_digest=self.schema_digest))
            await connection.execute(GPUSchemaMigration.__table__.insert().values(
                digest=self.schema_digest,version=self.schema_version,
                description='fresh constrained schema baseline'))
            await connection.run_sync(self._check_shape)

    async def close(self)->None:await self.engine.dispose()

    async def healthcheck(self)->bool:
        async with self.connections() as db:await db.execute(text('select 1'))
        return True

    async def register_node(self,value:GPUNodeInventory)->None:
        async with self.connections.begin() as db:
            row=await db.get(GPUNodeRow,value.node_id,with_for_update=True);timestamp=now()
            if row and value.generation<row.generation:raise RuntimeError('stale_gpu_node_generation')
            if row:
                row.generation=value.generation;row.inventory_json=value.model_dump_json()
                row.heartbeat_at=timestamp;row.updated_at=timestamp
            else:
                db.add(GPUNodeRow(id=value.node_id,generation=value.generation,
                    inventory_json=value.model_dump_json(),heartbeat_at=timestamp,
                    created_at=timestamp,updated_at=timestamp))

    @staticmethod
    def _view(row:GPUReservationRow)->GPUReservationView:
        request=GPUReservationRequest.model_validate_json(row.request_json)
        return GPUReservationView(id=row.id,idempotency_key=row.idempotency_key,
            owner_service=row.owner_service,owner_id=row.owner_id,job_id=row.job_id,
            job_generation=row.job_generation,model_key=row.model_key,node_id=row.node_id,
            node_generation=row.node_generation,policy_digest=row.policy_digest,
            gpu_ids=tuple(json.loads(row.gpu_uuids_json)),
            device_indices=tuple(json.loads(row.gpu_indices_json)),state=row.state,
            expires_at=row.expires_at.isoformat(),child_profile_id=request.child_profile_id,
            runtime_profile_id=request.runtime_profile_id,harness=request.harness,
            image_digest=request.image_digest,image_ref='gpu-scheduler:'+row.model_key,
            cpu=request.cpu,memory_mb=request.memory_mb,disk_mb=request.disk_mb)

    async def reserve(self,request:GPUReservationRequest,policy:GPUSchedulerPolicy,
                      policy_digest:str)->GPUReservationView:
        async with self.reserve_lock:
            return await self._reserve(request,policy,policy_digest)

    async def _reserve(self,request:GPUReservationRequest,policy:GPUSchedulerPolicy,
                       policy_digest:str)->GPUReservationView:
        import hashlib
        encoded=request.model_dump_json()
        digest=hashlib.sha256(encoded.encode()).hexdigest();global_policy=policy.global_policy
        model=policy.models.get(request.model_key)
        if model is None:raise KeyError('gpu_model_policy_missing')
        async with self.connections.begin() as db:
            existing=(await db.execute(select(GPUReservationRow).where(
                GPUReservationRow.idempotency_key==request.idempotency_key)
                .with_for_update())).scalar_one_or_none()
            if existing:
                if existing.request_digest!=digest:raise RuntimeError('gpu_reservation_conflict')
                if existing.state in {'reserved','running'} and aware(existing.expires_at)>now():
                    return self._view(existing)
            nodes=list((await db.execute(select(GPUNodeRow).where(
                GPUNodeRow.heartbeat_at>now()-timedelta(seconds=global_policy.node_ttl_seconds))
                .order_by(GPUNodeRow.id).with_for_update())).scalars().all())
            active=list((await db.execute(select(GPUReservationRow).where(
                GPUReservationRow.state.in_(['reserved','running']))
                .with_for_update())).scalars().all())
            if sum(row.model_key==request.model_key for row in active)>=model.max_replicas:
                raise RuntimeError('gpu_capacity_unavailable')
            used={gpu for row in active for gpu in json.loads(row.gpu_uuids_json)}
            candidates=[]
            for node in nodes:
                inventory=GPUNodeInventory.model_validate_json(node.inventory_json)
                allowed=set(global_policy.allowed_gpu_uuids) if global_policy.allowed_gpu_uuids else None
                required=math.ceil(model.min_vram_mb*global_policy.safety_factor)
                devices=[value for value in inventory.devices if value.uuid not in used
                    and (allowed is None or value.uuid in allowed)
                    and value.memory_free_mb>=required
                    and value.utilization_percent<=global_policy.max_utilization_percent]
                devices.sort(key=(lambda value:(value.memory_free_mb,-value.utilization_percent,value.uuid)
                    if global_policy.strategy=='best_fit' else
                    (value.utilization_percent,-value.memory_free_mb,value.uuid)))
                available=max(0,len(devices)-global_policy.reserved_gpu_count)
                if available<model.gpus_per_replica:continue
                selected=tuple(devices[:model.gpus_per_replica])
                score=(sum(row.utilization_percent for row in selected),
                    sum(row.memory_free_mb for row in selected),node.id)
                candidates.append((score,node,selected))
            if model.gpus_per_replica and not candidates:
                raise RuntimeError('gpu_capacity_unavailable')
            if candidates:
                _,node,devices=min(candidates,key=lambda value:value[0])
                node_id,node_generation=node.id,node.generation
            else:
                node_id,node_generation='cpu',1;devices=()
            timestamp=now();expires=timestamp+timedelta(seconds=global_policy.lease_seconds)
            if existing:
                row=existing;row.node_id=node_id;row.node_generation=node_generation
                row.gpu_uuids_json=json.dumps([value.uuid for value in devices])
                row.gpu_indices_json=json.dumps([value.index for value in devices])
                row.state='reserved';row.expires_at=expires;row.released_at=None
                row.policy_digest=policy_digest;row.updated_at=timestamp
            else:
                row=GPUReservationRow(id=identifier(),idempotency_key=request.idempotency_key,
                    owner_service=request.owner_service,owner_id=request.owner_id,
                    job_id=request.job_id,job_generation=request.job_generation,
                    model_key=request.model_key,request_json=encoded,request_digest=digest,
                    policy_digest=policy_digest,node_id=node_id,node_generation=node_generation,
                    gpu_uuids_json=json.dumps([value.uuid for value in devices]),
                    gpu_indices_json=json.dumps([value.index for value in devices]),
                    state='reserved',expires_at=expires,released_at=None,
                    created_at=timestamp,updated_at=timestamp)
                db.add(row)
            await db.flush();return self._view(row)

    async def get(self,identity:str)->GPUReservationView|None:
        async with self.connections() as db:
            row=await db.get(GPUReservationRow,identity)
            return self._view(row) if row else None

    async def active_for_job(self,owner_service:str,job_id:str)->GPUReservationView|None:
        async with self.connections() as db:
            row=(await db.execute(select(GPUReservationRow).where(
                GPUReservationRow.owner_service==owner_service,GPUReservationRow.job_id==job_id,
                GPUReservationRow.state.in_(['reserved','running']),
                GPUReservationRow.expires_at>now()).order_by(
                GPUReservationRow.job_generation.desc()).limit(1))).scalar_one_or_none()
            return self._view(row) if row else None

    async def transition(self,identity:str,node_id:str,node_generation:int,state:str,
                         lease_seconds:int)->GPUReservationView:
        async with self.connections.begin() as db:
            row=await db.get(GPUReservationRow,identity,with_for_update=True)
            if not row or row.node_id!=node_id or row.node_generation!=node_generation:
                raise RuntimeError('stale_gpu_reservation')
            if state=='released':
                if row.state!='released':row.state='released';row.released_at=now()
                row.expires_at=now()
            else:
                if row.state not in {'reserved','running'}:raise RuntimeError('stale_gpu_reservation')
                row.state=state;row.expires_at=now()+timedelta(seconds=lease_seconds)
            row.updated_at=now();await db.flush();return self._view(row)

    async def inventory(self)->list[GPUNodeInventory]:
        async with self.connections() as db:
            rows=list((await db.execute(select(GPUNodeRow).order_by(GPUNodeRow.id))).scalars())
            return [GPUNodeInventory.model_validate_json(row.inventory_json) for row in rows]

    async def reconcile_expired(self,active_gpu_uuids:set[str])->list[str]:
        """Release expired leases only after node observation proves no GPU process remains."""
        async with self.connections.begin() as db:
            rows=list((await db.execute(select(GPUReservationRow).where(
                GPUReservationRow.state.in_(['reserved','running']),
                GPUReservationRow.expires_at<=now()).with_for_update())).scalars().all())
            released=[];timestamp=now()
            for row in rows:
                if set(json.loads(row.gpu_uuids_json))&active_gpu_uuids:continue
                row.state='released';row.released_at=timestamp;row.expires_at=timestamp
                row.updated_at=timestamp;released.append(row.id)
            return released
