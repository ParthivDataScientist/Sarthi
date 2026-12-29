-- 0005 Global: public documents, entities and events. No column or key here may refer to a tenant.

create table global.sources (
  id           uuid primary key default core.uuid_v7(),
  name         text not null,
  kind         text not null check (kind in ('news','government','regulator','industry_report','company')),
  homepage_url text not null unique,
  license_code text not null default 'unknown' references core.license_policies,
  trust_tier   integer not null default 2 check (trust_tier between 1 and 3),
  is_active    boolean not null default true,
  created_at   timestamptz not null default now(),
  updated_at   timestamptz not null default now()
);
create index on global.sources (license_code);
comment on table  global.sources is 'Publishers we read, with the licence that governs reuse.';
comment on column global.sources.trust_tier is '3 official record, 2 established publisher, 1 unproven.';

create table global.documents (
  id                       uuid primary key default core.uuid_v7(),
  source_id                uuid not null references global.sources,
  canonical_url            text not null unique check (length(canonical_url) <= 2000),
  license_code             text not null,
  allows_global            boolean not null default true check (allows_global),
  allows_full_text         boolean not null,
  duplicate_of_document_id uuid references global.documents,
  status                   text not null default 'active' check (status in ('active','withdrawn')),
  first_published_at       timestamptz,
  created_at               timestamptz not null default now(),
  updated_at               timestamptz not null default now(),
  unique (id, allows_full_text),
  check (duplicate_of_document_id <> id),
  foreign key (license_code, allows_global, allows_full_text)
    references core.license_policies (code, allows_global, allows_full_text)
);
create index on global.documents (source_id, first_published_at desc);
create index on global.documents (duplicate_of_document_id);
create index on global.documents (license_code, allows_global, allows_full_text);
comment on table  global.documents is 'One row per public article, filing or page. Its content lives in versions.';
comment on column global.documents.allows_global is 'Always true. With the composite key it makes storing content under a non-reusable licence impossible.';
comment on column global.documents.duplicate_of_document_id is 'The original, when this is a syndicated copy. Copies are kept for provenance but never count as independent evidence.';

create table global.document_versions (
  id               uuid primary key default core.uuid_v7(),
  document_id      uuid not null references global.documents on delete cascade,
  allows_full_text boolean not null,
  version_no       integer not null check (version_no > 0),
  is_current       boolean not null default true,
  title            text not null,
  language_code    text not null default 'en' check (language_code ~ '^[a-z]{2,3}$'),
  raw_object_key   text not null,
  raw_sha256       core.sha256 not null,
  clean_text       text,
  clean_sha256     core.sha256 not null,
  published_at     timestamptz,
  fetched_at       timestamptz not null default now(),
  run_id           uuid references ops.processing_runs on delete set null,
  unique (document_id, version_no),
  unique (document_id, clean_sha256),
  foreign key (document_id, allows_full_text) references global.documents (id, allows_full_text) on update cascade,
  check (allows_full_text or clean_text is null)
);
create unique index on global.document_versions (document_id) where is_current;
create index on global.document_versions (document_id, allows_full_text);
create index on global.document_versions (clean_sha256);
create index on global.document_versions (run_id);
comment on table  global.document_versions is 'Each distinct text a document has had. Append-only, so evidence always points at what was actually read.';
comment on column global.document_versions.clean_sha256 is 'Hash of the cleaned text. A page whose ads changed but whose article did not is not a new version. Equal hashes across documents reveal exact syndication.';
comment on column global.document_versions.clean_text is 'Null when the licence allows only an excerpt.';

create table global.document_chunks (
  id                  uuid primary key default core.uuid_v7(),
  document_version_id uuid not null references global.document_versions on delete cascade,
  chunker_version     text not null,
  seq                 integer not null check (seq >= 0),
  kind                text not null default 'paragraph' check (kind in ('heading','paragraph','list','table')),
  section_path        text[] not null default '{}',
  char_start          integer not null check (char_start >= 0),
  char_end            integer not null,
  token_count         integer not null check (token_count > 0),
  content             text not null,
  content_tsv         tsvector generated always as (to_tsvector('english'::regconfig, content)) stored,
  run_id              uuid references ops.processing_runs on delete set null,
  unique (document_version_id, chunker_version, seq),
  check (char_end > char_start)
);
create index on global.document_chunks using gin (content_tsv);
create index on global.document_chunks (run_id);
comment on table global.document_chunks is 'Passages used for search, extraction and citation. Offsets lead back to the exact place in the version.';

create table global.chunk_embeddings (
  chunk_id           uuid not null references global.document_chunks on delete cascade,
  embedding_model_id uuid not null,
  dimensions         integer not null,
  embedding          extensions.halfvec not null,
  run_id             uuid references ops.processing_runs on delete set null,
  primary key (chunk_id, embedding_model_id),
  foreign key (embedding_model_id, dimensions) references core.embedding_models (id, dimensions),
  check (extensions.vector_dims(embedding) = dimensions)
);
create index on global.chunk_embeddings (embedding_model_id, dimensions);
create index on global.chunk_embeddings (run_id);
comment on table global.chunk_embeddings is 'Vectors, one per chunk and model. No dimension is fixed in the schema; the model registry defines it and a check enforces it.';

create table global.extraction_outputs (
  id             uuid primary key default core.uuid_v7(),
  run_id         uuid not null unique references ops.processing_runs on delete cascade,
  schema_version text not null,
  output         jsonb not null,
  is_valid       boolean not null,
  created_at     timestamptz not null default now()
);
comment on table global.extraction_outputs is 'The raw structured answer from the model before validation. Lets us debug and re-validate without paying again.';

create table global.entities (
  id               uuid primary key default core.uuid_v7(),
  entity_type_code text not null references core.entity_types,
  canonical_name   text not null,
  attributes       jsonb not null default '{}' check (jsonb_typeof(attributes) = 'object'),
  status           text not null default 'proposed' check (status in ('proposed','confirmed','merged','rejected')),
  merged_into_id   uuid references global.entities,
  created_at       timestamptz not null default now(),
  updated_at       timestamptz not null default now(),
  check ((status = 'merged') = (merged_into_id is not null)),
  check (merged_into_id <> id)
);
create index on global.entities (entity_type_code, lower(canonical_name));
create index on global.entities (merged_into_id);
comment on table  global.entities is 'Canonical public things: companies, products, places, regulations.';
comment on column global.entities.merged_into_id is 'Points straight at the surviving entity, so old references still resolve in one step.';

create table global.entity_aliases (
  id            uuid primary key default core.uuid_v7(),
  entity_id     uuid not null references global.entities on delete cascade,
  alias         text not null,
  language_code text not null default 'en',
  is_verified   boolean not null default false,
  created_at    timestamptz not null default now(),
  unique (entity_id, alias)
);
create index on global.entity_aliases using gin (alias extensions.gin_trgm_ops);
create index on global.entity_aliases (lower(alias));
comment on table global.entity_aliases is 'Other public names and spellings. Only verified aliases may resolve a mention automatically.';

create table global.entity_identifiers (
  scheme_code text not null references core.identifier_schemes,
  value       text not null,
  entity_id   uuid not null references global.entities on delete cascade,
  primary key (scheme_code, value)
);
create index on global.entity_identifiers (entity_id);
comment on table global.entity_identifiers is 'Official identifiers such as CAS numbers. One identifier belongs to exactly one entity.';

create table global.entity_mentions (
  id                uuid primary key default core.uuid_v7(),
  chunk_id          uuid not null references global.document_chunks on delete cascade,
  entity_type_code  text not null references core.entity_types,
  surface_text      text not null,
  char_start        integer not null check (char_start >= 0),
  entity_id         uuid references global.entities,
  resolution_status text not null default 'unresolved' check (resolution_status in ('unresolved','auto','confirmed','rejected')),
  resolution_method text check (resolution_method in ('identifier','verified_alias','fuzzy_name','model','human')),
  confidence        core.confidence,
  run_id            uuid references ops.processing_runs on delete set null,
  unique (chunk_id, char_start, surface_text, entity_type_code),
  check (resolution_status not in ('auto','confirmed') or (entity_id is not null and resolution_method is not null))
);
create index on global.entity_mentions (entity_id);
create index on global.entity_mentions (run_id);
comment on table global.entity_mentions is 'Where a name appears and which entity it was resolved to, how, and how surely.';

create table global.events (
  id                uuid primary key default core.uuid_v7(),
  event_type_code   text not null references core.event_types,
  title             text not null,
  summary           text not null,
  starts_on         date,
  ends_on           date,
  severity          integer not null default 3 check (severity between 1 and 5),
  confidence        core.confidence not null,
  reliability_grade text check (reliability_grade in ('A','B','C','D')),
  status            text not null default 'proposed' check (status in ('proposed','confirmed','retracted')),
  dedup_key         text not null unique,
  run_id            uuid references ops.processing_runs on delete set null,
  created_at        timestamptz not null default now(),
  updated_at        timestamptz not null default now(),
  check (ends_on >= starts_on)
);
create index on global.events (status, created_at desc);
create index on global.events (run_id);
comment on table  global.events is 'One row per thing that happened, however many articles report it.';
comment on column global.events.reliability_grade is 'A official or independently corroborated, B one established publisher, C one unproven source, D rumour. Set by rule from the evidence.';
comment on column global.events.dedup_key is 'Built by code from event type, main entities and time window, so two articles about one event meet here.';

create table global.event_entities (
  event_id  uuid not null references global.events on delete cascade,
  entity_id uuid not null references global.entities,
  role      text not null check (role in ('actor','product','location','regulation','affected')),
  primary key (event_id, entity_id, role)
);
create index on global.event_entities (entity_id);
comment on table global.event_entities is 'What each event involves. The public half of tenant matching.';

create table global.event_evidence (
  id         uuid primary key default core.uuid_v7(),
  event_id   uuid not null references global.events on delete cascade,
  chunk_id   uuid not null references global.document_chunks,
  quote      text not null check (length(quote) > 0),
  stance     text not null default 'supports' check (stance in ('supports','contradicts')),
  run_id     uuid references ops.processing_runs on delete set null,
  created_at timestamptz not null default now(),
  unique (event_id, chunk_id, stance)
);
create index on global.event_evidence (chunk_id);
create index on global.event_evidence (run_id);
comment on table global.event_evidence is 'The passages behind each event. Many sources can support, or contradict, one event.';

create trigger verify_quote before insert or update on global.event_evidence
  for each row execute function core.verify_quote('global.document_chunks', 'chunk_id');
create constraint trigger needs_evidence after insert on global.events deferrable initially deferred
  for each row execute function core.require_evidence('global.event_evidence', 'event_id');
create trigger touch before update on global.sources   for each row execute function core.touch_updated_at();
create trigger touch before update on global.documents for each row execute function core.touch_updated_at();
create trigger touch before update on global.entities  for each row execute function core.touch_updated_at();
create trigger touch before update on global.events    for each row execute function core.touch_updated_at();
create trigger audit after update on global.sources  for each row execute function ops.audit_row();
create trigger audit after update on global.entities for each row execute function ops.audit_row();
create trigger audit after update on global.events   for each row execute function ops.audit_row();

-- Independent support: syndicated copies collapse onto their original, and one publisher counts once.
create view global.event_support with (security_invoker = true) as
select ev.event_id,
       count(distinct o.source_id) filter (where ev.stance = 'supports')    as independent_sources,
       count(distinct o.source_id) filter (where ev.stance = 'contradicts') as contradicting_sources,
       max(s.trust_tier) filter (where ev.stance = 'supports')              as best_trust_tier
from global.event_evidence ev
join global.document_chunks c   on c.id = ev.chunk_id
join global.document_versions v on v.id = c.document_version_id
join global.documents d         on d.id = v.document_id
join global.documents o         on o.id = coalesce(d.duplicate_of_document_id, d.id)
join global.sources s           on s.id = o.source_id
where d.status = 'active'
group by ev.event_id;
comment on view global.event_support is 'How many independent publishers stand behind each event.';

-- Confirms an event only when a fixed rule is met; otherwise it waits for a curator.
-- ASSUMPTION (business rule): one official source, or two independent ones, and no contradiction.
create function global.auto_confirm_event(p_event_id uuid) returns boolean
language sql security definer set search_path = '' as $$
  with done as (
    update global.events e set status = 'confirmed', reliability_grade = 'A'
    from global.event_support s
    where e.id = p_event_id and e.status = 'proposed' and s.event_id = e.id
      and s.contradicting_sources = 0 and (s.best_trust_tier = 3 or s.independent_sources >= 2)
      and not exists (select 1 from global.event_entities ee join global.entities g on g.id = ee.entity_id
                      where ee.event_id = e.id and g.status not in ('confirmed','merged'))
    returning 1
  ) select exists (select 1 from done)
$$;

-- Run by the migration owner once a model is chosen and its first vectors are loaded.
create function global.create_embedding_index(p_model_id uuid) returns text language plpgsql set search_path = '' as $$
declare dims integer; idx text := 'chunk_embeddings_hnsw_' || replace(p_model_id::text, '-', '');
begin
  select dimensions into strict dims from core.embedding_models where id = p_model_id;
  execute format('create index if not exists %I on global.chunk_embeddings using hnsw
    ((embedding::extensions.halfvec(%s)) extensions.halfvec_cosine_ops) where embedding_model_id = %L', left(idx, 63), dims, p_model_id);
  return left(idx, 63);
end $$;
