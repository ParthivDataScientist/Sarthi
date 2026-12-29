-- 0003 Tenancy: tenants, members, information circles and the session context that RLS relies on.

-- Set per transaction by the service. Unset means NULL, which matches no row: forgetting it fails closed.
create function app.current_tenant_id() returns uuid language sql stable set search_path = '' as
$$ select nullif(current_setting('app.tenant_id', true), '')::uuid $$;
create function app.current_user_id() returns uuid language sql stable set search_path = '' as
$$ select nullif(current_setting('app.user_id', true), '')::uuid $$;

create table app.tenants (
  id         uuid primary key default core.uuid_v7(),
  name       text not null,
  status     text not null default 'active' check (status in ('active','suspended','closing')),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
comment on table app.tenants is 'One row per customer company. Deleting it removes everything the customer owns.';

create table app.tenant_members (
  tenant_id  uuid not null references app.tenants on delete cascade,
  user_id    uuid not null,
  role       text not null check (role in ('admin','analyst','viewer')),
  status     text not null default 'active' check (status in ('active','disabled')),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  primary key (tenant_id, user_id)
);
create index on app.tenant_members (user_id);
comment on table  app.tenant_members is 'Maps a login to a tenant and a role. The only source of truth for who belongs where.';
comment on column app.tenant_members.user_id is 'The auth provider''s user id. On Supabase it references auth.users.';

do $$ begin
  if to_regclass('auth.users') is not null then
    alter table app.tenant_members add constraint tenant_members_user_fk foreign key (user_id) references auth.users (id) on delete cascade;
  end if;
end $$;

create table app.circles (
  tenant_id   uuid not null default app.current_tenant_id() references app.tenants on delete cascade,
  id          uuid not null default core.uuid_v7(),
  name        text not null,
  description text,
  created_at  timestamptz not null default now(),
  primary key (tenant_id, id),
  unique (tenant_id, name)
);
comment on table app.circles is 'Restricted information groups inside a tenant, for example Procurement or M&A.';

create table app.circle_members (
  tenant_id  uuid not null default app.current_tenant_id() references app.tenants on delete cascade,
  circle_id  uuid not null,
  user_id    uuid not null,
  added_by   uuid default app.current_user_id(),
  created_at timestamptz not null default now(),
  primary key (tenant_id, circle_id, user_id),
  foreign key (tenant_id, circle_id) references app.circles on delete cascade,
  foreign key (tenant_id, user_id)   references app.tenant_members on delete cascade
);
create index on app.circle_members (tenant_id, user_id);
comment on table app.circle_members is 'Who may see each circle. Tenant admins get no automatic access; adding themselves is audited.';

-- Used inside policies. SECURITY DEFINER avoids policy recursion; each takes no arguments and
-- reveals only the caller's own standing in the caller's own context.
create function app.member_role() returns text language sql stable security definer set search_path = '' as $$
  select m.role from app.tenant_members m
  where m.tenant_id = app.current_tenant_id() and m.user_id = app.current_user_id() and m.status = 'active'
$$;
create function app.my_circles() returns uuid[] language sql stable security definer set search_path = '' as $$
  select coalesce(array_agg(c.circle_id), '{}') from app.circle_members c
  where c.tenant_id = app.current_tenant_id() and c.user_id = app.current_user_id() and app.member_role() is not null
$$;
