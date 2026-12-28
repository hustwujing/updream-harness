"""Separate root-held schema owners from runtime DML roles."""
from __future__ import annotations

import asyncio
import os
from pathlib import Path
import pwd
import re
import secrets
from urllib.parse import quote,unquote,urlsplit

import asyncpg
from dotenv import dotenv_values


ROOT=Path(__file__).resolve().parents[2]
CONFIG=ROOT/".data/config"
PLATFORM_ENV=CONFIG/"platform.env"
ADMIN_ENV=CONFIG/"database-admin.env"
MIGRATION_ENV=CONFIG/"database-migration.env"
DOMAINS=("accounts","core","media","sites","gpu")


def _identifier(value):
    if not re.fullmatch(r"[a-z][a-z0-9_]{2,62}",value):
        raise ValueError("database_identifier_invalid")
    return '"'+value+'"'


def _connection(value):
    parsed=urlsplit(str(value).replace("postgresql+asyncpg://","postgresql://",1))
    if (parsed.scheme!="postgresql" or parsed.hostname!="127.0.0.1" or parsed.port!=28433
            or not parsed.username or parsed.password is None or not parsed.path.strip("/")):
        raise ValueError("database_connection_invalid")
    return {"host":parsed.hostname,"port":parsed.port,"user":unquote(parsed.username),
        "password":unquote(parsed.password),"database":parsed.path.strip("/")}


def _url(role,password,database):
    return ("postgresql+asyncpg://"+quote(role,safe="")+":"+quote(password,safe="")+
        "@127.0.0.1:28433/"+database)


def _atomic_environment(path,values,uid,gid):
    temporary=path.with_suffix(path.suffix+".tmp")
    temporary.write_text("".join(f"{key}={value}\n" for key,value in values.items()))
    temporary.chmod(0o600);os.chown(temporary,uid,gid);os.replace(temporary,path)


async def harden():
    if ROOT!=Path("/data/wujing02/sandbox-harness-platform-parallel-ali").resolve() or os.geteuid()!=0:
        raise RuntimeError("database_role_hardening_context_invalid")
    platform_source=PLATFORM_ENV.read_text();platform=dotenv_values(PLATFORM_ENV)
    admin_values=dotenv_values(ADMIN_ENV) if ADMIN_ENV.exists() else {}
    admin_url=admin_values.get("SANDBOX_HARNESS_ADMIN_DATABASE_URL") or platform.get(
        "SANDBOX_HARNESS_ADMIN_DATABASE_URL")
    admin=_connection(admin_url)
    previous=dotenv_values(MIGRATION_ENV) if MIGRATION_ENV.exists() else {}
    migration_urls={};passwords={}
    for domain in DOMAINS:
        key=f"SANDBOX_HARNESS_{domain.upper()}_MIGRATION_DATABASE_URL"
        passwords[domain]=(_connection(previous[key])["password"] if previous.get(key)
            else secrets.token_urlsafe(32))
        migration_urls[key]=_url(f"sandbox_harness_ali_{domain}_owner",passwords[domain],
            f"sandbox_harness_ali_{domain}")
    maintenance=await asyncpg.connect(**admin)
    try:
        for domain in DOMAINS:
            runtime=f"sandbox_harness_ali_{domain}"
            owner=runtime+"_owner";database=runtime
            encoded=passwords[domain].replace("'","''")
            exists=await maintenance.fetchval("SELECT 1 FROM pg_roles WHERE rolname=$1",owner)
            if exists:
                await maintenance.execute(f"ALTER ROLE {_identifier(owner)} WITH LOGIN "
                    f"NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT PASSWORD '{encoded}'")
            else:
                await maintenance.execute(f"CREATE ROLE {_identifier(owner)} LOGIN "
                    f"NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT PASSWORD '{encoded}'")
            await maintenance.execute(f"ALTER DATABASE {_identifier(database)} OWNER TO "
                f"{_identifier(owner)}")
            await maintenance.execute(f"REVOKE ALL ON DATABASE {_identifier(database)} FROM "
                f"{_identifier(runtime)}")
            await maintenance.execute(f"GRANT CONNECT ON DATABASE {_identifier(database)} TO "
                f"{_identifier(runtime)}")
            target={**admin,"database":database};connection=await asyncpg.connect(**target)
            try:
                await connection.execute(f"REASSIGN OWNED BY {_identifier(runtime)} TO "
                    f"{_identifier(owner)}")
                await connection.execute(f"ALTER SCHEMA public OWNER TO {_identifier(owner)}")
                await connection.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
                await connection.execute(f"REVOKE ALL ON SCHEMA public FROM {_identifier(runtime)}")
                await connection.execute(f"GRANT USAGE ON SCHEMA public TO {_identifier(runtime)}")
                await connection.execute(f"REVOKE ALL ON ALL TABLES IN SCHEMA public FROM "
                    f"{_identifier(runtime)}")
                await connection.execute(f"GRANT SELECT,INSERT,UPDATE,DELETE ON ALL TABLES IN "
                    f"SCHEMA public TO {_identifier(runtime)}")
                await connection.execute(f"REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM "
                    f"{_identifier(runtime)}")
                await connection.execute(f"GRANT USAGE,SELECT,UPDATE ON ALL SEQUENCES IN SCHEMA "
                    f"public TO {_identifier(runtime)}")
                await connection.execute(f"ALTER DEFAULT PRIVILEGES FOR ROLE {_identifier(owner)} "
                    f"IN SCHEMA public GRANT SELECT,INSERT,UPDATE,DELETE ON TABLES TO "
                    f"{_identifier(runtime)}")
                await connection.execute(f"ALTER DEFAULT PRIVILEGES FOR ROLE {_identifier(owner)} "
                    f"IN SCHEMA public GRANT USAGE,SELECT,UPDATE ON SEQUENCES TO "
                    f"{_identifier(runtime)}")
            finally:await connection.close()
    finally:await maintenance.close()
    root_uid=root_gid=0
    _atomic_environment(ADMIN_ENV,{"SANDBOX_HARNESS_ADMIN_DATABASE_URL":admin_url},root_uid,root_gid)
    _atomic_environment(MIGRATION_ENV,migration_urls,root_uid,root_gid)
    service=pwd.getpwnam("sandbox-harness")
    retained="".join(line for line in platform_source.splitlines(keepends=True)
        if not line.startswith("SANDBOX_HARNESS_ADMIN_DATABASE_URL="))
    temporary=PLATFORM_ENV.with_suffix(".env.tmp");temporary.write_text(retained)
    temporary.chmod(0o600);os.chown(temporary,service.pw_uid,service.pw_gid)
    os.replace(temporary,PLATFORM_ENV)


if __name__=="__main__":
    asyncio.run(harden());print("hardened database runtime roles")
