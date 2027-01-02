"""Media v4 -> v5. Preserve the complete lifecycle status on disk."""

from sqlalchemy import select, text
from sqlalchemy.schema import CreateTable, CreateIndex

from .domain_database import DomainDatabase, DomainIdentity, _table_shape
from .models import MediaBatchRow, canonical_digest


V4_DIGEST = {
    "postgresql": "71818137a2f59399d77afd4b3294bd63b349f94de5524a25a630b25175da5458",
    "sqlite": "5f376f6cdada7477d4624983725b67ee41fdc55b20a89d9c932aec043344e2de",
}
V5_DIGEST = {
    "postgresql": "266db87915d81eb06c82ac3646e58cfd80b4ede26952f59f86f5ab44a98c7d25",
    "sqlite": "7f7b22ca70774518924ab3cd239a08e49838af4faea05bca4871d646169e2cf7",
}


async def _verify_shape(connection, length, digest):
    tables = DomainDatabase.domain_tables("media")
    shape = {name: _table_shape(table, connection.dialect.name) for name, table in tables.items()}
    shape["media_batches"]["columns"]["status"][0]["length"] = length
    if canonical_digest(shape) != digest:
        raise RuntimeError("media_status_schema_unknown")
    await connection.run_sync(DomainDatabase.verify_shape, shape)


async def verify_media_status(connection):
    await _verify_shape(connection, 64, V5_DIGEST[connection.dialect.name])


async def widen_media_status(connection):
    dialect = connection.dialect.name
    expected = V4_DIGEST[dialect]
    if await connection.scalar(select(DomainIdentity.schema_digest)) != expected:
        raise RuntimeError("media_status_predecessor_unknown")
    await _verify_shape(connection, 20, expected)
    if dialect == "postgresql":
        await connection.execute(text("ALTER TABLE media_batches ALTER COLUMN status TYPE VARCHAR(64)"))
    else:
        # SQLite cannot alter a declared width. Copy by name inside BEGIN IMMEDIATE.
        table = MediaBatchRow.__table__
        await connection.execute(text("ALTER TABLE media_batches RENAME TO media_batches_v4"))
        await connection.execute(CreateTable(table))
        columns = ", ".join(column.name for column in table.columns)
        await connection.exec_driver_sql(
            f"INSERT INTO media_batches ({columns}) SELECT {columns} FROM media_batches_v4")
        await connection.execute(text("DROP TABLE media_batches_v4"))
        for index in table.indexes:
            await connection.execute(CreateIndex(index))
    await connection.execute(text(
        "UPDATE media_batches SET status='waiting_thread_resume' WHERE status='waiting_resume'"))
