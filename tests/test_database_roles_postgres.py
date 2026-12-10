import os,uuid

import asyncpg
import pytest
from sqlalchemy.engine import make_url


async def test_postgres_owner_and_runtime_role_boundary():
    value=os.getenv("PARALLEL_TEST_POSTGRES_ADMIN_URL")
    if not value:pytest.skip("disposable PostgreSQL admin URL is not configured")
    parsed=make_url(value);suffix=uuid.uuid4().hex[:10]
    owner="shp_owner_"+suffix;runtime="shp_runtime_"+suffix;database="shp_roles_"+suffix
    admin=await asyncpg.connect(parsed.set(drivername="postgresql").render_as_string(
        hide_password=False))
    try:
        await admin.execute(f'CREATE ROLE "{owner}" LOGIN PASSWORD \'owner-secret\'')
        await admin.execute(f'CREATE ROLE "{runtime}" LOGIN PASSWORD \'runtime-secret\'')
        await admin.execute(f'CREATE DATABASE "{database}" OWNER "{owner}"')
        owner_db=await asyncpg.connect(host=parsed.host,port=parsed.port,user=owner,
            password="owner-secret",database=database)
        try:
            await owner_db.execute('CREATE TABLE records(id integer primary key)')
            await owner_db.execute(f'GRANT USAGE ON SCHEMA public TO "{runtime}"')
            await owner_db.execute(f'GRANT SELECT,INSERT,UPDATE,DELETE ON records TO "{runtime}"')
        finally:await owner_db.close()
        runtime_db=await asyncpg.connect(host=parsed.host,port=parsed.port,user=runtime,
            password="runtime-secret",database=database)
        try:
            await runtime_db.execute('INSERT INTO records VALUES (1)')
            assert await runtime_db.fetchval('SELECT count(*) FROM records')==1
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await runtime_db.execute('CREATE TABLE forbidden(id integer)')
        finally:await runtime_db.close()
    finally:
        await admin.execute(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)')
        await admin.execute(f'DROP ROLE IF EXISTS "{runtime}"')
        await admin.execute(f'DROP ROLE IF EXISTS "{owner}"')
        await admin.close()
