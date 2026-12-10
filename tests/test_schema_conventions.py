from sqlalchemy import CheckConstraint,DateTime,UniqueConstraint

from sandbox_harness.common.db.account_models import AccountBase
from sandbox_harness.common.db.domain_database import ProtocolBase
from sandbox_harness.common.db.media_models import MediaAuthorityBase
from sandbox_harness.common.db.models import Base
from sandbox_harness.common.db.ownership_models import OwnershipBase
from sandbox_harness.common.db.schema_conventions import (
    MUTABLE_AUDIT_TIMESTAMP_ADDITIONS,TABLE_PURPOSES,TIMESTAMP_EXEMPTIONS,
    apply_metadata_conventions)
from sandbox_harness.services.gpu_scheduler.repository import GPUBase


def test_every_fresh_table_and_column_is_documented_and_explicitly_named():
    timestamp_exemptions=set()
    mutable_tables={}
    for metadata in (Base.metadata,AccountBase.metadata,OwnershipBase.metadata,
                     MediaAuthorityBase.metadata,ProtocolBase.metadata,GPUBase.metadata):
        apply_metadata_conventions(metadata)
        for table in metadata.tables.values():
            mutable_tables[table.name]=table
            assert table.comment
            assert all(column.comment for column in table.columns)
            assert "持久化记录" not in table.comment
            assert all(not column.comment.endswith(" 字段") for column in table.columns)
            assert all("权威持久化值" not in column.comment for column in table.columns)
            assert table.primary_key.name and table.primary_key.name.startswith("pk_")
            assert all(constraint.name and constraint.name.startswith("uk_")
                for constraint in table.constraints if isinstance(constraint,UniqueConstraint))
            assert all(constraint.name and constraint.name.startswith("ck_")
                for constraint in table.constraints if isinstance(constraint,CheckConstraint))
            checked_columns={column.name for constraint in table.constraints
                if isinstance(constraint,CheckConstraint) for column in constraint.columns}
            assert all(column.name in checked_columns for column in table.columns
                if column.name in {"state","status","phase","kind","type"})
            assert all(index.name.startswith("idx_") for index in table.indexes)
            assert all(column.server_default is not None for column in table.columns
                if isinstance(column.type,DateTime) and not column.nullable and not column.primary_key)
            if "created_at" not in table.c or "updated_at" not in table.c:
                timestamp_exemptions.add(table.name)
            if "updated_at" in table.c:
                assert table.c.updated_at.onupdate is not None
    assert timestamp_exemptions==set(TIMESTAMP_EXEMPTIONS)
    assert set(mutable_tables)==set(TABLE_PURPOSES)
    assert all(reason.strip() for reason in TIMESTAMP_EXEMPTIONS.values())
    for table_name in MUTABLE_AUDIT_TIMESTAMP_ADDITIONS:
        table=mutable_tables[table_name]
        assert {"created_at","updated_at"}<=set(table.c.keys())
