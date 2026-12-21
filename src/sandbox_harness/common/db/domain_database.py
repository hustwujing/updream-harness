"""Fresh domain schemas and single-authority transactions.

There is no routing Session: a session can touch only one domain. Connections
used by schema administration are deliberately separate from business sessions.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime
import os

from sqlalchemy import (CheckConstraint,DateTime,Integer,String,Text,UniqueConstraint,
                        event,inspect,select,text)
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column
from sqlalchemy.sql import visitors
from sqlalchemy.sql.elements import TextClause
from sqlalchemy.sql.schema import Table

from .models import Base, SCHEMA_INITIALIZATION_LOCK_ID, audit_timestamp,canonical_digest
from .account_models import AccountBase
from .ownership_models import OwnershipBase
from .media_models import MediaAuthorityBase
from .schema_conventions import CanonicalJSONString,apply_metadata_conventions


DOMAIN_TABLES = {
    "accounts": frozenset({"users", "auth_sessions", "registration_intents", "account_registrations"}),
    "core": frozenset({
        "artifacts", "authorization_snapshots", "budget_accounts", "budget_ledger",
        "budget_reservations", "capability_ledger", "child_job_continuations", "events",
        "checkpoint_versions",
        "external_task_principals", "interactions", "internal_tasks", "internal_task_nonces", "internal_task_webhooks",
        "task_projection_dirty",
        "items", "job_activities", "job_artifacts", "job_attempts",
        "job_cleanups", "job_display_activities", "job_group_drafts", "job_groups",
        "job_leases", "job_outbox", "jobs", "model_token_reservations", "nodes",
        "pause_participants", "project_files", "resource_reservations", "review_gates",
        "platform_leaders",
        "provider_circuits",
        "owner_admission",
        "sandbox_allocations", "sandbox_audit_events", "sandbox_controls", "sandbox_port_grants",
        "thread_controls", "threads", "turn_inputs", "turn_order", "turn_project_files",
        "turns", "uploads",
        "usage_ledger",
        "user_skills","user_skill_drafts","user_skill_draft_files",
        "user_skill_versions","user_skill_files","user_skill_operations",
        "turn_user_skills","turn_user_skill_usage",
        "sandbox_ownership",
        "remote_obligations",
        "persistent_workspace_bindings", "persistent_workspace_operations",
    }),
    "media": frozenset({
        "media_batches", "media_drafts", "media_job_executions", "media_job_outbox",
        "media_job_outputs", "media_jobs", "media_reference_assets", "media_reference_uploads",
        "media_voice_clones",
        "media_source_permits",
    }),
    "sites": frozenset({
        "site_projects", "site_drafts", "site_draft_files", "site_deploy_jobs",
        "site_versions", "site_files",
    }),
}


class ProtocolBase(DeclarativeBase):
    pass


class DomainIdentity(ProtocolBase):
    __tablename__ = "domain_identity"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    domain: Mapped[str] = mapped_column(String(32))
    version: Mapped[int] = mapped_column(Integer)
    schema_digest: Mapped[str] = mapped_column(String(64))


class SchemaMigration(ProtocolBase):
    __tablename__="schema_migrations"
    digest:Mapped[str]=mapped_column(String(64),primary_key=True)
    version:Mapped[int]=mapped_column(Integer)
    description:Mapped[str]=mapped_column(String(200))
    applied_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),default=audit_timestamp)


class DomainStream(ProtocolBase):
    __tablename__ = "domain_streams"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    sequence: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),default=audit_timestamp)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),
        default=audit_timestamp,onupdate=audit_timestamp)


class DomainOutbox(ProtocolBase):
    __tablename__ = "domain_outbox"
    __table_args__ = (UniqueConstraint("stream_id", "sequence"),)
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    target: Mapped[str] = mapped_column(String(32))
    stream_id: Mapped[str] = mapped_column(String(64), index=True)
    sequence: Mapped[int] = mapped_column(Integer)
    envelope_json: Mapped[str] = mapped_column(Text)
    digest: Mapped[str] = mapped_column(String(64))
    state: Mapped[str] = mapped_column(String(24), index=True, default="pending")
    receipt_json: Mapped[str] = mapped_column(Text, default="")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_code: Mapped[str] = mapped_column(String(80), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),
        default=audit_timestamp,onupdate=audit_timestamp)


class DomainInbox(ProtocolBase):
    __tablename__ = "domain_inbox"
    __table_args__ = (UniqueConstraint("stream_id", "sequence"),)
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    stream_id: Mapped[str] = mapped_column(String(64), index=True)
    sequence: Mapped[int] = mapped_column(Integer)
    digest: Mapped[str] = mapped_column(String(64))
    receipt_json: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class DomainScope(ProtocolBase):
    __tablename__ = "domain_scopes"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    owner_id: Mapped[str] = mapped_column(String(64), index=True)
    thread_id: Mapped[str] = mapped_column(String(32))
    generation: Mapped[int] = mapped_column(Integer, default=0)
    state: Mapped[str] = mapped_column(String(24), default="open")
    frozen_by: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),default=audit_timestamp)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),
        default=audit_timestamp,onupdate=audit_timestamp)


class DomainBarrier(ProtocolBase):
    __tablename__ = "domain_barriers"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    proposal_json: Mapped[str] = mapped_column(Text)
    state: Mapped[str] = mapped_column(String(24))
    error_code: Mapped[str] = mapped_column(String(80), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),default=audit_timestamp)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),
        default=audit_timestamp,onupdate=audit_timestamp)


class DomainLifecycle(ProtocolBase):
    __tablename__ = "domain_lifecycles"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    owner_id: Mapped[str] = mapped_column(String(64), index=True)
    proposal_json: Mapped[str] = mapped_column(Text)
    participants_json: Mapped[str] = mapped_column(Text)
    phase: Mapped[str] = mapped_column(String(24), index=True)
    error_code: Mapped[str] = mapped_column(String(80), default="")
    requester: Mapped[str] = mapped_column(String(32), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),default=audit_timestamp)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),
        default=audit_timestamp,onupdate=audit_timestamp)


PROTOCOL_TABLES = frozenset(ProtocolBase.metadata.tables)


class OwnedSession(Session):
    """Reject cross-authority ORM and textual SQL before it reaches the driver."""


@event.listens_for(OwnedSession, "do_orm_execute")
def _check_statement(state):
    owned = state.session.info["owned_tables"]
    for node in visitors.iterate(state.statement):
        if isinstance(node, TextClause):
            raise ValueError("database_raw_sql_forbidden")
        if isinstance(node, Table) and node.name not in owned:
            raise ValueError("database_table_not_owned")


@event.listens_for(OwnedSession, "before_flush")
def _check_models(session, flush_context, instances):
    owned = session.info["owned_tables"]
    for model in session.new | session.dirty | session.deleted:
        if inspect(type(model)).local_table.name not in owned:
            raise ValueError("database_table_not_owned")


def _type_shape(value, dialect):
    if isinstance(value,CanonicalJSONString) and dialect=="postgresql":
        return {"type":"JSON"}
    result = {"type": value._type_affinity.__name__}
    for name in ("length", "precision", "scale", "timezone", "collation"):
        if name == "timezone" and dialect == "sqlite":
            continue
        if getattr(value, name, None) is not None:
            result[name] = getattr(value, name)
    return result


def _table_shape(table, dialect):
    result={
        "columns": {
            c.name: (_type_shape(c.type, dialect), bool(c.nullable), bool(c.primary_key))
            for c in table.columns
        },
        "indexes": sorted((i.name, tuple(c.name for c in i.columns), bool(i.unique)) for i in table.indexes),
        "unique": sorted(tuple(c.name for c in constraint.columns)
                         for constraint in table.constraints if isinstance(constraint, UniqueConstraint)),
    }
    if dialect=="postgresql":
        result["checks"]=sorted(constraint.name for constraint in table.constraints
            if isinstance(constraint,CheckConstraint))
    return result


class DomainDatabase:
    schema_version = 4

    def __init__(self, domain: str, url: str):
        if domain not in DOMAIN_TABLES:
            raise ValueError("database_domain_invalid")
        self.domain, self.url = domain, url
        for metadata in (Base.metadata,AccountBase.metadata,OwnershipBase.metadata,
                         MediaAuthorityBase.metadata,ProtocolBase.metadata):
            apply_metadata_conventions(metadata)
        self.owned_tables = DOMAIN_TABLES[domain] | PROTOCOL_TABLES
        self.tables = {name: table for metadata in (Base.metadata, AccountBase.metadata,
                       OwnershipBase.metadata, MediaAuthorityBase.metadata)
                       for name, table in metadata.tables.items() if name in DOMAIN_TABLES[domain]}
        self.tables.update(ProtocolBase.metadata.tables)
        options = {"pool_pre_ping": True}
        if url.startswith("postgresql+"):
            options.update(pool_size=int(os.getenv("SANDBOX_HARNESS_DATABASE_POOL_SIZE", "2")),
                max_overflow=int(os.getenv("SANDBOX_HARNESS_DATABASE_MAX_OVERFLOW", "0")),
                pool_timeout=float(os.getenv("SANDBOX_HARNESS_DATABASE_POOL_TIMEOUT_SECONDS", "2")),
                pool_recycle=int(os.getenv("SANDBOX_HARNESS_DATABASE_POOL_RECYCLE_SECONDS", "1800")))
        self.engine = create_async_engine(url, **options)
        self.shape = {name: _table_shape(table, self.engine.dialect.name) for name, table in self.tables.items()}
        self.schema_digest = canonical_digest(self.shape)
        self.connections = async_sessionmaker(self.engine, expire_on_commit=False,
            sync_session_class=OwnedSession,
            info={"owned_tables": self.owned_tables, "domain": domain})

    def _check_shape(self, connection, expected_shape=None):
        expected_shape = self.shape if expected_shape is None else expected_shape
        inspector = inspect(connection)
        if set(inspector.get_table_names()) != set(expected_shape):
            raise RuntimeError("database_schema_mismatch")
        for name, expected in expected_shape.items():
            primary = set(inspector.get_pk_constraint(name)["constrained_columns"])
            columns = {c["name"]: (_type_shape(c["type"], connection.dialect.name), bool(c["nullable"]),
                                   c["name"] in primary) for c in inspector.get_columns(name)}
            indexes = sorted((i["name"], tuple(i["column_names"]), bool(i["unique"]))
                for i in inspector.get_indexes(name) if not i.get("duplicates_constraint"))
            unique = sorted(tuple(c["column_names"]) for c in inspector.get_unique_constraints(name))
            actual={"columns":columns,"indexes":indexes,"unique":unique}
            if "checks" in expected:
                actual["checks"]=sorted(value["name"] for value in
                    inspector.get_check_constraints(name))
            if actual != expected:
                mismatch = RuntimeError("database_schema_mismatch")
                fields = sorted(k for k in expected if actual.get(k) != expected[k])
                mismatch.add_note(f"table={name} fields={','.join(fields)}")
                if "checks" in fields:
                    missing = sorted(set(expected["checks"]) - set(actual["checks"]))
                    mismatch.add_note(f"missing_checks={','.join(missing[:10])}")
                raise mismatch

    async def initialize(self):
        async with self.engine.begin() as connection:
            if connection.dialect.name == "postgresql":
                await connection.execute(text("SELECT pg_advisory_xact_lock(:id)"),
                                         {"id": SCHEMA_INITIALIZATION_LOCK_ID})
            elif connection.dialect.name == "sqlite":
                await connection.exec_driver_sql("BEGIN IMMEDIATE")
            existing = await connection.run_sync(lambda c: set(inspect(c).get_table_names()))
            if existing:
                if DomainIdentity.__tablename__ not in existing:
                    raise RuntimeError("database_unversioned")
                identity = (await connection.execute(select(DomainIdentity.__table__))).mappings().all()
                if len(identity) != 1 or identity[0]["domain"] != self.domain:
                    raise RuntimeError("database_domain_mismatch")
                if (identity[0]["version"] != self.schema_version
                        or identity[0]["schema_digest"] != self.schema_digest):
                    raise RuntimeError("database_schema_mismatch")
                await connection.run_sync(self._check_shape)
                return
            for metadata in (Base.metadata, AccountBase.metadata, OwnershipBase.metadata,
                             MediaAuthorityBase.metadata):
                await connection.run_sync(lambda c, metadata=metadata: metadata.create_all(c,
                    tables=[table for name, table in metadata.tables.items() if name in DOMAIN_TABLES[self.domain]]))
            await connection.run_sync(ProtocolBase.metadata.create_all)
            await connection.execute(DomainIdentity.__table__.insert().values(
                id=1, domain=self.domain, version=self.schema_version, schema_digest=self.schema_digest))
            await connection.execute(SchemaMigration.__table__.insert().values(
                digest=self.schema_digest,version=self.schema_version,
                description="private user skill baseline"))
            await connection.run_sync(self._check_shape)

    @asynccontextmanager
    async def transaction(self):
        async with self.connections() as session:
            async with session.begin():
                if self.engine.dialect.name == "sqlite":
                    connection = await session.connection()
                    await connection.exec_driver_sql("BEGIN IMMEDIATE")
                yield session

    async def close(self):
        await self.engine.dispose()

    async def healthcheck(self):
        async with self.connections() as session:
            await session.execute(select(1))
        return True
