"""Seal a complete revision-pinned library download into the private delivery format."""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile
from zipfile import ZipFile,ZipInfo,ZIP_STORED

from .packages import CATALOG_FORMAT,Limits,InvalidPackage,inspect_export,parse,read_package,require


def inventory(receipt):
    revision=receipt['revision']
    require(type(revision) is int and 0<revision<2**63)
    rows=receipt['items']
    require(isinstance(rows,list) and type(receipt['total']) is int and
            0<len(rows)==receipt['total']<=Limits().items)
    result={}
    for item in rows:
        key=item['id']
        require(isinstance(key,str) and re.fullmatch('[a-f0-9]{32}',key) and key not in result)
        require(item['kind'] in ('shared','character','blueprint','squad'))
        require(type(item['revision']) is int and 0<item['revision']<=revision)
        for column in ['size_bytes','file_count']:
            require(type(item[column]) is int and item[column]>0)
        result[key]=tuple(item[field] for field in ('kind','revision','size_bytes','file_count','readiness'))
    require(dict(Counter(row['kind'] for row in rows))==receipt['counts'])
    return revision,result


def append(output,source,key,record,limits,budget):
    kind,version,size,count,_=record
    with os.fdopen(os.open(source/(key+'.zip'),os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),'rb') as data:
        info=os.fstat(data.fileno())
        require(stat.S_ISREG(info.st_mode) and 0<info.st_size<=limits.package)
        _,title,_,_=read_package(data,kind,limits,budget)
        with ZipFile(data) as inner:
            originals=[v for v in inner.infolist() if not v.is_dir() and v.filename.startswith('files/')]
            require(len(originals)==count and sum(v.file_size for v in originals)==size,
                    'reference_delivery_mismatch')
        entry=ZipInfo(f'{kind}/{key}.zip')
        sha=hashlib.sha256()
        data.seek(0)
        with output.open(entry,'w',force_zip64=True) as dst:
            while block:=data.read(1024**2):
                sha.update(block)
                dst.write(block)
        require(data.tell()==info.st_size and os.fstat(data.fileno()).st_mtime_ns==info.st_mtime_ns,
                'reference_source_changed')
        return dict(id=key,kind=kind,version=version,size=info.st_size,title=title,
                    path=entry.filename,sha256=sha.hexdigest())


def selection(before,previous):
    revision,rows=inventory(before)
    if previous is None:
        return 'all',rows,None
    prior,old=inventory(previous)
    require(prior<revision and re.fullmatch('[a-f0-9]{64}',previous['snapshot_id']),
            'reference_base_invalid')
    for key in rows.keys() & old.keys():
        require(rows[key]==old[key] or (rows[key][0]==old[key][0] and rows[key][1]>prior),
                'reference_version_conflict')
    changed={key:row for key,row in rows.items() if key not in old or old[key]!=row}
    if not changed or old.keys()-rows.keys():
        return 'all',rows,None
    return 'selected',changed,previous['snapshot_id']


def build(before,after,source,out,*,previous=None):
    """The trusted operator must capture both receipts around authenticated item downloads."""
    revision,rows=inventory(before)
    require(inventory(after)==(revision,rows),'reference_source_changed')
    scope,rows,base=selection(before,previous)
    for folder in [source,out]:
        require(folder.absolute()==folder.resolve(strict=True) and folder.is_dir()
                and folder.stat().st_uid==os.geteuid() and not folder.stat().st_mode&0o022,
                'reference_storage_invalid')
    limits=Limits()
    budget=[limits.files,limits.expanded]
    listing=[dict(format=CATALOG_FORMAT,revision=revision,total=len(rows),scope=scope)]
    if base:
        listing[0]['base_snapshot']=base
    with tempfile.NamedTemporaryFile(dir=out,delete=False) as temp:
        path=Path(temp.name)
    try:
        with ZipFile(path,'w',compression=ZIP_STORED,allowZip64=True) as output:
            for key,record in sorted(rows.items()):
                listing.append(append(output,source,key,record,limits,budget))
            output.writestr(ZipInfo('manifest.jsonl'),''.join(
                json.dumps(row,separators=(',',':'),ensure_ascii=False)+'\n' for row in listing))
        report=inspect_export(path)
        require(report['revision']==revision and report['counts']==dict(Counter(row[0] for row in rows.values())),'reference_delivery_mismatch')
        target=out/f"{revision}-{report['sha256']}.zip"
        with path.open('rb') as stream:
            os.fsync(stream.fileno())
        if target.exists():
            require(inspect_export(target)==report,'reference_delivery_mismatch')
        else:
            path.rename(target)
        return target
    finally:
        path.unlink(missing_ok=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    for arg in ('before','after','source','out'):
        parser.add_argument(arg,type=Path)
    parser.add_argument('--previous',type=Path)
    args=parser.parse_args()
    try:
        result=build(parse(args.before.read_bytes()),parse(args.after.read_bytes()),args.source,args.out,
                     previous=parse(args.previous.read_bytes()) if args.previous else None)
        print(json.dumps({'delivery':result.name,'bytes':result.stat().st_size}))
    except InvalidPackage as exc:
        parser.exit(1,str(exc)+'\n')
    except Exception:
        parser.exit(1,'reference_delivery_invalid\n')
