-- =============================================================================
-- QLHT / TKB — Direct Browser-to-Supabase Cloud Schema & Row Level Security
-- Architecture modeled on QEnglish Cloud (Auth + PostgREST RLS + Realtime WSS)
--
-- Safe to run in EITHER:
--   1. A brand-new Supabase project dedicated to TKB, OR
--   2. An existing Supabase project (e.g. shared with QEnglish) — all tables
--      use the `tkb_*` prefix so there are ZERO naming collisions!
-- =============================================================================

-- 1. User Profiles (authenticated via Supabase Auth `auth.users`)
create table if not exists public.tkb_user_profiles (
    user_id uuid primary key references auth.users(id) on delete cascade,
    display_name text not null default 'Học viên QLHT',
    email text not null default '',
    avatar text not null default '📖',
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

alter table public.tkb_user_profiles enable row level security;

drop policy if exists "TKB users select own profile" on public.tkb_user_profiles;
create policy "TKB users select own profile"
on public.tkb_user_profiles for select
using (auth.uid() = user_id);

drop policy if exists "TKB users insert own profile" on public.tkb_user_profiles;
create policy "TKB users insert own profile"
on public.tkb_user_profiles for insert
with check (auth.uid() = user_id);

drop policy if exists "TKB users update own profile" on public.tkb_user_profiles;
create policy "TKB users update own profile"
on public.tkb_user_profiles for update
using (auth.uid() = user_id)
with check (auth.uid() = user_id);

drop policy if exists "TKB users delete own profile" on public.tkb_user_profiles;
create policy "TKB users delete own profile"
on public.tkb_user_profiles for delete
using (auth.uid() = user_id);

-- 2. Complete Isolated Timetable Workspace Snapshots (Real-time Sync across devices)
create table if not exists public.tkb_user_snapshots (
    user_id uuid primary key references auth.users(id) on delete cascade,
    revision bigint not null default 1,
    device_id text not null default '',
    device_name text not null default 'Web Browser',
    data_json jsonb not null default '{}'::jsonb,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

alter table public.tkb_user_snapshots enable row level security;

drop policy if exists "TKB users select own snapshot" on public.tkb_user_snapshots;
create policy "TKB users select own snapshot"
on public.tkb_user_snapshots for select
using (auth.uid() = user_id);

drop policy if exists "TKB users insert own snapshot" on public.tkb_user_snapshots;
create policy "TKB users insert own snapshot"
on public.tkb_user_snapshots for insert
with check (auth.uid() = user_id);

drop policy if exists "TKB users update own snapshot" on public.tkb_user_snapshots;
create policy "TKB users update own snapshot"
on public.tkb_user_snapshots for update
using (auth.uid() = user_id)
with check (auth.uid() = user_id);

drop policy if exists "TKB users delete own snapshot" on public.tkb_user_snapshots;
create policy "TKB users delete own snapshot"
on public.tkb_user_snapshots for delete
using (auth.uid() = user_id);

-- 3. Multi-Device Active Sessions Registry (concurrent logins + remote device sign-out)
create table if not exists public.tkb_user_devices (
    user_id uuid not null references auth.users(id) on delete cascade,
    device_id text not null,
    device_name text not null default 'Web Browser',
    platform text not null default 'web',
    user_agent text not null default '',
    is_revoked boolean not null default false,
    last_seen_at timestamptz not null default now(),
    created_at timestamptz not null default now(),
    primary key (user_id, device_id)
);

create index if not exists idx_tkb_user_devices_last_seen
    on public.tkb_user_devices (user_id, last_seen_at desc);

alter table public.tkb_user_devices enable row level security;

drop policy if exists "TKB users manage own devices" on public.tkb_user_devices;
create policy "TKB users manage own devices"
on public.tkb_user_devices for all
using (auth.uid() = user_id)
with check (auth.uid() = user_id);

-- 4. Cloud Backups (Versioned snapshots & safe pre-restore protection)
create table if not exists public.tkb_user_backups (
    id text not null,
    user_id uuid not null references auth.users(id) on delete cascade,
    label text not null default 'Cloud Snapshot',
    trigger_type text not null default 'manual',
    data_json jsonb not null default '{}'::jsonb,
    counts_json jsonb not null default '{}'::jsonb,
    created_at timestamptz not null default now(),
    primary key (user_id, id)
);

create index if not exists idx_tkb_backups_user_created
    on public.tkb_user_backups (user_id, created_at desc);

alter table public.tkb_user_backups enable row level security;

drop policy if exists "TKB users manage own backups" on public.tkb_user_backups;
create policy "TKB users manage own backups"
on public.tkb_user_backups for all
using (auth.uid() = user_id)
with check (auth.uid() = user_id);

-- 5. User-Scoped Audit Logs (Lịch sử chỉnh sửa TKB đa thiết bị)
create table if not exists public.tkb_audit_logs (
    id text not null,
    user_id uuid not null references auth.users(id) on delete cascade,
    device_id text not null default '',
    device_name text not null default 'Web Browser',
    entity_type text not null default 'schedule',
    entity_id text not null default '',
    action text not null default 'update',
    summary text not null default '',
    created_at timestamptz not null default now(),
    primary key (user_id, id)
);

create index if not exists idx_tkb_audit_user_created
    on public.tkb_audit_logs (user_id, created_at desc);

alter table public.tkb_audit_logs enable row level security;

drop policy if exists "TKB users manage own audit logs" on public.tkb_audit_logs;
create policy "TKB users manage own audit logs"
on public.tkb_audit_logs for all
using (auth.uid() = user_id)
with check (auth.uid() = user_id);

-- 6. Enable Supabase Realtime (CDC WebSocket Push) on TKB multi-device tables
alter table public.tkb_user_snapshots replica identity full;
alter table public.tkb_user_devices replica identity full;

do $$
begin
    if not exists (
        select 1 from pg_publication_tables
        where pubname = 'supabase_realtime' and schemaname = 'public' and tablename = 'tkb_user_snapshots'
    ) then
        alter publication supabase_realtime add table public.tkb_user_snapshots;
    end if;

    if not exists (
        select 1 from pg_publication_tables
        where pubname = 'supabase_realtime' and schemaname = 'public' and tablename = 'tkb_user_devices'
    ) then
        alter publication supabase_realtime add table public.tkb_user_devices;
    end if;
end $$;

-- 7. Explicit least-privilege table grants for authenticated users (RLS isolates by auth.uid())
grant usage on schema public to authenticated;
grant select, insert, update, delete on table
    public.tkb_user_profiles,
    public.tkb_user_snapshots,
    public.tkb_user_devices,
    public.tkb_user_backups,
    public.tkb_audit_logs
to authenticated;
