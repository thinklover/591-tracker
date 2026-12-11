"""一次性：從 591 列表頁的 __NUXT__ 找出縣市清單（id 與名稱）。"""
import json
import sys

sys.path.insert(0, ".")
from scraper.fetch import Client  # noqa: E402
from scraper.nuxt import parse_nuxt  # noqa: E402

CITY = ("市", "縣")


def walk(o, path="$"):
    if isinstance(o, list):
        items = [x for x in o if isinstance(x, dict)]
        named = [x for x in items if any(isinstance(v, str) and v.endswith(CITY) and len(v) <= 4 for v in x.values())]
        if len(named) >= 15:
            yield path, items
        for i, x in enumerate(o):
            yield from walk(x, f"{path}[{i}]")
    elif isinstance(o, dict):
        for k, v in o.items():
            yield from walk(v, f"{path}.{k}")


c = Client()
for url in ("https://rent.591.com.tw/list?region=1&sort=posttime_desc",
            "https://business.591.com.tw/list?type=1&region=1&kind=5&sort=posttime_desc"):
    data = parse_nuxt(c.fetch_html(url))
    print("=====", url)
    seen = set()
    for path, items in walk(data):
        sig = json.dumps([{k: v for k, v in x.items() if not isinstance(v, (list, dict))} for x in items],
                         ensure_ascii=False)
        if sig in seen:
            continue
        seen.add(sig)
        print("---", path, len(items))
        for x in items:
            print(json.dumps({k: v for k, v in x.items() if not isinstance(v, (list, dict))}, ensure_ascii=False))
