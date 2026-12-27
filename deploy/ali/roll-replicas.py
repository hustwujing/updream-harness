"""Roll one selected Ali HTTP service without overlapping nginx failure windows."""
import argparse
import fcntl
import json
import re
import subprocess
import time
import urllib.request
from pathlib import Path


ROOT = Path("/data/wujing02/sandbox-harness-platform-parallel-ali")
SERVICES = {"api": (24767, "/api/health"), "task-client": (24768, "/health")}
HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def quarantine_seconds(config, base):
    values = []
    for port in (base, base + 2):
        matches = re.findall(rf"^\s*server 127\.0\.0\.1:{port} [^;]*?fail_timeout=(\d+)s;", config, re.M)
        if len(matches) != 1:
            raise RuntimeError("nginx_replica_failure_window_unknown")
        values.append(int(matches[0]))
    return max(values) + 1


def health(port, path):
    try:
        with HTTP.open(f"http://127.0.0.1:{port}{path}", timeout=3) as response:
            body = json.loads(response.read(65536))
        if body.get("status") == "ok" and body["instance"]["count"] == 2:
            return body["instance"]["index"]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def pid(unit):
    return int(subprocess.check_output(["systemctl", "show", "-p", "MainPID", "--value", unit]))


def wait_ready(service, index, digest, grace, old_pid=None):
    base, path = SERVICES[service]
    unit = f"sandbox-harness-parallel-ali-{service}-{index}.service"
    proxy = "/sandbox-harness-platform-parallel-ali" + ("/task-client" if service == "task-client" else "") + path
    deadline = time.monotonic() + 100
    stable_since = current = None
    while time.monotonic() < deadline:
        process = pid(unit)
        ready = process > 1 and process != old_pid
        if ready and digest is not None:
            try:
                env = Path(f"/proc/{process}/environ").read_bytes().split(b"\0")
                ready = f"SANDBOX_HARNESS_RELEASE_DIGEST={digest}".encode() in env
            except OSError:
                ready = False
        if not ready or health(base + index * 2, path) != index:
            stable_since = current = None
        elif current != process:
            stable_since, current = time.monotonic(), process
        elif time.monotonic() - stable_since >= grace and health(80, proxy) == index:
            print(service, index, process, "ready through nginx", flush=True)
            return
        time.sleep(1)
    raise RuntimeError(f"replica_unavailable_{service}_{index}")


def roll(service, check_only=False):
    base, path = SERVICES[service]
    config = ROOT / "deploy/nginx-upstreams-ali.conf"
    installed = Path("/etc/nginx/conf.d/sandbox-harness-parallel-ali-upstreams.conf")
    if installed.read_bytes() != config.read_bytes():
        raise RuntimeError("nginx_upstream_config_mismatch")
    grace = quarantine_seconds(config.read_text(), base)
    descriptor = ROOT / ".data/service-current" / (service + ".json")
    digest = json.loads(descriptor.read_bytes())["digest"]
    if not check_only:
        # Ensure the peer is eligible before taking the first replica down.
        wait_ready(service, 1, None, grace)
    for index in (0, 1):
        old_pid = None
        if not check_only:
            if (health(base + (1 - index) * 2, path) != 1 - index
                    or json.loads(descriptor.read_bytes())["digest"] != digest):
                raise RuntimeError("replica_peer_or_selection_changed")
            unit = f"sandbox-harness-parallel-ali-{service}-{index}.service"
            old_pid = pid(unit)
            if old_pid < 2:
                raise RuntimeError("replica_not_running")
            subprocess.run(["systemctl", "kill", "--kill-who=main", "--signal=SIGKILL", unit], check=True)
        wait_ready(service, index, digest, grace, old_pid)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("service", choices=SERVICES)
    parser.add_argument("--check-only", action="store_true")
    args = parser.parse_args()
    with (ROOT / "deploy/nginx-upstreams-ali.conf").open() as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.service == "api" and not args.check_only:
            subprocess.run([ROOT/".venv/bin/python", ROOT/"deploy/ali/database_capacity.py"], check=True)
        roll(args.service, args.check_only)
