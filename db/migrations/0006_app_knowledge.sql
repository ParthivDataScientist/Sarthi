-- 0006 App knowledge: private documents, entities, taxonomy and evidence-backed relationships.
-- Every key starts with tenant_id and every reference is (tenant_id, id), so a row cannot point at
-- another tenant's row even when it is written by a role that bypasses row-level security.

create table app.tenant_sources (
  tenant_id    uuid not null default app.current_tenant_id() references app.tenants on delete cascade,
  id           uuid not null default core.uuid_v7(),
  name         text not null,
  kind         text not null check (kind in ('internal','field_team','paid_report','subscription')),
  license_code text not null default 'tenant_owned' references core.license_policies,
  created_at   timestamptz not null default now(),
  primary key (tenant_id, id),
  unique (tenant_id, name)
);
comment on table app.tenant_sources is 'Where a tenant''s own content comes from, including paid reports that must stay private.';

create table app.documents (
  tenant_id        uuid not null default app.current_tenant_id() references app.tenants on delete cascade,
  id               uuid not null default core.uuid_v7(),
  tenant_source_id uuid not null,
  title            text not null,
  kind             text not null check (kind in ('report','field_note','contract','meeting_note','other')),
  circle_id        uuid,
  status           text not null default 'active' check (status in ('active','withdrawn')),
  created_by       uuid default app.current_user_id(),
  created_at       timestamptz not null default now(),
  updated_at       timestamptz not null default now(),
  primary key (tenant_id, id),
  foreign key (tenant_id, tenant_source_id) references app.tenant_sources,
  foreign key (tenant_id, circle_id)        references app.circles
);
create index on app.documents (tenant_id, tenant_source_id);
create index on app.documents (tenant_id, circle_id);
comment on table  app.documents is 'A tenant''s own documents and field intelligence.';
comment on column app.documents.circle_id is 'Null means the whole tenant may see it. Everything derived from the document inherits this.';

create table app.document_versions (
  tenant_id      uuid not null default app.current_tenant_id() references app.tenants on delete cascade,
  id             uuid not null default core.uuid_v7(),
  document_id    uuid not null,
  version_no     integer not null default 1 check (version_no > 0),
  is_current     boolean not null default true,
  language_code  text not null default 'en' check (language_code ~ '^[a-z]{2,3}$'),
  raw_object_key text not null,
  raw_sha256     core.sha256 not null,
  clean_text     text,
  clean_sha256   core.sha256,
  run_id         uuid,
  created_at     timestamptz not null default now(),
  primary key (tenant_id, id),
  unique (tenant_id, document_id, version_no),
  unique (tenant_id, id, document_id),
  foreign key (tenant_id, document_id) references app.documents on delete cascade,
  foreign key (tenant_id, run_id)      references ops.processing_runs (tenant_id, id),
  check (starts_with(raw_object_key, tenant_id::text || '/')),
  check ((clean_text is null) = (clean_sha256 is null))
);
create unique index on app.document_versions (tenant_id, document_id) where is_current;
create index on app.document_versions (tenant_id, run_id);
comment on table  app.document_versions is 'Each uploaded revision. Clean text is filled in by the worker.';
comment on column app.document_versions.raw_object_key is 'Path of the untouched original. Must sit under the tenant''s own folder.';

create table app.document_chunks (
  tenant_id           uuid not null default app.current_tenant_id() references app.tenants on delete cascade,
  id                  uuid not null default core.uuid_v7(),
  document_id         uuid not null,
  document_version_id uuid not null,
  chunker_version     text not null,
  seq                 integer not null check (seq >= 0),
  kind                text not null default 'paragraph' check (kind in ('heading','paragraph','list','table')),
  section_path        text[] not null default '{}',
  char_start          integer not null check (char_start >= 0),
  char_end            integer not null,
  token_count         integer not null check (token_count > 0),
  content             text not null,
  content_tsv         tsvector generated always as (to_tsvector('english'::regconfig, content)) stored,
  run_id              uuid,
  primary key (tenant_id, id),
  unique (tenant_id, document_version_id, chunker_version, seq),
  unique (tenant_id, id, document_id),
  foreign key (tenant_id, document_version_id, document_id) references app.document_versions (tenant_id, id, document_id) on delete cascade,
  foreign key (tenant_id, run_id) references ops.processing_runs (tenant_id, id),
  check (char_end > char_start)
);
create index on app.document_chunks (tenant_id, document_id);
create index on app.document_chunks (tenant_id, document_version_id, document_id);
create index on app.document_chunks (tenant_id, run_id);
comment on table app.document_chunks is 'Private passages for search and citation. Has no GIN index on purpose: row-level security would prevent its use.';

create table app.chunk_embeddings (
  tenant_id          uuid not null default app.current_tenant_id() references app.tenants on delete cascade,
  chunk_id           uuid not null,
  document_id        uuid not null,
  embedding_model_id uuid not null,
  dimensions         integer not null,
  embedding          extensions.halfvec not null,
  run_id             uuid,
  primary key (tenant_id, chunk_id, embedding_model_id),
  foreign key (tenant_id, chunk_id, document_id) references app.document_chunks (tenant_id, id, document_id) on delete cascade,
  foreign key (embedding_model_id, dimensions) references core.embedding_models (id, dimensions),
  foreign key (tenant_id, run_id) references ops.processing_runs (tenant_id, id),
  check (extensions.vector_dims(embedding) = dimensions)
);
create index on app.chunk_embeddings (tenant_id, chunk_id, document_id);
create index on app.chunk_embeddings (tenant_id, run_id);
comment on table app.chunk_embeddings is 'Private vectors. Compared exactly within one tenant; no shared vector index exists.';

create table app.extraction_outputs (
  tenant_id      uuid not null default app.current_tenant_id() references app.tenants on delete cascade,
  id             uuid not null default core.uuid_v7(),
  run_id         uuid not null,
  document_id    uuid not null,
  schema_version text not null,
  output         jsonb not null,
  is_valid       boolean not null,
  created_at     timestamptz not null default now(),
  primary key (tenant_id, id),
  unique (tenant_id, run_id),
  foreign key (tenant_id, run_id)      references ops.processing_runs (tenant_id, id),
  foreign key (tenant_id, document_id) references app.documents on delete cascade
);
create index on app.extraction_outputs (tenant_id, document_id);
comment on table app.extraction_outputs is 'Raw model answers about private documents. Kept here, not in ops, because they contain business content.';

create table app.entities (
  tenant_id        uuid not null default app.current_tenant_id() references app.tenants on delete cascade,
  id               uuid not null default core.uuid_v7(),
  entity_type_code text not null references core.entity_types,
  name             text not null,
  is_self          boolean not null default false,
  circle_id        uuid,
  attributes       jsonb not null default '{}' check (jsonb_typeof(attributes) = 'object'),
  status           text not null default 'proposed' check (status in ('proposed','confirmed','rejected','archived')),
  run_id           uuid,
  created_at       timestamptz not null default now(),
  updated_at       timestamptz not null default now(),
  primary key (tenant_id, id),
  foreign key (tenant_id, circle_id) references app.circles,
  foreign key (tenant_id, run_id)    references ops.processing_runs (tenant_id, id),
  check (not is_self or entity_type_code = 'company')
);
create unique index on app.entities (tenant_id) where is_self;
create index on app.entities (tenant_id, entity_type_code, lower(name));
create index on app.entities (tenant_id, circle_id);
create index on app.entities (tenant_id, run_id);
comment on table  app.entities is 'What this tenant knows about: its suppliers, customers, products, sites and itself.';
comment on column app.entities.is_self is 'True for the one entity that is the tenant. Supply direction is worked out from it.';
comment on column app.entities.circle_id is 'Set when the name itself is confidential. An entity proposed from a restricted document must start in that document''s circle.';

create table app.entity_aliases (
  tenant_id  uuid not null default app.current_tenant_id() references app.tenants on delete cascade,
  id         uuid not null default core.uuid_v7(),
  entity_id  uuid not null,
  alias      text not null,
  kind       text not null default 'name' check (kind in ('name','internal_code','abbreviation')),
  created_at timestamptz not null default now(),
  primary key (tenant_id, id),
  unique (tenant_id, entity_id, alias),
  foreign key (tenant_id, entity_id) references app.entities on delete cascade
);
create index on app.entity_aliases (tenant_id, lower(alias));
comment on table app.entity_aliases is 'Internal names and codes. Private: these must never reach global.entity_aliases.';

create table app.entity_global_mappings (
  tenant_id        uuid not null default app.current_tenant_id() references app.tenants on delete cascade,
  id               uuid not null default core.uuid_v7(),
  entity_id        uuid not null,
  global_entity_id uuid not null references global.entities,
  status           text not null default 'proposed' check (status in ('proposed','confirmed','rejected')),
  method           text not null check (method in ('identifier','verified_alias','fuzzy_name','model','human')),
  confidence       core.confidence,
  confirmed_by     uuid,
  run_id           uuid,
  created_at       timestamptz not null default now(),
  updated_at       timestamptz not null default now(),
  primary key (tenant_id, id),
  unique (tenant_id, entity_id, global_entity_id),
  foreign key (tenant_id, entity_id) references app.entities on delete cascade,
  foreign key (tenant_id, run_id)    references ops.processing_runs (tenant_id, id),
  check (status <> 'confirmed' or confirmed_by is not null)
);
create unique index on app.entity_global_mappings (tenant_id, entity_id) where status = 'confirmed';
create index on app.entity_global_mappings (tenant_id, global_entity_id);
create index on app.entity_global_mappings (tenant_id, run_id);
comment on table app.entity_global_mappings is 'The bridge from private to public knowledge. Lives on the private side, so Global never learns who watches what.';

create table app.entity_mentions (
  tenant_id         uuid not null default app.current_tenant_id() references app.tenants on delete cascade,
  id                uuid not null default core.uuid_v7(),
  chunk_id          uuid not null,
  document_id       uuid not null,
  entity_type_code  text not null references core.entity_types,
  surface_text      text not null,
  char_start        integer not null check (char_start >= 0),
  entity_id         uuid,
  resolution_status text not null default 'unresolved' check (resolution_status in ('unresolved','auto','confirmed','rejected')),
  resolution_method text check (resolution_method in ('identifier','verified_alias','fuzzy_name','model','human')),
  confidence        core.confidence,
  run_id            uuid,
  primary key (tenant_id, id),
  unique (tenant_id, chunk_id, char_start, surface_text, entity_type_code),
  foreign key (tenant_id, chunk_id, document_id) references app.document_chunks (tenant_id, id, document_id) on delete cascade,
  foreign key (tenant_id, entity_id) references app.entities,
  foreign key (tenant_id, run_id)    references ops.processing_runs (tenant_id, id),
  check (resolution_status not in ('auto','confirmed') or (entity_id is not null and resolution_method is not null))
);
create index on app.entity_mentions (tenant_id, chunk_id, document_id);
create index on app.entity_mentions (tenant_id, entity_id);
create index on app.entity_mentions (tenant_id, run_id);
comment on table app.entity_mentions is 'Where names appear in private documents and what they resolved to.';

create table app.taxonomy_terms (
  tenant_id        uuid not null default app.current_tenant_id() references app.tenants on delete cascade,
  id               uuid not null default core.uuid_v7(),
  parent_id        uuid,
  entity_type_code text references core.entity_types,
  name             text not null,
  created_at       timestamptz not null default now(),
  primary key (tenant_id, id),
  unique nulls not distinct (tenant_id, parent_id, name),
  foreign key (tenant_id, parent_id) references app.taxonomy_terms,
  check (parent_id <> id)
);
comment on table  app.taxonomy_terms is 'The tenant''s own classification tree, for example Strategic supplier. Extends Core without changing it.';
comment on column app.taxonomy_terms.entity_type_code is 'Limits the term to one kind of entity. Null means any.';

create table app.entity_classifications (
  tenant_id  uuid not null default app.current_tenant_id() references app.tenants on delete cascade,
  entity_id  uuid not null,
  term_id    uuid not null,
  created_at timestamptz not null default now(),
  primary key (tenant_id, entity_id, term_id),
  foreign key (tenant_id, entity_id) references app.entities on delete cascade,
  foreign key (tenant_id, term_id)   references app.taxonomy_terms on delete cascade
);
create index on app.entity_classifications (tenant_id, term_id);
comment on table app.entity_classifications is 'Which taxonomy terms apply to which entity.';

create table app.entity_relationships (
  tenant_id              uuid not null default app.current_tenant_id() references app.tenants on delete cascade,
  id                     uuid not null default core.uuid_v7(),
  relationship_type_code text not null references core.relationship_types,
  subject_entity_id      uuid not null,
  object_entity_id       uuid not null,
  counterparty_entity_id uuid,
  share_pct              numeric(5,2) check (share_pct between 0 and 100),
  criticality            integer not null default 3 check (criticality between 1 and 5),
  valid_from             date,
  valid_to               date,
  status                 text not null default 'proposed' check (status in ('proposed','confirmed','rejected','expired')),
  confidence             core.confidence,
  circle_id              uuid,
  required_circle_ids    uuid[] not null default '{}',
  confirmed_by           uuid,
  confirmed_at           timestamptz,
  run_id                 uuid,
  created_at             timestamptz not null default now(),
  updated_at             timestamptz not null default now(),
  primary key (tenant_id, id),
  unique nulls not distinct (tenant_id, subject_entity_id, relationship_type_code, object_entity_id, counterparty_entity_id, valid_from, circle_id),
  foreign key (tenant_id, subject_entity_id)      references app.entities,
  foreign key (tenant_id, object_entity_id)       references app.entities,
  foreign key (tenant_id, counterparty_entity_id) references app.entities,
  foreign key (tenant_id, circle_id)              references app.circles,
  foreign key (tenant_id, run_id)                 references ops.processing_runs (tenant_id, id),
  check (valid_to >= valid_from),
  check (subject_entity_id <> object_entity_id),
  check (status <> 'confirmed' or (confirmed_by is not null and confirmed_at is not null))
);
create index on app.entity_relationships (tenant_id, object_entity_id);
create index on app.entity_relationships (tenant_id, counterparty_entity_id);
create index on app.entity_relationships (tenant_id, circle_id);
create index on app.entity_relationships (tenant_id, run_id);
comment on table  app.entity_relationships is 'The tenant''s business graph. "Z supplies chlorine to us" is one row with three parties, so we never lose who supplies what.';
comment on column app.entity_relationships.share_pct is 'Share of the counterparty''s need for the object that this relationship covers.';
comment on column app.entity_relationships.required_circle_ids is 'Computed by trigger from the entities and evidence. A reader must belong to all of these circles. Values sent by clients are ignored.';

create table app.relationship_evidence (
  tenant_id       uuid not null default app.current_tenant_id() references app.tenants on delete cascade,
  id              uuid not null default core.uuid_v7(),
  relationship_id uuid not null,
  chunk_id        uuid,
  global_chunk_id uuid references global.document_chunks,
  stated_by       uuid,
  quote           text not null check (length(quote) > 0),
  run_id          uuid,
  created_at      timestamptz not null default now(),
  primary key (tenant_id, id),
  foreign key (tenant_id, relationship_id) references app.entity_relationships on delete cascade,
  foreign key (tenant_id, chunk_id)        references app.document_chunks,
  foreign key (tenant_id, run_id)          references ops.processing_runs (tenant_id, id),
  check (num_nonnulls(chunk_id, global_chunk_id, stated_by) = 1)
);
create index on app.relationship_evidence (tenant_id, relationship_id);
create index on app.relationship_evidence (tenant_id, chunk_id);
create index on app.relationship_evidence (tenant_id, run_id);
comment on table  app.relationship_evidence is 'Why we believe a relationship: a private passage, a public passage, or a named person''s statement. Exactly one per row.';
comment on column app.relationship_evidence.stated_by is 'The user who vouches for the fact when there is no document. The quote is their statement.';

-- Checks the ontology rules and computes access. SECURITY DEFINER because the restriction must be worked
-- out from every piece of evidence, including pieces the current user cannot see.
create function app.prepare_relationship() returns trigger language plpgsql security definer set search_path = '' as $$
declare t core.relationship_types; s_type text; o_type text;
begin
  select * into t from core.relationship_types where code = new.relationship_type_code;
  if not found then
    raise exception 'unknown relationship type "%"', new.relationship_type_code using errcode = 'foreign_key_violation';
  end if;
  select entity_type_code into s_type from app.entities where tenant_id = new.tenant_id and id = new.subject_entity_id;
  select entity_type_code into o_type from app.entities where tenant_id = new.tenant_id and id = new.object_entity_id;
  if t.inverse_of is not null then
    raise exception 'store "%" as its canonical form "%"', t.code, t.inverse_of using errcode = 'check_violation';
  end if;
  if tg_op = 'INSERT' and t.deprecated_in is not null then
    raise exception 'relationship type "%" is deprecated', t.code using errcode = 'check_violation';
  end if;
  if t.requires_counterparty and new.counterparty_entity_id is null then
    raise exception 'relationship type "%" needs a counterparty', t.code using errcode = 'check_violation';
  end if;
  if s_type is not null and o_type is not null and not exists (
    select 1 from core.relationship_type_rules r
    where r.relationship_type_code = t.code and r.subject_type_code = s_type and r.object_type_code = o_type) then
    raise exception '% cannot "%" %', s_type, t.code, o_type using errcode = 'check_violation';
  end if;
  if new.status = 'confirmed' and (tg_op = 'INSERT' or old.status <> 'confirmed') then
    new.confirmed_by := coalesce(app.current_user_id(), new.confirmed_by);
    new.confirmed_at := now();
  end if;
  select coalesce(array_agg(distinct x.c order by x.c), '{}') into new.required_circle_ids from (
    select new.circle_id as c
    union all
    select e.circle_id from app.entities e
    where e.tenant_id = new.tenant_id and e.id in (new.subject_entity_id, new.object_entity_id, new.counterparty_entity_id)
    union all
    select d.circle_id from app.relationship_evidence re
    join app.document_chunks c on c.tenant_id = re.tenant_id and c.id = re.chunk_id
    join app.documents d       on d.tenant_id = c.tenant_id and d.id = c.document_id
    where re.tenant_id = new.tenant_id and re.relationship_id = new.id
  ) x where x.c is not null;
  return new;
end $$;
create trigger prepare before insert or update on app.entity_relationships
  for each row execute function app.prepare_relationship();

create trigger verify_private_quote before insert or update on app.relationship_evidence
  for each row execute function core.verify_quote('app.document_chunks', 'chunk_id');
create trigger verify_public_quote before insert or update on app.relationship_evidence
  for each row execute function core.verify_quote('global.document_chunks', 'global_chunk_id');
create constraint trigger needs_evidence after insert on app.entity_relationships deferrable initially deferred
  for each row execute function core.require_evidence('app.relationship_evidence', 'relationship_id');
