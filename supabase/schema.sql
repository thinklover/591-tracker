-- 591-tracker 資料表。可重複執行，不會刪除既有資料。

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
  select distinct source, kind from public.listings where kind is not null;

-- 權限：網站需登入（Supabase Auth）才能讀取，未登入的 anon 什麼都讀不到；
-- 寫入只能用 service role（或資料庫擁有者）。請在 Supabase 關閉公開註冊，帳號由管理者在 Dashboard 建立。
alter table public.listings         enable row level security;
alter table public.scrape_runs      enable row level security;
alter table public.listing_details  enable row level security;
alter table public.listing_contacts enable row level security;

revoke all on public.listings, public.scrape_runs, public.listing_kinds, public.listing_details, public.listing_contacts
  from anon, authenticated;
grant select on public.listings, public.scrape_runs, public.listing_kinds, public.listing_details, public.listing_contacts
  to authenticated;
grant select, insert, update, delete on public.listings, public.scrape_runs, public.listing_details, public.listing_contacts
  to service_role;

do $$
declare t text;
begin
  foreach t in array array['listings', 'scrape_runs', 'listing_details', 'listing_contacts'] loop
    execute format('drop policy if exists "public read" on public.%I', t);
    execute format('drop policy if exists "signed-in read" on public.%I', t);
    execute format('create policy "signed-in read" on public.%I for select to authenticated using (true)', t);
  end loop;
end $$;

notify pgrst, 'reload schema';
