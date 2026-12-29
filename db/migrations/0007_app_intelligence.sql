-- 0007 App intelligence: event matches, cards, inherited access, tenant matching and hybrid search.

create table app.tenant_global_matches (
  tenant_id             uuid not null default app.current_tenant_id() references app.tenants on delete cascade,
  id                    uuid not null default core.uuid_v7(),
  event_id              uuid not null references global.events,
  entry_relationship_id uuid not null,
  exposed_entity_id     uuid not null,
  match_basis           text not null check (match_basis in ('supplier_and_product','supplier','product','customer','direct')),
  depth                 integer not null check (depth >= 0),
  score                 core.confidence not null,
  status                text not null default 'new' check (status in ('new','relevant','not_relevant')),
  required_circle_ids   uuid[] not null default '{}',
  run_id                uuid,
  created_at            timestamptz not null default now(),
  updated_at            timestamptz not null default now(),
  primary key (tenant_id, id),
  unique (tenant_id, event_id, entry_relationship_id, exposed_entity_id),
  foreign key (tenant_id, entry_relationship_id) references app.entity_relationships,
  foreign key (tenant_id, exposed_entity_id)     references app.entities,
  foreign key (tenant_id, run_id)                references ops.processing_runs (tenant_id, id)
);
create index on app.tenant_global_matches (tenant_id, entry_relationship_id);
create index on app.tenant_global_matches (tenant_id, exposed_entity_id);
create index on app.tenant_global_matches (tenant_id, run_id);
comment on table  app.tenant_global_matches is 'A public event touching one thing this tenant cares about. Refers to the event; never copies it.';
comment on column app.tenant_global_matches.match_basis is 'How the event reached us. supplier_and_product is the strongest; product alone is only a market signal.';

create table app.match_path_steps (
  tenant_id       uuid not null default app.current_tenant_id() references app.tenants on delete cascade,
  match_id        uuid not null,
  step_no         integer not null check (step_no > 0),
  relationship_id uuid not null,
  primary key (tenant_id, match_id, step_no),
  foreign key (tenant_id, match_id)        references app.tenant_global_matches on delete cascade,
  foreign key (tenant_id, relationship_id) references app.entity_relationships
);
create index on app.match_path_steps (tenant_id, relationship_id);
comment on table app.match_path_steps is 'The chain of relationships behind a match, in order. Answers "why am I seeing this?"';

create table app.cards (
  tenant_id           uuid not null default app.current_tenant_id() references app.tenants on delete cascade,
  id                  uuid not null default core.uuid_v7(),
  kind                text not null check (kind in ('impact_brief','internal_insight')),
  event_id            uuid references global.events,
  title               text not null,
  summary             text not null,
  body                text not null,
  severity            integer not null check (severity between 1 and 5),
  confidence          core.confidence,
  reliability_grade   text check (reliability_grade in ('A','B','C','D')),
  status              text not null default 'draft' check (status in ('draft','published','withdrawn','archived')),
  supersedes_card_id  uuid,
  circle_id           uuid,
  required_circle_ids uuid[] not null default '{}',
  published_by        uuid,
  published_at        timestamptz,
  run_id              uuid,
  created_at          timestamptz not null default now(),
  updated_at          timestamptz not null default now(),
  primary key (tenant_id, id),
  foreign key (tenant_id, supersedes_card_id) references app.cards,
  foreign key (tenant_id, circle_id)          references app.circles,
  foreign key (tenant_id, run_id)             references ops.processing_runs (tenant_id, id),
  check ((kind = 'impact_brief') = (event_id is not null)),
  check (status <> 'published' or (published_by is not null and published_at is not null))
);
create index on app.cards (tenant_id, status, created_at desc);
create index on app.cards (tenant_id, event_id);
create index on app.cards (tenant_id, supersedes_card_id);
create index on app.cards (tenant_id, circle_id);
create index on app.cards (tenant_id, run_id);
comment on table  app.cards is 'What a person reads: an impact brief about a public event, or an insight from internal information.';
comment on column app.cards.supersedes_card_id is 'A corrected card is a new row. The text a decision was based on is never rewritten.';

create table app.card_entities (
  tenant_id uuid not null default app.current_tenant_id() references app.tenants on delete cascade,
  card_id   uuid not null,
  entity_id uuid not null,
  role      text not null check (role in ('subject','exposed','mentioned')),
  primary key (tenant_id, card_id, entity_id),
  foreign key (tenant_id, card_id)   references app.cards on delete cascade,
  foreign key (tenant_id, entity_id) references app.entities
);
create index on app.card_entities (tenant_id, entity_id);
comment on table app.card_entities is 'Which of the tenant''s entities a card is about.';

create table app.card_evidence (
  tenant_id         uuid not null default app.current_tenant_id() references app.tenants on delete cascade,
  id                uuid not null default core.uuid_v7(),
  card_id           uuid not null,
  usage             text not null default 'cited' check (usage in ('cited','context')),
  event_evidence_id uuid references global.event_evidence,
  chunk_id          uuid,
  relationship_id   uuid,
  match_id          uuid,
  quote             text,
  created_at        timestamptz not null default now(),
  primary key (tenant_id, id),
  foreign key (tenant_id, card_id)         references app.cards on delete cascade,
  foreign key (tenant_id, chunk_id)        references app.document_chunks,
  foreign key (tenant_id, relationship_id) references app.entity_relationships,
  foreign key (tenant_id, match_id)        references app.tenant_global_matches,
  check (num_nonnulls(event_evidence_id, chunk_id, relationship_id, match_id) = 1),
  check (usage <> 'cited' or chunk_id is null or quote is not null)
);
create index on app.card_evidence (tenant_id, card_id);
create index on app.card_evidence (tenant_id, chunk_id);
create index on app.card_evidence (tenant_id, relationship_id);
create index on app.card_evidence (tenant_id, match_id);
comment on table  app.card_evidence is 'Everything a card rests on: public evidence, private passages, relationships and matches. Exactly one per row.';
comment on column app.card_evidence.usage is 'cited appears in the card. context was given to the model but not cited; it must still be recorded, because it can still influence the text and so must restrict who reads it.';

create table app.card_reviews (
  tenant_id           uuid not null default app.current_tenant_id() references app.tenants on delete cascade,
  id                  uuid not null default core.uuid_v7(),
  card_id             uuid not null,
  user_id             uuid not null default app.current_user_id(),
  verdict             text not null check (verdict in ('useful','not_relevant','incorrect')),
  decision            text,
  outcome             text,
  outcome_recorded_at timestamptz,
  created_at          timestamptz not null default now(),
  updated_at          timestamptz not null default now(),
  primary key (tenant_id, id),
  unique (tenant_id, card_id, user_id),
  foreign key (tenant_id, card_id) references app.cards on delete cascade,
  check ((outcome is null) = (outcome_recorded_at is null))
);
comment on table app.card_reviews is 'What people thought of a card, what they decided, and how it turned out. The raw material for tuning scores.';

-- ------------------------------------------------------------ inherited access
-- required_circle_ids is always recomputed here, never accepted from a client. SECURITY DEFINER because
-- the answer must include evidence the current user cannot see. The owner must not be subject to RLS on
-- these tables, which is why the tables are not set to FORCE row-level security (see 0008).

create function app.prepare_match() returns trigger language plpgsql security definer set search_path = '' as $$
begin
  select coalesce(array_agg(distinct x.c order by x.c), '{}') into new.required_circle_ids from (
    select e.circle_id as c from app.entities e where e.tenant_id = new.tenant_id and e.id = new.exposed_entity_id
    union all
    select unnest(r.required_circle_ids) from app.entity_relationships r
    where r.tenant_id = new.tenant_id and (r.id = new.entry_relationship_id
       or r.id in (select s.relationship_id from app.match_path_steps s where s.tenant_id = new.tenant_id and s.match_id = new.id))
  ) x where x.c is not null;
  return new;
end $$;
create trigger prepare before insert or update on app.tenant_global_matches for each row execute function app.prepare_match();

create function app.prepare_card() returns trigger language plpgsql security definer set search_path = '' as $$
begin
  select coalesce(array_agg(distinct x.c order by x.c), '{}') into new.required_circle_ids from (
    select new.circle_id as c
    union all
    select e.circle_id from app.card_entities ce join app.entities e on e.tenant_id = ce.tenant_id and e.id = ce.entity_id
    where ce.tenant_id = new.tenant_id and ce.card_id = new.id
    union all
    select d.circle_id from app.card_evidence ev
    join app.document_chunks c on c.tenant_id = ev.tenant_id and c.id = ev.chunk_id
    join app.documents d       on d.tenant_id = c.tenant_id and d.id = c.document_id
    where ev.tenant_id = new.tenant_id and ev.card_id = new.id
    union all
    select unnest(r.required_circle_ids) from app.card_evidence ev
    join app.entity_relationships r on r.tenant_id = ev.tenant_id and r.id = ev.relationship_id
    where ev.tenant_id = new.tenant_id and ev.card_id = new.id
    union all
    select unnest(m.required_circle_ids) from app.card_evidence ev
    join app.tenant_global_matches m on m.tenant_id = ev.tenant_id and m.id = ev.match_id
    where ev.tenant_id = new.tenant_id and ev.card_id = new.id
  ) x where x.c is not null;

  if new.status = 'published' and (tg_op = 'INSERT' or old.status <> 'published') then
    if not exists (select 1 from app.card_evidence ev where ev.tenant_id = new.tenant_id and ev.card_id = new.id
                   and ev.usage = 'cited' and (ev.event_evidence_id is not null or ev.chunk_id is not null)) then
      raise exception 'card % cites no document', new.id using errcode = 'check_violation';
    end if;
    new.published_by := coalesce(app.current_user_id(), new.published_by);
    new.published_at := now();
  end if;
  return new;
end $$;
create trigger prepare before insert or update on app.cards for each row execute function app.prepare_card();

-- A child row changed: rewrite the parent so its "prepare" trigger recomputes access.
-- Arguments: parent table, child column holding the parent id.
create function app.refresh_parent_access() returns trigger language plpgsql security definer set search_path = '' as $$
declare r jsonb := to_jsonb(case when tg_op = 'DELETE' then old else new end);
begin
  execute format('update %s set required_circle_ids = required_circle_ids where tenant_id = $1 and id = $2', tg_argv[0])
    using (r->>'tenant_id')::uuid, (r->>tg_argv[1])::uuid;
  return null;
end $$;
create trigger refresh_access after insert or update or delete on app.relationship_evidence
  for each row execute function app.refresh_parent_access('app.entity_relationships', 'relationship_id');
create trigger refresh_access after insert or update or delete on app.match_path_steps
  for each row execute function app.refresh_parent_access('app.tenant_global_matches', 'match_id');
create trigger refresh_access after insert or update or delete on app.card_evidence
  for each row execute function app.refresh_parent_access('app.cards', 'card_id');
create trigger refresh_access after insert or update or delete on app.card_entities
  for each row execute function app.refresh_parent_access('app.cards', 'card_id');

-- A source's restriction changed: push it to everything built on that source.
create function app.propagate_access() returns trigger language plpgsql security definer set search_path = '' as $$
begin
  if tg_table_name = 'documents' then
    update app.entity_relationships r set required_circle_ids = r.required_circle_ids
    where r.tenant_id = new.tenant_id and r.id in (
      select re.relationship_id from app.relationship_evidence re join app.document_chunks c on c.tenant_id = re.tenant_id and c.id = re.chunk_id
      where c.tenant_id = new.tenant_id and c.document_id = new.id);
    update app.cards k set required_circle_ids = k.required_circle_ids
    where k.tenant_id = new.tenant_id and k.id in (
      select ev.card_id from app.card_evidence ev join app.document_chunks c on c.tenant_id = ev.tenant_id and c.id = ev.chunk_id
      where c.tenant_id = new.tenant_id and c.document_id = new.id);
  elsif tg_table_name = 'entities' then
    update app.entity_relationships r set required_circle_ids = r.required_circle_ids
    where r.tenant_id = new.tenant_id and new.id in (r.subject_entity_id, r.object_entity_id, r.counterparty_entity_id);
    update app.tenant_global_matches m set required_circle_ids = m.required_circle_ids
    where m.tenant_id = new.tenant_id and m.exposed_entity_id = new.id;
    update app.cards k set required_circle_ids = k.required_circle_ids
    where k.tenant_id = new.tenant_id and k.id in (select ce.card_id from app.card_entities ce where ce.tenant_id = new.tenant_id and ce.entity_id = new.id);
  elsif tg_table_name = 'entity_relationships' then
    update app.tenant_global_matches m set required_circle_ids = m.required_circle_ids
    where m.tenant_id = new.tenant_id and (m.entry_relationship_id = new.id
       or m.id in (select s.match_id from app.match_path_steps s where s.tenant_id = new.tenant_id and s.relationship_id = new.id));
    update app.cards k set required_circle_ids = k.required_circle_ids
    where k.tenant_id = new.tenant_id and k.id in (select ev.card_id from app.card_evidence ev where ev.tenant_id = new.tenant_id and ev.relationship_id = new.id);
  else
    update app.cards k set required_circle_ids = k.required_circle_ids
    where k.tenant_id = new.tenant_id and k.id in (select ev.card_id from app.card_evidence ev where ev.tenant_id = new.tenant_id and ev.match_id = new.id);
  end if;
  return null;
end $$;
create trigger propagate_access after update on app.documents for each row
  when (old.circle_id is distinct from new.circle_id) execute function app.propagate_access();
create trigger propagate_access after update on app.entities for each row
  when (old.circle_id is distinct from new.circle_id) execute function app.propagate_access();
create trigger propagate_access after update on app.entity_relationships for each row
  when (old.required_circle_ids is distinct from new.required_circle_ids) execute function app.propagate_access();
create trigger propagate_access after update on app.tenant_global_matches for each row
  when (old.required_circle_ids is distinct from new.required_circle_ids) execute function app.propagate_access();

create trigger verify_quote before insert or update on app.card_evidence
  for each row execute function core.verify_quote('app.document_chunks', 'chunk_id');
create constraint trigger needs_evidence after insert on app.cards deferrable initially deferred
  for each row execute function core.require_evidence('app.card_evidence', 'card_id');

-- The person confirming a mapping is whoever is signed in, not whoever the request names.
create function app.stamp_confirmation() returns trigger language plpgsql set search_path = '' as $$
begin
  if new.status = 'confirmed' and (tg_op = 'INSERT' or old.status <> 'confirmed') then
    new.confirmed_by := coalesce(app.current_user_id(), new.confirmed_by);
  end if;
  return new;
end $$;
create trigger stamp before insert or update on app.entity_global_mappings for each row execute function app.stamp_confirmation();

do $$ declare t text; begin
  foreach t in array array['tenants','tenant_members','documents','entities','entity_global_mappings','entity_relationships','tenant_global_matches','cards','card_reviews'] loop
    execute format('create trigger touch before update on app.%I for each row execute function core.touch_updated_at()', t);
  end loop;
  foreach t in array array['tenant_members','circles','circle_members','documents','entities','entity_global_mappings','entity_relationships','cards'] loop
    execute format('create trigger audit after insert or update or delete on app.%I for each row execute function ops.audit_row()', t);
  end loop;
end $$;

-- ------------------------------------------------------------ human decision

-- Records a decision on a proposed relationship and closes its queue item together.
create function app.review_relationship(p_id uuid, p_decision text) returns boolean language plpgsql set search_path = '' as $$
begin
  if p_decision is null or p_decision not in ('confirmed','rejected') then
    raise exception 'decision must be confirmed or rejected' using errcode = 'check_violation';
  end if;
  update app.entity_relationships set status = p_decision
  where tenant_id = app.current_tenant_id() and id = p_id and status = 'proposed';
  if not found then return false; end if;
  update ops.review_items set status = 'resolved', resolved_at = now(), resolved_by = app.current_user_id(),
         resolution = case p_decision when 'confirmed' then 'approved' else 'rejected' end
  where tenant_id = app.current_tenant_id() and subject_table = 'app.entity_relationships' and subject_id = p_id and status <> 'resolved';
  return true;
end $$;

-- ------------------------------------------------------------ matching
-- Relational and deterministic. Vector similarity plays no part: being similar is not being connected.
-- Runs as the caller, so row-level security applies to every table it reads.

create function app.match_event(p_event_id uuid, p_max_depth integer default 5)
returns table (entry_relationship_id uuid, exposed_entity_id uuid, match_basis text, depth integer, path uuid[], score numeric)
language sql stable set search_path = '' as $$
  with recursive
  me as (
    select e.id from app.entities e where e.tenant_id = (select app.current_tenant_id()) and e.is_self
  ),
  hit as (   -- the tenant's own entities that this event is about
    select distinct m.entity_id as id
    from global.events ev
    join global.event_entities ee on ee.event_id = ev.id
    join global.entities ge       on ge.id = ee.entity_id
    join global.entities gm       on coalesce(gm.merged_into_id, gm.id) = coalesce(ge.merged_into_id, ge.id)
    join app.entity_global_mappings m on m.global_entity_id = gm.id
    where ev.id = p_event_id and ev.status = 'confirmed'
      and m.tenant_id = (select app.current_tenant_id()) and m.status = 'confirmed'
  ),
  live as (
    select r.id, t.traversal, r.subject_entity_id as s, r.object_entity_id as o, r.counterparty_entity_id as c, r.criticality
    from app.entity_relationships r
    join core.relationship_types t on t.code = r.relationship_type_code
    where r.tenant_id = (select app.current_tenant_id()) and r.status = 'confirmed'
      and (r.valid_from is null or r.valid_from <= current_date)
      and (r.valid_to   is null or r.valid_to   >= current_date)
  ),
  entry as (
    select l.id, l.o as entity_id, l.criticality, true as flows,           -- what we buy: impact flows downstream
           case when l.s in (select id from hit) and l.o in (select id from hit) then 'supplier_and_product'
                when l.s in (select id from hit) then 'supplier' else 'product' end as basis
    from live l where l.traversal = 'supply' and l.c in (select id from me)
      and (l.s in (select id from hit) or l.o in (select id from hit))
    union all
    select l.id, l.c, l.criticality, false, 'customer'                      -- who we sell to
    from live l where l.traversal = 'supply' and l.s in (select id from me) and l.c in (select id from hit)
    union all
    select l.id, l.o, l.criticality, false, 'direct'                        -- what we make, run, or compete with
    from live l where l.traversal = 'direct' and l.s in (select id from me) and l.o in (select id from hit)
  ),
  edge as (
    select l.id, l.s as a, l.o as b from live l where l.traversal = 'transform'
    union all
    select l.id, l.o, l.c from live l where l.traversal = 'supply' and l.s in (select id from me)
  ),
  walk as (
    select e.id as entry_id, e.entity_id, e.basis, e.criticality, e.flows, 0 as depth,
           array[e.id] as path, array[e.entity_id] as seen
    from entry e
    union all
    select w.entry_id, g.b, w.basis, w.criticality, w.flows, w.depth + 1, w.path || g.id, w.seen || g.b
    from walk w join edge g on g.a = w.entity_id
    where w.flows and w.depth < p_max_depth and not g.b = any (w.seen)      -- recycle loops exist in real plants
  )
  select distinct on (w.entry_id, w.entity_id)
    w.entry_id, w.entity_id, w.basis, w.depth, w.path,
    -- ASSUMPTION: starting weights. Tune them from app.card_reviews.
    round((case w.basis when 'supplier_and_product' then 1.0 when 'direct' then 0.8 when 'customer' then 0.7 when 'supplier' then 0.5 else 0.3 end)
          * (w.criticality / 5.0) * power(0.8, w.depth), 3)
  from walk w
  order by w.entry_id, w.entity_id, w.depth, w.path
$$;

-- Stores matches with their paths. Safe to repeat: existing matches are left alone.
create function app.record_matches(p_event_id uuid, p_run_id uuid default null) returns integer
language plpgsql set search_path = '' as $$
declare m record; new_id uuid; n integer := 0;
begin
  for m in select * from app.match_event(p_event_id) loop
    insert into app.tenant_global_matches (event_id, entry_relationship_id, exposed_entity_id, match_basis, depth, score, run_id)
    values (p_event_id, m.entry_relationship_id, m.exposed_entity_id, m.match_basis, m.depth, m.score, p_run_id)
    on conflict (tenant_id, event_id, entry_relationship_id, exposed_entity_id) do nothing
    returning id into new_id;
    if new_id is not null then
      insert into app.match_path_steps (match_id, step_no, relationship_id)
      select new_id, s.n, s.rel from unnest(m.path) with ordinality s(rel, n);
      n := n + 1;
    end if;
  end loop;
  return n;
end $$;

-- One job per active tenant, so no process ever queries across tenants to see who is affected.
create function ops.fan_out_event(p_event_id uuid, p_reason text default 'confirmed') returns integer
language sql set search_path = '' as $$
  with ins as (
    insert into ops.jobs (tenant_id, kind, payload, idempotency_key)
    select t.id, 'match_event', jsonb_build_object('event_id', p_event_id, 'reason', p_reason), p_event_id || ':' || p_reason
    from app.tenants t
    where t.status = 'active' and exists (select 1 from global.events e where e.id = p_event_id and e.status <> 'proposed')
    order by t.id
    on conflict do nothing
    returning 1
  ) select count(*)::integer from ins
$$;

-- ------------------------------------------------------------ hybrid search (reciprocal rank fusion)
-- Both run as the caller. Pass a null vector for keyword-only search.

create function app.search_chunks(p_query text, p_vector extensions.halfvec, p_model_id uuid, p_limit integer default 10)
returns table (chunk_id uuid, document_id uuid, content text, score numeric)
language sql stable set search_path = '' as $$
  with readable as materialized (
    select c.id, c.document_id, c.content, c.content_tsv
    from app.document_chunks c
    join app.document_versions v on v.tenant_id = c.tenant_id and v.id = c.document_version_id and v.is_current
    join app.documents d         on d.tenant_id = c.tenant_id and d.id = c.document_id and d.status = 'active'
    where c.tenant_id = (select app.current_tenant_id())
  ),
  kw as (
    select r.id, row_number() over (order by ts_rank_cd(r.content_tsv, q.q) desc, r.id) as rank
    from readable r, websearch_to_tsquery('english', p_query) q(q)
    where r.content_tsv @@ q.q order by rank limit 50
  ),
  vec as (
    select r.id, row_number() over (order by e.embedding operator(extensions.<=>) p_vector, r.id) as rank
    from readable r
    join app.chunk_embeddings e on e.tenant_id = (select app.current_tenant_id()) and e.chunk_id = r.id and e.embedding_model_id = p_model_id
    where p_vector is not null order by rank limit 50
  )
  select r.id, r.document_id, r.content, round(sum(1.0 / (60 + f.rank)), 6)
  from (select * from kw union all select * from vec) f join readable r on r.id = f.id
  group by r.id, r.document_id, r.content order by 4 desc, r.id limit p_limit
$$;

create function global.search_chunks(p_query text, p_vector extensions.halfvec, p_model_id uuid, p_limit integer default 10)
returns table (chunk_id uuid, document_id uuid, content text, score numeric)
language plpgsql stable set search_path = '' as $$
declare dims integer;
begin
  select m.dimensions into dims from core.embedding_models m where m.id = p_model_id;
  -- The cast and the literal model id must match the partial index exactly for it to be used.
  return query execute format($q$
    with kw as (
      select c.id, row_number() over (order by ts_rank_cd(c.content_tsv, q.q) desc, c.id) as rank
      from global.document_chunks c, websearch_to_tsquery('english', $1) q(q)
      where c.content_tsv @@ q.q order by rank limit 50
    ),
    near as (
      select e.chunk_id as id, e.embedding::extensions.halfvec(%1$s) operator(extensions.<=>) $2::extensions.halfvec(%1$s) as dist
      from global.chunk_embeddings e
      where e.embedding_model_id = %2$L and $2 is not null
      order by e.embedding::extensions.halfvec(%1$s) operator(extensions.<=>) $2::extensions.halfvec(%1$s) limit 50
    ),
    vec as (select n.id, row_number() over (order by n.dist, n.id) as rank from near n)
    select c.id, d.id, c.content, round(sum(1.0 / (60 + f.rank)), 6)
    from (select * from kw union all select * from vec) f
    join global.document_chunks c   on c.id = f.id
    join global.document_versions v on v.id = c.document_version_id and v.is_current
    join global.documents d         on d.id = v.document_id and d.status = 'active' and d.duplicate_of_document_id is null
    group by c.id, d.id, c.content order by 4 desc, c.id limit $3$q$, coalesce(dims, 1), p_model_id)
  using p_query, p_vector, p_limit;
end $$;
