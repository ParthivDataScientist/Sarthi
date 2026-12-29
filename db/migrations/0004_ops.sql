-- 0004 Operations: jobs, runs, review queue, audit. Rows here hold ids, codes and counts, never business text.

create table ops.processing_stages (
  code        text primary key check (code ~ '^[a-z_]+$'),
  sort_order  integer not null unique,
  description text not null
);
comment on table ops.processing_stages is 'The fixed steps of the pipeline, in order.';
insert into ops.processing_stages values
  ('fetch',10,'Obtain the original and store it unchanged'),
  ('extract_text',20,'Turn PDF, HTML or DOCX into text'),
  ('clean',30,'Remove boilerplate, detect language, create a version'),
  ('chunk',40,'Split by section, paragraph and token budget'),
  ('embed',50,'Create vectors for one embedding model'),
  ('extract_entities',60,'Find mentions'),
  ('resolve_entities',70,'Link mentions to known entities'),
  ('extract_events',80,'Find and classify events'),
  ('extract_relationships',90,'Propose relationships'),
  ('match_event',100,'Match a public event against one tenant'),
  ('generate_card',110,'Write an impact brief');

create table ops.processing_versions (
  id               uuid primary key default core.uuid_v7(),
  stage_code       text not null references ops.processing_stages,
  code_version     text not null,
  provider         text,
  model_name       text,
  prompt_version   text,
  prompt_sha256    core.sha256,
  config           jsonb not null default '{}' check (jsonb_typeof(config) = 'object'),
  ontology_version integer references core.ontology_versions,
  created_at       timestamptz not null default now(),
  unique nulls not distinct (stage_code, code_version, provider, model_name, prompt_version, prompt_sha256, config, ontology_version)
);
comment on table ops.processing_versions is 'An exact recipe: code, model, prompt, settings and ontology. Answers "what produced this?" and makes reprocessing selective.';

create table ops.jobs (
  id              bigint generated always as identity primary key,
  tenant_id       uuid references app.tenants on delete cascade,
  parent_job_id   bigint references ops.jobs on delete set null,
  kind            text not null,
  payload         jsonb not null default '{}' check (jsonb_typeof(payload) = 'object'),
  idempotency_key text not null,
  status          text not null default 'queued' check (status in ('queued','running','succeeded','dead')),
  priority        integer not null default 100,
  attempts        integer not null default 0,
  max_attempts    integer not null default 5 check (max_attempts > 0),
  run_after       timestamptz not null default now(),
  lease_token     text,
  leased_until    timestamptz,
  last_error_code text check (length(last_error_code) <= 100),
  created_at      timestamptz not null default now(),
  finished_at     timestamptz,
  unique nulls not distinct (tenant_id, kind, idempotency_key),
  check ((status = 'running') = (lease_token is not null and leased_until is not null))
);
create index on ops.jobs (priority, run_after, id) where status in ('queued','running');
create index on ops.jobs (parent_job_id);
comment on table  ops.jobs is 'The work queue. A null tenant_id means public pipeline work.';
comment on column ops.jobs.payload is 'Ids and options only. A worker reads this before it takes on a tenant, so it must never hold private text.';
comment on column ops.jobs.lease_token is 'Random per claim. Proves the holder still owns the job and unlocks that tenant''s rows for the worker.';

create table ops.processing_runs (
  id                    uuid primary key default core.uuid_v7(),
  tenant_id             uuid references app.tenants on delete cascade,
  job_id                bigint references ops.jobs on delete set null,
  parent_run_id         uuid references ops.processing_runs on delete set null,
  processing_version_id uuid not null references ops.processing_versions,
  input_kind            text not null check (input_kind in ('source','document','document_version','chunk','entity_mention','event','relationship','card')),
  input_id              uuid not null,
  input_sha256          core.sha256 not null,
  status                text not null default 'running' check (status in ('running','succeeded','failed')),
  error_code            text check (length(error_code) <= 100),
  input_tokens          integer,
  output_tokens         integer,
  cost_usd              numeric(12,6),
  started_at            timestamptz not null default now(),
  finished_at           timestamptz,
  unique (tenant_id, id)
);
create unique index processing_runs_once on ops.processing_runs (tenant_id, processing_version_id, input_id, input_sha256)
  nulls not distinct where status = 'succeeded';
create index on ops.processing_runs (job_id);
create index on ops.processing_runs (parent_run_id);
create index on ops.processing_runs (processing_version_id);
create index on ops.processing_runs (input_id);
comment on table  ops.processing_runs is 'One row per attempt at one step on one input, for every stage. Carries outcome, error code, tokens and cost.';
comment on column ops.processing_runs.input_sha256 is 'Fingerprint of everything the step read. The same recipe on the same input can succeed only once.';

create table ops.review_items (
  id            uuid primary key default core.uuid_v7(),
  tenant_id     uuid references app.tenants on delete cascade,
  subject_table text not null check (subject_table in ('global.entities','global.events','global.entity_mentions',
                  'app.entities','app.entity_global_mappings','app.entity_relationships','app.cards')),
  subject_id    uuid not null,
  reason_code   text not null check (length(reason_code) <= 100),
  priority      integer not null default 100,
  status        text not null default 'open' check (status in ('open','claimed','resolved')),
  assigned_to   uuid,
  resolution    text check (resolution in ('approved','rejected','edited')),
  resolved_by   uuid,
  resolved_at   timestamptz,
  run_id        uuid references ops.processing_runs on delete set null,
  created_at    timestamptz not null default now(),
  check ((status = 'resolved') = (resolution is not null))
);
create unique index review_items_open_once on ops.review_items (tenant_id, subject_table, subject_id) nulls not distinct where status <> 'resolved';
create index on ops.review_items (tenant_id, status, priority, created_at);
create index on ops.review_items (run_id);
comment on table ops.review_items is 'Queue of AI proposals waiting for a person. Points at the record; the record holds the content and its access rules.';

create table ops.audit_log (
  id              bigint generated always as identity primary key,
  occurred_at     timestamptz not null default now(),
  tenant_id       uuid,
  actor_role      text not null,
  actor_user_id   uuid,
  table_name      text not null,
  row_id          text,
  action          text not null check (action in ('insert','update','delete')),
  changed_columns text[],
  old_status      text,
  new_status      text
);
create index on ops.audit_log (tenant_id, occurred_at desc);
create index on ops.audit_log (row_id);
comment on table ops.audit_log is 'Append-only record of who changed what. Column names and status only, so it can outlive an offboarded tenant.';

-- SECURITY DEFINER so services need no INSERT grant on the log and cannot forge entries.
create function ops.audit_row() returns trigger language plpgsql security definer set search_path = '' as $$
declare
  n jsonb := case when tg_op <> 'DELETE' then to_jsonb(new) end;
  o jsonb := case when tg_op <> 'INSERT' then to_jsonb(old) end;
  r jsonb := coalesce(n, o);
  cols text[];
begin
  if tg_op = 'UPDATE' then
    select array_agg(k.key order by k.key) into cols from jsonb_each(n) k where k.value is distinct from o->k.key and k.key <> 'updated_at';
    if cols is null then return null; end if;
  end if;
  insert into ops.audit_log (tenant_id, actor_role, actor_user_id, table_name, row_id, action, changed_columns, old_status, new_status)
  values ((r->>'tenant_id')::uuid, session_user, app.current_user_id(), tg_table_schema || '.' || tg_table_name,
          coalesce(r->>'id', r->>'user_id', r->>'entity_id'), lower(tg_op), cols, o->>'status', n->>'status');
  return null;
end $$;

-- ------------------------------------------------------------ queue functions

-- Atomically claims one job. Expired leases are reclaimed; exhausted ones become dead.
create function ops.claim_job(p_token text, p_kinds text[], p_lease interval default '5 minutes')
returns setof ops.jobs language sql set search_path = '' as $$
  with reaped as (
    update ops.jobs set status = 'dead', finished_at = now(), lease_token = null, leased_until = null,
                        last_error_code = coalesce(last_error_code, 'lease_expired')
    where status = 'running' and leased_until < now() and attempts >= max_attempts
  )
  update ops.jobs set status = 'running', attempts = attempts + 1, lease_token = p_token, leased_until = now() + p_lease
  where id = (
    select j.id from ops.jobs j
    where j.kind = any (p_kinds) and j.attempts < j.max_attempts
      and ((j.status = 'queued' and j.run_after <= now()) or (j.status = 'running' and j.leased_until < now()))
    order by j.priority, j.run_after, j.id
    limit 1 for update skip locked
  )
  returning *
$$;

-- False means the lease was lost: roll the transaction back, another worker owns the job.
create function ops.finish_job(p_id bigint, p_token text, p_error_code text default null)
returns boolean language sql set search_path = '' as $$
  with done as (
    update ops.jobs set
      status          = case when p_error_code is null then 'succeeded' when attempts >= max_attempts then 'dead' else 'queued' end,
      run_after       = case when p_error_code is null then run_after else now() + make_interval(secs => 30 * power(2, attempts)) end,
      finished_at     = case when p_error_code is null or attempts >= max_attempts then now() end,
      last_error_code = p_error_code, lease_token = null, leased_until = null
    where id = p_id and status = 'running' and lease_token = p_token
    returning 1
  ) select exists (select 1 from done)
$$;

-- The tenant a worker may touch right now: the one whose job it holds a live lease on. Nothing else.
create function app.job_tenant_id() returns uuid language sql stable security definer set search_path = '' as $$
  select j.tenant_id from ops.jobs j
  where j.id = nullif(current_setting('app.job_id', true), '')::bigint
    and j.lease_token = current_setting('app.job_token', true)
    and j.status = 'running' and j.leased_until > now()
$$;

-- First statement of every worker transaction. Returns the tenant, or null if the lease is gone.
create function ops.enter_job(p_id bigint, p_token text) returns uuid language plpgsql set search_path = '' as $$
declare t uuid;
begin
  perform set_config('app.job_id', p_id::text, true), set_config('app.job_token', p_token, true);
  t := app.job_tenant_id();
  perform set_config('app.tenant_id', coalesce(t::text, ''), true), set_config('app.user_id', '', true);
  return t;
end $$;
