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

notify pgrst, 'reload schema';
