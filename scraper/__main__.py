"""591 爬蟲進入點：python -m scraper [--dry-run] [--pages N|auto] [--source rent|business]

預設 auto：一頁一頁往下抓，抓到「上次成功執行之前就更新過」的物件就停，最多 MAX_PAGES 頁。
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from datetime import datetime, timezone

from .db import open_store
from .listings import SOURCES, age_minutes, page_url, parse_page
from .mcp_client import MCPClient

MCP_URL = "https://scrapling.use.tw/mcp"
PAGE_DELAY = 2  # 每頁間隔秒數，避免對 591 造成負擔
MAX_PAGES = 15  # auto 模式的上限
WINDOW_BUFFER = 10  # 分鐘；多往回抓一點，避免排程延遲或時間文字誤差而漏抓
DEFAULT_WINDOW = 70  # 分鐘；找不到上次成功執行時（首次執行、dry run）


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def pages_arg(v: str) -> int | None:
    """回傳固定頁數；auto 回傳 None。"""
    if v == "auto":
        return None
    n = int(v)
    if not 1 <= n <= 50:
        raise argparse.ArgumentTypeError("頁數需介於 1–50")
    return n


def scrape(client: MCPClient, source: str, pages: int | None, window: int,
           counts: dict, errors: list[str]) -> list[dict]:
    """pages 為 None 時自動決定頁數：該頁最後一筆的更新時間超過 window 分鐘就停。"""
    rows: dict[int, dict] = {}
    failed = 0
    for page in range(1, (pages or MAX_PAGES) + 1):
        if page > 1:
            time.sleep(PAGE_DELAY)
        url = page_url(source, page)
        try:
            page_rows = parse_page(source, client.fetch_html(url))
        except Exception as e:
            errors.append(f"{source} 第 {page} 頁：{type(e).__name__}: {e}"[:500])
            counts[source][str(page)] = 0
            print(f"::error::{errors[-1]}", file=sys.stderr)
            failed += 1
            if pages is None and failed >= 2:  # 連續失敗多半是被擋，不要一直打
                break
            continue
        failed = 0
        counts[source][str(page)] = len(page_rows)
        for r in page_rows:
            rows.setdefault(r["listing_id"], r)
        age = age_minutes(page_rows[-1]["updated_text"])
        print(f"[{source}] 第 {page} 頁：{len(page_rows)} 筆，最後一筆 {page_rows[-1]['updated_text'] or '?'}  {url}",
              flush=True)
        if pages is None and (age is None or age >= window):
            break
    else:
        if pages is None:
            print(f"::warning::[{source}] 已達 {MAX_PAGES} 頁上限，可能有漏抓", file=sys.stderr)
    return list(rows.values())


def show_sample(rows: list[dict], n: int = 3) -> None:
    for r in rows[:n]:
        print(f"    {r['listing_id']} | {r['title']} | {r['price']} {r['price_unit']} | {r['kind']} | "
              f"{r['area_ping']}坪 | {r['floor']} | {r['address']} | {r['updated_text']}")


def main() -> int:
    ap = argparse.ArgumentParser(prog="scraper")
    ap.add_argument("--dry-run", action="store_true", help="只印出解析結果，不寫入 Supabase")
    ap.add_argument("--pages", type=pages_arg, default=os.environ.get("PAGES") or "auto",
                    help="每個來源的頁數，或 auto（預設）")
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
    window = DEFAULT_WINDOW
    if store:
        last = store.last_success_started_at()
        if last:
            since = (datetime.now(timezone.utc) - datetime.fromisoformat(last)).total_seconds() / 60
            window = int(since) + WINDOW_BUFFER
        print(f"往回抓 {window} 分鐘內更新的物件" if args.pages is None else f"每個來源固定抓 {args.pages} 頁",
              flush=True)
        run_id = store.start_run({"started_at": now(), "status": "running",
                                  "trigger": os.environ.get("SCRAPE_TRIGGER") or "local"})

    sources = args.source or list(SOURCES)
    counts: dict = {s: {} for s in sources}
    errors: list[str] = []
    try:
        client = MCPClient(os.environ.get("SCRAPLING_MCP_URL") or MCP_URL, token)
        for source in sources:
            rows = scrape(client, source, args.pages, window, counts, errors)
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
