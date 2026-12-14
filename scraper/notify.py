"""Email 通知：python -m scraper.notify（在每個分組的詳情爬蟲跑完後執行）

1. 比對這個分組縣市裡的新物件，符合網站「通知設定」條件的記到 notify_matches（待寄送）。
2. 查 GitHub 還有沒有別的「591 爬蟲」在跑；這是最後一個跑完的，才把所有待寄送的合併成一封信，
   用 Resend 寄給每個收件人。寄失敗下一輪重寄，連續失敗 MAX_ATTEMPTS 次標成失敗。
3. 網站按了「寄測試信」時，寄一封測試信。

需要 SUPABASE_DB_URL；GITHUB_TOKEN、GITHUB_REPOSITORY、GITHUB_RUN_ID 由 GitHub Actions 提供。
"""
from __future__ import annotations

import html
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

from .regions import REGIONS, resolve

MAX_ATTEMPTS = 3
MAX_IN_EMAIL = 100
DETAIL_WAIT = timedelta(hours=1)  # 新物件等詳情最多多久，超過就不看刊登者相關條件
LOOKBACK = timedelta(days=1)  # 只比對最近這段時間第一次出現的物件
LOCK_KEY = 591_001  # pg_advisory_lock 的鍵
SITE = "https://thinklover.github.io/object-tracker/"
RESEND_URL = "https://api.resend.com/emails/batch"
TZ = timezone(timedelta(hours=8))
WORKFLOW = "scrape.yml"
SOURCE_NAMES = {"rent": "租屋", "business": "商用"}


def _words(v) -> list[str]:
    if isinstance(v, str):
        v = v.replace("，", ",").replace("、", ",").split(",")
    return [w.strip().lower() for w in v or [] if str(w).strip()]


def _num(v) -> float | None:
    try:
        return None if v in (None, "") else float(v)
    except (TypeError, ValueError):
        return None


def matches(f: dict, row: dict) -> bool:
    """row 符不符合條件 f。不同條件之間 AND；同一條件內的多個選項 OR；沒填的不限。
    row["detail"] 是 None 時（詳情等太久還沒抓到）不看刊登者身分與服務費。"""
    if f.get("regions") and row["region"] not in [int(r) for r in f["regions"]]:
        return False
    if f.get("source") and row["source"] != f["source"]:
        return False
    if f.get("kinds") and row.get("kind") not in f["kinds"]:
        return False
    if f.get("districts") and row.get("district") not in f["districts"]:
        return False
    for key, col, cmp in (("price_min", "price", 1), ("price_max", "price", -1),
                          ("area_min", "area_ping", 1), ("area_max", "area_ping", -1)):
        bound = _num(f.get(key))
        if bound is None:
            continue
        v = _num(row.get(col))
        if v is None or (v - bound) * cmp < 0:
            return False
    text = f"{row.get('title') or ''} {row.get('address') or ''}".lower()
    kw = _words(f.get("keywords"))
    if kw and not any(w in text for w in kw):
        return False
    if any(w in text for w in _words(f.get("exclude"))):
        return False
    d = row.get("detail")
    if d is not None:
        roles = _words(f.get("poster_roles"))
        role = f"{d.get('poster_role') or ''} {row.get('contact_role') or ''}".lower()
        if roles and not any(r in role for r in roles):
            return False
        if f.get("no_service_fee") and d.get("service_fee") is True:
            return False
    return True


# ---------- 資料庫 ----------
CANDIDATES = """
select l.source, l.listing_id, l.region, l.title, l.price, l.kind, l.area_ping, l.address, l.district,
       l.first_seen_at, d.status, d.detail, c.role
from public.listings l
left join public.listing_details d using (source, listing_id)
left join public.listing_contacts c using (source, listing_id)
where l.region = any(%(regions)s) and l.first_seen_at >= %(since)s and l.first_seen_at >= now() - %(lookback)s
  and not exists (select 1 from public.notify_matches m where m.source = l.source and m.listing_id = l.listing_id)
"""


def find_matches(conn, settings: dict, regions: list[int]) -> int:
    """把符合條件的新物件記到符合列表，回傳新增幾筆。詳情還沒好的先跳過（等最多 DETAIL_WAIT）。
    「寄送 Email」開著記成待寄送，關著記成 skipped（不寄）。"""
    now = datetime.now(timezone.utc)
    rows = conn.execute(CANDIDATES, {"regions": regions, "since": settings["active_since"],
                                     "lookback": LOOKBACK}).fetchall()
    found = []
    for source, lid, region, title, price, kind, area, address, district, first_seen, status, detail, role in rows:
        if status == "gone":
            continue
        ready = detail is not None
        if not ready and now - first_seen < DETAIL_WAIT:
            continue  # 詳情還沒抓到（或解析失敗待重抓），下一輪再看
        row = {"source": source, "region": region, "title": title, "price": price, "kind": kind,
               "area_ping": area, "address": address, "district": district,
               "detail": detail if ready else None, "contact_role": role}
        if matches(settings["filters"] or {}, row):
            found.append((source, lid))
    status = "pending" if settings.get("send_enabled") else "skipped"
    for source, lid in found:
        conn.execute("insert into public.notify_matches (source, listing_id, status) values (%s, %s, %s) "
                     "on conflict do nothing", (source, lid, status))
    return len(found)


PENDING = """
select m.source, m.listing_id, m.attempts, l.region, l.district, l.title, l.url, l.price, l.price_unit, l.kind,
       l.area_ping, l.floor, l.address, l.first_seen_at, c.name, c.role, c.company, c.mobile, c.phone, c.line,
       d.detail->>'poster_role'
from public.notify_matches m
join public.listings l using (source, listing_id)
left join public.listing_contacts c using (source, listing_id)
left join public.listing_details d using (source, listing_id)
where m.status = 'pending'
order by l.region, m.source, l.first_seen_at, m.listing_id
"""
PENDING_COLS = ["source", "listing_id", "attempts", "region", "district", "title", "url", "price", "price_unit",
                "kind", "area_ping", "floor", "address", "first_seen_at", "name", "role", "company", "mobile",
                "phone", "line", "poster_role"]


# ---------- GitHub：是不是最後一個跑完的 ----------
def running_runs() -> list[int] | None:
    """其他還在排隊或執行中的「591 爬蟲」執行 id；查不到時回傳 None。"""
    token, repo = os.environ.get("GITHUB_TOKEN"), os.environ.get("GITHUB_REPOSITORY")
    if not token or not repo:
        return None
    me = int(os.environ.get("GITHUB_RUN_ID") or 0)
    ids = []
    for status in ("in_progress", "queued"):
        req = urllib.request.Request(
            f"https://api.github.com/repos/{repo}/actions/workflows/{WORKFLOW}/runs?status={status}&per_page=100",
            headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                ids += [run["id"] for run in json.loads(r.read())["workflow_runs"] if run["id"] != me]
        except (urllib.error.URLError, OSError, ValueError, KeyError) as e:
            print(f"::warning::查詢 GitHub 執行狀態失敗：{e}", file=sys.stderr)
            return None
    return ids


def others_running(conn) -> list[int]:
    """還沒跑完通知步驟的其他執行。查不到 GitHub 時當作只剩自己（寄過的會記錄，不會重複寄）。"""
    ids = running_runs()
    if not ids:
        return []
    done = {r[0] for r in conn.execute(
        "select run_id from public.notify_finished where run_id = any(%s)", (ids,)).fetchall()}
    return [i for i in ids if i not in done]


# ---------- 信件 ----------
def _fmt_num(v) -> str:
    v = float(v)
    return f"{int(v):,}" if v == int(v) else f"{v:,.1f}"


def _price(r: dict) -> str:
    return "面議" if r["price"] is None else f"{_fmt_num(r['price'])} {r['price_unit'] or '元'}"


def _contact(r: dict) -> list[str]:
    who = "・".join(x for x in (r["name"], r["role"] or r["poster_role"]) if x)
    out = [who] if who else []
    if r["company"]:
        out.append(r["company"])
    phones = [p for p in (r["mobile"], r["phone"]) if p]
    if phones:
        out.append("電話 " + "、".join(phones))
    if r["line"]:
        out.append(f"LINE {r['line']}")
    return out


def build_email(rows: list[dict], total: int, at: datetime) -> tuple[str, str, str]:
    """回傳 (標題, HTML, 純文字)。rows 依縣市排好，最多 MAX_IN_EMAIL 筆。"""
    stamp = at.astimezone(TZ).strftime("%m/%d %H:%M")
    subject = f"591 新物件通知：{total} 筆（{stamp}）"
    e = html.escape
    parts = [f'<div style="font-family:system-ui,sans-serif;font-size:14px;color:#17202b;max-width:720px">'
             f'<h2 style="margin:0 0 4px">591 新物件通知：{total} 筆</h2>'
             f'<p style="margin:0 0 16px;color:#647081">{e(stamp)}・符合你在網站設定的通知條件</p>']
    text = [subject, ""]
    region = None
    for r in rows:
        if r["region"] != region:
            region = r["region"]
            name = REGIONS.get(region, str(region))
            parts.append(f'<h3 style="margin:20px 0 8px;padding-bottom:4px;border-bottom:2px solid #ea580c">{e(name)}</h3>')
            text += [f"== {name} ==", ""]
        place = "・".join(x for x in (r["district"], SOURCE_NAMES.get(r["source"]), r["kind"]) if x)
        specs = "・".join(x for x in (_price(r), f"{_fmt_num(r['area_ping'])} 坪" if r["area_ping"] is not None else None,
                                     r["floor"]) if x)
        contact = _contact(r)
        url = r["url"] if str(r["url"]).startswith("https://") else ""
        parts.append(
            '<div style="padding:10px 0;border-bottom:1px solid #e4e7eb">'
            f'<div style="font-weight:600;font-size:15px"><a href="{e(url)}" style="color:#ea580c">{e(r["title"])}</a></div>'
            f'<div>{e(specs)}</div><div style="color:#647081">{e(place)}'
            + (f"・{e(r['address'])}" if r["address"] else "") + "</div>"
            + (f'<div>{e("｜".join(contact))}</div>' if contact else "")
            + f'<div style="font-size:12px"><a href="{e(url)}">591 原網址</a>　<a href="{SITE}#matches">網站</a></div></div>')
        text += [r["title"], specs, place + (f"・{r['address']}" if r["address"] else "")]
        if contact:
            text.append("｜".join(contact))
        text += [url, ""]
    if total > len(rows):
        more = total - len(rows)
        parts.append(f'<p style="margin-top:16px">還有 {more} 筆，請到<a href="{SITE}#matches">網站</a>查看。</p>')
        text += [f"還有 {more} 筆，請到網站查看：{SITE}#matches", ""]
    parts.append(f'<p style="margin-top:20px;color:#8b95a3;font-size:12px">要修改條件或收件人，請到'
                 f'<a href="{SITE}#settings">網站的通知設定</a>。</p></div>')
    text.append(f"修改條件或收件人：{SITE}#settings")
    return subject, "".join(parts), "\n".join(text)


def send(key: str, sender: str, recipients: list[str], subject: str, html_body: str, text: str) -> None:
    """每個收件人各寄一封（彼此看不到對方的信箱）。失敗時 raise RuntimeError。"""
    body = [{"from": sender, "to": [to], "subject": subject, "html": html_body, "text": text} for to in recipients]
    req = urllib.request.Request(RESEND_URL, json.dumps(body).encode(), method="POST", headers={
        "Authorization": f"Bearer {key}", "Content-Type": "application/json", "User-Agent": "object-tracker"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            r.read()
    except urllib.error.HTTPError as e:
        msg = e.read()[:300].decode("utf-8", "replace")
        try:
            msg = json.loads(msg).get("message") or msg
        except ValueError:
            pass
        raise RuntimeError(f"Resend 回應 {e.code}：{msg}") from None
    except (urllib.error.URLError, OSError) as e:
        raise RuntimeError(f"無法連線 Resend：{e}") from None


def problem(settings: dict, key: str | None) -> str | None:
    if not key:
        return "尚未設定 Resend API 金鑰"
    if not settings["sender"]:
        return "尚未設定寄件地址"
    if not settings["recipients"]:
        return "尚未設定收件人"
    return None


def send_pending(conn, settings: dict, key: str | None) -> None:
    rows = [dict(zip(PENDING_COLS, r)) for r in conn.execute(PENDING).fetchall()]
    if not rows:
        print("[通知] 沒有待寄送的物件")
        return
    ids = [(r["source"], r["listing_id"]) for r in rows]
    err = problem(settings, key)
    if not err:
        subject, body, text = build_email(rows[:MAX_IN_EMAIL], len(rows), datetime.now(timezone.utc))
        try:
            send(key, settings["sender"], settings["recipients"], subject, body, text)
        except RuntimeError as e:
            err = str(e)
    if err:
        print(f"::warning::[通知] {len(rows)} 筆寄送失敗：{err}", file=sys.stderr)
    else:
        print(f"[通知] 已寄出 {len(rows)} 筆給 {len(settings['recipients'])} 位收件人", flush=True)
    for source, lid in ids:
        if err:
            conn.execute("update public.notify_matches set attempts = attempts + 1, error = %s, "
                         "status = case when attempts + 1 >= %s then 'failed' else 'pending' end "
                         "where source = %s and listing_id = %s", (err[:300], MAX_ATTEMPTS, source, lid))
        else:
            conn.execute("update public.notify_matches set status = 'sent', sent_at = now(), error = null "
                         "where source = %s and listing_id = %s", (source, lid))


def send_test(conn, settings: dict, key: str | None) -> None:
    err = problem(settings, key)
    if not err:
        stamp = datetime.now(TZ).strftime("%m/%d %H:%M")
        try:
            send(key, settings["sender"], settings["recipients"], f"591 通知測試信（{stamp}）",
                 f'<p>這是測試信，收到代表通知設定正確。</p><p><a href="{SITE}#settings">通知設定</a></p>',
                 f"這是測試信，收到代表通知設定正確。\n通知設定：{SITE}#settings")
        except RuntimeError as e:
            err = str(e)
    result = f"失敗：{err}" if err else f"已寄給 {len(settings['recipients'])} 位收件人"
    print(f"[通知] 測試信{result}", flush=True)
    conn.execute("update public.notify_settings set test_done_at = now(), test_result = %s, test_ok = %s where id = 1",
                 (result[:300], not err))


SETTINGS = ("select enabled, send_enabled, recipients, sender, filters, active_since, test_requested_at, test_done_at "
            "from public.notify_settings where id = 1")


def load_settings(conn) -> dict | None:
    row = conn.execute(SETTINGS).fetchone()
    if not row:
        return None
    return dict(zip(["enabled", "send_enabled", "recipients", "sender", "filters", "active_since",
                     "test_requested_at", "test_done_at"], row))


def main() -> int:
    if not os.environ.get("SUPABASE_DB_URL"):
        print("::warning::未設定 SUPABASE_DB_URL，略過通知")
        return 0
    from .db import pg_connect

    try:
        group, regions = resolve(os.environ.get("SCRAPE_GROUP") or None, None, None)
    except ValueError as e:
        print(f"::error::{e}", file=sys.stderr)
        return 2
    import psycopg

    conn = pg_connect()
    try:
        settings = load_settings(conn)
    except (psycopg.errors.UndefinedTable, psycopg.errors.UndefinedColumn):
        print("::warning::資料庫還沒更新通知用的資料表，請先執行 setup-db（不用清除資料）")
        return 0
    if settings is None:
        print("::warning::資料庫還沒有通知設定，請先執行 setup-db")
        return 0
    if settings["enabled"]:
        n = find_matches(conn, settings, regions)
        print(f"[通知] {group}：新增 {n} 筆符合條件的物件" + ("" if settings["send_enabled"] else "（寄送 Email 關閉，不寄）"),
              flush=True)
    else:
        print("[通知] 比對條件未啟用", flush=True)

    run_id = int(os.environ.get("GITHUB_RUN_ID") or 0)
    conn.execute("select pg_advisory_lock(%s)", (LOCK_KEY,))  # 同時跑完的爬蟲一個一個來，避免重複寄
    try:
        if run_id:
            conn.execute("insert into public.notify_finished (run_id) values (%s) on conflict do nothing", (run_id,))
            conn.execute("delete from public.notify_finished where finished_at < now() - interval '2 days'")
        settings = load_settings(conn)  # 拿鎖之後重讀，測試信才不會被兩個爬蟲各寄一次
        key_row = conn.execute("select resend_key from public.notify_secrets where id = 1").fetchone()
        key = key_row[0] if key_row else None
        if settings["test_requested_at"] and (settings["test_done_at"] is None
                                              or settings["test_done_at"] < settings["test_requested_at"]):
            send_test(conn, settings, key)
        if not settings["send_enabled"]:
            print("[通知] 寄送 Email 未啟用", flush=True)
            return 0
        others = others_running(conn)
        if others:
            print(f"[通知] 還有 {len(others)} 個爬蟲在跑，由最後跑完的寄信", flush=True)
            return 0
        send_pending(conn, settings, key)
    finally:
        conn.execute("select pg_advisory_unlock(%s)", (LOCK_KEY,))
    return 0


if __name__ == "__main__":
    sys.exit(main())
