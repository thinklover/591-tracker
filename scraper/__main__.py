"""591 爬蟲進入點：python -m scraper [--dry-run] [--pages N] [--source rent|business]"""
from __future__ import annotations

import argparse
import os
import sys
import time
from datetime import datetime, timezone

from .db import open_store
from .listings import SOURCES, page_url, parse_page
from .mcp_client import MCPClient

MCP_URL = "https://scrapling.use.tw/mcp"
PAGE_DELAY = 2  # 每頁間隔秒數，避免對 591 造成負擔


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def positive(v: str) -> int:
    n = int(v)
    if not 1 <= n <= 50:
        raise argparse.ArgumentTypeError("頁數需介於 1–50")
    return n


def scrape(client: MCPClient, source: str, pages: int, counts: dict, errors: list[str]) -> list[dict]:
    rows: dict[int, dict] = {}
    for page in range(1, pages + 1):
        url = page_url(source, page)
        try:
            page_rows = parse_page(source, client.fetch_html(url))
        except Exception as e:
            errors.append(f"{source} 第 {page} 頁：{type(e).__name__}: {e}"[:500])
            counts[source][str(page)] = 0
            print(f"::error::{errors[-1]}", file=sys.stderr)
        else:
            counts[source][str(page)] = len(page_rows)
            for r in page_rows:
                rows.setdefault(r["listing_id"], r)
            print(f"[{source}] 第 {page} 頁：{len(page_rows)} 筆  {url}", flush=True)
        time.sleep(PAGE_DELAY)
    return list(rows.values())


def show_sample(rows: list[dict], n: int = 3) -> None:
    for r in rows[:n]:
        print(f"    {r['listing_id']} | {r['title']} | {r['price']} {r['price_unit']} | {r['kind']} | "
              f"{r['area_ping']}坪 | {r['floor']} | {r['address']} | {r['updated_text']}")


def main() -> int:
    ap = argparse.ArgumentParser(prog="scraper")
    ap.add_argument("--dry-run", action="store_true", help="只印出解析結果，不寫入 Supabase")
    ap.add_argument("--pages", type=positive, default=os.environ.get("PAGES") or "3", help="每個來源的頁數")
    ap.add_argument("--source", choices=list(SOURCES), action="append", help="只跑指定來源（可重複）")
    args = ap.parse_args()

    token = os.environ.get("SCRAPLING_MCP_TOKEN")
    if not token:
        print("缺少環境變數 SCRAPLING_MCP_TOKEN", file=sys.stderr)
        return 2

    store = None if args.dry_run else open_store()
    if store is None and not args.dry_run:
        print("::warning::未設定 Supabase 憑證，改以 dry run 執行")

    run_id = None
    if store:
        run_id = store.start_run({"started_at": now(), "status": "running",
                                  "trigger": os.environ.get("SCRAPE_TRIGGER") or "local"})

    sources = args.source or list(SOURCES)
    counts: dict = {s: {} for s in sources}
    errors: list[str] = []
    try:
        client = MCPClient(os.environ.get("SCRAPLING_MCP_URL") or MCP_URL, token)
        for source in sources:
            rows = scrape(client, source, args.pages, counts, errors)
            counts[source]["unique"] = len(rows)
            if store and rows:
                # 591 由新到舊；反過來寫入，最新的物件 first_seen_at 才會最大，網站排序才不會顛倒
                store.upsert(rows[::-1])
            print(f"[{source}] 不重複合計 {len(rows)} 筆" + ("，已寫入" if store and rows else ""))
            if store is None:
                show_sample(rows)
    except BaseException as e:
        errors.append(f"{type(e).__name__}: {e}"[:500])
        print(f"::error::{errors[-1]}", file=sys.stderr)
        if not isinstance(e, Exception):
            raise
    finally:
        if store:
            store.finish_run(run_id, {
                "finished_at": now(),
                "status": "failed" if errors else "success",
                "counts": counts,
                "error": "\n".join(errors)[:2000] or None,
            })
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
