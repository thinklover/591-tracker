"""暫時的診斷工具：重抓「無法解析」的詳情頁，存下原始 HTML 與錯誤原因。"""
from __future__ import annotations

import json
import os
import re
import time
from collections import Counter

from .db import pg_connect
from .detail import parse_detail
from .fetch import Client
from .nuxt import parse_nuxt

OUT = "diag"


def main() -> int:
    os.makedirs(OUT, exist_ok=True)
    conn = pg_connect()
    with conn.cursor() as cur:
        cur.execute("select status, count(*) from listing_details group by 1 order by 1")
        print("詳情狀態：", cur.fetchall())
        cur.execute("select l.region, l.source, count(*) filter (where d.listing_id is null), count(*) "
                    "from listings l left join listing_details d using (source, listing_id) group by 1, 2 order by 1, 2")
        for row in cur.fetchall():
            print("縣市 %s %-8s 沒詳情 %4d / 共 %4d" % row)
        cur.execute("select d.error, count(*) from listing_details d where d.status in ('error','gone') "
                    "group by 1 order by 2 desc limit 20")
        for e, n in cur.fetchall():
            print(f"{n:4d}  {e}")
        cur.execute("select l.source, l.listing_id, l.url, l.kind, l.region from listing_details d "
                    "join listings l using (source, listing_id) where d.status = 'error' "
                    "order by d.fetched_at desc limit 3")
        rows = cur.fetchall()
    client = Client()
    why = Counter()
    for source, lid, url, kind, region in rows:
        time.sleep(2)
        try:
            html = client.fetch_html(url)
        except Exception as e:
            print(f"{source} {lid} {kind} 抓取失敗：{e}")
            why["fetch"] += 1
            continue
        open(f"{OUT}/{source}-{lid}.html", "w").write(html)
        try:
            parse_detail(source, html)
            print(f"{source} {lid} {kind} r{region} 現在可以解析了")
            why["ok-now"] += 1
            continue
        except Exception as e:
            msg = f"{type(e).__name__}: {e}"
        keys = []
        try:
            nuxt = parse_nuxt(html)
            data = nuxt.get("data") or []
            for blk in (data if isinstance(data, list) else [data]):
                if isinstance(blk, dict):
                    keys.append(sorted(blk.keys())[:30])
            json.dump(nuxt, open(f"{OUT}/{source}-{lid}.json", "w"), ensure_ascii=False, default=str)
        except Exception as e:
            keys = [f"nuxt 失敗 {e}"]
        mm = re.search(r"window\.__NUXT__\s*=\s*\(function\(([^)]*)\)", html)
        if mm:
            print("   after-params:", repr(html[mm.end():mm.end() + 400]))
        title = re.search(r"<title>(.*?)</title>", html, re.S)
        print(f"{source} {lid} {kind} r{region} {url}\n   {msg[:200]}\n   title={title and title[1].strip()[:80]!r}\n   keys={keys}")
        why[msg[:60]] += 1
    print("統計：", dict(why))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
