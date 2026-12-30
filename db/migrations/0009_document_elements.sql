-- 0009 Document elements: ordered structural elements extracted from a document version.
-- Keeps raw/structural extraction separate from AI chunks (global.document_chunks) and embeddings.
-- Reversible via 0009_document_elements.down.sql.

create table global.document_elements (
  id                  uuid primary key default core.uuid_v7(),
  document_version_id uuid not null references global.document_versions on delete cascade,
  seq                 integer not null check (seq >= 0),
  element_type        text not null check (element_type in ('heading','paragraph','list','list_item','quote','table','image','caption','code')),
  heading_level       smallint check (heading_level between 1 and 6),
  text_content        text,
  attributes          jsonb not null default '{}' check (jsonb_typeof(attributes) = 'object'),
  created_at          timestamptz not null default now(),
  unique (document_version_id, seq),
  check ((element_type = 'heading') = (heading_level is not null))
);
create index on global.document_elements (document_version_id, element_type);
comment on table  global.document_elements is 'Ordered structural elements (headings, paragraphs, lists, images, captions) extracted from a document version before any AI chunking.';
comment on column global.document_elements.attributes is 'Element-specific metadata such as image src/alt/caption, list style, or inferred vs publisher-provided flags.';

-- Match 0008_security.sql conventions for global.* tables.
alter table global.document_elements enable row level security;
create policy readable on global.document_elements
  for select to saarthi_api, saarthi_ingest, saarthi_tenant_worker, saarthi_curator, saarthi_dispatcher
  using (true);
create policy pipeline_inserts on global.document_elements
  for insert to saarthi_ingest
  with check (true);
create policy curator_writes on global.document_elements
  to saarthi_curator
  using (true) with check (true);

grant select on global.document_elements to saarthi_api, saarthi_ingest, saarthi_tenant_worker, saarthi_curator;
grant insert on global.document_elements to saarthi_ingest;
grant insert, update, delete on global.document_elements to saarthi_curator;
