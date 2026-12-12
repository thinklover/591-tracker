"""暫時的診斷：比對 591 金門縣列表與資料庫的順序，並找出 591「最新」排序的參數。"""
from __future__ import annotations

import re
import time

from .db import pg_connect
from .fetch import Client
from .listings import SOURCES, parse_list
from urllib.parse import urlencode


def main() -> int:
    client = Client()
    html = client.fetch_html("https://rent.591.com.tw/list?region=25")
    print("591 頁面中的 sort 值：", sorted(set(re.findall(r"sort=([a-z_]+)", html)))[:30])
    for m in sorted(set(re.findall(r'["\']?(?:key|value|sort)["\']?\s*:\s*"([a-z]+_(?:desc|asc))"', html)))[:30]:
        print("  候選：", m)
    for m in re.finditer(r"最新", html):
        print("  「最新」附近：", repr(html[max(0, m.start() - 150):m.start() + 60]))
        break
    conn = pg_connect()
    for source in SOURCES:
        print(f"\n===== {source} =====")
        for sort in ["posttime_desc", None]:
            time.sleep(2)
            base, params = SOURCES[source]
            q = {**params, "region": 25, **({"sort": sort} if sort else {})}
            url = f"{base}?{urlencode(q)}"
            rows, total = parse_list(source, client.fetch_html(url), 25)
            print(f"-- 591 sort={sort} total={total}  {url}")
            for r in rows[:8]:
                print(f"   {r['listing_id']}  {r['updated_text'] or '':10} {r['title'][:30]}")
        with conn.cursor() as cur:
            cur.execute("select listing_id, updated_text, title, first_seen_at, last_seen_at from listings "
                        "where source=%s and region=25 order by last_seen_at desc, first_seen_at desc, listing_id desc "
                        "limit 8", (source,))
            print("-- 我們網站（最新更新）")
            for lid, upd, title, fs, ls in cur.fetchall():
                print(f"   {lid}  {upd or '':10} {title[:30]}  last_seen={ls:%H:%M:%S.%f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
