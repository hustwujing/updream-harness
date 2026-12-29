"""Single-host active/passive process admission, independent of GPU allocation."""
import errno
import os
from pathlib import Path
import socket
import sys
import time

EXCLUSIVE={"gpu-scheduler","controlled-worker","image-inference"}


def acquire(name):
    # An abstract address is released by the kernel even after SIGKILL.
    guard=socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM)
    while True:
        try:
            guard.bind("\0"+name)
            return guard
        except OSError as exc:
            if exc.errno!=errno.EADDRINUSE:
                guard.close()
                raise
            time.sleep(.25)


def main(component):
    service=component.removesuffix("-1")
    if service not in EXCLUSIVE:
        raise ValueError("unknown_standby_component")
    guard=acquire("sandbox-harness-parallel-ali."+service)
    guard.set_inheritable(True)
    launcher=Path(__file__).with_name("run-service.sh")
    os.execv("/bin/bash",["bash",str(launcher),component,"active"])


if __name__=="__main__":
    main(sys.argv[1])
