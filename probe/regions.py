"""一次性：逐一嘗試 region=1..30，從頁面標題與第一筆物件地址判斷是哪個縣市。"""
import re
import sys
import time

sys.path.insert(0, ".")
from scraper.fetch import Client, FetchError  # noqa: E402
from scraper.listings import parse_page  # noqa: E402

c = Client(retries=2)
for source, base in (("rent", "https://rent.591.com.tw/list?sort=posttime_desc&region="),
                     ("business", "https://business.591.com.tw/list?type=1&kind=5&sort=posttime_desc&region=")):
    for rid in range(1, 31):
        url = base + str(rid)
        try:
            html = c.fetch_html(url)
        except FetchError as e:
            print(f"{source}\t{rid}\tERROR\t{e}")
            continue
        title = re.search(r"<title>(.*?)</title>", html, re.S)
        try:
            rows = parse_page(source, html)
        except Exception as e:  # noqa: BLE001
            rows = []
            print(f"{source}\t{rid}\tparse error {e}")
        addrs = [r.get("address") or "" for r in rows[:3]]
        print(f"{source}\t{rid}\t{len(rows)}\t{(title.group(1).strip() if title else '')[:40]}\t{' | '.join(addrs)}", flush=True)
        time.sleep(1.5)
