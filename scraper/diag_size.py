"""唯讀診斷：資料庫大小、各表大小、每天新增筆數（不修改任何資料）。"""
from .db import pg_connect

conn = pg_connect()
x = lambda q, *a: conn.execute(q, a).fetchall()
conn.execute("set default_transaction_read_only = on")
print("資料庫總大小：", x("select pg_size_pretty(pg_database_size(current_database()))")[0][0])
print("\n== 各表大小（含索引） ==")
for name, total, table, idx, rows in x("""
  select c.relname, pg_size_pretty(pg_total_relation_size(c.oid)), pg_size_pretty(pg_relation_size(c.oid)),
         pg_size_pretty(pg_indexes_size(c.oid)), c.reltuples::bigint
  from pg_class c join pg_namespace n on n.oid = c.relnamespace
  where n.nspname = 'public' and c.relkind = 'r' order by pg_total_relation_size(c.oid) desc"""):
    print(f"{name:20} 總 {total:>10}  表 {table:>10}  索引 {idx:>10}  約 {rows} 筆")
print("\n== 每筆平均大小 ==")
for label, q in (("listings 一筆", "select avg(pg_column_size(l.*))::int from public.listings l"),
                 ("listings.raw 欄位", "select avg(pg_column_size(raw))::int from public.listings"),
                 ("listing_details 一筆", "select avg(pg_column_size(d.*))::int from public.listing_details d"),
                 ("listing_contacts 一筆", "select avg(pg_column_size(c.*))::int from public.listing_contacts c")):
    print(f"{label:22} {x(q)[0][0]} bytes")
print("\n== 每天新增物件（台北時間） ==")
for day, n in x("select (first_seen_at at time zone 'Asia/Taipei')::date, count(*) from public.listings group by 1 order by 1"):
    print(day, n)
print("\n== 每小時新增（最近 24 小時） ==")
for h, n in x("""select date_trunc('hour', first_seen_at at time zone 'Asia/Taipei'), count(*) from public.listings
                 where first_seen_at > now() - interval '24 hours' group by 1 order by 1"""):
    print(h, n)
print("\n== 死資料（更新造成的膨脹） ==")
for name, live, dead in x("select relname, n_live_tup, n_dead_tup from pg_stat_user_tables order by n_dead_tup desc limit 5"):
    print(f"{name:20} 有效 {live}  待回收 {dead}")
