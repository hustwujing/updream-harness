"""Run against locally built frpc-new and frps-new in the working directory."""
import os
import secrets
import signal
import socket
import subprocess
import tempfile
import threading
import time
from pathlib import Path


def echo(listener):
    while True:
        conn, _ = listener.accept()
        with conn:
            conn.sendall(conn.recv(64))


def check(port):
    deadline = time.monotonic() + 25
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1) as conn:
                conn.sendall(b"ok")
                if conn.recv(2) == b"ok":
                    return
        except OSError:
            pass
        time.sleep(0.2)
    raise RuntimeError("forwarding failed")


def run(folder):
    sockets = [socket.socket() for _ in range(3)]
    for sock in sockets:
        sock.bind(("127.0.0.1", 0))
    control, public, origin = [sock.getsockname()[1] for sock in sockets]
    sockets[2].listen()
    threading.Thread(target=echo, args=(sockets[2],), daemon=True).start()
    common = f'''auth.token = "{secrets.token_hex(32)}"
auth.additionalScopes = ["HeartBeats", "NewWorkConns"]
transport.tcpMux = false
'''
    server = common + f'''bindAddr = "127.0.0.1"
bindPort = {control}
transport.tls.force = true
transport.heartbeatTimeout = 6
'''
    client = common + f'''serverAddr = "127.0.0.1"
serverPort = {control}
loginFailExit = false
transport.poolCount = 3
transport.heartbeatInterval = 1
transport.heartbeatTimeout = 4
[[proxies]]
name = "test"
type = "tcp"
localIP = "127.0.0.1"
localPort = {origin}
remotePort = {public}
'''
    sockets[0].close()
    sockets[1].close()
    processes = []
    try:
        for role, config in (("frps", server), ("frpc", client)):
            path = folder / (role + ".toml")
            path.write_text(config)
            with (folder / role).open("wb") as log:
                processes.append(subprocess.Popen(
                    ["./" + role + "-new", "-c", str(path)],
                    stdout=log, stderr=subprocess.STDOUT))
        check(public)
        processes[0].send_signal(signal.SIGSTOP)
        time.sleep(7)
        assert b"heartbeat timeout" in (folder / "frpc").read_bytes()
        start = time.monotonic()
        processes[0].send_signal(signal.SIGCONT)
        check(public)
        print("Recovered in %.2fs after resume" % (time.monotonic() - start))
    finally:
        for process in processes:
            process.kill()
            process.wait()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir=os.getcwd()) as directory:
        run(Path(directory))
