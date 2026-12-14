#!/usr/bin/env python3
"""Verify the FUSE dependency chain, optionally with a real non-root mount."""
from __future__ import annotations

import argparse
import ctypes.util
import errno
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import time


PAYLOAD=b"sandbox-fuse-probe\n"


def import_probe()->None:
    if not ctypes.util.find_library("fuse"):
        raise RuntimeError("libfuse2_unavailable")
    import fuse
    if not all(hasattr(fuse,name) for name in ("FUSE","FuseOSError","Operations")):
        raise RuntimeError("fusepy_contract_invalid")


def serve(mountpoint:str)->None:
    import fuse
    class Filesystem(fuse.Operations):
        def getattr(self,path,fh=None):
            timestamp=int(time.time())
            if path=="/":return {"st_mode":stat.S_IFDIR|0o755,"st_nlink":2,
                "st_ctime":timestamp,"st_mtime":timestamp,"st_atime":timestamp}
            if path=="/probe.txt":return {"st_mode":stat.S_IFREG|0o444,"st_nlink":1,
                "st_size":len(PAYLOAD),"st_ctime":timestamp,"st_mtime":timestamp,
                "st_atime":timestamp}
            raise fuse.FuseOSError(errno.ENOENT)
        def readdir(self,path,fh):return [".","..","probe.txt"]
        def open(self,path,flags):
            if path!="/probe.txt":raise fuse.FuseOSError(errno.ENOENT)
            if flags&3!=os.O_RDONLY:raise fuse.FuseOSError(errno.EACCES)
            return 0
        def read(self,path,size,offset,fh):return PAYLOAD[offset:offset+size]
    fuse.FUSE(Filesystem(),mountpoint,foreground=True,nothreads=True,fsname="sandbox-fuse-probe")


def mount_probe()->None:
    import_probe()
    fusermount=shutil.which("fusermount3") or shutil.which("fusermount")
    if not fusermount or not Path("/dev/fuse").exists():
        raise RuntimeError("fuse_mount_plumbing_unavailable")
    with tempfile.TemporaryDirectory(prefix="sandbox-fuse-probe-",dir="/workspace/tmp") as root:
        process=subprocess.Popen([sys.executable,__file__,"--serve",root],
            stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,text=True)
        try:
            deadline=time.monotonic()+10
            while time.monotonic()<deadline:
                if process.poll() is not None:
                    raise RuntimeError("fuse_probe_process_failed:"+(process.stderr.read()[-1000:]
                        if process.stderr else ""))
                if subprocess.run(["mountpoint","-q",root]).returncode==0:break
                time.sleep(.1)
            else:raise RuntimeError("fuse_probe_mount_timeout")
            if (Path(root)/"probe.txt").read_bytes()!=PAYLOAD:
                raise RuntimeError("fuse_probe_read_mismatch")
        finally:
            subprocess.run([fusermount,"-u",root],capture_output=True)
            process.terminate()
            try:process.wait(5)
            except subprocess.TimeoutExpired:process.kill();process.wait(5)


def main()->None:
    parser=argparse.ArgumentParser();parser.add_argument("--import-only",action="store_true")
    parser.add_argument("--mount",action="store_true");parser.add_argument("--serve")
    args=parser.parse_args()
    if args.serve:serve(args.serve)
    elif args.mount:mount_probe();print("fuse mount ok")
    elif args.import_only:import_probe();print("fuse import ok")
    else:parser.error("one probe mode is required")


if __name__=="__main__":main()
