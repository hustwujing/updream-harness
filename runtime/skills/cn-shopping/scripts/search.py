"""Python 3.9+ read-only YuanToutao shelf lookup. No credentials or installation."""
import argparse
import json
import re
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler

PLATFORMS = {"tb": "淘宝/天猫", "jd": "京东", "pdd": "拼多多"}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def search(query, platform, limit):
    args = {"query": query, "platform": platform, "page_size": limit}
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "shelf_search", "arguments": args}}
    req = Request("https://mcp.yuantoutao.com/mcp", data=json.dumps(body).encode(),
                  headers={"Content-Type": "application/json",
                           "Accept": "application/json, text/event-stream"})
    with build_opener(NoRedirect).open(req, timeout=15) as response:
        raw = response.read(4_000_001)
    if len(raw) > 4_000_000:
        raise ValueError("oversize")
    result = json.loads(raw)["result"]
    if result.get("isError"):
        raise ValueError("service error")
    page = json.loads(result["content"][0]["text"])
    if page.get("demo") or not isinstance(page["items"], list):
        raise ValueError("invalid result")
    return select_items(page["items"], platform, limit)


def select_items(rows, platform, limit):
    items = []
    seen = set()
    for row in rows[:limit]:
        if row.get("demo") or row.get("platform") != platform:
            continue
        link = row.get("detail_url") or ""
        if link in seen or not re.fullmatch(
                rf"https://(?:www\.)?yuantoutao\.com/(?:p/)?{platform}/[A-Za-z0-9_-]+(?:\.html)?", link):
            continue
        price = row.get("price_final")
        if type(price) is not int or price <= 0 or not row.get("title"):
            continue
        seen.add(link)
        image = row.get("image") or ""
        parsed = urlsplit(image)
        if (parsed.scheme != "https" or parsed.username is not None or
                not (parsed.hostname or "").endswith((".alicdn.com", ".360buyimg.com", ".pddpic.com"))):
            image = None
        items.append({"平台": PLATFORMS[platform], "标题": row["title"],
                      "货架参考价（元）": str(Decimal(price).scaleb(-2)),
                      "图片": image, "详情页（含推广链接）": row["detail_url"]})
    if rows and not items:
        raise ValueError("invalid items")
    return items


def budget(value):
    try:
        return Decimal(value)
    except InvalidOperation as error:
        raise argparse.ArgumentTypeError("预算须为数字") from error


def main():
    parser = argparse.ArgumentParser(description="只读查询源头淘精选货架，查询词将发送到源头淘。")
    parser.add_argument("keyword")
    parser.add_argument("--platform", choices=list(PLATFORMS))
    parser.add_argument("--limit", type=int, choices=range(1, 21), default=5)
    parser.add_argument("--max-price", type=budget)
    args = parser.parse_args()
    query = args.keyword.strip()
    if not 1 <= len(query) <= 100:
        parser.error("关键词长度须为 1 到 100")
    cap = args.max_price
    if cap is not None and (not cap.is_finite() or cap <= 0):
        parser.error("预算须为正数")
    report = {}
    for key in ([args.platform] if args.platform else PLATFORMS):
        try:
            rows = search(query, key, args.limit)
            if cap is not None:
                rows = [row for row in rows if Decimal(row["货架参考价（元）"]) <= cap]
            report[key] = {"status": "ok" if rows else "empty", "items": rows}
        except HTTPError as error:
            report[key] = {"status": "http_error", "code": error.code}
        except (URLError, OSError, HTTPException):
            report[key] = {"status": "network_unavailable"}
        except (KeyError, ValueError, TypeError, IndexError, AttributeError):
            report[key] = {"status": "invalid_response"}
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
