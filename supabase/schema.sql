-- object-tracker 資料表。可重複執行，不會刪除既有資料。

create table if not exists public.listings (
  source        text        not null check (source in ('rent', 'business')),
  listing_id    bigint      not null,
  title         text        not null,
  url           text        not null,
  price         numeric,
  price_unit    text,
  kind          text,
  area_ping     numeric,
  floor         text,
  address       text,
  district      text,
  raw           jsonb,
  updated_text  text,
  first_seen_at timestamptz not null default now(),
  last_seen_at  timestamptz not null default now(),
  primary key (source, listing_id)
);

create index if not exists listings_newest_idx on public.listings (source, first_seen_at desc, listing_id desc);
create index if not exists listings_latest_idx on public.listings (source, last_seen_at desc);

-- 縣市（591 的 region 代碼，見 scraper/regions.py）；既有資料都是台北市
alter table public.listings add column if not exists region smallint not null default 1;
create index if not exists listings_region_latest_idx on public.listings (source, region, last_seen_at desc);
create index if not exists listings_region_newest_idx on public.listings (source, region, first_seen_at desc, listing_id desc);

create table if not exists public.scrape_runs (
  id          bigint generated always as identity primary key,
  started_at  timestamptz not null default now(),
  finished_at timestamptz,
  status      text        not null default 'running',
  counts      jsonb,
  "trigger"   text,
  error       text
);

create index if not exists scrape_runs_started_idx on public.scrape_runs (started_at desc);

-- 每次執行涵蓋的縣市與分組；舊紀錄都是台北市
alter table public.scrape_runs add column if not exists regions smallint[];
alter table public.scrape_runs add column if not exists run_group text;
update public.scrape_runs set regions = '{1}', run_group = 'taipei' where regions is null;
create index if not exists scrape_runs_regions_idx on public.scrape_runs using gin (regions);

-- 詳情頁（另存一張表：更新詳情不會觸發 listings 的 last_seen_at）
create table if not exists public.listing_details (
  source      text        not null,
  listing_id  bigint      not null,
  fetched_at  timestamptz not null default now(),
  posted_at   timestamptz,
  status      text,
  detail      jsonb,
  error       text,
  primary key (source, listing_id),
  foreign key (source, listing_id) references public.listings (source, listing_id) on delete cascade
);

-- 刊登者聯絡資料
create table if not exists public.listing_contacts (
  source      text        not null,
  listing_id  bigint      not null,
  fetched_at  timestamptz not null default now(),
  name        text,
  role        text,
  company     text,
  mobile      text,
  phone       text,
  line        text,
  primary key (source, listing_id),
  foreign key (source, listing_id) references public.listings (source, listing_id) on delete cascade
);

-- upsert 時保留 first_seen_at、更新 last_seen_at
create or replace function public.listings_touch() returns trigger
language plpgsql set search_path = '' as $$
begin
  if tg_op = 'UPDATE' then
    new.first_seen_at := old.first_seen_at;
  else
    new.first_seen_at := clock_timestamp();
  end if;
  new.last_seen_at := clock_timestamp();
  return new;
end $$;

drop trigger if exists listings_touch on public.listings;
create trigger listings_touch before insert or update on public.listings
  for each row execute function public.listings_touch();

-- 網站「類型」篩選選單用
create or replace view public.listing_kinds with (security_invoker = true) as
  select distinct source, kind, region from public.listings where kind is not null;

-- 網站「行政區」篩選選單用（依縣市）
create or replace view public.listing_districts with (security_invoker = true) as
  select distinct source, region, district from public.listings where district is not null;

-- ---------- 網站登入（帳號密碼存在資料庫，密碼只存 bcrypt 雜湊） ----------
create extension if not exists pgcrypto with schema extensions;

create table if not exists public.app_users (
  username      text primary key,
  password_hash text        not null,
  created_at    timestamptz not null default now()
);

create table if not exists public.app_sessions (
  token      text        primary key,
  username   text        not null references public.app_users (username) on delete cascade on update cascade,
  created_at timestamptz not null default now(),
  expires_at timestamptz not null
);

-- 網站每次讀資料都帶 x-session 標頭，這裡確認它是有效的登入
create or replace function public.session_ok() returns boolean
language sql stable security definer set search_path = '' as $$
  select exists (
    select 1 from public.app_sessions
    where token = nullif(current_setting('request.headers', true), '')::json ->> 'x-session'
      and expires_at > now()
  )
$$;

create or replace function public.login(p_username text, p_password text) returns json
language plpgsql volatile security definer set search_path = '' as $$
declare
  h text;
  t text;
  exp timestamptz := now() + interval '30 days';
begin
  select password_hash into h from public.app_users where username = lower(trim(p_username));
  if h is null or extensions.crypt(p_password, h) <> h then
    perform pg_sleep(1);  -- 減緩暴力猜密碼
    return null;
  end if;
  delete from public.app_sessions where expires_at < now();
  t := encode(extensions.gen_random_bytes(32), 'hex');
  insert into public.app_sessions (token, username, expires_at) values (t, lower(trim(p_username)), exp);
  return json_build_object('token', t, 'username', lower(trim(p_username)), 'expires_at', exp);
end $$;

create or replace function public.logout() returns void
language sql volatile security definer set search_path = '' as $$
  delete from public.app_sessions
  where token = nullif(current_setting('request.headers', true), '')::json ->> 'x-session'
$$;

revoke all on function public.session_ok(), public.login(text, text), public.logout() from public;
grant execute on function public.session_ok(), public.login(text, text), public.logout() to anon, authenticated, service_role;

-- 新增或改密碼（在 Supabase SQL Editor 執行）：select public.set_password('帳號', '密碼');
create or replace function public.set_password(p_username text, p_password text) returns void
language sql volatile security definer set search_path = '' as $$
  insert into public.app_users (username, password_hash)
  values (lower(trim(p_username)), extensions.crypt(p_password, extensions.gen_salt('bf', 10)))
  on conflict (username) do update set password_hash = excluded.password_hash;
  delete from public.app_sessions where username = lower(trim(p_username));
$$;
revoke all on function public.set_password(text, text) from public, anon, authenticated;

-- ---------- 權限 ----------
-- 讀取：必須帶有效的登入（x-session），否則什麼都讀不到；寫入只能用 service role（或資料庫擁有者）
alter table public.listings         enable row level security;
alter table public.scrape_runs      enable row level security;
alter table public.listing_details  enable row level security;
alter table public.listing_contacts enable row level security;
alter table public.app_users        enable row level security;
alter table public.app_sessions     enable row level security;

revoke all on public.listings, public.scrape_runs, public.listing_kinds, public.listing_districts, public.listing_details, public.listing_contacts,
  public.app_users, public.app_sessions from anon, authenticated;
grant select on public.listings, public.scrape_runs, public.listing_kinds, public.listing_districts, public.listing_details, public.listing_contacts
  to anon, authenticated;
grant select, insert, update, delete on public.listings, public.scrape_runs, public.listing_details, public.listing_contacts
  to service_role;

do $$
declare t text;
begin
  foreach t in array array['listings', 'scrape_runs', 'listing_details', 'listing_contacts'] loop
    execute format('drop policy if exists "public read" on public.%I', t);
    execute format('drop policy if exists "signed-in read" on public.%I', t);
    execute format('create policy "signed-in read" on public.%I for select to anon, authenticated using ((select public.session_ok()))', t);
  end loop;
end $$;

-- ---------- Email 通知（條件、收件人、寄送狀態；見 scraper/notify.py） ----------
-- 全站只有一組設定（id = 1）
create table if not exists public.notify_settings (
  id                int primary key default 1 check (id = 1),
  enabled           boolean     not null default false,
  recipients        text[]      not null default '{}',
  sender            text,
  filters           jsonb       not null default '{}',
  active_since      timestamptz not null default now(),  -- 只比對這個時間之後才第一次出現的物件
  test_requested_at timestamptz,
  test_done_at      timestamptz,
  test_result       text,
  updated_at        timestamptz not null default now()
);
insert into public.notify_settings (id) values (1) on conflict do nothing;
-- 兩個開關：enabled＝比對條件、send_enabled＝寄送 Email。剛加欄位時沿用原本的啟用狀態
alter table public.notify_settings add column if not exists send_enabled boolean;
update public.notify_settings set send_enabled = enabled where send_enabled is null;
alter table public.notify_settings alter column send_enabled set default false, alter column send_enabled set not null;
-- 測試信成功且之後沒改過收件人、寄件地址、金鑰，才能打開寄送 Email
alter table public.notify_settings add column if not exists test_ok boolean;
update public.notify_settings set test_ok = coalesce(test_result like '已寄給%', false) where test_ok is null;
update public.notify_settings set send_enabled = false where send_enabled and not test_ok;
alter table public.notify_settings alter column test_ok set default false, alter column test_ok set not null;

-- Resend 金鑰：網站只能寫入（notify_set_key），任何網站角色都讀不到，只有爬蟲的資料庫連線讀得到
create table if not exists public.notify_secrets (
  id         int primary key default 1 check (id = 1),
  resend_key text,
  updated_at timestamptz not null default now()
);

-- 符合條件的物件與寄送狀態：pending 待寄送、sent 已寄送、failed 連續失敗 3 次
create table if not exists public.notify_matches (
  source     text        not null,
  listing_id bigint      not null,
  matched_at timestamptz not null default now(),
  status     text        not null default 'pending' check (status in ('pending', 'sent', 'failed')),
  attempts   int         not null default 0,
  sent_at    timestamptz,
  error      text,
  primary key (source, listing_id),
  foreign key (source, listing_id) references public.listings (source, listing_id) on delete cascade
);
-- skipped：比對到時「寄送 Email」是關的，不會寄
alter table public.notify_matches drop constraint if exists notify_matches_status_check;
alter table public.notify_matches add constraint notify_matches_status_check
  check (status in ('pending', 'sent', 'failed', 'skipped'));
create index if not exists notify_matches_status_idx on public.notify_matches (status, matched_at);
create index if not exists notify_matches_matched_idx on public.notify_matches (matched_at desc);

-- 已跑完通知步驟的 GitHub 執行（判斷「最後一個跑完的爬蟲」用）
create table if not exists public.notify_finished (
  run_id      bigint primary key,
  finished_at timestamptz not null default now()
);

-- 網站用的函式：都要有效登入
create or replace function public.notify_get() returns json
language plpgsql stable security definer set search_path = '' as $$
begin
  if not public.session_ok() then raise exception '請先登入' using errcode = '42501'; end if;
  return (select json_build_object(
    'enabled', s.enabled, 'send_enabled', s.send_enabled, 'recipients', s.recipients, 'sender', s.sender, 'filters', s.filters,
    'active_since', s.active_since, 'test_requested_at', s.test_requested_at, 'test_done_at', s.test_done_at,
    'test_result', s.test_result, 'test_ok', s.test_ok, 'updated_at', s.updated_at,
    'key_set', coalesce((select k.resend_key is not null and k.resend_key <> '' from public.notify_secrets k where k.id = 1), false))
    from public.notify_settings s where s.id = 1);
end $$;

-- 比對開關打開或條件改變時重設 active_since：只看之後才出現的物件，不補寄
-- 寄送關掉時，還沒寄的改成 skipped，重新打開時不會一次補寄
drop function if exists public.notify_save(boolean, text[], text, jsonb);
create or replace function public.notify_save(p_enabled boolean, p_send_enabled boolean, p_recipients text[],
                                              p_sender text, p_filters jsonb)
returns void
language plpgsql volatile security definer set search_path = '' as $$
declare
  rcpt text[] := coalesce((select array_agg(distinct lower(trim(r)) order by lower(trim(r)))
                           from unnest(p_recipients) r where trim(r) <> ''), '{}');
  snd text := nullif(trim(p_sender), '');
  cur public.notify_settings;
  ok boolean;
begin
  if not public.session_ok() then raise exception '請先登入' using errcode = '42501'; end if;
  select * into cur from public.notify_settings where id = 1;
  -- 收件人或寄件地址改了，之前的測試信就不算數
  ok := cur.test_ok and cur.recipients = rcpt and cur.sender is not distinct from snd;
  if coalesce(p_send_enabled, false) and not ok then
    raise exception '要先寄測試信並成功，才能打開寄送 Email' using errcode = 'P0001';
  end if;
  update public.notify_settings s set
    active_since = case when s.filters is distinct from coalesce(p_filters, '{}'::jsonb)
                          or (p_enabled and not s.enabled) then now() else s.active_since end,
    enabled = coalesce(p_enabled, false),
    send_enabled = coalesce(p_send_enabled, false),
    recipients = rcpt,
    sender = snd,
    test_ok = ok,
    filters = coalesce(p_filters, '{}'::jsonb),
    updated_at = now()
  where s.id = 1;
  if not coalesce(p_send_enabled, false) then
    update public.notify_matches set status = 'skipped' where status = 'pending';
  end if;
end $$;

create or replace function public.notify_set_key(p_key text) returns void
language plpgsql volatile security definer set search_path = '' as $$
begin
  if not public.session_ok() then raise exception '請先登入' using errcode = '42501'; end if;
  insert into public.notify_secrets (id, resend_key, updated_at) values (1, nullif(trim(p_key), ''), now())
  on conflict (id) do update set resend_key = excluded.resend_key, updated_at = now();
  -- 換了金鑰要重新測試，寄送先關掉
  update public.notify_settings set test_ok = false, send_enabled = false where id = 1;
  update public.notify_matches set status = 'skipped' where status = 'pending';
end $$;

create or replace function public.notify_request_test() returns void
language plpgsql volatile security definer set search_path = '' as $$
begin
  if not public.session_ok() then raise exception '請先登入' using errcode = '42501'; end if;
  update public.notify_settings set test_requested_at = now() where id = 1;
end $$;

-- 寄送失敗的改回待寄送；不帶參數＝全部失敗的
create or replace function public.notify_retry(p_source text default null, p_listing_id bigint default null) returns int
language plpgsql volatile security definer set search_path = '' as $$
declare n int;
begin
  if not public.session_ok() then raise exception '請先登入' using errcode = '42501'; end if;
  update public.notify_matches set status = 'pending', attempts = 0, error = null
  where status = 'failed' and (p_source is null or (source = p_source and listing_id = p_listing_id));
  get diagnostics n = row_count;
  return n;
end $$;

alter table public.notify_settings enable row level security;
alter table public.notify_secrets  enable row level security;
alter table public.notify_matches  enable row level security;
alter table public.notify_finished enable row level security;
revoke all on public.notify_settings, public.notify_secrets, public.notify_matches, public.notify_finished
  from anon, authenticated;
grant select on public.notify_matches to anon, authenticated;
drop policy if exists "signed-in read" on public.notify_matches;
create policy "signed-in read" on public.notify_matches for select to anon, authenticated using ((select public.session_ok()));

revoke all on function public.notify_get(), public.notify_save(boolean, boolean, text[], text, jsonb), public.notify_set_key(text),
  public.notify_request_test(), public.notify_retry(text, bigint) from public;
grant execute on function public.notify_get(), public.notify_save(boolean, boolean, text[], text, jsonb), public.notify_set_key(text),
  public.notify_request_test(), public.notify_retry(text, bigint) to anon, authenticated;

notify pgrst, 'reload schema';
