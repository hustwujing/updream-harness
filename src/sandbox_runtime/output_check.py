"""Local advisory check before a file-only child closes its native session."""
from __future__ import annotations

import json
import mimetypes
import os
import stat
from pathlib import Path


def _manifest(path):
    # Read no file other than a bounded regular manifest. No path supplied by
    # the manifest is opened; it must point into the validated inventory.
    descriptor=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(descriptor,"rb") as stream:
        info=os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or info.st_size>1024*1024:
            raise ValueError("invalid_manifest")
        raw=stream.read(1024*1024+1)
    if len(raw)>1024*1024:raise ValueError("invalid_manifest")
    value=json.loads(raw)
    if not isinstance(value,dict) or not isinstance(value.get("outputs"),list):
        raise ValueError("invalid_manifest")
    return value["outputs"]


def check_outputs(root:Path,contracts):
    """Return only bounded failure facts. Host still verifies bytes and grants."""
    roles={item.artifact_role:item for item in contracts}
    if not roles:return None
    if root.is_symlink():return "Use the original output directory, not a link."
    files={}
    for path in root.rglob("*"):
        if path==root/".sandbox-output-batch":continue
        info=path.lstat()
        if stat.S_ISDIR(info.st_mode):continue
        if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1:
            return "Use only independent regular files in outputs."
        files[path.relative_to(root).as_posix()]=info.st_size
        if len(files)>50000:return "Too many output files."
    manifest='job-output-manifest.json'
    if manifest in files:
        files.pop(manifest)
        try:rows=_manifest(root/manifest)
        except (OSError,ValueError,RecursionError):
            return "Fix the output manifest JSON and its outputs array."
    elif len(roles)==1:
        rows=[dict(path=path,artifact_role=next(iter(roles)),position=i)
              for i,path in enumerate(sorted(files))]
    else:
        return "Multiple roles require job-output-manifest.json."
    counts={role:[] for role in roles}
    paths=set()
    for row in rows:
        if not isinstance(row,dict):return "Each manifest entry must be an object."
        path=row.get('path')
        role=row.get('artifact_role')
        position=row.get('position',0)
        if not isinstance(path,str) or path not in files or path in paths:
            return "Each manifest path must match one distinct existing output file."
        if not isinstance(role,str) or role not in roles or type(position) is not int:
            return "Fix the manifest role or integer position."
        paths.add(path)
        contract=roles[role]
        size=files[path]
        if size>contract.max_item_bytes or (not size and "nonempty" in contract.validators):
            return f"Check file size for role {role}."
        mime=mimetypes.guess_type(path)[0]
        if mime and contract.mime_patterns and not any(
                pattern in {mime,"*/*","*"} or pattern==mime.split("/")[0]+"/*"
                for pattern in contract.mime_patterns):
            return f"Verify the file format and extension for role {role}."
        counts[role].append((position,size))
    for role,items in counts.items():
        contract=roles[role]
        if not contract.min_items<=len(items)<=contract.max_items:
            return f"Role {role} expects {contract.min_items}..{contract.max_items} files; found {len(items)}."
        if sorted(pos for pos,_ in items)!=list(range(len(items))):
            return f"Use consecutive positions starting at zero for role {role}."
        if sum(size for _,size in items)>contract.max_total_bytes:
            return f"Reduce total file size for role {role}."
    return None
