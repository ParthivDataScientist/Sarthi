# SAARTHI entity relationship diagrams

Generated from the migrations by `npm run docs` in `db/`. Do not edit by hand. The diagrams are Mermaid, so they render on GitHub and in most Markdown viewers.

Reading the lines: `||--o{` is one-to-many, `||--o|` is one-to-one (or none), and `|o` means the reference is optional. Tables whose primary key is made of two references, such as `global.event_entities`, are the many-to-many links. Every `app` table also belongs to `app.tenants` through `tenant_id`; those lines are left out to keep the diagrams readable.

## Core

The controlled vocabulary and platform rules.

```mermaid
erDiagram
  core_ontology_versions ||--o{ core_entity_types : "introduced_in"
  core_ontology_versions |o--o{ core_entity_types : "deprecated_in"
  core_entity_types ||--o{ core_identifier_schemes : "entity_type_code"
  core_relationship_types |o--o{ core_relationship_types : "inverse_of"
  core_ontology_versions ||--o{ core_relationship_types : "introduced_in"
  core_ontology_versions |o--o{ core_relationship_types : "deprecated_in"
  core_entity_types ||--o{ core_relationship_type_rules : "object_type_code"
  core_entity_types ||--o{ core_relationship_type_rules : "subject_type_code"
  core_relationship_types ||--o{ core_relationship_type_rules : "relationship_type_code"
  core_ontology_versions |o--o{ core_event_types : "deprecated_in"
  core_ontology_versions ||--o{ core_event_types : "introduced_in"
  core_event_categories ||--o{ core_event_types : "category_code"
  core_ontology_versions {
    integer version PK
    timestamptz released_at
    text notes
  }
  core_entity_types {
    text code PK
    text label
    text description
    integer introduced_in FK
    integer deprecated_in FK
  }
  core_identifier_schemes {
    text code PK
    text label
    text entity_type_code FK
    text pattern
  }
  core_relationship_types {
    text code PK
    text label
    text description
    text inverse_of FK
    boolean requires_counterparty
    text traversal
    text_array example_phrases
    integer introduced_in FK
    integer deprecated_in FK
  }
  core_relationship_type_rules {
    text relationship_type_code PK, FK
    text subject_type_code PK, FK
    text object_type_code PK, FK
  }
  core_event_categories {
    text code PK
    text label
  }
  core_event_types {
    text code PK
    text category_code FK
    text label
    text description
    text_array example_phrases
    integer introduced_in FK
    integer deprecated_in FK
  }
  core_license_policies {
    text code PK
    text label
    boolean allows_global
    boolean allows_full_text
    integer max_quote_chars
    text notes
  }
  core_embedding_models {
    uuid id PK
    text provider
    text model_name
    text version
    integer dimensions
    text status
    timestamptz created_at
  }
```

## Global

Public documents on one side, public entities and events on the other, joined by evidence.

```mermaid
erDiagram
  global_sources ||--o{ global_documents : "source_id"
  global_documents |o--o{ global_documents : "duplicate_of_document_id"
  global_documents ||--o{ global_document_versions : "document_id+allows_full_text"
  global_documents ||--o{ global_document_versions : "document_id"
  global_document_versions ||--o{ global_document_chunks : "document_version_id"
  global_document_chunks ||--o{ global_chunk_embeddings : "chunk_id"
  global_entities |o--o{ global_entities : "merged_into_id"
  global_entities ||--o{ global_entity_aliases : "entity_id"
  global_entities ||--o{ global_entity_identifiers : "entity_id"
  global_document_chunks ||--o{ global_entity_mentions : "chunk_id"
  global_entities |o--o{ global_entity_mentions : "entity_id"
  global_entities ||--o{ global_event_entities : "entity_id"
  global_events ||--o{ global_event_entities : "event_id"
  global_document_chunks ||--o{ global_event_evidence : "chunk_id"
  global_events ||--o{ global_event_evidence : "event_id"
  global_sources {
    uuid id PK
    text name
    text kind
    text homepage_url UK
    text license_code FK
    integer trust_tier
    boolean is_active
    timestamptz created_at
    timestamptz updated_at
  }
  global_documents {
    uuid id PK
    uuid source_id FK
    text canonical_url UK
    text license_code FK
    boolean allows_global FK
    boolean allows_full_text FK
    uuid duplicate_of_document_id FK
    text status
    timestamptz first_published_at
    timestamptz created_at
    timestamptz updated_at
  }
  global_document_versions {
    uuid id PK
    uuid document_id FK
    boolean allows_full_text FK
    integer version_no
    boolean is_current
    text title
    text language_code
    text raw_object_key
    sha256 raw_sha256
    text clean_text
    sha256 clean_sha256
    timestamptz published_at
    timestamptz fetched_at
    uuid run_id FK
  }
  global_document_chunks {
    uuid id PK
    uuid document_version_id FK
    text chunker_version
    integer seq
    text kind
    text_array section_path
    integer char_start
    integer char_end
    integer token_count
    text content
    tsvector content_tsv
    uuid run_id FK
  }
  global_chunk_embeddings {
    uuid chunk_id PK, FK
    uuid embedding_model_id PK, FK
    integer dimensions FK
    halfvec embedding
    uuid run_id FK
  }
  global_extraction_outputs {
    uuid id PK
    uuid run_id FK, UK
    text schema_version
    jsonb output
    boolean is_valid
    timestamptz created_at
  }
  global_entities {
    uuid id PK
    text entity_type_code FK
    text canonical_name
    jsonb attributes
    text status
    uuid merged_into_id FK
    timestamptz created_at
    timestamptz updated_at
  }
  global_entity_aliases {
    uuid id PK
    uuid entity_id FK
    text alias
    text language_code
    boolean is_verified
    timestamptz created_at
  }
  global_entity_identifiers {
    text scheme_code PK, FK
    text value PK
    uuid entity_id FK
  }
  global_entity_mentions {
    uuid id PK
    uuid chunk_id FK
    text entity_type_code FK
    text surface_text
    integer char_start
    uuid entity_id FK
    text resolution_status
    text resolution_method
    confidence confidence
    uuid run_id FK
  }
  global_events {
    uuid id PK
    text event_type_code FK
    text title
    text summary
    date starts_on
    date ends_on
    integer severity
    confidence confidence
    text reliability_grade
    text status
    text dedup_key UK
    uuid run_id FK
    timestamptz created_at
    timestamptz updated_at
  }
  global_event_entities {
    uuid event_id PK, FK
    uuid entity_id PK, FK
    text role PK
  }
  global_event_evidence {
    uuid id PK
    uuid event_id FK
    uuid chunk_id FK
    text quote
    text stance
    uuid run_id FK
    timestamptz created_at
  }
```

## App 1: tenancy and circles

Who belongs to which tenant, and who may see restricted information.

```mermaid
erDiagram
  app_tenants ||--o{ app_tenant_members : "tenant_id"
  app_tenants ||--o{ app_circles : "tenant_id"
  app_tenants ||--o{ app_circle_members : "tenant_id"
  app_circles ||--o{ app_circle_members : "circle_id"
  app_tenant_members ||--o{ app_circle_members : "user_id"
  app_tenants {
    uuid id PK
    text name
    text status
    timestamptz created_at
    timestamptz updated_at
  }
  app_tenant_members {
    uuid tenant_id PK, FK
    uuid user_id PK
    text role
    text status
    timestamptz created_at
    timestamptz updated_at
  }
  app_circles {
    uuid tenant_id PK, FK
    uuid id PK
    text name
    text description
    timestamptz created_at
  }
  app_circle_members {
    uuid tenant_id PK, FK
    uuid circle_id PK, FK
    uuid user_id PK, FK
    uuid added_by
    timestamptz created_at
  }
```

## App 2: private documents

A document has versions, a version has chunks, a chunk has one vector per model.

```mermaid
erDiagram
  app_circles |o--o{ app_documents : "circle_id"
  app_tenant_sources ||--o{ app_documents : "tenant_source_id"
  app_documents ||--o{ app_document_versions : "document_id"
  app_document_versions ||--o{ app_document_chunks : "document_version_id+document_id"
  app_document_chunks ||--o{ app_chunk_embeddings : "chunk_id+document_id"
  app_documents ||--o{ app_extraction_outputs : "document_id"
  app_document_chunks ||--o{ app_entity_mentions : "chunk_id+document_id"
  app_circles {
    uuid tenant_id PK, FK
    uuid id PK
    text name
    text description
    timestamptz created_at
  }
  app_tenant_sources {
    uuid tenant_id PK, FK
    uuid id PK
    text name
    text kind
    text license_code FK
    timestamptz created_at
  }
  app_documents {
    uuid tenant_id PK, FK
    uuid id PK
    uuid tenant_source_id FK
    text title
    text kind
    uuid circle_id FK
    text status
    uuid created_by
    timestamptz created_at
    timestamptz updated_at
  }
  app_document_versions {
    uuid tenant_id PK, FK
    uuid id PK
    uuid document_id FK
    integer version_no
    boolean is_current
    text language_code
    text raw_object_key
    sha256 raw_sha256
    text clean_text
    sha256 clean_sha256
    uuid run_id FK
    timestamptz created_at
  }
  app_document_chunks {
    uuid tenant_id PK, FK
    uuid id PK
    uuid document_id FK
    uuid document_version_id FK
    text chunker_version
    integer seq
    text kind
    text_array section_path
    integer char_start
    integer char_end
    integer token_count
    text content
    tsvector content_tsv
    uuid run_id FK
  }
  app_chunk_embeddings {
    uuid tenant_id PK, FK
    uuid chunk_id PK, FK
    uuid document_id FK
    uuid embedding_model_id PK, FK
    integer dimensions FK
    halfvec embedding
    uuid run_id FK
  }
  app_extraction_outputs {
    uuid tenant_id PK, FK
    uuid id PK
    uuid run_id FK
    uuid document_id FK
    text schema_version
    jsonb output
    boolean is_valid
    timestamptz created_at
  }
  app_entity_mentions {
    uuid tenant_id PK, FK
    uuid id PK
    uuid chunk_id FK
    uuid document_id FK
    text entity_type_code FK
    text surface_text
    integer char_start
    uuid entity_id FK
    text resolution_status
    text resolution_method
    confidence confidence
    uuid run_id FK
  }
```

## App 3: entities and relationships

The business graph, its taxonomy and its evidence.

```mermaid
erDiagram
  app_circles |o--o{ app_entities : "circle_id"
  app_entities ||--o{ app_entity_aliases : "entity_id"
  app_entities ||--o{ app_entity_global_mappings : "entity_id"
  app_taxonomy_terms |o--o{ app_taxonomy_terms : "parent_id"
  app_taxonomy_terms ||--o{ app_entity_classifications : "term_id"
  app_entities ||--o{ app_entity_classifications : "entity_id"
  app_circles |o--o{ app_entity_relationships : "circle_id"
  app_entities |o--o{ app_entity_relationships : "counterparty_entity_id"
  app_entities ||--o{ app_entity_relationships : "object_entity_id"
  app_entities ||--o{ app_entity_relationships : "subject_entity_id"
  app_entity_relationships ||--o{ app_relationship_evidence : "relationship_id"
  app_circles {
    uuid tenant_id PK, FK
    uuid id PK
    text name
    text description
    timestamptz created_at
  }
  app_entities {
    uuid tenant_id PK, FK
    uuid id PK
    text entity_type_code FK
    text name
    boolean is_self
    uuid circle_id FK
    jsonb attributes
    text status
    uuid run_id FK
    timestamptz created_at
    timestamptz updated_at
  }
  app_entity_aliases {
    uuid tenant_id PK, FK
    uuid id PK
    uuid entity_id FK
    text alias
    text kind
    timestamptz created_at
  }
  app_entity_global_mappings {
    uuid tenant_id PK, FK
    uuid id PK
    uuid entity_id FK
    uuid global_entity_id FK
    text status
    text method
    confidence confidence
    uuid confirmed_by
    uuid run_id FK
    timestamptz created_at
    timestamptz updated_at
  }
  app_taxonomy_terms {
    uuid tenant_id PK, FK
    uuid id PK
    uuid parent_id FK
    text entity_type_code FK
    text name
    timestamptz created_at
  }
  app_entity_classifications {
    uuid tenant_id PK, FK
    uuid entity_id PK, FK
    uuid term_id PK, FK
    timestamptz created_at
  }
  app_entity_relationships {
    uuid tenant_id PK, FK
    uuid id PK
    text relationship_type_code FK
    uuid subject_entity_id FK
    uuid object_entity_id FK
    uuid counterparty_entity_id FK
    numeric share_pct
    integer criticality
    date valid_from
    date valid_to
    text status
    confidence confidence
    uuid circle_id FK
    uuid_array required_circle_ids
    uuid confirmed_by
    timestamptz confirmed_at
    uuid run_id FK
    timestamptz created_at
    timestamptz updated_at
  }
  app_relationship_evidence {
    uuid tenant_id PK, FK
    uuid id PK
    uuid relationship_id FK
    uuid chunk_id FK
    uuid global_chunk_id FK
    uuid stated_by
    text quote
    uuid run_id FK
    timestamptz created_at
  }
```

## App 4: matches and cards

Tenant-specific results and everything they rest on.

```mermaid
erDiagram
  app_entity_relationships ||--o{ app_tenant_global_matches : "entry_relationship_id"
  app_entity_relationships ||--o{ app_match_path_steps : "relationship_id"
  app_tenant_global_matches ||--o{ app_match_path_steps : "match_id"
  app_cards |o--o{ app_cards : "supersedes_card_id"
  app_cards ||--o{ app_card_entities : "card_id"
  app_tenant_global_matches |o--o{ app_card_evidence : "match_id"
  app_entity_relationships |o--o{ app_card_evidence : "relationship_id"
  app_cards ||--o{ app_card_evidence : "card_id"
  app_cards ||--o{ app_card_reviews : "card_id"
  app_entity_relationships {
    uuid tenant_id PK, FK
    uuid id PK
    text relationship_type_code FK
    uuid subject_entity_id FK
    uuid object_entity_id FK
    uuid counterparty_entity_id FK
    numeric share_pct
    integer criticality
    date valid_from
    date valid_to
    text status
    confidence confidence
    uuid circle_id FK
    uuid_array required_circle_ids
    uuid confirmed_by
    timestamptz confirmed_at
    uuid run_id FK
    timestamptz created_at
    timestamptz updated_at
  }
  app_tenant_global_matches {
    uuid tenant_id PK, FK
    uuid id PK
    uuid event_id FK
    uuid entry_relationship_id FK
    uuid exposed_entity_id FK
    text match_basis
    integer depth
    confidence score
    text status
    uuid_array required_circle_ids
    uuid run_id FK
    timestamptz created_at
    timestamptz updated_at
  }
  app_match_path_steps {
    uuid tenant_id PK, FK
    uuid match_id PK, FK
    integer step_no PK
    uuid relationship_id FK
  }
  app_cards {
    uuid tenant_id PK, FK
    uuid id PK
    text kind
    uuid event_id FK
    text title
    text summary
    text body
    integer severity
    confidence confidence
    text reliability_grade
    text status
    uuid supersedes_card_id FK
    uuid circle_id FK
    uuid_array required_circle_ids
    uuid published_by
    timestamptz published_at
    uuid run_id FK
    timestamptz created_at
    timestamptz updated_at
  }
  app_card_entities {
    uuid tenant_id PK, FK
    uuid card_id PK, FK
    uuid entity_id PK, FK
    text role
  }
  app_card_evidence {
    uuid tenant_id PK, FK
    uuid id PK
    uuid card_id FK
    text usage
    uuid event_evidence_id FK
    uuid chunk_id FK
    uuid relationship_id FK
    uuid match_id FK
    text quote
    timestamptz created_at
  }
  app_card_reviews {
    uuid tenant_id PK, FK
    uuid id PK
    uuid card_id FK
    uuid user_id
    text verdict
    text decision
    text outcome
    timestamptz outcome_recorded_at
    timestamptz created_at
    timestamptz updated_at
  }
```

## Operations

`review_items.subject_id` and `processing_runs.input_id` point at different tables depending on their kind, so they are not foreign keys.

```mermaid
erDiagram
  ops_processing_stages ||--o{ ops_processing_versions : "stage_code"
  ops_jobs |o--o{ ops_jobs : "parent_job_id"
  ops_processing_runs |o--o{ ops_processing_runs : "parent_run_id"
  ops_processing_versions ||--o{ ops_processing_runs : "processing_version_id"
  ops_jobs |o--o{ ops_processing_runs : "job_id"
  ops_processing_runs |o--o{ ops_review_items : "run_id"
  ops_processing_stages {
    text code PK
    integer sort_order UK
    text description
  }
  ops_processing_versions {
    uuid id PK
    text stage_code FK
    text code_version
    text provider
    text model_name
    text prompt_version
    sha256 prompt_sha256
    jsonb config
    integer ontology_version FK
    timestamptz created_at
  }
  ops_jobs {
    bigint id PK
    uuid tenant_id FK
    bigint parent_job_id FK
    text kind
    jsonb payload
    text idempotency_key
    text status
    integer priority
    integer attempts
    integer max_attempts
    timestamptz run_after
    text lease_token
    timestamptz leased_until
    text last_error_code
    timestamptz created_at
    timestamptz finished_at
  }
  ops_processing_runs {
    uuid id PK
    uuid tenant_id FK
    bigint job_id FK
    uuid parent_run_id FK
    uuid processing_version_id FK
    text input_kind
    uuid input_id
    sha256 input_sha256
    text status
    text error_code
    integer input_tokens
    integer output_tokens
    numeric cost_usd
    timestamptz started_at
    timestamptz finished_at
  }
  ops_review_items {
    uuid id PK
    uuid tenant_id FK
    text subject_table
    uuid subject_id
    text reason_code
    integer priority
    text status
    uuid assigned_to
    text resolution
    uuid resolved_by
    timestamptz resolved_at
    uuid run_id FK
    timestamptz created_at
  }
  ops_audit_log {
    bigint id PK
    timestamptz occurred_at
    uuid tenant_id
    text actor_role
    uuid actor_user_id
    text table_name
    text row_id
    text action
    text_array changed_columns
    text old_status
    text new_status
  }
```

## Cross-schema integration

Where private knowledge meets public knowledge. Every line between the two sides starts in `app` and ends in `global`, never the reverse. Only key columns are shown.

```mermaid
erDiagram
  global_entities ||--o{ global_event_entities : "entity_id"
  global_events ||--o{ global_event_entities : "event_id"
  global_document_chunks ||--o{ global_event_evidence : "chunk_id"
  global_events ||--o{ global_event_evidence : "event_id"
  app_entities ||--o{ app_entity_global_mappings : "entity_id"
  global_entities ||--o{ app_entity_global_mappings : "global_entity_id"
  global_document_chunks |o--o{ app_relationship_evidence : "global_chunk_id"
  app_document_chunks |o--o{ app_relationship_evidence : "chunk_id"
  app_entity_relationships ||--o{ app_relationship_evidence : "relationship_id"
  app_entity_relationships ||--o{ app_tenant_global_matches : "entry_relationship_id"
  global_events ||--o{ app_tenant_global_matches : "event_id"
  app_entities ||--o{ app_tenant_global_matches : "exposed_entity_id"
  app_entity_relationships ||--o{ app_match_path_steps : "relationship_id"
  app_tenant_global_matches ||--o{ app_match_path_steps : "match_id"
  global_events |o--o{ app_cards : "event_id"
  app_tenant_global_matches |o--o{ app_card_evidence : "match_id"
  app_entity_relationships |o--o{ app_card_evidence : "relationship_id"
  global_event_evidence |o--o{ app_card_evidence : "event_evidence_id"
  app_cards ||--o{ app_card_evidence : "card_id"
  app_document_chunks |o--o{ app_card_evidence : "chunk_id"
  global_document_chunks {
    uuid id PK
    uuid document_version_id FK
    uuid run_id FK
  }
  global_entities {
    uuid id PK
    text entity_type_code FK
    uuid merged_into_id FK
  }
  global_events {
    uuid id PK
    text event_type_code FK
    text dedup_key UK
    uuid run_id FK
  }
  global_event_entities {
    uuid event_id PK, FK
    uuid entity_id PK, FK
    text role PK
  }
  global_event_evidence {
    uuid id PK
    uuid event_id FK
    uuid chunk_id FK
    uuid run_id FK
  }
  app_document_chunks {
    uuid tenant_id PK, FK
    uuid id PK
    uuid document_id FK
    uuid document_version_id FK
    uuid run_id FK
  }
  app_entities {
    uuid tenant_id PK, FK
    uuid id PK
    text entity_type_code FK
    uuid circle_id FK
    uuid run_id FK
  }
  app_entity_global_mappings {
    uuid tenant_id PK, FK
    uuid id PK
    uuid entity_id FK
    uuid global_entity_id FK
    uuid run_id FK
  }
  app_entity_relationships {
    uuid tenant_id PK, FK
    uuid id PK
    text relationship_type_code FK
    uuid subject_entity_id FK
    uuid object_entity_id FK
    uuid counterparty_entity_id FK
    uuid circle_id FK
    uuid run_id FK
  }
  app_relationship_evidence {
    uuid tenant_id PK, FK
    uuid id PK
    uuid relationship_id FK
    uuid chunk_id FK
    uuid global_chunk_id FK
    uuid run_id FK
  }
  app_tenant_global_matches {
    uuid tenant_id PK, FK
    uuid id PK
    uuid event_id FK
    uuid entry_relationship_id FK
    uuid exposed_entity_id FK
    uuid run_id FK
  }
  app_match_path_steps {
    uuid tenant_id PK, FK
    uuid match_id PK, FK
    integer step_no PK
    uuid relationship_id FK
  }
  app_cards {
    uuid tenant_id PK, FK
    uuid id PK
    uuid event_id FK
    uuid supersedes_card_id FK
    uuid circle_id FK
    uuid run_id FK
  }
  app_card_evidence {
    uuid tenant_id PK, FK
    uuid id PK
    uuid card_id FK
    uuid event_evidence_id FK
    uuid chunk_id FK
    uuid relationship_id FK
    uuid match_id FK
  }
```
