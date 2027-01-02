"""Material Gateway client included only in the opt-in Runtime Code Bundle."""
import argparse
import json
import os

import httpx

from sandbox_runtime.state import capability_token_file


SOURCES=("web","bilibili","bilibili_opus","images","moegirl","bwiki","bilibili_web","bilibili_opus_web","douyin","xiaohongshu")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Search the shared material catalog")
    parser.add_argument("--query", default="")
    parser.add_argument("--type", choices=("character", "blueprint", "squad", "style", "preset", "subtitle", "sound"), action="append")
    parser.add_argument("--limit", type=int, choices=range(1, 21), default=5)
    parser.add_argument("--cursor")
    parser.add_argument("--detail", nargs=3, metavar=("SNAPSHOT", "ITEM", "VERSION"))
    parser.add_argument("--prepare-import", metavar="MEMBER", help="Prepare a user confirmation for a detail member")
    parser.add_argument("--sources",action="store_true",help="List enabled external sources without submitting a query")
    parser.add_argument("--research",choices=SOURCES,help="Prepare an external search confirmation")
    parser.add_argument("--request-id", help="Stable identity of this search request")
    args = parser.parse_args(argv)
    if args.sources and any((args.research,args.detail,args.query,args.type,args.cursor,args.request_id,args.prepare_import)):
        parser.error("--sources cannot be combined with a query")
    if args.research and (args.detail or args.type or args.cursor or not args.query.strip() or not args.request_id):
        parser.error("External search requires --query and --request-id only")
    if args.prepare_import and not args.detail:
        parser.error("--prepare-import requires --detail")
    data = {"query": args.query, "limit": args.limit, "cursor": args.cursor}
    if args.type:
        data["types"] = list(dict.fromkeys(args.type))
    if len(args.query) > 200 or len(args.cursor or "") > 128:
        parser.error("Invalid query or cursor length")
    route = "/v1/references/search"
    if args.detail:
        snapshot, item, version = args.detail
        if not version.isascii() or not version.isdigit() or len(version)>19:
            parser.error("Invalid version")
        route = "/v1/references/resolve"
        data = dict(snapshot_id=snapshot, item_id=item, version=int(version))
    if args.prepare_import:
        route = "/v1/references/import"
        data["member_id"] = args.prepare_import
    if args.research:
        route = "/v1/references/discover"
        data = dict(request_id=args.request_id,source=args.research,query=args.query,limit=args.limit)
    try:
        token = capability_token_file().read_text().strip()
        endpoint = os.environ["HARNESS_GATEWAY_URL"].rstrip("/")
        headers={"Authorization":"Bearer "+token}
        if args.sources:
            response=httpx.get(endpoint+"/v1/references/sources",headers=headers,timeout=5,
                               trust_env=False,follow_redirects=False)
        else:
            response=httpx.post(endpoint+route,json=data,headers=headers,timeout=5,
                                trust_env=False,follow_redirects=False)
        response.raise_for_status()
        page = response.json()
        if args.sources:
            sources=page.get("sources") if isinstance(page,dict) else None
            if not isinstance(sources,list) or any(source not in SOURCES for source in sources):
                raise ValueError
            print(json.dumps({"sources":sources}))
            return 0
        if args.prepare_import or args.research:
            draft = page.get("draft") if isinstance(page, dict) else None
            if not isinstance(draft, dict) or not draft.get("id"):
                raise ValueError
            print(json.dumps({"draft_id":draft["id"],"state":draft["state"]}))
            return 0
        if not isinstance(page, dict) or not isinstance(page.get("media" if args.detail else "items"), list):
            raise ValueError
        print(json.dumps(page, ensure_ascii=False))
        return 0
    except httpx.HTTPStatusError as exc:
        code = {409: "reference_cursor_stale", 422: "reference_invalid_request"}.get(
            exc.response.status_code, "reference_unavailable")
        if args.research and exc.response.status_code in (403,409):
            code="reference_source_disabled" if exc.response.status_code==403 else "reference_request_conflict"
    except (KeyError, OSError, ValueError, httpx.HTTPError):
        code = "reference_unavailable"
    print(json.dumps({"error_code": code}))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
