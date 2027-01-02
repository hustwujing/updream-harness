"""Operator-side snapshot staging. No input or database paths are accepted over HTTP."""
import argparse
import asyncio
import json
import io
from zipfile import ZipFile

from PIL import Image, ImageOps
import os
import re
import stat
from pathlib import Path

import asyncpg

from sandbox_harness.common.configuration.reference_switch import ReferenceSwitch
from sandbox_harness.common.storage.objects import ObjectStore
from . import originals
from .details import describe_package, shared_entries, media_id
from .packages import inspect_export, InvalidPackage, require
from .repository import Catalog, migrate


def thumbnail(objects,raw,entry,thumbnails):
    key=entry["id"]
    try:
        with Image.open(io.BytesIO(raw),formats=['JPEG','PNG','WEBP']) as image:
            if image.width*image.height>16_777_216:
                return
            image.thumbnail((384,384))
            preview=ImageOps.exif_transpose(image).convert('RGB')
            preview.info.clear()
            output=io.BytesIO()
            preview.save(output,format='JPEG',quality=80)
    except (Image.DecompressionBombError,ValueError,OSError,SyntaxError):
        return
    if output.tell()<=256*1024:
        thumbnails[key]=objects.put(output.getvalue())[0]
        entry['preview']=True


def previews(objects,path,item):
    thumbnails={}
    indexed={m['id']:m for m in item['details']['media']}
    with ZipFile(path) as package:
        for member in package.infolist():
            key=media_id(item['sha256'],member.filename)
            entry=indexed.get(key)
            if not entry or entry['format'] not in ('png','jpg','jpeg','webp'):
                continue
            if member.file_size>16*1024**2 or len(thumbnails)>=12:
                continue
            thumbnail(objects,package.read(member),entry,thumbnails)
    return thumbnails


def stage(archive, root, *, permit=lambda:True):
    root = root.absolute()
    require(root.resolve() == root, "reference_storage_invalid")
    objects = ObjectStore(root)
    require(not root.stat().st_mode & 0o077, "reference_storage_invalid")
    items = []
    pending=[]

    def store(path, item):
        require(permit(),"reference_disabled")
        try:
            item['details'] = {}
            item['previews'] = {}
            if item['kind'] != 'shared':
                with path.open('rb') as source:
                    item['details'] = describe_package(source, item['kind'], item['sha256'])
                item['previews']=previews(objects,path,item)
            if item['kind']=='character':
                pending.append((len(items),list(originals.references(path))))
            size = path.stat().st_size
            ref, _ = objects.put_file(path, digest=item["sha256"], size=size)
            # A full streamed read verifies the stored bytes before publication.
            for _ in objects.iter_bytes(ref, maximum=size):
                pass
        except InvalidPackage:
            raise
        except (ValueError, OSError):
            raise InvalidPackage("reference_storage_corrupt") from None
        item['source_item_id']=item['item_id']
        items.append(item)
        if item['kind']=='shared':
            items.extend(shared_entries(path,item))

    report = inspect_export(archive, on_verified=store)
    report.update(originals.materialize(objects,items,pending,permit,thumbnail))
    return report, items


def deliveries(inbox):
    require(inbox.is_absolute() and inbox.resolve(strict=True)==inbox,'reference_inbox_invalid')
    info=inbox.lstat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid in (0,os.geteuid()) and not info.st_mode&0o022,
            'reference_inbox_invalid')
    candidates={}
    for path in inbox.iterdir():
        if not path.name.endswith('.zip'):
            continue
        match=re.fullmatch(r'(0|[1-9][0-9]{0,18})-([0-9a-f]{64})\.zip',path.name)
        require(match is not None,'reference_delivery_name')
        revision=int(match[1])
        require(revision<2**63 and revision not in candidates,'reference_delivery_revision')
        entry=path.lstat()
        require(stat.S_ISREG(entry.st_mode) and entry.st_nlink==1 and entry.st_uid in (0,os.geteuid())
                and not entry.st_mode&0o022,'reference_delivery_invalid')
        candidates[revision]=(match[2],path)
        require(len(candidates)<=10000,'reference_delivery_limit')
    return sorted(candidates.items())


async def receive(db,inbox,root,*,permit):
    """One bounded pass. Only this connection owns the session lock while staging."""
    require(permit(),'reference_disabled')
    if not await db.fetchval('SELECT pg_try_advisory_lock(67540412)'):
        return {'busy':True,'activated':0}
    try:
        files=await asyncio.to_thread(deliveries,inbox)
        known={v['id']:v['revision'] for v in await db.fetch(
            'SELECT id,revision FROM reference_snapshots WHERE id=ANY($1::text[])',
            [digest for _,(digest,_) in files])}
        pending=[]
        for revision,(digest,path) in files:
            if digest in known:
                require(known[digest]==revision,'reference_delivery_revision')
            else:
                pending.append((revision,digest,path))
        activated=0
        for revision,digest,path in pending[:32]:
            require(permit(),'reference_disabled')
            report,items=await asyncio.to_thread(stage,path,root,permit=permit)
            require(report['sha256']==digest and report['revision']==revision,'reference_delivery_mismatch')
            activated+=int(await Catalog(db).activate(digest,revision,report['scope'],items,permit=permit,origin=report['origin'],
                                                     base_snapshot=report['base_snapshot']))
        return {'busy':False,'activated':activated,'remaining':max(0,len(pending)-32)}
    finally:
        await db.execute('SELECT pg_advisory_unlock(67540412)')


async def execute(command, archive, version=None):
    switch=ReferenceSwitch()
    if command in ('publish','receive','index-names') and not switch.permits("activate"):
        if command=='receive':
            return {'disabled':True,'activated':0}
        raise InvalidPackage("reference_disabled")
    key="MIGRATION" if command=="migrate" else "IMPORT"
    dsn=os.environ.get("SANDBOX_HARNESS_REFERENCE_"+key+"_DATABASE_URL","")
    if not dsn.startswith(("postgresql://","postgresql+asyncpg://")):
        raise InvalidPackage("reference_database_invalid")
    if command in ('publish','receive'):
        root=Path(os.environ.get("SANDBOX_HARNESS_REFERENCE_OBJECT_ROOT",""))
        require(root.is_absolute() and archive is not None,"reference_storage_invalid")
    if command=="publish":
        report,items=await asyncio.to_thread(stage,archive,root,permit=switch.enabled)
    db=await asyncpg.connect(dsn.replace("postgresql+asyncpg://","postgresql://"),timeout=5,command_timeout=30)
    try:
        if command=="migrate":
            await migrate(db)
            return {"schema":"reference-v1"}
        if command=='index-names':
            return {'added':await Catalog(db).index_names(permit=switch.enabled)}
        if command=='receive':
            return await receive(db,archive,root,permit=switch.enabled)
        if command=='revoke':
            return {'changed':await Catalog(db).revoke(str(archive),version)}
        report["activated"]=await Catalog(db).activate(report["sha256"], report["revision"],
                                                      report["scope"],items,permit=switch.enabled,origin=report["origin"],
                                                      base_snapshot=report["base_snapshot"])
        return report
    finally:
        await db.close()


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    actions=parser.add_subparsers(dest='command',required=True)
    actions.add_parser('migrate')
    actions.add_parser('index-names')
    for action in ('publish','receive'):
        actions.add_parser(action).add_argument('archive',type=Path)
    revoke=actions.add_parser('revoke')
    revoke.add_argument('source_id')
    revoke.add_argument('through_version',type=int)
    args=parser.parse_args()
    try:
        print(json.dumps(asyncio.run(execute(args.command,getattr(args,'archive',getattr(args,'source_id',None)),
                                              getattr(args,'through_version',None)))))
    except InvalidPackage as exc:
        parser.exit(1,str(exc)+"\n")
    except Exception:
        parser.exit(1,"reference_sync_failed\n")
