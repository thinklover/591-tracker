"""套用 supabase/schema.sql 並驗證權限（需 SUPABASE_DB_URL）。不會刪除任何既有資料。"""
import os
import sys
from pathlib import Path

from .db import pg_connect

SCHEMA = Path(__file__).parent.parent / "supabase" / "schema.sql"


def main() -> int:
    conn = pg_connect()
    tables = [r[0] for r in conn.execute(
        "select table_name from information_schema.tables where table_schema='public' order by 1")]
    print("套用前 public 資料表：", tables)
    for t, col in (("listings", "listing_id"), ("scrape_runs", "counts")):
        if t in tables and not conn.execute(
                "select 1 from information_schema.columns where table_schema='public' "
                "and table_name=%s and column_name=%s", (t, col)).fetchone():
            print(f"::error::已存在結構不同的 {t} 資料表，為避免影響既有資料而中止")
            return 1
    with conn.transaction():
        conn.execute(SCHEMA.read_text(encoding="utf-8"))

    # 清除爬到的資料（物件、詳情、聯絡資料、執行紀錄），保留登入帳號；需明確輸入 DELETE
    reset = os.environ.get("RESET_DATA", "").strip()
    if reset == "DELETE":
        n = conn.execute("select count(*) from public.listings").fetchone()[0]
        conn.execute("truncate public.listings, public.listing_details, public.listing_contacts, "
                     "public.notify_matches, public.notify_finished, public.scrape_runs restart identity")
        print(f"已清除資料：物件 {n} 筆，以及所有詳情、聯絡資料、符合通知與執行紀錄（登入帳號與通知設定保留）")
    elif reset:
        print(f"::error::RESET_DATA 必須是 DELETE 才會清除，收到 {reset!r}，未清除任何資料")
        return 1

    ok = True
    for t in ("listings", "scrape_runs", "listing_details", "listing_contacts"):
        rls = conn.execute("select relrowsecurity from pg_class where oid=%s::regclass", (f"public.{t}",)).fetchone()[0]
        privs = {p: conn.execute("select has_table_privilege('anon', %s, %s)", (f"public.{t}", p)).fetchone()[0]
                 for p in ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE")}
        n = conn.execute(f"select count(*) from public.{t}").fetchone()[0]
        print(f"{t}: RLS={rls} anon={privs} 筆數={n}")
        ok &= rls and privs == {"SELECT": True, "INSERT": False, "UPDATE": False, "DELETE": False, "TRUNCATE": False}

    # 在會回滾的交易中測試 trigger：first_seen_at 不變、last_seen_at 更新
    import psycopg
    with conn.transaction(force_rollback=True):
        q = ("insert into public.listings (source, listing_id, title, url) values ('rent', -1, %s, 'https://x') "
             "on conflict (source, listing_id) do update set title=excluded.title, first_seen_at='2000-01-01' "
             "returning first_seen_at, last_seen_at")
        a = conn.execute(q, ("a",)).fetchone()
        conn.execute("select pg_sleep(0.05)")
        b = conn.execute(q, ("b",)).fetchone()
        good = a[0] == b[0] and b[1] > a[1]
        print("trigger 測試：", "通過" if good else f"失敗 {a} {b}")
        ok &= good
        conn.execute("set local role anon")
        conn.execute("select count(*) from public.listings")
        try:
            with conn.transaction():
                conn.execute("insert into public.scrape_runs (status) values ('x')")
            ok = False
            print("anon 寫入測試：失敗（竟然可寫）")
        except psycopg.errors.InsufficientPrivilege:
            print("anon 寫入測試：已正確拒絕")
        # 沒有登入（x-session）時 anon 什麼都讀不到；帳號與登入資料表完全不能碰
        leaked = [t for t in ("listings", "scrape_runs", "listing_details", "listing_contacts", "notify_matches")
                  if conn.execute(f"select count(*) from public.{t}").fetchone()[0]]
        print("未登入讀取測試：", "通過（讀不到資料）" if not leaked else f"失敗，讀得到 {leaked}")
        ok &= not leaked
        for t in ("app_users", "app_sessions", "notify_settings", "notify_secrets", "notify_finished"):
            try:
                with conn.transaction():
                    conn.execute(f"select 1 from public.{t}")
                ok = False
                print(f"{t} 測試：失敗（anon 可讀）")
            except psycopg.errors.InsufficientPrivilege:
                print(f"{t} 測試：anon 已正確拒絕")
    users = conn.execute("select count(*) from public.app_users").fetchone()[0]
    print(f"網站帳號數：{users}" + ("（尚未建立帳號，請見 README）" if not users else ""))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
