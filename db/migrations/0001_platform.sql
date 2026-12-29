-- 0001 Platform: extensions, schemas, service roles, shared helpers. PostgreSQL 15+.
-- Service roles are created NOLOGIN. Grant LOGIN and a password out of band, never in a migration.

create schema if not exists extensions;
create extension if not exists vector  with schema extensions;
create extension if not exists pg_trgm with schema extensions;

create schema core;
create schema global;
create schema app;
create schema ops;
comment on schema core   is 'Shared platform definitions. Changed only by migrations.';
comment on schema global is 'Approved public knowledge, reusable across customers. Never contains tenant information.';
comment on schema app    is 'Tenant-owned knowledge and intelligence. tenant_id and row-level security on every table.';
comment on schema ops    is 'Processing metadata: jobs, runs, review queue, audit. Ids and codes only, no business content.';

do $$
declare r text;
begin
  foreach r in array array['saarthi_api','saarthi_ingest','saarthi_tenant_worker','saarthi_dispatcher','saarthi_curator'] loop
    if not exists (select 1 from pg_roles where rolname = r) then
      execute format('create role %I nologin', r);
    end if;
    execute format('alter role %I set search_path = pg_catalog, extensions', r);   -- pgvector operators
    execute format('grant usage on schema extensions to %I', r);
  end loop;
end $$;

-- Time-ordered ids keep indexes compact. Replace the body with uuidv7() on PostgreSQL 18+.
create function core.uuid_v7() returns uuid language sql volatile set search_path = '' as $$
  select encode(set_bit(set_bit(overlay(uuid_send(gen_random_uuid())
    placing substring(int8send(floor(extract(epoch from clock_timestamp()) * 1000)::bigint) from 3) from 1 for 6), 52, 1), 53, 1), 'hex')::uuid
$$;

create domain core.sha256 as text check (value ~ '^[0-9a-f]{64}$');
create domain core.confidence as numeric(4,3) check (value between 0 and 1);

create function core.touch_updated_at() returns trigger language plpgsql set search_path = '' as $$
begin new.updated_at := now(); return new; end $$;

-- Deferred check: a fact must have at least one evidence row when its transaction commits.
-- Arguments: evidence table, column that points back at the fact. SECURITY DEFINER because it runs at commit,
-- when a worker has already given up its lease and can no longer see its own rows.
create function core.require_evidence() returns trigger language plpgsql security definer set search_path = '' as $$
declare ok boolean;
begin
  if tg_table_schema = 'app' then
    execute format('select exists (select 1 from %s where tenant_id = $1 and %I = $2)', tg_argv[0], tg_argv[1])
      into ok using (to_jsonb(new)->>'tenant_id')::uuid, new.id;
  else
    execute format('select exists (select 1 from %s where %I = $1)', tg_argv[0], tg_argv[1]) into ok using new.id;
  end if;
  if not ok then
    raise exception '%.% % has no evidence', tg_table_schema, tg_table_name, new.id using errcode = 'check_violation';
  end if;
  return null;
end $$;

-- A quote must really occur in the chunk it cites (ignoring whitespace). Stops invented citations.
-- Arguments: chunk table, column holding the chunk id. Runs as the caller, so an unreadable chunk cannot be cited.
create function core.verify_quote() returns trigger language plpgsql set search_path = '' as $$
declare chunk_id uuid := (to_jsonb(new)->>tg_argv[1])::uuid; body text;
begin
  if chunk_id is null or new.quote is null then return new; end if;
  if tg_argv[0] like 'app.%' then
    execute format('select content from %s where tenant_id = $1 and id = $2', tg_argv[0]) into body using (to_jsonb(new)->>'tenant_id')::uuid, chunk_id;
  else
    execute format('select content from %s where id = $1', tg_argv[0]) into body using chunk_id;
  end if;
  if body is null
     or strpos(regexp_replace(body, '\s+', ' ', 'g'), regexp_replace(btrim(new.quote), '\s+', ' ', 'g')) = 0 then
    raise exception 'quote does not occur in chunk %', chunk_id using errcode = 'check_violation';
  end if;
  return new;
end $$;
