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

-- 權限：anon 只能讀；寫入只能用 service role（或資料庫擁有者）
alter table public.listings    enable row level security;
alter table public.scrape_runs enable row level security;

revoke all on public.listings, public.scrape_runs, public.listing_kinds from anon, authenticated;
grant select on public.listings, public.scrape_runs, public.listing_kinds to anon, authenticated;
grant select, insert, update, delete on public.listings, public.scrape_runs to service_role;

drop policy if exists "public read" on public.listings;
create policy "public read" on public.listings for select to anon, authenticated using (true);
drop policy if exists "public read" on public.scrape_runs;
create policy "public read" on public.scrape_runs for select to anon, authenticated using (true);

notify pgrst, 'reload schema';
