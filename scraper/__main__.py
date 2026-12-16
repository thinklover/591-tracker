"""591 爬蟲進入點：python -m scraper [--dry-run] [--pages N|auto] [--source rent|business]

預設 auto：一頁一頁往下抓，抓到「上次成功執行之前就更新過」的物件就停，最多 MAX_PAGES 頁。
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import time
from datetime import datetime, timezone

from .db import open_store
from .detail import DetailParseError, parse_detail
from .listings import SOURCES, EmptyPageError, age_minutes, page_url, parse_list
from .regions import REGIONS, resolve
from .fetch import Client, FetchError
from .nuxt import NuxtParseError

PAGE_DELAY = 2  # 每頁間隔秒數，避免對 591 造成負擔
EMPTY_RETRY_DELAY = 5  # 591 回空頁時，等幾秒重抓一次
MAX_PAGES = 15  # auto 模式的上限
WINDOW_BUFFER = 10  # 分鐘；多往回抓一點，避免排程延遲或時間文字誤差而漏抓
DEFAULT_WINDOW = 70  # 分鐘；找不到上次成功執行時（首次執行、dry run）
MAX_DETAILS = 150  # 每次執行最多抓幾筆詳情頁（新物件優先，其餘下次補齊）
MIN_REGION_DETAILS = 30
DETAIL_BATCH = 20  # 詳情爬蟲每輪每個縣市抓幾筆  # 多縣市分組時，每個縣市至少分到的詳情名額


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


def scrape(client, source: str, region: int, pages: int | None, window: int,
           counts: dict, errors: list[str]) -> list[dict]:
    """pages 為 None 時自動決定頁數：該頁最後一筆的更新時間超過 window 分鐘、或已到最後一頁就停。"""
    label = f"{REGIONS.get(region, region)} {source}"
    stat = counts.setdefault(str(region), {}).setdefault(source, {})
    rows: dict[int, dict] = {}
    failed = seen = 0
    for page in range(1, (pages or MAX_PAGES) + 1):
        if page > 1:
            time.sleep(PAGE_DELAY)
        url = page_url(source, region, page)
        try:
            try:
                page_rows, total = parse_list(source, client.fetch_html(url), region)
            except EmptyPageError:  # 591 偶爾回一頁空的，隔幾秒重抓通常就正常
                print(f"[{label}] 第 {page} 頁解析出 0 筆，{EMPTY_RETRY_DELAY} 秒後重抓", flush=True)
                time.sleep(EMPTY_RETRY_DELAY)
                page_rows, total = parse_list(source, client.fetch_html(url), region)
        except Exception as e:
            errors.append(f"{label} 第 {page} 頁：{type(e).__name__}: {e}"[:500])
            stat[str(page)] = 0
            print(f"::error::{errors[-1]}", file=sys.stderr)
            failed += 1
            if pages is None and failed >= 2:  # 連續失敗多半是被擋，不要一直打
                break
            continue
        failed = 0
        stat[str(page)] = len(page_rows)
        if not page_rows:
            print(f"[{label}] 目前沒有物件", flush=True)
            break
        seen += len(page_rows)
        for r in page_rows:
            rows.setdefault(r["listing_id"], r)
        age = age_minutes(page_rows[-1]["updated_text"])
        print(f"[{label}] 第 {page} 頁：{len(page_rows)} 筆，最後一筆 {page_rows[-1]['updated_text'] or '?'}  {url}",
              flush=True)
        if total >= 0 and seen >= total:  # 最後一頁
            break
        if pages is None and (age is None or age >= window):
            break
    else:
        if pages is None:
            print(f"::warning::[{label}] 已達 {MAX_PAGES} 頁上限，可能有漏抓", file=sys.stderr)
    return list(rows.values())


def fetch_details(client, store, sources: list[str], regions: list[int], limit: int, counts: dict,
                  deadline: float | None = None) -> list[str]:
    """抓還沒有詳情的物件，再重抓之前解析失敗的；暫時性錯誤下次再試，已下架則不再重抓。
    deadline（time.time()）到了就停，剩下的下次再抓。"""
    queues = {s: store.missing_details(s, regions, limit) for s in sources}
    if hasattr(store, "failed_details"):
        for s in sources:
            if len(queues[s]) < limit:
                queues[s] += store.failed_details(s, regions, limit - len(queues[s]))
    todo = []
    while len(todo) < limit and any(queues.values()):  # 各來源輪流，避免一邊佔滿名額
        for s in sources:
            if queues[s] and len(todo) < limit:
                todo.append((s, *queues[s].pop(0)))
    stat = {"ok": 0, "gone": 0, "error": 0, "retry": 0}
    problems: list[str] = []
    done = 0
    for i, (source, listing_id, url) in enumerate(todo):
        if deadline and time.time() >= deadline:
            print(f"[詳情] 時間到，還剩 {len(todo) - i} 筆下次再抓", flush=True)
            break
        done += 1
        if i:
            time.sleep(PAGE_DELAY)
        row = {"source": source, "listing_id": listing_id, "fetched_at": now(),
               "posted_at": None, "status": None, "detail": None, "error": None}
        contact = None
        try:
            d, contact = parse_detail(source, client.fetch_html(url))
        except (DetailParseError, NuxtParseError) as e:
            row.update(status="error", error=str(e)[:300])
            stat["error"] += 1
            problems.append(f"{source} {listing_id} 無法解析：{e}"[:300])
        except FetchError as e:
            if re.search(r"回應狀態 (404|410)", str(e)):
                row.update(status="gone", error=str(e)[:300])
                stat["gone"] += 1
            else:
                stat["retry"] += 1
                problems.append(f"{source} {listing_id}：{e}"[:300])
                continue
        else:
            row.update(posted_at=d.pop("posted_at"), status=d.get("status"), detail=d)
            stat["ok"] += 1
        store.save_detail(row)
        if contact:
            store.save_contact({"source": source, "listing_id": listing_id, "fetched_at": row["fetched_at"], **contact})
    total = counts.setdefault("details", {"ok": 0, "gone": 0, "error": 0, "retry": 0})
    for k, v in stat.items():
        total[k] += v
    where = "、".join(REGIONS.get(r, str(r)) for r in regions)
    print(f"[{where} 詳情] 抓 {done} 筆：成功 {stat['ok']}、已下架 {stat['gone']}、無法解析 {stat['error']}、稍後重試 {stat['retry']}",
          flush=True)
    for p in problems:
        print(f"::warning::詳情頁 {p}", file=sys.stderr)
    # 全部失敗多半是 591 改版或被擋，標成錯誤讓 Actions 通知
    if done and stat["ok"] == 0 and stat["gone"] + stat["error"] + stat["retry"] >= 5:
        return [f"詳情頁全部失敗（{done} 筆），591 可能改版或擋下了請求"]
    return []


def region_detail_limit(total: int, n_regions: int) -> int:
    """每個縣市的詳情名額：總數平均分配，但至少 MIN_REGION_DETAILS 筆。"""
    if total <= 0:
        return 0
    return max(-(-total // n_regions), min(total, MIN_REGION_DETAILS))


def details_only(client, store, sources: list[str], regions: list[int], minutes: float) -> int:
    """詳情爬蟲：各縣市輪流，把沒有詳情的物件抓完；時間到就停，下次接著抓。不記錄在 scrape_runs。"""
    if store is None:
        print("::error::只抓詳情需要 Supabase 憑證", file=sys.stderr)
        return 2
    deadline = time.time() + minutes * 60
    counts: dict = {}
    errors: list[str] = []
    rounds = 0
    while time.time() < deadline:
        before = sum(counts.get("details", {}).values())
        for region in regions:  # 每輪每個縣市抓一批，避免一個縣市佔滿時間
            if time.time() >= deadline:
                break
            errors.extend(fetch_details(client, store, sources, [region], DETAIL_BATCH, counts, deadline))
        rounds += 1
        if sum(counts.get("details", {}).values()) == before:  # 全部抓完了
            break
    total = counts.get("details", {})
    print(f"[詳情爬蟲] {rounds} 輪，成功 {total.get('ok', 0)}、已下架 {total.get('gone', 0)}、"
          f"無法解析 {total.get('error', 0)}、稍後重試 {total.get('retry', 0)}；"
          f"[抓取] 成功 {client.stats['ok']} 次、失敗 {client.stats['failed']} 次", flush=True)
    for e in errors:
        print(f"::error::{e}", file=sys.stderr)
    return 1 if errors else 0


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
    ap.add_argument("--group", default=os.environ.get("SCRAPE_GROUP") or None,
                    help="縣市分組（見 scraper/regions.py），all 為全部；排程執行時由 SCRAPE_SCHEDULE 決定")
    ap.add_argument("--region", type=int, action="append", help="只跑指定縣市代碼（可重複），優先於 --group")
    ap.add_argument("--details", type=int, default=int(os.environ.get("DETAILS") or MAX_DETAILS),
                    help=f"最多抓幾筆詳情頁，多縣市時平均分給各縣市，0 表示不抓（預設 {MAX_DETAILS}）")
    ap.add_argument("--details-only", type=float, metavar="分鐘",
                    default=float(os.environ.get("DETAILS_ONLY_MINUTES") or 0) or None,
                    help="只抓詳情：把這個分組還沒有詳情（和之前解析失敗）的物件抓完，最多跑這麼多分鐘")
    args = ap.parse_args()

    try:
        client = Client()
    except ImportError:
        print("缺少 scrapling，請先 pip install -r requirements.txt", file=sys.stderr)
        return 2

    store = None if args.dry_run else open_store()
    if store is None and not args.dry_run:
        print("::warning::未設定 Supabase 憑證，改以 dry run 執行")

    try:
        group, regions = resolve(args.group, os.environ.get("SCRAPE_SCHEDULE"), args.region)
    except ValueError as e:
        print(f"::error::{e}", file=sys.stderr)
        return 2
    print(f"分組：{group}（{'、'.join(REGIONS[r] for r in regions)}）", flush=True)
    if args.details_only:
        return details_only(client, store, args.source or list(SOURCES), regions, args.details_only)

    run_id = None
    if store:
        run_id = store.start_run({"started_at": now(), "status": "running", "regions": regions,
                                  "run_group": group, "trigger": os.environ.get("SCRAPE_TRIGGER") or "local"})

    sources = args.source or list(SOURCES)
    counts: dict = {}
    errors: list[str] = []
    per_region = region_detail_limit(args.details, len(regions))
    if store and per_region:
        print(f"詳情：每個縣市最多抓 {per_region} 筆", flush=True)
    try:
        for i, region in enumerate(regions):
            window = DEFAULT_WINDOW
            if store:
                last = store.last_success_started_at(region)
                if last:
                    since = (datetime.now(timezone.utc) - datetime.fromisoformat(last)).total_seconds() / 60
                    window = int(since) + WINDOW_BUFFER
            print(f"== {REGIONS[region]}：" + (f"往回抓 {window} 分鐘內更新的物件" if args.pages is None
                                               else f"每個來源固定抓 {args.pages} 頁"), flush=True)
            for j, source in enumerate(sources):
                if i or j:
                    time.sleep(PAGE_DELAY)
                rows = scrape(client, source, region, args.pages, window, counts, errors)
                counts[str(region)][source]["unique"] = len(rows)
                if store and rows:
                    # 591 由新到舊；反過來寫入，最新的物件 first_seen_at 才會最大，網站排序才不會顛倒
                    store.upsert(rows[::-1])
                print(f"[{REGIONS[region]} {source}] 不重複合計 {len(rows)} 筆" + ("，已寫入" if store and rows else ""))
                if store is None:
                    show_sample(rows)
            # 每個縣市抓完列表就接著補它的詳情，不用等全部縣市跑完
            if store and per_region:
                time.sleep(PAGE_DELAY)
                errors.extend(fetch_details(client, store, sources, [region], per_region, counts))
    except BaseException as e:
        errors.append(f"{type(e).__name__}: {e}"[:500])
        print(f"::error::{errors[-1]}", file=sys.stderr)
        if not isinstance(e, Exception):
            raise
    finally:
        counts["fetch"] = dict(client.stats, last_error=client.last_error or None)
        print(f"[抓取] 成功 {client.stats['ok']} 次、失敗 {client.stats['failed']} 次"
              + (f"（最後錯誤：{client.last_error}）" if client.last_error else ""), flush=True)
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
