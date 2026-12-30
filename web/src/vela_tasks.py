"""Vela Task API v1. Run on your server with Python 3.9 or newer."""
import hashlib
import hmac
import json
import os
import secrets
import time
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None  # Never forward signed headers to a storage host.


def request(method, suffix="", *, params=None, payload=None, etag=None):
    base = os.environ["VELA_BASE_URL"].rstrip("/")
    appid = os.environ["VELA_APPID"]
    if urlsplit(base).scheme != "https":
        raise ValueError("VELA_BASE_URL requires HTTPS")
    path = "/internal/v1/tasks" + suffix
    pairs = sorted((quote(k, safe=""), quote(str(v), safe=""))
                   for k, v in (params or {}).items())
    query = "&".join(k + "=" + v for k, v in pairs)
    body = b"" if payload is None else json.dumps(
        payload, ensure_ascii=False, separators=(",", ":")).encode()
    mime = "" if payload is None else "application/json"
    digest = hashlib.sha256(body).hexdigest()
    stamp, nonce = str(int(time.time())), secrets.token_hex(16)
    canonical = "\n".join(["UPDREAM-TASK-V1", appid, stamp, nonce,
                           method.upper(), path, query, mime, digest])
    sign = hmac.new(os.environ["VELA_APPKEY"].encode(), canonical.encode(),
                    hashlib.sha256).hexdigest()
    headers = {"appid": appid, "timestamp": stamp, "nonce": nonce,
               "content-sha256": digest, "sign": sign}
    if mime:
        headers["Content-Type"] = mime
    if etag:
        headers["If-None-Match"] = etag
    req = Request(base + path + ("?" + query if query else ""),
                  data=body or None, headers=headers, method=method.upper())
    try:
        with build_opener(NoRedirect).open(req, timeout=30) as response:
            return response.status, response.headers, json.load(response)
    except HTTPError as error:
        with error:
            if error.code == 304:
                return 304, error.headers, {}
            raise RuntimeError(f"HTTP {error.code}, check request ID "
                               f"{error.headers.get('X-Request-ID', '-')}") from None


def main():
    user = {"extern_user_id": os.environ["VELA_USER_ID"]}
    if not os.getenv("VELA_REQUEST_ID"):
        _, _, catalog = request("GET", "/catalog", params=user)
        print("Catalog OK. Max priority:", catalog["max_priority"])
        return
    _, _, task = request("POST", payload={
        **user, "message": "用一句话说明什么是幂等性。",
        "idempotency_key": os.environ["VELA_REQUEST_ID"]})
    path = "/" + task["task_id"]
    print("Task:", task["task_id"])
    etag = None
    for _ in range(60):
        code, headers, snapshot = request("GET", path, params=user, etag=etag)
        if code == 200:
            etag = headers.get("ETag")
            status = snapshot["status"]
            print(status)
            if status in {"SUCCEEDED", "FAILED", "CANCELLED"}:
                _, _, result = request("GET", path + "/result", params=user)
                print("Artifacts:", len(result.get("artifacts", [])))
                return result
            if status in {"ACTION_REQUIRED", "PAUSED"}:
                return snapshot  # Hand off to your application's UI.
        delay = (snapshot.get("retry_after_ms") or snapshot.get("poll_after_ms")
                 or headers.get("X-Task-Poll-After-Ms") or 2000)
        time.sleep(max(1, int(delay) / 1000))
    print("Polling stopped. Resume with the same request ID and input.")


if __name__ == "__main__":
    main()
