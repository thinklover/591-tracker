"""寫入 Supabase：REST（service role key）或直連 Postgres（SUPABASE_DB_URL）。"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from urllib.parse import unquote, urlsplit

RETRY_AFTER = timedelta(hours=1)  # 解析失敗的詳情，隔多久再重抓

COLUMNS = ["source", "listing_id", "region", "title", "url", "price", "price_unit", "kind",
           "area_ping", "floor", "address", "district", "updated_text", "raw"]

POOLER_REGIONS = [
    "ap-northeast-1", "ap-southeast-1", "ap-northeast-2", "ap-southeast-2", "ap-south-1",
    "us-east-1", "us-east-2", "us-west-1", "us-west-2", "ca-central-1", "sa-east-1",
    "eu-central-1", "eu-central-2", "eu-west-1", "eu-west-2", "eu-west-3", "eu-north-1",
]


class RestStore:
    def __init__(self, url: str, key: str):
        self.base = url.rstrip("/") + "/rest/v1/"
        self.headers = {"apikey": key, "Content-Type": "application/json"}
        if key.startswith("eyJ"):  # 新版 sb_secret_ 金鑰不是 JWT，只放 apikey
            self.headers["Authorization"] = f"Bearer {key}"

    def _send(self, method: str, path: str, body, prefer: str):
        req = urllib.request.Request(self.base + path, json.dumps(body).encode(),
                                     {**self.headers, "Prefer": prefer}, method=method)
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                data = r.read()
                return json.loads(data) if data else None
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"Supabase REST {e.code}: {e.read()[:300]!r}") from None

    def last_success_started_at(self, region: int) -> str | None:
        """最近一次「包含這個縣市」且成功的執行。"""
        req = urllib.request.Request(
            self.base + f"scrape_runs?select=started_at&status=eq.success&regions=cs.%7B{int(region)}%7D"
            "&order=started_at.desc&limit=1",
            headers=self.headers)
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                data = json.loads(r.read())
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"Supabase REST {e.code}: {e.read()[:300]!r}") from None
        return data[0]["started_at"] if data else None

    def start_run(self, run: dict) -> int:
        return self._send("POST", "scrape_runs", run, "return=representation")[0]["id"]

    def finish_run(self, run_id: int, run: dict) -> None:
        self._send("PATCH", f"scrape_runs?id=eq.{run_id}", run, "return=minimal")

    def upsert(self, rows: list[dict]) -> None:
        self._send("POST", "listings?on_conflict=source,listing_id", rows,
                   "resolution=merge-duplicates,return=minimal")

    def missing_details(self, source: str, regions: list[int], limit: int) -> list[tuple[int, str]]:
        """這些縣市中還沒有詳情的物件，最近在 591 出現的優先。"""
        req = urllib.request.Request(
            self.base + f"listings?select=listing_id,url,listing_details(listing_id)&source=eq.{source}"
            f"&region=in.({','.join(str(int(r)) for r in regions)})"
            f"&listing_details=is.null&order=last_seen_at.desc&limit={int(limit)}",
            headers=self.headers)
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                data = json.loads(r.read())
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"Supabase REST {e.code}: {e.read()[:300]!r}") from None
        return [(d["listing_id"], d["url"]) for d in data]

    def failed_details(self, source: str, regions: list[int], limit: int) -> list[tuple[int, str]]:
        """之前解析失敗、超過 RETRY_AFTER 的詳情，再試一次。"""
        since = (datetime.now(timezone.utc) - RETRY_AFTER).isoformat()
        req = urllib.request.Request(
            self.base + f"listing_details?select=listing_id,listings!inner(url)&source=eq.{source}&status=eq.error"
            f"&fetched_at=lt.{urllib.parse.quote(since)}"
            f"&listings.region=in.({','.join(str(int(r)) for r in regions)})&order=fetched_at.asc&limit={int(limit)}",
            headers=self.headers)
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                data = json.loads(r.read())
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"Supabase REST {e.code}: {e.read()[:300]!r}") from None
        return [(d["listing_id"], d["listings"]["url"]) for d in data]

    def save_detail(self, row: dict) -> None:
        self._send("POST", "listing_details?on_conflict=source,listing_id", [row],
                   "resolution=merge-duplicates,return=minimal")

    def save_contact(self, row: dict) -> None:
        self._send("POST", "listing_contacts?on_conflict=source,listing_id", [row],
                   "resolution=merge-duplicates,return=minimal")


def pg_connect():
    """直連 host 只有 IPv6（GitHub runner 不支援），因此改走 Supabase session pooler。"""
    import psycopg

    try:
        u = urlsplit(os.environ["SUPABASE_DB_URL"])
        user, password = unquote(u.username), unquote(u.password)
        direct, ref = u.hostname, u.hostname.split(".")[1]
    except Exception:
        # from None 且不帶內容：解析錯誤訊息可能含密碼
        raise RuntimeError("SUPABASE_DB_URL 格式不正確") from None

    if direct.endswith("pooler.supabase.com"):
        targets = [(direct, user)]
    else:
        hosts = [os.environ.get("SUPABASE_POOLER_HOST", "")] if os.environ.get("SUPABASE_POOLER_HOST") else [
            f"aws-{n}-{r}.pooler.supabase.com" for r in POOLER_REGIONS for n in (0, 1)]
        targets = [(h, f"{user}.{ref}") for h in hosts]
        if not os.environ.get("SUPABASE_POOLER_HOST"):
            targets.insert(0, (direct, user))

    errors = []
    for host, name in targets:
        try:
            conn = psycopg.connect(host=host, port=5432, user=name, password=password,
                                   dbname=u.path.strip("/") or "postgres",
                                   sslmode="require", connect_timeout=10, autocommit=True)
            print(f"已連上資料庫：{host}", flush=True)
            return conn
        except psycopg.OperationalError as e:
            errors.append(f"{host}: {str(e).replace(password, '***').strip()[-120:]}")
    raise RuntimeError("無法連上 Supabase 資料庫：\n" + "\n".join(errors))


class PgStore:
    def __init__(self):
        self.conn = pg_connect()

    def last_success_started_at(self, region: int) -> str | None:
        row = self.conn.execute(
            "select started_at from public.scrape_runs where status='success' and regions @> array[%s]::smallint[] "
            "order by started_at desc limit 1", (region,)).fetchone()
        return row[0].isoformat() if row else None

    def start_run(self, run: dict) -> int:
        return self.conn.execute(
            'insert into public.scrape_runs (started_at, status, regions, run_group, "trigger") '
            "values (%s, %s, %s, %s, %s) returning id",
            (run["started_at"], run["status"], run["regions"], run["run_group"], run["trigger"])).fetchone()[0]

    def finish_run(self, run_id: int, run: dict) -> None:
        self.conn.execute(
            "update public.scrape_runs set finished_at=%s, status=%s, counts=%s::jsonb, error=%s where id=%s",
            (run["finished_at"], run["status"], json.dumps(run["counts"]), run["error"], run_id))

    def missing_details(self, source: str, regions: list[int], limit: int) -> list[tuple[int, str]]:
        return self.conn.execute(
            "select l.listing_id, l.url from public.listings l left join public.listing_details d "
            "using (source, listing_id) where l.source=%s and l.region = any(%s) and d.listing_id is null "
            "order by l.last_seen_at desc limit %s", (source, regions, limit)).fetchall()

    def failed_details(self, source: str, regions: list[int], limit: int) -> list[tuple[int, str]]:
        return self.conn.execute(
            "select l.listing_id, l.url from public.listing_details d join public.listings l "
            "using (source, listing_id) where d.source=%s and l.region = any(%s) and d.status='error' "
            "and d.fetched_at < now() - %s order by d.fetched_at limit %s",
            (source, regions, RETRY_AFTER, limit)).fetchall()

    def save_detail(self, row: dict) -> None:
        self.conn.execute(
            "insert into public.listing_details (source, listing_id, fetched_at, posted_at, status, detail, error) "
            "values (%(source)s, %(listing_id)s, %(fetched_at)s, %(posted_at)s, %(status)s, %(detail)s::jsonb, %(error)s) "
            "on conflict (source, listing_id) do update set fetched_at=excluded.fetched_at, "
            "posted_at=excluded.posted_at, status=excluded.status, detail=excluded.detail, error=excluded.error",
            {**row, "detail": json.dumps(row["detail"], ensure_ascii=False) if row["detail"] is not None else None})

    def save_contact(self, row: dict) -> None:
        cols = ["source", "listing_id", "fetched_at", "name", "role", "company", "mobile", "phone", "line"]
        self.conn.execute(
            f"insert into public.listing_contacts ({', '.join(cols)}) values ({', '.join('%(' + c + ')s' for c in cols)}) "
            f"on conflict (source, listing_id) do update set {', '.join(f'{c}=excluded.{c}' for c in cols[2:])}",
            row)

    def upsert(self, rows: list[dict]) -> None:
        cols = ", ".join(COLUMNS)
        sets = ", ".join(f"{c}=excluded.{c}" for c in COLUMNS[2:])
        self.conn.execute(
            f"insert into public.listings ({cols}) "
            f"select {cols} from jsonb_populate_recordset(null::public.listings, %s::jsonb) "
            f"on conflict (source, listing_id) do update set {sets}",
            (json.dumps(rows, ensure_ascii=False),))


def open_store():
    """依現有憑證選擇寫入方式；都沒有時回傳 None。"""
    env = os.environ
    if env.get("SUPABASE_URL") and env.get("SUPABASE_SERVICE_ROLE_KEY"):
        return RestStore(env["SUPABASE_URL"], env["SUPABASE_SERVICE_ROLE_KEY"])
    if env.get("SUPABASE_DB_URL"):
        return PgStore()
    return None
