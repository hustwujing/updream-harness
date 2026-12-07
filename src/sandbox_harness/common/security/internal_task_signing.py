"""V1 request signing for the internal task API."""
import hashlib
import hmac
import re
from datetime import datetime, timezone
import time
from urllib.parse import quote_from_bytes, unquote_to_bytes


SIGNATURE_WINDOW = 300
HEX_DIGEST = re.compile(r"[0-9a-f]{64}")
NONCE = re.compile(r"[A-Za-z0-9_-]{16,96}")


def canonical_query(raw):
    if not raw:
        return b""
    rows=[]
    for field in raw.decode("ascii").split("&"):
        key, separator, value = field.partition("=")
        encode=lambda item:quote_from_bytes(unquote_to_bytes(item),safe="-_.~")
        rows.append((encode(key), encode(value if separator else "")))
    return "&".join(f"{key}={value}" for key,value in sorted(rows)).encode()


def sign_internal_task_request(secret, *, appid, timestamp, nonce, method, path, query,
                               content_type, body_sha256):
    signing_bytes = b"\n".join((b"UPDREAM-TASK-V1", appid.encode(), timestamp.encode(),
        nonce.encode(), method.upper().encode(), path, canonical_query(query), content_type.encode(),
        body_sha256.encode()))
    return hmac.new(secret.encode(), signing_bytes, hashlib.sha256).hexdigest()


async def verify_internal_task_request(store, clients, request):
    appid = request.headers.get("appid", "")
    sign = request.headers.get("sign", "")
    stamp = request.headers.get("timestamp", "")
    nonce = request.headers.get("nonce", "")
    digest = request.headers.get("content-sha256", "")
    secret = clients.get(appid, {}).get("appkey", "")
    if (len(appid) > 64 or len(secret) < 32 or not re.fullmatch(r"[0-9]{10}", stamp)
            or not NONCE.fullmatch(nonce) or not HEX_DIGEST.fullmatch(digest)
            or not HEX_DIGEST.fullmatch(sign)):
        raise ValueError("task_signature_invalid")
    issued = int(stamp)
    if abs(time.time() - issued) >= SIGNATURE_WINDOW:
        raise ValueError("task_signature_expired")
    expected = sign_internal_task_request(secret, appid=appid, timestamp=stamp, nonce=nonce,
        method=request.method, path=request.scope["raw_path"], query=request.scope["query_string"],
        content_type=request.headers.get("content-type", "").strip(), body_sha256=digest)
    if not hmac.compare_digest(expected, sign):
        raise ValueError("task_signature_invalid")
    if request.method.upper() not in {"GET","HEAD","OPTIONS"}:
        expires = datetime.fromtimestamp(issued + SIGNATURE_WINDOW + 1, tz=timezone.utc)
        if not await store.claim_internal_task_nonce(appid, nonce, expires):
            raise ValueError("task_signature_replayed")
    return appid, digest
