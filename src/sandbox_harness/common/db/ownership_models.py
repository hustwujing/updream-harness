"""Core-owned Thread sandbox cleanup obligations, independent of provider metadata."""
from datetime import datetime

from sqlalchemy import BigInteger,DateTime, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class OwnershipBase(DeclarativeBase):
    pass


class SandboxOwnershipRow(OwnershipBase):
    __tablename__ = "sandbox_ownership"
    __table_args__ = (UniqueConstraint("namespace", "provider", "allocation_id"),)
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    namespace: Mapped[str] = mapped_column(String(64), index=True)
    provider: Mapped[str] = mapped_column(String(64))
    allocation_id: Mapped[str] = mapped_column(String(160))
    owner_id: Mapped[str] = mapped_column(String(64), index=True)
    thread_id: Mapped[str] = mapped_column(String(32), index=True)
    profile_key: Mapped[str] = mapped_column(String(160))
    request_json: Mapped[str] = mapped_column(Text)
    request_digest: Mapped[str] = mapped_column(String(64))
    handle_json: Mapped[str] = mapped_column(Text, default="")
    owner_generation: Mapped[int] = mapped_column(Integer)
    thread_generation: Mapped[int] = mapped_column(Integer)
    state: Mapped[str] = mapped_column(String(24), index=True)
    operation_id: Mapped[str] = mapped_column(String(64), index=True, default="")
    claim_owner: Mapped[str] = mapped_column(String(64), default="")
    claim_generation: Mapped[int] = mapped_column(Integer, default=0)
    claim_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    retained_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_code: Mapped[str] = mapped_column(String(80), default="")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    absent_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    capacity_released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class RemoteObligationRow(OwnershipBase):
    __tablename__ = "remote_obligations"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    owner_id: Mapped[str] = mapped_column(String(64), index=True)
    thread_id: Mapped[str] = mapped_column(String(32), index=True)
    target: Mapped[str] = mapped_column(String(32))
    kind: Mapped[str] = mapped_column(String(80))
    state: Mapped[str] = mapped_column(String(24), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class PersistentWorkspaceBindingRow(OwnershipBase):
    __tablename__="persistent_workspace_bindings"
    __table_args__=(UniqueConstraint("namespace","owner_id","provider","authority_id"),)
    id:Mapped[str]=mapped_column(String(64),primary_key=True)
    namespace:Mapped[str]=mapped_column(String(64),index=True)
    owner_id:Mapped[str]=mapped_column(String(64),index=True)
    provider:Mapped[str]=mapped_column(String(64))
    authority_id:Mapped[str]=mapped_column(String(160))
    policy_digest:Mapped[str]=mapped_column(String(64))
    policy_json:Mapped[str]=mapped_column(Text)
    mount_dir:Mapped[str]=mapped_column(String(160))
    mount_ref:Mapped[str]=mapped_column(String(256),default="")
    external_state_json:Mapped[str]=mapped_column(Text,default="{}")
    state:Mapped[str]=mapped_column(String(32),index=True)
    generation:Mapped[int]=mapped_column(Integer,default=1)
    quota_bytes:Mapped[int]=mapped_column(BigInteger)
    quota_files:Mapped[int]=mapped_column(BigInteger)
    used_bytes:Mapped[int]=mapped_column(BigInteger,default=0)
    used_files:Mapped[int]=mapped_column(BigInteger,default=0)
    observed_at:Mapped[datetime|None]=mapped_column(DateTime(timezone=True),nullable=True)
    error_code:Mapped[str]=mapped_column(String(80),default="")
    created_at:Mapped[datetime]=mapped_column(DateTime(timezone=True))
    updated_at:Mapped[datetime]=mapped_column(DateTime(timezone=True))


class PersistentWorkspaceOperationRow(OwnershipBase):
    __tablename__="persistent_workspace_operations"
    __table_args__=(UniqueConstraint("binding_id","kind","binding_generation","request_digest"),)
    id:Mapped[str]=mapped_column(String(64),primary_key=True)
    binding_id:Mapped[str]=mapped_column(String(64),index=True)
    binding_generation:Mapped[int]=mapped_column(Integer)
    kind:Mapped[str]=mapped_column(String(24),index=True)
    state:Mapped[str]=mapped_column(String(24),index=True)
    phase:Mapped[str]=mapped_column(String(80))
    request_json:Mapped[str]=mapped_column(Text)
    request_digest:Mapped[str]=mapped_column(String(64))
    external_state_json:Mapped[str]=mapped_column(Text,default="{}")
    claim_owner:Mapped[str]=mapped_column(String(64),default="")
    claim_generation:Mapped[int]=mapped_column(Integer,default=0)
    claim_expires_at:Mapped[datetime|None]=mapped_column(DateTime(timezone=True),nullable=True)
    attempts:Mapped[int]=mapped_column(Integer,default=0)
    next_attempt_at:Mapped[datetime|None]=mapped_column(DateTime(timezone=True),nullable=True)
    error_code:Mapped[str]=mapped_column(String(80),default="")
    created_at:Mapped[datetime]=mapped_column(DateTime(timezone=True))
    updated_at:Mapped[datetime]=mapped_column(DateTime(timezone=True))
