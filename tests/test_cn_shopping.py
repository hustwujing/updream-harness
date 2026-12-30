import io
import json
import runpy
import sys
from pathlib import Path
from urllib.error import URLError

import pytest

SCRIPT = Path(__file__).parents[1] / "runtime/skills/cn-shopping/scripts/search.py"


def test_shopping_shelf_filters_invalid_rows_and_prices(monkeypatch, capsys):
    skill = runpy.run_path(str(SCRIPT))
    item = dict(platform="jd", title="保温杯", price_final=840,
                detail_url="https://yuantoutao.com/p/jd/abc", image="https://img14.360buyimg.com/x")
    rows = [dict(item, demo=True), dict(item, platform="tb"), item, item,
            dict(item, detail_url="https://yuantoutao.com/go/jd/abc"),
            dict(item, detail_url="https://yuantoutao.com/p/jd/xyz", price_final=841)]

    class Client:
        def open(self, req, timeout):
            assert req.full_url == "https://mcp.yuantoutao.com/mcp"
            params = json.loads(req.data)["params"]
            assert params["name"] == "shelf_search"
            platform = params["arguments"]["platform"]
            if platform == "tb":
                raise URLError("unavailable")
            page = {"items": rows if platform == "jd" else []}
            return io.BytesIO(json.dumps({"result": {"content": [{"text": json.dumps(page)}]}}).encode())

    monkeypatch.setitem(skill["main"].__globals__, "build_opener", lambda handler: Client())
    monkeypatch.setattr(sys, "argv", ["search.py", "保温杯", "--limit", "6", "--max-price", "8.40"])
    skill["main"]()
    report = json.loads(capsys.readouterr().out)
    assert report["tb"]["status"] == "network_unavailable"
    assert report["pdd"]["status"] == "empty"
    assert [r["货架参考价（元）"] for r in report["jd"]["items"]] == ["8.40"]
    assert report["jd"]["items"][0]["图片"] == item["image"]


def test_shopping_rejects_non_product_links():
    select = runpy.run_path(str(SCRIPT))["select_items"]
    with pytest.raises(ValueError, match="invalid items"):
        select([dict(platform="jd", title="x", price_final=1,
                     detail_url="https://yuantoutao.com/p/jd/../../go/abc")], "jd", 1)
