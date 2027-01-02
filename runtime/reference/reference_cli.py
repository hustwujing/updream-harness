"""Material Gateway client included only in the opt-in Runtime Code Bundle."""
import argparse
import json
import os
import re
from urllib.parse import urlsplit,parse_qs

import httpx

from sandbox_runtime.state import capability_token_file
from sandbox_runtime.tool_io import reference_failure


SOURCES=("web","bilibili","bilibili_opus","images","moegirl","bwiki","bilibili_web","bilibili_opus_web","douyin","xiaohongshu")


def video_identity(raw,page):
    if '://' in raw:
        url=urlsplit(raw)
        if (url.scheme!='https' or url.netloc not in {'www.bilibili.com','m.bilibili.com'}
                or not re.fullmatch(r'/video/[^/]+/?',url.path)):
            raise ValueError
        raw=url.path.rstrip('/').split('/')[-1]
        parts=parse_qs(url.query,keep_blank_values=True,max_num_fields=32).get('p')
        if parts:
            if len(parts)!=1 or not re.fullmatch('[1-9][0-9]{0,4}',parts[0]):
                raise ValueError
            if page is not None and int(parts[0])!=page:
                raise ValueError
            page=int(parts[0])
    if not re.fullmatch(r'(?:av[1-9][0-9]{0,17}|BV[0-9A-Za-z]{10})',raw):
        raise ValueError
    if page is not None and not 1<=page<=10000:
        raise ValueError
    return dict(video=raw,page=page or 1)


def public_reference_error(response):
    """Keep transport failures distinct from a stale selection or a conflicting search."""
    if response.status_code == 429:
        return "reference_rate_limited"
    allowed = {
        403: ("reference_source_disabled", "reference_video_rejected"),
        422: ("reference_video_part_missing", "reference_video_changed", "reference_video_invalid"),
        503: ("reference_video_unavailable",),
        409: ("reference_cursor_stale", "reference_request_conflict"),
    }
    if response.status_code in allowed and len(response.content) <= 1024:
        try:
            body = response.json()
        except (ValueError, RecursionError):
            return "reference_unavailable"
        if isinstance(body, dict) and body.get("detail") in allowed[response.status_code]:
            return body["detail"]
    return "reference_invalid_request" if response.status_code == 422 else "reference_unavailable"


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, json.dumps(reference_failure("reference", "reference_invalid_request"),
                               ensure_ascii=False) + "\n")


def main(argv=None):
    parser = Parser(description="Search the shared material catalog")
    parser.add_argument("--query", default="")
    parser.add_argument("--type", choices=("character", "blueprint", "squad", "style", "preset", "subtitle", "sound"), action="append")
    parser.add_argument("--limit", type=int, choices=range(1, 21), default=5)
    parser.add_argument("--cursor")
    parser.add_argument("--detail", nargs=3, metavar=("SNAPSHOT", "ITEM", "VERSION"))
    parser.add_argument("--prepare-import", metavar="MEMBER", help="Prepare a user confirmation for a detail member")
    parser.add_argument("--sources",action="store_true",help="List enabled external sources without submitting a query")
    parser.add_argument("--research",choices=SOURCES,help="Prepare an external search confirmation")
    parser.add_argument("--request-id", help="Stable identity of this search request")
    parser.add_argument('--video',help='Inspect a public Bilibili video ID or canonical URL')
    parser.add_argument('--page',type=int,help='One-based part number')
    parser.add_argument('--prepare-clip',nargs=3,type=int,metavar=('CID','START_MS','END_MS'))
    args = parser.parse_args(argv)
    if args.video and any((args.sources,args.research,args.query,args.detail,args.type,args.request_id,args.cursor,args.prepare_import)):
        parser.error('--video only accepts --page and --prepare-clip')
    if not args.video and (args.prepare_clip or args.page is not None):
        parser.error('--video is required')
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
    if args.video:
        try:data=video_identity(args.video,args.page)
        except ValueError:parser.error('Invalid video identity or part')
        route='/v1/references/video'
        if args.prepare_clip:
            cid,start,end=args.prepare_clip
            if cid<1 or start<0 or not 100<=end-start<=90000:
                parser.error('Invalid selected part or interval')
            data.update(cid=cid,start_ms=start,end_ms=end)
            route='/v1/references/clip'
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
    preparing = bool(args.prepare_import or args.research or args.prepare_clip)
    sent = False
    response = None
    uncertain = False
    try:
        token = capability_token_file().read_text().strip()
        endpoint = os.environ["HARNESS_GATEWAY_URL"].rstrip("/")
        headers={"Authorization":"Bearer "+token}
        if args.sources:
            response=httpx.get(endpoint+"/v1/references/sources",headers=headers,timeout=5,
                               trust_env=False,follow_redirects=False)
        else:
            sent = True
            response=httpx.post(endpoint+route,json=data,headers=headers,timeout=30 if args.video else 5,
                                trust_env=False,follow_redirects=False)
        response.raise_for_status()
        page = response.json()
        if args.sources:
            sources=page.get("sources") if isinstance(page,dict) else None
            if not isinstance(sources,list) or any(source not in SOURCES for source in sources):
                raise ValueError
            print(json.dumps({"sources":sources}))
            return 0
        if args.video and not args.prepare_clip:
            if not isinstance(page,dict) or not page.get('cid') or page.get('page')!=data['page']:
                raise ValueError
            print(json.dumps(page,ensure_ascii=False))
            return 0
        if args.prepare_import or args.research or args.prepare_clip:
            draft = page.get("draft") if isinstance(page, dict) else None
            if (not isinstance(draft, dict) or not isinstance(draft.get("id"), str)
                    or not re.fullmatch("[a-f0-9]{32}", draft["id"])
                    or draft.get("state") not in ("AWAITING_CONFIRMATION", "CONFIRMED", "REJECTED", "EXPIRED")):
                raise ValueError
            print(json.dumps({"draft_id":draft["id"],"state":draft["state"]}))
            return 0
        if not isinstance(page, dict) or not isinstance(page.get("media" if args.detail else "items"), list):
            raise ValueError
        print(json.dumps(page, ensure_ascii=False))
        return 0
    except httpx.HTTPStatusError as exc:
        code = public_reference_error(exc.response)
        uncertain = preparing and (exc.response.status_code in (408, 429) or exc.response.status_code >= 500)
    except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout, OSError):
        code = "reference_unavailable"
    except httpx.HTTPError:
        code = "reference_unavailable"
        uncertain = preparing and sent
    except (KeyError, ValueError, RecursionError):
        code = "reference_invalid_receipt" if response is not None else "reference_unavailable"
        uncertain = preparing and sent
    failure = reference_failure("reference", code, unknown=uncertain,
        status=response.status_code if response is not None else 0,
        request_id=response.headers.get("x-request-id", "") if response is not None else "")
    print(json.dumps(failure, ensure_ascii=False))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
