"""Read-only Ali PostgreSQL preflight. Runs before launch or a planned API roll."""
import argparse
import asyncio
import json
from pathlib import Path
import re
import subprocess
import sys

import asyncpg
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from sandbox_harness.common.configuration.config import ConnectionPoolSettings, Settings
from sandbox_harness.common.configuration.databases import SERVICE_DOMAINS

PREFIX = "SANDBOX_HARNESS_"
SERVICES = tuple(s for s, domains in SERVICE_DOMAINS.items() if domains and s != "account-admin")
SPECIAL = {"task-projector", "gpu-scheduler"}


def budget(service, env, modern):
    options = {name:env.get(PREFIX + name.upper(), field.default)
               for name, field in ConnectionPoolSettings.model_fields.items()}
    policy = ConnectionPoolSettings.model_validate(options)
    processes = int(env.get(PREFIX + "TASK_PROJECTION_PROCESSES", 4)) if service == "task-projector" else 1
    if not 1 <= processes <= 64:
        raise ValueError("invalid_process_count")
    if not modern and service == "gpu-scheduler":
        return 15  # SQLAlchemy QueuePool defaults in legacy releases.
    return processes * sum(sum(policy.pool_limits(service if modern else "", domain))
                           for domain in SERVICE_DOMAINS[service])


def modern_release(service, digest):
    if service not in SPECIAL:
        return True
    if not re.fullmatch('[0-9a-f]{64}', digest):
        raise ValueError("invalid_release_digest")
    release = ROOT / ".data/service-releases" / service / digest
    module, = release.glob("source/*/src/sandbox_harness/common/db/domain_database.py")
    versions = re.findall(r"^DATABASE_POOL_POLICY_VERSION = (.+)$",module.read_text(),re.M)
    if versions and versions != ["1"]:
        raise ValueError("unsupported_database_pool_policy")
    return bool(versions)


def running(unit):
    pid = int(subprocess.check_output(["systemctl","show","sandbox-harness-parallel-ali-"+unit,
                                      "-p","MainPID","--value"], text=True,timeout=5))
    if not pid:
        return None
    keep = {PREFIX + key.upper() for key in ConnectionPoolSettings.model_fields}
    keep.update({PREFIX+"TASK_PROJECTION_PROCESSES", PREFIX+"RELEASE_DIGEST", PREFIX+"SERVICE_INSTANCE_COUNT", PREFIX+"SERVICE_INSTANCE_INDEX"})
    values = {}
    for part in Path(f"/proc/{pid}/environ").read_bytes().split(b"\0"):
        key, _, value = part.partition(b"=")
        if key.decode(errors="ignore") in keep:
            values[key.decode()] = value.decode()
    if PREFIX+"RELEASE_DIGEST" not in values and b"standby.py" in Path(f"/proc/{pid}/cmdline").read_bytes():
        return None
    return values


def inventory(env, extra):
    totals = {}
    for service in SERVICES:
        selected = json.loads((ROOT/".data/service-current"/(service+".json")).read_text())
        target = budget(service, env, modern_release(service, selected["digest"]))
        units = [service]
        if service == "api":
            units = ["api-0", "api-1"]
        elif service in {"platform-worker","job-worker","allocation-worker","site-worker","media-worker"}:
            units = [service,service+"-1"]
        elif service == "sandbox-gateway":
            base = service+"-"+env[PREFIX+"BACKEND"]
            units = [base,base+"-1"]
        if service=="task-projector":
            active=0
            for unit in (service,service+"-1"):
                current=running(unit)
                if current is None:continue
                count=int(current.get(PREFIX+"SERVICE_INSTANCE_COUNT",1))
                index=int(current.get(PREFIX+"SERVICE_INSTANCE_INDEX",0))
                n=int(current.get(PREFIX+"TASK_PROJECTION_PROCESSES",4))
                if not 0<=index<count<=n:raise ValueError("invalid_projector_shard")
                cost=budget(service,current,modern_release(service,current[PREFIX+"RELEASE_DIGEST"]))
                active+=cost//n * len(range(index,n,count))
            totals[service]=max(target,active)+target*extra.count(service)
            continue
        if service in {"controlled-worker","gpu-scheduler"}:
            # Either unit can own the exclusive process. The waiting launcher
            # has no database connections. Count both if an old release overlaps.
            current=[v for unit in (service,service+"-1") if (v:=running(unit)) is not None]
            cost=sum(budget(service,v,modern_release(service,v[PREFIX+"RELEASE_DIGEST"])) for v in current)
            totals[service]=max(cost,target)+target*extra.count(service)
            continue
        total = target * extra.count(service)
        for unit in units:
            current = running(unit)
            active = 0 if current is None else budget(service, current,
                modern_release(service, current[PREFIX+"RELEASE_DIGEST"]))
            total += max(active, target)
        totals[service] = total
    return totals


async def database_limits(url):
    conn = await asyncpg.connect(url.replace('postgresql+asyncpg://','postgresql://',1),
        timeout=5, command_timeout=5, server_settings={"default_transaction_read_only":"on"})
    try:
        return await conn.fetchrow("""SELECT current_setting('max_connections')::int
          - current_setting('superuser_reserved_connections')::int
          - coalesce(current_setting('reserved_connections',true)::int,0) AS usable,
          (SELECT sum(numbackends) FROM pg_stat_database WHERE datid <> 0) AS connected""")
    finally:
        await conn.close(timeout=3)


def assess(totals, usable, connected, reserve):
    if reserve < 0 or usable <= 0:
        raise ValueError("invalid_reserve")
    peak = sum(totals.values())
    # The observer itself disconnects before service startup.
    margin = usable - reserve - max(peak, int(connected) - 1)
    return dict(services=totals, peak=peak, usable=usable, connected=int(connected),
                reserve=reserve, margin=margin, allowed=margin >= 0,
                warning=max(peak,connected) >= usable * .85)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--extra", action="append", choices=SERVICES, default=[],
                        help="additional concurrent service group, repeat for multiple groups")
    parser.add_argument('--reference',action='store_true',help='include the catalog pool and single importer')
    args = parser.parse_args()
    env = dotenv_values(ROOT/".data/config/platform.env", interpolate=False)
    totals = inventory(env, args.extra)
    if args.reference or running('reference-service') is not None:
        totals['reference-service']=2
        totals['reference-sync']=1
    limits = asyncio.run(database_limits(env[PREFIX+"CORE_DATABASE_URL"]))
    result = assess(totals, **limits, reserve=int(env.get(PREFIX+"DATABASE_DEPLOY_RESERVE",
                    Settings.model_fields["database_deploy_reserve"].default)))
    print(json.dumps(result, sort_keys=True))
    return 0 if result["allowed"] else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        print("database_capacity_unverified", type(error).__name__, file=sys.stderr)
        sys.exit(2)
