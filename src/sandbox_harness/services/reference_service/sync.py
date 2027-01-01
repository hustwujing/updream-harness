"""Operator-side snapshot staging. No input or database paths are accepted over HTTP."""
import argparse
import asyncio
import json
import os
from pathlib import Path

import asyncpg

from sandbox_harness.common.configuration.reference_switch import ReferenceSwitch
from sandbox_harness.common.storage.objects import ObjectStore
from .packages import inspect_export, InvalidPackage, require
from .repository import Catalog, migrate


def stage(archive, root):
    root = root.absolute()
    require(root.resolve() == root, "reference_storage_invalid")
    objects = ObjectStore(root)
    require(not root.stat().st_mode & 0o077, "reference_storage_invalid")
    items = []

    def store(path, item):
        try:
            size = path.stat().st_size
            ref, _ = objects.put_file(path, digest=item["sha256"], size=size)
            # A full streamed read verifies the stored bytes before publication.
            for _ in objects.iter_bytes(ref, maximum=size):
                pass
        except (ValueError, OSError):
            raise InvalidPackage("reference_storage_corrupt") from None
        items.append(item)

    report = inspect_export(archive, on_verified=store)
    return report, items


async def execute(command, archive):
    switch=ReferenceSwitch()
    if command=="publish" and not switch.permits("activate"):
        raise InvalidPackage("reference_disabled")
    key="MIGRATION" if command=="migrate" else "IMPORT"
    dsn=os.environ.get("SANDBOX_HARNESS_REFERENCE_"+key+"_DATABASE_URL","")
    if not dsn.startswith(("postgresql://","postgresql+asyncpg://")):
        raise InvalidPackage("reference_database_invalid")
    if command=="publish":
        root=Path(os.environ.get("SANDBOX_HARNESS_REFERENCE_OBJECT_ROOT",""))
        require(root.is_absolute() and archive is not None,"reference_storage_invalid")
        report,items=await asyncio.to_thread(stage,archive,root)
    db=await asyncpg.connect(dsn.replace("postgresql+asyncpg://","postgresql://"),timeout=5,command_timeout=30)
    try:
        if command=="migrate":
            await migrate(db)
            return {"schema":"reference-v1"}
        report["activated"]=await Catalog(db).activate(report["sha256"], report["revision"],
                                                      report["scope"],items,permit=switch.enabled)
        return report
    finally:
        await db.close()


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("command",choices=("migrate","publish"))
    parser.add_argument("archive",type=Path,nargs="?")
    args=parser.parse_args()
    try:
        print(json.dumps(asyncio.run(execute(args.command,args.archive))))
    except InvalidPackage as exc:
        parser.exit(1,str(exc)+"\n")
    except Exception:
        parser.exit(1,"reference_sync_failed\n")
