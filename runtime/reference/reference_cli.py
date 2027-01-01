"""Read-only Gateway client included only in the opt-in Runtime Code Bundle."""
import argparse
import json
import os

import httpx

from sandbox_runtime.state import capability_token_file


def main(argv=None):
    parser = argparse.ArgumentParser(description="Search the shared material catalog")
    parser.add_argument("--query", default="")
    parser.add_argument("--type", choices=("character", "blueprint", "squad"), action="append")
    parser.add_argument("--limit", type=int, choices=range(1, 21), default=5)
    parser.add_argument("--cursor")
    args = parser.parse_args(argv)
    data = {"query": args.query, "limit": args.limit, "cursor": args.cursor}
    if args.type:
        data["types"] = list(dict.fromkeys(args.type))
    if len(args.query) > 200 or len(args.cursor or "") > 128:
        parser.error("Invalid query or cursor length")
    try:
        token = capability_token_file().read_text().strip()
        endpoint = os.environ["HARNESS_GATEWAY_URL"].rstrip("/")
        response = httpx.post(endpoint + "/v1/references/search", json=data,
                              headers={"Authorization": "Bearer " + token},
                              timeout=5, trust_env=False, follow_redirects=False)
        response.raise_for_status()
        page = response.json()
        if not isinstance(page, dict) or not isinstance(page.get("items"), list):
            raise ValueError
        print(json.dumps(page, ensure_ascii=False))
        return 0
    except httpx.HTTPStatusError as exc:
        code = {409: "reference_cursor_stale", 422: "reference_invalid_request"}.get(
            exc.response.status_code, "reference_unavailable")
    except (KeyError, OSError, ValueError, httpx.HTTPError):
        code = "reference_unavailable"
    print(json.dumps({"error_code": code}))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
