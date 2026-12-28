"""Tag synthetic threads from trusted local runners only."""
import hashlib
import os
from pathlib import Path
import stat


def record(thread, category):
    if category not in {"smoke","acceptance","fault"}:
        raise ValueError("unknown traffic category")
    root=Path(__file__).resolve().parents[1]/".data"
    if os.geteuid()!=0:
        return  # Unprivileged test runs remain unattributed.
    info=root.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid or info.st_mode&0o022:
        raise PermissionError("unsafe registry directory")
    fd=os.open(root/"tool-traffic.tsv",os.O_WRONLY|os.O_APPEND|os.O_CREAT|os.O_NOFOLLOW|os.O_NONBLOCK,0o644)
    try:
        info=os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid or info.st_mode&0o022 or info.st_nlink!=1:
            raise PermissionError("unsafe traffic registry")
        digest=hashlib.sha256(thread.encode()).hexdigest()
        os.write(fd,f"{digest}\t{category}\n".encode())
    finally:
        os.close(fd)
