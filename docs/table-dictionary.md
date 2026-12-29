# SAARTHI table dictionary

Generated from the migrations by `npm run docs` in `db/`. Do not edit by hand.

How to read it:
- **Key** column: PK is primary key, FK is foreign key (with its target).
- **Child of tenant** tables have `tenant_id` first in every key, so rows cannot reference another tenant.
- **Access** combines grants and row-level security. A service needs both. Restrictive policies must all pass; permissive ones let a row in.

## Contents

**core**: [ontology_versions](#coreontology_versions), [entity_types](#coreentity_types), [identifier_schemes](#coreidentifier_schemes), [relationship_types](#corerelationship_types), [relationship_type_rules](#corerelationship_type_rules), [event_categories](#coreevent_categories), [event_types](#coreevent_types), [license_policies](#corelicense_policies), [embedding_models](#coreembedding_models)

**global**: [sources](#globalsources), [documents](#globaldocuments), [document_versions](#globaldocument_versions), [document_chunks](#globaldocument_chunks), [chunk_embeddings](#globalchunk_embeddings), [extraction_outputs](#globalextraction_outputs), [entities](#globalentities), [entity_aliases](#globalentity_aliases), [entity_identifiers](#globalentity_identifiers), [entity_mentions](#globalentity_mentions), [events](#globalevents), [event_entities](#globalevent_entities), [event_evidence](#globalevent_evidence), [event_support](#globalevent_support)

**app**: [tenants](#apptenants), [tenant_members](#apptenant_members), [circles](#appcircles), [circle_members](#appcircle_members), [tenant_sources](#apptenant_sources), [documents](#appdocuments), [document_versions](#appdocument_versions), [document_chunks](#appdocument_chunks), [chunk_embeddings](#appchunk_embeddings), [extraction_outputs](#appextraction_outputs), [entities](#appentities), [entity_aliases](#appentity_aliases), [entity_global_mappings](#appentity_global_mappings), [entity_mentions](#appentity_mentions), [taxonomy_terms](#apptaxonomy_terms), [entity_classifications](#appentity_classifications), [entity_relationships](#appentity_relationships), [relationship_evidence](#apprelationship_evidence), [tenant_global_matches](#apptenant_global_matches), [match_path_steps](#appmatch_path_steps), [cards](#appcards), [card_entities](#appcard_entities), [card_evidence](#appcard_evidence), [card_reviews](#appcard_reviews)

**ops**: [processing_stages](#opsprocessing_stages), [processing_versions](#opsprocessing_versions), [jobs](#opsjobs), [processing_runs](#opsprocessing_runs), [review_items](#opsreview_items), [audit_log](#opsaudit_log)

# Schema `core`

<a id="coreontology_versions"></a>
## core.ontology_versions

**Why it exists:** Releases of the controlled vocabulary. Every AI run records the version it used, so old extractions stay interpretable.

**Used by:** core.entity_types, core.relationship_types, core.event_types, ops.processing_versions

| Column | Type | Nullable | Default | Key | Notes |
|---|---|---|---|---|---|
| version | integer | No |  | PK |  |
| released_at | timestamp with time zone | No | `now()` |  |  |
| notes | text | No |  |  |  |

**Constraints:**
- `CHECK ((version > 0))`

**Access:** `saarthi_api` read; `saarthi_curator` read; `saarthi_ingest` read; `saarthi_tenant_worker` read

**Row-level security:** readable (permissive, read)

<a id="coreentity_types"></a>
## core.entity_types

**Why it exists:** Fundamental kinds of thing the platform recognises. Tenants refine these with their own taxonomy instead of adding types.

**Used by:** core.identifier_schemes, core.relationship_type_rules, global.entities, global.entity_mentions, app.entities, app.entity_mentions, app.taxonomy_terms

| Column | Type | Nullable | Default | Key | Notes |
|---|---|---|---|---|---|
| code | text | No |  | PK |  |
| label | text | No |  |  |  |
| description | text | No |  |  |  |
| introduced_in | integer | No |  | FK core.ontology_versions.version |  |
| deprecated_in | integer | Yes |  | FK core.ontology_versions.version |  |

**Constraints:**
- `CHECK ((code ~ '^[a-z_]+$'))`

**Access:** `saarthi_api` read; `saarthi_curator` read; `saarthi_ingest` read; `saarthi_tenant_worker` read

**Row-level security:** readable (permissive, read)

<a id="coreidentifier_schemes"></a>
## core.identifier_schemes

**Why it exists:** Official identifier systems such as CAS and CIN. The safest basis for entity resolution.

**Used by:** global.entity_identifiers

| Column | Type | Nullable | Default | Key | Notes |
|---|---|---|---|---|---|
| code | text | No |  | PK |  |
| label | text | No |  |  |  |
| entity_type_code | text | No |  | FK core.entity_types.code |  |
| pattern | text | No |  |  |  |

**Constraints:**
- `CHECK ((code ~ '^[a-z_]+$'))`

**Access:** `saarthi_api` read; `saarthi_curator` read; `saarthi_ingest` read; `saarthi_tenant_worker` read

**Row-level security:** readable (permissive, read)

<a id="corerelationship_types"></a>
## core.relationship_types

**Why it exists:** Stable, typed relationships. Wording variants go in example_phrases, never in new types.

**Used by:** core.relationship_type_rules, app.entity_relationships

| Column | Type | Nullable | Default | Key | Notes |
|---|---|---|---|---|---|
| code | text | No |  | PK |  |
| label | text | No |  |  |  |
| description | text | No |  |  |  |
| inverse_of | text | Yes |  | FK core.relationship_types.code | Set when this code is only another way to say a canonical type. Such codes are normalised on extraction and never stored. |
| requires_counterparty | boolean | No | `false` |  |  |
| traversal | text | No | `'none'` |  | How impact spreads: supply (inbound to us, or outbound to a customer), transform (input to output), direct (touches us directly), none. |
| example_phrases | text[] | No | `'{}'[]` |  | Source wording that maps to this type. Feeds prompts and tests. |
| introduced_in | integer | No |  | FK core.ontology_versions.version |  |
| deprecated_in | integer | Yes |  | FK core.ontology_versions.version |  |

**Constraints:**
- `CHECK ((code ~ '^[a-z_]+$'))`
- `CHECK ((traversal = ANY (ARRAY['supply', 'transform', 'direct', 'none'])))`

**Access:** `saarthi_api` read; `saarthi_curator` read; `saarthi_ingest` read; `saarthi_tenant_worker` read

**Row-level security:** readable (permissive, read)

<a id="corerelationship_type_rules"></a>
## core.relationship_type_rules

**Why it exists:** Which entity types each relationship may connect. Rejects nonsense such as a region manufacturing a person.

**Used by:** nothing references it

| Column | Type | Nullable | Default | Key | Notes |
|---|---|---|---|---|---|
| relationship_type_code | text | No |  | PK; FK core.relationship_types.code |  |
| subject_type_code | text | No |  | PK; FK core.entity_types.code |  |
| object_type_code | text | No |  | PK; FK core.entity_types.code |  |

**Access:** `saarthi_api` read; `saarthi_curator` read; `saarthi_ingest` read; `saarthi_tenant_worker` read

**Row-level security:** readable (permissive, read)

<a id="coreevent_categories"></a>
## core.event_categories

**Why it exists:** Groups event types for filtering and reporting.

**Used by:** core.event_types

| Column | Type | Nullable | Default | Key | Notes |
|---|---|---|---|---|---|
| code | text | No |  | PK |  |
| label | text | No |  |  |  |

**Constraints:**
- `CHECK ((code ~ '^[a-z_]+$'))`

**Access:** `saarthi_api` read; `saarthi_curator` read; `saarthi_ingest` read; `saarthi_tenant_worker` read

**Row-level security:** readable (permissive, read)

<a id="coreevent_types"></a>
## core.event_types

**Why it exists:** Canonical business events, independent of source wording.

**Used by:** global.events

| Column | Type | Nullable | Default | Key | Notes |
|---|---|---|---|---|---|
| code | text | No |  | PK |  |
| category_code | text | No |  | FK core.event_categories.code |  |
| label | text | No |  |  |  |
| description | text | No |  |  |  |
| example_phrases | text[] | No | `'{}'[]` |  |  |
| introduced_in | integer | No |  | FK core.ontology_versions.version |  |
| deprecated_in | integer | Yes |  | FK core.ontology_versions.version |  |

**Constraints:**
- `CHECK ((code ~ '^[a-z_]+$'))`

**Access:** `saarthi_api` read; `saarthi_curator` read; `saarthi_ingest` read; `saarthi_tenant_worker` read

**Row-level security:** readable (permissive, read)

<a id="corelicense_policies"></a>
## core.license_policies

**Why it exists:** What each licence lets us do with content. Global documents reference it through a composite key, so restricted content cannot be stored as Global.

**Used by:** global.sources, global.documents, app.tenant_sources

| Column | Type | Nullable | Default | Key | Notes |
|---|---|---|---|---|---|
| code | text | No |  | PK |  |
| label | text | No |  |  |  |
| allows_global | boolean | No |  |  |  |
| allows_full_text | boolean | No |  |  |  |
| max_quote_chars | integer | Yes |  |  | Longest quote we may show. Null means no platform limit. |
| notes | text | No |  |  |  |

**Constraints:**
- `UNIQUE (code, allows_global, allows_full_text)`
- `CHECK ((code ~ '^[a-z_]+$'))`
- `CHECK ((max_quote_chars >= 0))`

**Access:** `saarthi_api` read; `saarthi_curator` read; `saarthi_ingest` read; `saarthi_tenant_worker` read

**Row-level security:** readable (permissive, read)

<a id="coreembedding_models"></a>
## core.embedding_models

**Why it exists:** Registered embedding models. Several can coexist while a new one is evaluated or rolled out.

**Used by:** global.chunk_embeddings, app.chunk_embeddings

| Column | Type | Nullable | Default | Key | Notes |
|---|---|---|---|---|---|
| id | uuid | No | `core.uuid_v7()` | PK |  |
| provider | text | No |  |  |  |
| model_name | text | No |  |  |  |
| version | text | No | `'1'` |  |  |
| dimensions | integer | No |  |  | Capped at 4000, the pgvector HNSW limit for halfvec. |
| status | text | No | `'candidate'` |  |  |
| created_at | timestamp with time zone | No | `now()` |  |  |

**Constraints:**
- `CHECK (((dimensions >= 1) AND (dimensions <= 4000)))`
- `CHECK ((status = ANY (ARRAY['candidate', 'active', 'retired'])))`
- `UNIQUE (provider, model_name, version, dimensions)`
- `UNIQUE (id, dimensions)`

**Access:** `saarthi_api` read; `saarthi_curator` read; `saarthi_ingest` read; `saarthi_tenant_worker` read

**Row-level security:** readable (permissive, read)

# Schema `global`

<a id="globalsources"></a>
## global.sources

**Why it exists:** Publishers we read, with the licence that governs reuse.

**Used by:** global.documents

| Column | Type | Nullable | Default | Key | Notes |
|---|---|---|---|---|---|
| id | uuid | No | `core.uuid_v7()` | PK |  |
| name | text | No |  |  |  |
| kind | text | No |  |  |  |
| homepage_url | text | No |  |  |  |
| license_code | text | No | `'unknown'` | FK core.license_policies.code |  |
| trust_tier | integer | No | `2` |  | 3 official record, 2 established publisher, 1 unproven. |
| is_active | boolean | No | `true` |  |  |
| created_at | timestamp with time zone | No | `now()` |  |  |
| updated_at | timestamp with time zone | No | `now()` |  |  |

**Constraints:**
- `CHECK ((kind = ANY (ARRAY['news', 'government', 'regulator', 'industry_report', 'company'])))`
- `UNIQUE (homepage_url)`
- `CHECK (((trust_tier >= 1) AND (trust_tier <= 3)))`

**Indexes** (besides keys):
- `USING btree (license_code)`

**Triggers:** audit (`ops.audit_row`), touch (`core.touch_updated_at`)

**Access:** `saarthi_api` read; `saarthi_curator` read, insert, update; `saarthi_ingest` read; `saarthi_tenant_worker` read

**Row-level security:** curator_writes (permissive, all), pipeline_inserts (permissive, insert), readable (permissive, read)

<a id="globaldocuments"></a>
## global.documents

**Why it exists:** One row per public article, filing or page. Its content lives in versions.

**Used by:** global.document_versions

| Column | Type | Nullable | Default | Key | Notes |
|---|---|---|---|---|---|
| id | uuid | No | `core.uuid_v7()` | PK |  |
| source_id | uuid | No |  | FK global.sources.id |  |
| canonical_url | text | No |  |  |  |
| license_code | text | No |  | FK core.license_policies.code |  |
| allows_global | boolean | No | `true` | FK core.license_policies.allows_global | Always true. With the composite key it makes storing content under a non-reusable licence impossible. |
| allows_full_text | boolean | No |  | FK core.license_policies.allows_full_text |  |
| duplicate_of_document_id | uuid | Yes |  | FK global.documents.id | The original, when this is a syndicated copy. Copies are kept for provenance but never count as independent evidence. |
| status | text | No | `'active'` |  |  |
| first_published_at | timestamp with time zone | Yes |  |  |  |
| created_at | timestamp with time zone | No | `now()` |  |  |
| updated_at | timestamp with time zone | No | `now()` |  |  |

**Composite foreign keys:** `(license_code, allows_global, allows_full_text) REFERENCES core.license_policies(code, allows_global, allows_full_text)`

**Constraints:**
- `CHECK ((status = ANY (ARRAY['active', 'withdrawn'])))`
- `CHECK (allows_global)`
- `CHECK ((length(canonical_url) <= 2000))`
- `UNIQUE (canonical_url)`
- `CHECK ((duplicate_of_document_id <> id))`
- `UNIQUE (id, allows_full_text)`

**Indexes** (besides keys):
- `USING btree (duplicate_of_document_id)`
- `USING btree (license_code, allows_global, allows_full_text)`
- `USING btree (source_id, first_published_at DESC)`

**Triggers:** touch (`core.touch_updated_at`)

**Access:** `saarthi_api` read; `saarthi_curator` read, update; `saarthi_ingest` read, insert, update (some columns); `saarthi_tenant_worker` read

**Row-level security:** curator_writes (permissive, all), pipeline_inserts (permissive, insert), pipeline_updates (permissive, update), readable (permissive, read)

<a id="globaldocument_versions"></a>
## global.document_versions

**Why it exists:** Each distinct text a document has had. Append-only, so evidence always points at what was actually read.

**Used by:** global.document_chunks

| Column | Type | Nullable | Default | Key | Notes |
|---|---|---|---|---|---|
| id | uuid | No | `core.uuid_v7()` | PK |  |
| document_id | uuid | No |  | FK global.documents.id; FK global.documents.id |  |
| allows_full_text | boolean | No |  | FK global.documents.allows_full_text |  |
| version_no | integer | No |  |  |  |
| is_current | boolean | No | `true` |  |  |
| title | text | No |  |  |  |
| language_code | text | No | `'en'` |  |  |
| raw_object_key | text | No |  |  |  |
| raw_sha256 | core.sha256 | No |  |  |  |
| clean_text | text | Yes |  |  | Null when the licence allows only an excerpt. |
| clean_sha256 | core.sha256 | No |  |  | Hash of the cleaned text. A page whose ads changed but whose article did not is not a new version. Equal hashes across documents reveal exact syndication. |
| published_at | timestamp with time zone | Yes |  |  |  |
| fetched_at | timestamp with time zone | No | `now()` |  |  |
| run_id | uuid | Yes |  | FK ops.processing_runs.id |  |

**Composite foreign keys:** `(document_id, allows_full_text) REFERENCES global.documents(id, allows_full_text) ON UPDATE CASCADE`

**Constraints:**
- `CHECK ((language_code ~ '^[a-z]{2,3}$'))`
- `CHECK ((allows_full_text OR (clean_text IS NULL)))`
- `UNIQUE (document_id, clean_sha256)`
- `UNIQUE (document_id, version_no)`
- `CHECK ((version_no > 0))`

**Indexes** (besides keys):
- `USING btree (clean_sha256)`
- `USING btree (document_id, allows_full_text)`
- `UNIQUE USING btree (document_id) WHERE is_current`
- `USING btree (run_id)`

**Access:** `saarthi_api` read; `saarthi_curator` read; `saarthi_ingest` read, insert, update (some columns); `saarthi_tenant_worker` read

**Row-level security:** curator_writes (permissive, all), pipeline_inserts (permissive, insert), pipeline_updates (permissive, update), readable (permissive, read)

<a id="globaldocument_chunks"></a>
## global.document_chunks

**Why it exists:** Passages used for search, extraction and citation. Offsets lead back to the exact place in the version.

**Used by:** global.chunk_embeddings, global.entity_mentions, global.event_evidence, app.relationship_evidence

| Column | Type | Nullable | Default | Key | Notes |
|---|---|---|---|---|---|
| id | uuid | No | `core.uuid_v7()` | PK |  |
| document_version_id | uuid | No |  | FK global.document_versions.id |  |
| chunker_version | text | No |  |  |  |
| seq | integer | No |  |  |  |
| kind | text | No | `'paragraph'` |  |  |
| section_path | text[] | No | `'{}'[]` |  |  |
| char_start | integer | No |  |  |  |
| char_end | integer | No |  |  |  |
| token_count | integer | No |  |  |  |
| content | text | No |  |  |  |
| content_tsv | tsvector | Yes | generated |  |  |
| run_id | uuid | Yes |  | FK ops.processing_runs.id |  |

**Constraints:**
- `CHECK ((kind = ANY (ARRAY['heading', 'paragraph', 'list', 'table'])))`
- `CHECK ((token_count > 0))`
- `CHECK ((char_start >= 0))`
- `CHECK ((char_end > char_start))`
- `CHECK ((seq >= 0))`
- `UNIQUE (document_version_id, chunker_version, seq)`

**Indexes** (besides keys):
- `USING gin (content_tsv)`
- `USING btree (run_id)`

**Access:** `saarthi_api` read; `saarthi_curator` read; `saarthi_ingest` read, insert; `saarthi_tenant_worker` read

**Row-level security:** curator_writes (permissive, all), pipeline_inserts (permissive, insert), readable (permissive, read)

<a id="globalchunk_embeddings"></a>
## global.chunk_embeddings

**Why it exists:** Vectors, one per chunk and model. No dimension is fixed in the schema; the model registry defines it and a check enforces it.

**Used by:** nothing references it

| Column | Type | Nullable | Default | Key | Notes |
|---|---|---|---|---|---|
| chunk_id | uuid | No |  | PK; FK global.document_chunks.id |  |
| embedding_model_id | uuid | No |  | PK; FK core.embedding_models.id |  |
| dimensions | integer | No |  | FK core.embedding_models.dimensions |  |
| embedding | halfvec | No |  |  |  |
| run_id | uuid | Yes |  | FK ops.processing_runs.id |  |

**Composite foreign keys:** `(embedding_model_id, dimensions) REFERENCES core.embedding_models(id, dimensions)`

**Constraints:**
- `CHECK ((vector_dims(embedding) = dimensions))`

**Indexes** (besides keys):
- `USING btree (embedding_model_id, dimensions)`
- `USING btree (run_id)`

**Access:** `saarthi_api` read; `saarthi_curator` read; `saarthi_ingest` read, insert; `saarthi_tenant_worker` read

**Row-level security:** curator_writes (permissive, all), pipeline_inserts (permissive, insert), readable (permissive, read)

<a id="globalextraction_outputs"></a>
## global.extraction_outputs

**Why it exists:** The raw structured answer from the model before validation. Lets us debug and re-validate without paying again.

**Used by:** nothing references it

| Column | Type | Nullable | Default | Key | Notes |
|---|---|---|---|---|---|
| id | uuid | No | `core.uuid_v7()` | PK |  |
| run_id | uuid | No |  | FK ops.processing_runs.id |  |
| schema_version | text | No |  |  |  |
| output | jsonb | No |  |  |  |
| is_valid | boolean | No |  |  |  |
| created_at | timestamp with time zone | No | `now()` |  |  |

**Constraints:**
- `UNIQUE (run_id)`

**Access:** `saarthi_api` read; `saarthi_curator` read; `saarthi_ingest` read, insert; `saarthi_tenant_worker` read

**Row-level security:** curator_writes (permissive, all), pipeline_inserts (permissive, insert), readable (permissive, read)

<a id="globalentities"></a>
## global.entities

**Why it exists:** Canonical public things: companies, products, places, regulations.

**Used by:** global.entity_aliases, global.entity_identifiers, global.entity_mentions, global.event_entities, app.entity_global_mappings

| Column | Type | Nullable | Default | Key | Notes |
|---|---|---|---|---|---|
| id | uuid | No | `core.uuid_v7()` | PK |  |
| entity_type_code | text | No |  | FK core.entity_types.code |  |
| canonical_name | text | No |  |  |  |
| attributes | jsonb | No | `'{}'::jsonb` |  |  |
| status | text | No | `'proposed'` |  |  |
| merged_into_id | uuid | Yes |  | FK global.entities.id | Points straight at the surviving entity, so old references still resolve in one step. |
| created_at | timestamp with time zone | No | `now()` |  |  |
| updated_at | timestamp with time zone | No | `now()` |  |  |

**Constraints:**
- `CHECK (((status = 'merged') = (merged_into_id IS NOT NULL)))`
- `CHECK ((status = ANY (ARRAY['proposed', 'confirmed', 'merged', 'rejected'])))`
- `CHECK ((jsonb_typeof(attributes) = 'object'))`
- `CHECK ((merged_into_id <> id))`

**Indexes** (besides keys):
- `USING btree (entity_type_code, lower(canonical_name))`
- `USING btree (merged_into_id)`

**Triggers:** audit (`ops.audit_row`), touch (`core.touch_updated_at`)

**Access:** `saarthi_api` read; `saarthi_curator` read, insert, update; `saarthi_ingest` read, insert; `saarthi_tenant_worker` read

**Row-level security:** curator_writes (permissive, all), pipeline_inserts (permissive, insert), pipeline_proposes (restrictive, insert), readable (permissive, read)

<a id="globalentity_aliases"></a>
## global.entity_aliases

**Why it exists:** Other public names and spellings. Only verified aliases may resolve a mention automatically.

**Used by:** nothing references it

| Column | Type | Nullable | Default | Key | Notes |
|---|---|---|---|---|---|
| id | uuid | No | `core.uuid_v7()` | PK |  |
| entity_id | uuid | No |  | FK global.entities.id |  |
| alias | text | No |  |  |  |
| language_code | text | No | `'en'` |  |  |
| is_verified | boolean | No | `false` |  |  |
| created_at | timestamp with time zone | No | `now()` |  |  |

**Constraints:**
- `UNIQUE (entity_id, alias)`

**Indexes** (besides keys):
- `USING gin (alias gin_trgm_ops)`
- `USING btree (lower(alias))`

**Access:** `saarthi_api` read; `saarthi_curator` read, insert, update, delete; `saarthi_ingest` read, insert; `saarthi_tenant_worker` read

**Row-level security:** curator_writes (permissive, all), pipeline_inserts (permissive, insert), pipeline_proposes (restrictive, insert), readable (permissive, read)

<a id="globalentity_identifiers"></a>
## global.entity_identifiers

**Why it exists:** Official identifiers such as CAS numbers. One identifier belongs to exactly one entity.

**Used by:** nothing references it

| Column | Type | Nullable | Default | Key | Notes |
|---|---|---|---|---|---|
| scheme_code | text | No |  | PK; FK core.identifier_schemes.code |  |
| value | text | No |  | PK |  |
| entity_id | uuid | No |  | FK global.entities.id |  |

**Indexes** (besides keys):
- `USING btree (entity_id)`

**Access:** `saarthi_api` read; `saarthi_curator` read, insert, update, delete; `saarthi_ingest` read; `saarthi_tenant_worker` read

**Row-level security:** curator_writes (permissive, all), pipeline_inserts (permissive, insert), readable (permissive, read)

<a id="globalentity_mentions"></a>
## global.entity_mentions

**Why it exists:** Where a name appears and which entity it was resolved to, how, and how surely.

**Used by:** nothing references it

| Column | Type | Nullable | Default | Key | Notes |
|---|---|---|---|---|---|
| id | uuid | No | `core.uuid_v7()` | PK |  |
| chunk_id | uuid | No |  | FK global.document_chunks.id |  |
| entity_type_code | text | No |  | FK core.entity_types.code |  |
| surface_text | text | No |  |  |  |
| char_start | integer | No |  |  |  |
| entity_id | uuid | Yes |  | FK global.entities.id |  |
| resolution_status | text | No | `'unresolved'` |  |  |
| resolution_method | text | Yes |  |  |  |
| confidence | core.confidence | Yes |  |  |  |
| run_id | uuid | Yes |  | FK ops.processing_runs.id |  |

**Constraints:**
- `CHECK ((char_start >= 0))`
- `CHECK (((resolution_status <> ALL (ARRAY['auto', 'confirmed'])) OR ((entity_id IS NOT NULL) AND (resolution_method IS NOT NULL))))`
- `UNIQUE (chunk_id, char_start, surface_text, entity_type_code)`
- `CHECK ((resolution_method = ANY (ARRAY['identifier', 'verified_alias', 'fuzzy_name', 'model', 'human'])))`
- `CHECK ((resolution_status = ANY (ARRAY['unresolved', 'auto', 'confirmed', 'rejected'])))`

**Indexes** (besides keys):
- `USING btree (entity_id)`
- `USING btree (run_id)`

**Access:** `saarthi_api` read; `saarthi_curator` read, insert, update; `saarthi_ingest` read, insert, update (some columns); `saarthi_tenant_worker` read

**Row-level security:** curator_writes (permissive, all), pipeline_inserts (permissive, insert), pipeline_proposes (restrictive, insert), pipeline_updates (permissive, update), readable (permissive, read)

<a id="globalevents"></a>
## global.events

**Why it exists:** One row per thing that happened, however many articles report it.

**Used by:** global.event_entities, global.event_evidence, app.tenant_global_matches, app.cards

| Column | Type | Nullable | Default | Key | Notes |
|---|---|---|---|---|---|
| id | uuid | No | `core.uuid_v7()` | PK |  |
| event_type_code | text | No |  | FK core.event_types.code |  |
| title | text | No |  |  |  |
| summary | text | No |  |  |  |
| starts_on | date | Yes |  |  |  |
| ends_on | date | Yes |  |  |  |
| severity | integer | No | `3` |  |  |
| confidence | core.confidence | No |  |  |  |
| reliability_grade | text | Yes |  |  | A official or independently corroborated, B one established publisher, C one unproven source, D rumour. Set by rule from the evidence. |
| status | text | No | `'proposed'` |  |  |
| dedup_key | text | No |  |  | Built by code from event type, main entities and time window, so two articles about one event meet here. |
| run_id | uuid | Yes |  | FK ops.processing_runs.id |  |
| created_at | timestamp with time zone | No | `now()` |  |  |
| updated_at | timestamp with time zone | No | `now()` |  |  |

**Constraints:**
- `CHECK ((status = ANY (ARRAY['proposed', 'confirmed', 'retracted'])))`
- `UNIQUE (dedup_key)`
- `CHECK ((ends_on >= starts_on))`
- `CHECK ((reliability_grade = ANY (ARRAY['A', 'B', 'C', 'D'])))`
- `CHECK (((severity >= 1) AND (severity <= 5)))`

**Indexes** (besides keys):
- `USING btree (run_id)`
- `USING btree (status, created_at DESC)`

**Triggers:** audit (`ops.audit_row`), needs_evidence (`core.require_evidence`), touch (`core.touch_updated_at`)

**Access:** `saarthi_api` read; `saarthi_curator` read, insert, update; `saarthi_dispatcher` read (some columns); `saarthi_ingest` read, insert; `saarthi_tenant_worker` read

**Row-level security:** curator_writes (permissive, all), pipeline_inserts (permissive, insert), pipeline_proposes (restrictive, insert), readable (permissive, read)

<a id="globalevent_entities"></a>
## global.event_entities

**Why it exists:** What each event involves. The public half of tenant matching.

**Used by:** nothing references it

| Column | Type | Nullable | Default | Key | Notes |
|---|---|---|---|---|---|
| event_id | uuid | No |  | PK; FK global.events.id |  |
| entity_id | uuid | No |  | PK; FK global.entities.id |  |
| role | text | No |  | PK |  |

**Constraints:**
- `CHECK ((role = ANY (ARRAY['actor', 'product', 'location', 'regulation', 'affected'])))`

**Indexes** (besides keys):
- `USING btree (entity_id)`

**Access:** `saarthi_api` read; `saarthi_curator` read, insert, update, delete; `saarthi_ingest` read, insert; `saarthi_tenant_worker` read

**Row-level security:** curator_writes (permissive, all), pipeline_inserts (permissive, insert), readable (permissive, read)

<a id="globalevent_evidence"></a>
## global.event_evidence

**Why it exists:** The passages behind each event. Many sources can support, or contradict, one event.

**Used by:** app.card_evidence

| Column | Type | Nullable | Default | Key | Notes |
|---|---|---|---|---|---|
| id | uuid | No | `core.uuid_v7()` | PK |  |
| event_id | uuid | No |  | FK global.events.id |  |
| chunk_id | uuid | No |  | FK global.document_chunks.id |  |
| quote | text | No |  |  |  |
| stance | text | No | `'supports'` |  |  |
| run_id | uuid | Yes |  | FK ops.processing_runs.id |  |
| created_at | timestamp with time zone | No | `now()` |  |  |

**Constraints:**
- `CHECK ((stance = ANY (ARRAY['supports', 'contradicts'])))`
- `CHECK ((length(quote) > 0))`
- `UNIQUE (event_id, chunk_id, stance)`

**Indexes** (besides keys):
- `USING btree (chunk_id)`
- `USING btree (run_id)`

**Triggers:** verify_quote (`core.verify_quote`)

**Access:** `saarthi_api` read; `saarthi_curator` read, insert, update; `saarthi_ingest` read, insert; `saarthi_tenant_worker` read

**Row-level security:** curator_writes (permissive, all), pipeline_inserts (permissive, insert), readable (permissive, read)

<a id="globalevent_support"></a>
## global.event_support (view)

**Why it exists:** How many independent publishers stand behind each event.

| Column | Type | Nullable | Default | Key | Notes |
|---|---|---|---|---|---|
| event_id | uuid |  |  |  |  |
| independent_sources | bigint |  |  |  |  |
| contradicting_sources | bigint |  |  |  |  |
| best_trust_tier | integer |  |  |  |  |

**Access:** `saarthi_api` read; `saarthi_curator` read; `saarthi_ingest` read, insert; `saarthi_tenant_worker` read

# Schema `app`

<a id="apptenants"></a>
## app.tenants

**Why it exists:** One row per customer company. Deleting it removes everything the customer owns.

**Used by:** app.tenant_members, app.circles, app.circle_members, ops.jobs, ops.processing_runs, ops.review_items, app.tenant_sources, app.documents, app.document_versions, app.document_chunks, app.chunk_embeddings, app.extraction_outputs, app.entities, app.entity_aliases, app.entity_global_mappings, app.entity_mentions, app.taxonomy_terms, app.entity_classifications, app.entity_relationships, app.relationship_evidence, app.tenant_global_matches, app.match_path_steps, app.cards, app.card_entities, app.card_evidence, app.card_reviews

| Column | Type | Nullable | Default | Key | Notes |
|---|---|---|---|---|---|
| id | uuid | No | `core.uuid_v7()` | PK |  |
| name | text | No |  |  |  |
| status | text | No | `'active'` |  |  |
| created_at | timestamp with time zone | No | `now()` |  |  |
| updated_at | timestamp with time zone | No | `now()` |  |  |

**Constraints:**
- `CHECK ((status = ANY (ARRAY['active', 'suspended', 'closing'])))`

**Triggers:** touch (`core.touch_updated_at`)

**Access:** `saarthi_api` read; `saarthi_dispatcher` read (some columns); `saarthi_tenant_worker` read

**Row-level security:** job_tenant (permissive, read), list_for_fan_out (permissive, read), own_tenants (permissive, read)

<a id="apptenant_members"></a>
## app.tenant_members

**Why it exists:** Maps a login to a tenant and a role. The only source of truth for who belongs where.

**Used by:** app.circle_members

| Column | Type | Nullable | Default | Key | Notes |
|---|---|---|---|---|---|
| tenant_id | uuid | No |  | PK; FK app.tenants.id |  |
| user_id | uuid | No |  | PK | The auth provider's user id. On Supabase it references auth.users. |
| role | text | No |  |  |  |
| status | text | No | `'active'` |  |  |
| created_at | timestamp with time zone | No | `now()` |  |  |
| updated_at | timestamp with time zone | No | `now()` |  |  |

**Constraints:**
- `CHECK ((status = ANY (ARRAY['active', 'disabled'])))`
- `CHECK ((role = ANY (ARRAY['admin', 'analyst', 'viewer'])))`

**Indexes** (besides keys):
- `USING btree (user_id)`

**Triggers:** audit (`ops.audit_row`), touch (`core.touch_updated_at`)

**Access:** `saarthi_api` read, insert, update, delete

**Row-level security:** admin_manages (permissive, all), own_memberships (permissive, read), team_read (permissive, read)

<a id="appcircles"></a>
## app.circles

**Why it exists:** Restricted information groups inside a tenant, for example Procurement or M&A.

**Used by:** app.circle_members, app.documents, app.entities, app.entity_relationships, app.cards

| Column | Type | Nullable | Default | Key | Notes |
|---|---|---|---|---|---|
| tenant_id | uuid | No | `app.current_tenant_id()` | PK; FK app.tenants.id |  |
| id | uuid | No | `core.uuid_v7()` | PK |  |
| name | text | No |  |  |  |
| description | text | Yes |  |  |  |
| created_at | timestamp with time zone | No | `now()` |  |  |

**Constraints:**
- `UNIQUE (tenant_id, name)`

**Triggers:** audit (`ops.audit_row`)

**Access:** `saarthi_api` read, insert, update; `saarthi_tenant_worker` read

**Row-level security:** admin_inserts (restrictive, insert), admin_updates (restrictive, update), member_reads (restrictive, all), tenant_isolation (permissive, all), viewer_keeps (restrictive, delete), worker_holds_job (restrictive, all)

<a id="appcircle_members"></a>
## app.circle_members

**Why it exists:** Who may see each circle. Tenant admins get no automatic access; adding themselves is audited.

**Used by:** nothing references it

| Column | Type | Nullable | Default | Key | Notes |
|---|---|---|---|---|---|
| tenant_id | uuid | No | `app.current_tenant_id()` | PK; FK app.tenants.id |  |
| circle_id | uuid | No |  | PK; FK app.circles.id |  |
| user_id | uuid | No |  | PK; FK app.tenant_members.user_id |  |
| added_by | uuid | Yes | `app.current_user_id()` |  |  |
| created_at | timestamp with time zone | No | `now()` |  |  |

**Composite foreign keys:** `(tenant_id, circle_id) REFERENCES app.circles(tenant_id, id) ON DELETE CASCADE`; `(tenant_id, user_id) REFERENCES app.tenant_members(tenant_id, user_id) ON DELETE CASCADE`

**Indexes** (besides keys):
- `USING btree (tenant_id, user_id)`

**Triggers:** audit (`ops.audit_row`)

**Access:** `saarthi_api` read, insert, delete

**Row-level security:** admin_deletes (restrictive, delete), admin_inserts (restrictive, insert), member_reads (restrictive, all), tenant_isolation (permissive, all), viewer_keeps (restrictive, delete), worker_holds_job (restrictive, all)

<a id="apptenant_sources"></a>
## app.tenant_sources

**Why it exists:** Where a tenant's own content comes from, including paid reports that must stay private.

**Used by:** app.documents

| Column | Type | Nullable | Default | Key | Notes |
|---|---|---|---|---|---|
| tenant_id | uuid | No | `app.current_tenant_id()` | PK; FK app.tenants.id |  |
| id | uuid | No | `core.uuid_v7()` | PK |  |
| name | text | No |  |  |  |
| kind | text | No |  |  |  |
| license_code | text | No | `'tenant_owned'` | FK core.license_policies.code |  |
| created_at | timestamp with time zone | No | `now()` |  |  |

**Constraints:**
- `CHECK ((kind = ANY (ARRAY['internal', 'field_team', 'paid_report', 'subscription'])))`
- `UNIQUE (tenant_id, name)`

**Access:** `saarthi_api` read, insert, update; `saarthi_tenant_worker` read

**Row-level security:** member_reads (restrictive, all), tenant_isolation (permissive, all), viewer_keeps (restrictive, delete), worker_holds_job (restrictive, all)

<a id="appdocuments"></a>
## app.documents

**Why it exists:** A tenant's own documents and field intelligence.

**Used by:** app.document_versions, app.extraction_outputs

| Column | Type | Nullable | Default | Key | Notes |
|---|---|---|---|---|---|
| tenant_id | uuid | No | `app.current_tenant_id()` | PK; FK app.tenants.id |  |
| id | uuid | No | `core.uuid_v7()` | PK |  |
| tenant_source_id | uuid | No |  | FK app.tenant_sources.id |  |
| title | text | No |  |  |  |
| kind | text | No |  |  |  |
| circle_id | uuid | Yes |  | FK app.circles.id | Null means the whole tenant may see it. Everything derived from the document inherits this. |
| status | text | No | `'active'` |  |  |
| created_by | uuid | Yes | `app.current_user_id()` |  |  |
| created_at | timestamp with time zone | No | `now()` |  |  |
| updated_at | timestamp with time zone | No | `now()` |  |  |

**Composite foreign keys:** `(tenant_id, circle_id) REFERENCES app.circles(tenant_id, id)`; `(tenant_id, tenant_source_id) REFERENCES app.tenant_sources(tenant_id, id)`

**Constraints:**
- `CHECK ((status = ANY (ARRAY['active', 'withdrawn'])))`
- `CHECK ((kind = ANY (ARRAY['report', 'field_note', 'contract', 'meeting_note', 'other'])))`

**Indexes** (besides keys):
- `USING btree (tenant_id, circle_id)`
- `USING btree (tenant_id, tenant_source_id)`

**Triggers:** audit (`ops.audit_row`), propagate_access (`app.propagate_access`), touch (`core.touch_updated_at`)

**Access:** `saarthi_api` read, insert, update; `saarthi_tenant_worker` read

**Row-level security:** circle_access (restrictive, all), member_reads (restrictive, all), tenant_isolation (permissive, all), viewer_keeps (restrictive, delete), worker_holds_job (restrictive, all)

<a id="appdocument_versions"></a>
## app.document_versions

**Why it exists:** Each uploaded revision. Clean text is filled in by the worker.

**Used by:** app.document_chunks

| Column | Type | Nullable | Default | Key | Notes |
|---|---|---|---|---|---|
| tenant_id | uuid | No | `app.current_tenant_id()` | PK; FK app.tenants.id |  |
| id | uuid | No | `core.uuid_v7()` | PK |  |
| document_id | uuid | No |  | FK app.documents.id |  |
| version_no | integer | No | `1` |  |  |
| is_current | boolean | No | `true` |  |  |
| language_code | text | No | `'en'` |  |  |
| raw_object_key | text | No |  |  | Path of the untouched original. Must sit under the tenant's own folder. |
| raw_sha256 | core.sha256 | No |  |  |  |
| clean_text | text | Yes |  |  |  |
| clean_sha256 | core.sha256 | Yes |  |  |  |
| run_id | uuid | Yes |  | FK ops.processing_runs.id |  |
| created_at | timestamp with time zone | No | `now()` |  |  |

**Composite foreign keys:** `(tenant_id, document_id) REFERENCES app.documents(tenant_id, id) ON DELETE CASCADE`; `(tenant_id, run_id) REFERENCES ops.processing_runs(tenant_id, id)`

**Constraints:**
- `CHECK (starts_with(raw_object_key, ((tenant_id) \|\| '/')))`
- `CHECK (((clean_text IS NULL) = (clean_sha256 IS NULL)))`
- `CHECK ((language_code ~ '^[a-z]{2,3}$'))`
- `CHECK ((version_no > 0))`
- `UNIQUE (tenant_id, id, document_id)`
- `UNIQUE (tenant_id, document_id, version_no)`

**Indexes** (besides keys):
- `UNIQUE USING btree (tenant_id, document_id) WHERE is_current`
- `USING btree (tenant_id, run_id)`

**Access:** `saarthi_api` read, insert; `saarthi_tenant_worker` read, insert, update (some columns)

**Row-level security:** follows_parent (restrictive, all), member_reads (restrictive, all), tenant_isolation (permissive, all), viewer_keeps (restrictive, delete), worker_holds_job (restrictive, all)

<a id="appdocument_chunks"></a>
## app.document_chunks

**Why it exists:** Private passages for search and citation. Has no GIN index on purpose: row-level security would prevent its use.

**Used by:** app.chunk_embeddings, app.entity_mentions, app.relationship_evidence, app.card_evidence

| Column | Type | Nullable | Default | Key | Notes |
|---|---|---|---|---|---|
| tenant_id | uuid | No | `app.current_tenant_id()` | PK; FK app.tenants.id |  |
| id | uuid | No | `core.uuid_v7()` | PK |  |
| document_id | uuid | No |  | FK app.document_versions.document_id |  |
| document_version_id | uuid | No |  | FK app.document_versions.id |  |
| chunker_version | text | No |  |  |  |
| seq | integer | No |  |  |  |
| kind | text | No | `'paragraph'` |  |  |
| section_path | text[] | No | `'{}'[]` |  |  |
| char_start | integer | No |  |  |  |
| char_end | integer | No |  |  |  |
| token_count | integer | No |  |  |  |
| content | text | No |  |  |  |
| content_tsv | tsvector | Yes | generated |  |  |
| run_id | uuid | Yes |  | FK ops.processing_runs.id |  |

**Composite foreign keys:** `(tenant_id, document_version_id, document_id) REFERENCES app.document_versions(tenant_id, id, document_id) ON DELETE CASCADE`; `(tenant_id, run_id) REFERENCES ops.processing_runs(tenant_id, id)`

**Constraints:**
- `CHECK ((char_end > char_start))`
- `CHECK ((seq >= 0))`
- `UNIQUE (tenant_id, document_version_id, chunker_version, seq)`
- `UNIQUE (tenant_id, id, document_id)`
- `CHECK ((token_count > 0))`
- `CHECK ((kind = ANY (ARRAY['heading', 'paragraph', 'list', 'table'])))`
- `CHECK ((char_start >= 0))`

**Indexes** (besides keys):
- `USING btree (tenant_id, document_id)`
- `USING btree (tenant_id, document_version_id, document_id)`
- `USING btree (tenant_id, run_id)`

**Access:** `saarthi_api` read; `saarthi_tenant_worker` read, insert

**Row-level security:** follows_parent (restrictive, all), member_reads (restrictive, all), tenant_isolation (permissive, all), viewer_keeps (restrictive, delete), worker_holds_job (restrictive, all)

<a id="appchunk_embeddings"></a>
## app.chunk_embeddings

**Why it exists:** Private vectors. Compared exactly within one tenant; no shared vector index exists.

**Used by:** nothing references it

| Column | Type | Nullable | Default | Key | Notes |
|---|---|---|---|---|---|
| tenant_id | uuid | No | `app.current_tenant_id()` | PK; FK app.tenants.id |  |
| chunk_id | uuid | No |  | PK; FK app.document_chunks.id |  |
| document_id | uuid | No |  | FK app.document_chunks.document_id |  |
| embedding_model_id | uuid | No |  | PK; FK core.embedding_models.id |  |
| dimensions | integer | No |  | FK core.embedding_models.dimensions |  |
| embedding | halfvec | No |  |  |  |
| run_id | uuid | Yes |  | FK ops.processing_runs.id |  |

**Composite foreign keys:** `(tenant_id, run_id) REFERENCES ops.processing_runs(tenant_id, id)`; `(tenant_id, chunk_id, document_id) REFERENCES app.document_chunks(tenant_id, id, document_id) ON DELETE CASCADE`; `(embedding_model_id, dimensions) REFERENCES core.embedding_models(id, dimensions)`

**Constraints:**
- `CHECK ((vector_dims(embedding) = dimensions))`

**Indexes** (besides keys):
- `USING btree (tenant_id, chunk_id, document_id)`
- `USING btree (tenant_id, run_id)`

**Access:** `saarthi_api` read; `saarthi_tenant_worker` read, insert

**Row-level security:** follows_parent (restrictive, all), member_reads (restrictive, all), tenant_isolation (permissive, all), viewer_keeps (restrictive, delete), worker_holds_job (restrictive, all)

<a id="appextraction_outputs"></a>
## app.extraction_outputs

**Why it exists:** Raw model answers about private documents. Kept here, not in ops, because they contain business content.

**Used by:** nothing references it

| Column | Type | Nullable | Default | Key | Notes |
|---|---|---|---|---|---|
| tenant_id | uuid | No | `app.current_tenant_id()` | PK; FK app.tenants.id |  |
| id | uuid | No | `core.uuid_v7()` | PK |  |
| run_id | uuid | No |  | FK ops.processing_runs.id |  |
| document_id | uuid | No |  | FK app.documents.id |  |
| schema_version | text | No |  |  |  |
| output | jsonb | No |  |  |  |
| is_valid | boolean | No |  |  |  |
| created_at | timestamp with time zone | No | `now()` |  |  |

**Composite foreign keys:** `(tenant_id, run_id) REFERENCES ops.processing_runs(tenant_id, id)`; `(tenant_id, document_id) REFERENCES app.documents(tenant_id, id) ON DELETE CASCADE`

**Constraints:**
- `UNIQUE (tenant_id, run_id)`

**Indexes** (besides keys):
- `USING btree (tenant_id, document_id)`

**Access:** `saarthi_tenant_worker` read, insert

**Row-level security:** follows_parent (restrictive, all), member_reads (restrictive, all), tenant_isolation (permissive, all), viewer_keeps (restrictive, delete), worker_holds_job (restrictive, all)

<a id="appentities"></a>
## app.entities

**Why it exists:** What this tenant knows about: its suppliers, customers, products, sites and itself.

**Used by:** app.entity_aliases, app.entity_global_mappings, app.entity_mentions, app.entity_classifications, app.entity_relationships, app.tenant_global_matches, app.card_entities

| Column | Type | Nullable | Default | Key | Notes |
|---|---|---|---|---|---|
| tenant_id | uuid | No | `app.current_tenant_id()` | PK; FK app.tenants.id |  |
| id | uuid | No | `core.uuid_v7()` | PK |  |
| entity_type_code | text | No |  | FK core.entity_types.code |  |
| name | text | No |  |  |  |
| is_self | boolean | No | `false` |  | True for the one entity that is the tenant. Supply direction is worked out from it. |
| circle_id | uuid | Yes |  | FK app.circles.id | Set when the name itself is confidential. An entity proposed from a restricted document must start in that document's circle. |
| attributes | jsonb | No | `'{}'::jsonb` |  |  |
| status | text | No | `'proposed'` |  |  |
| run_id | uuid | Yes |  | FK ops.processing_runs.id |  |
| created_at | timestamp with time zone | No | `now()` |  |  |
| updated_at | timestamp with time zone | No | `now()` |  |  |

**Composite foreign keys:** `(tenant_id, run_id) REFERENCES ops.processing_runs(tenant_id, id)`; `(tenant_id, circle_id) REFERENCES app.circles(tenant_id, id)`

**Constraints:**
- `CHECK ((jsonb_typeof(attributes) = 'object'))`
- `CHECK ((status = ANY (ARRAY['proposed', 'confirmed', 'rejected', 'archived'])))`
- `CHECK (((NOT is_self) OR (entity_type_code = 'company')))`

**Indexes** (besides keys):
- `USING btree (tenant_id, circle_id)`
- `USING btree (tenant_id, entity_type_code, lower(name))`
- `UNIQUE USING btree (tenant_id) WHERE is_self`
- `USING btree (tenant_id, run_id)`

**Triggers:** audit (`ops.audit_row`), propagate_access (`app.propagate_access`), touch (`core.touch_updated_at`)

**Access:** `saarthi_api` read, insert, update; `saarthi_tenant_worker` read, insert

**Row-level security:** circle_access (restrictive, all), member_reads (restrictive, all), tenant_isolation (permissive, all), viewer_keeps (restrictive, delete), worker_holds_job (restrictive, all), worker_proposes (restrictive, insert)

<a id="appentity_aliases"></a>
## app.entity_aliases

**Why it exists:** Internal names and codes. Private: these must never reach global.entity_aliases.

**Used by:** nothing references it

| Column | Type | Nullable | Default | Key | Notes |
|---|---|---|---|---|---|
| tenant_id | uuid | No | `app.current_tenant_id()` | PK; FK app.tenants.id |  |
| id | uuid | No | `core.uuid_v7()` | PK |  |
| entity_id | uuid | No |  | FK app.entities.id |  |
| alias | text | No |  |  |  |
| kind | text | No | `'name'` |  |  |
| created_at | timestamp with time zone | No | `now()` |  |  |

**Composite foreign keys:** `(tenant_id, entity_id) REFERENCES app.entities(tenant_id, id) ON DELETE CASCADE`

**Constraints:**
- `CHECK ((kind = ANY (ARRAY['name', 'internal_code', 'abbreviation'])))`
- `UNIQUE (tenant_id, entity_id, alias)`

**Indexes** (besides keys):
- `USING btree (tenant_id, lower(alias))`

**Access:** `saarthi_api` read, insert, delete; `saarthi_tenant_worker` read

**Row-level security:** follows_parent (restrictive, all), member_reads (restrictive, all), tenant_isolation (permissive, all), viewer_keeps (restrictive, delete), worker_holds_job (restrictive, all)

<a id="appentity_global_mappings"></a>
## app.entity_global_mappings

**Why it exists:** The bridge from private to public knowledge. Lives on the private side, so Global never learns who watches what.

**Used by:** nothing references it

| Column | Type | Nullable | Default | Key | Notes |
|---|---|---|---|---|---|
| tenant_id | uuid | No | `app.current_tenant_id()` | PK; FK app.tenants.id |  |
| id | uuid | No | `core.uuid_v7()` | PK |  |
| entity_id | uuid | No |  | FK app.entities.id |  |
| global_entity_id | uuid | No |  | FK global.entities.id |  |
| status | text | No | `'proposed'` |  |  |
| method | text | No |  |  |  |
| confidence | core.confidence | Yes |  |  |  |
| confirmed_by | uuid | Yes |  |  |  |
| run_id | uuid | Yes |  | FK ops.processing_runs.id |  |
| created_at | timestamp with time zone | No | `now()` |  |  |
| updated_at | timestamp with time zone | No | `now()` |  |  |

**Composite foreign keys:** `(tenant_id, entity_id) REFERENCES app.entities(tenant_id, id) ON DELETE CASCADE`; `(tenant_id, run_id) REFERENCES ops.processing_runs(tenant_id, id)`

**Constraints:**
- `CHECK (((status <> 'confirmed') OR (confirmed_by IS NOT NULL)))`
- `CHECK ((status = ANY (ARRAY['proposed', 'confirmed', 'rejected'])))`
- `CHECK ((method = ANY (ARRAY['identifier', 'verified_alias', 'fuzzy_name', 'model', 'human'])))`
- `UNIQUE (tenant_id, entity_id, global_entity_id)`

**Indexes** (besides keys):
- `UNIQUE USING btree (tenant_id, entity_id) WHERE (status = 'confirmed')`
- `USING btree (tenant_id, global_entity_id)`
- `USING btree (tenant_id, run_id)`

**Triggers:** audit (`ops.audit_row`), stamp (`app.stamp_confirmation`), touch (`core.touch_updated_at`)

**Access:** `saarthi_api` read, insert, update; `saarthi_tenant_worker` read, insert

**Row-level security:** follows_parent (restrictive, all), member_reads (restrictive, all), tenant_isolation (permissive, all), viewer_keeps (restrictive, delete), worker_holds_job (restrictive, all), worker_proposes (restrictive, insert)

<a id="appentity_mentions"></a>
## app.entity_mentions

**Why it exists:** Where names appear in private documents and what they resolved to.

**Used by:** nothing references it

| Column | Type | Nullable | Default | Key | Notes |
|---|---|---|---|---|---|
| tenant_id | uuid | No | `app.current_tenant_id()` | PK; FK app.tenants.id |  |
| id | uuid | No | `core.uuid_v7()` | PK |  |
| chunk_id | uuid | No |  | FK app.document_chunks.id |  |
| document_id | uuid | No |  | FK app.document_chunks.document_id |  |
| entity_type_code | text | No |  | FK core.entity_types.code |  |
| surface_text | text | No |  |  |  |
| char_start | integer | No |  |  |  |
| entity_id | uuid | Yes |  | FK app.entities.id |  |
| resolution_status | text | No | `'unresolved'` |  |  |
| resolution_method | text | Yes |  |  |  |
| confidence | core.confidence | Yes |  |  |  |
| run_id | uuid | Yes |  | FK ops.processing_runs.id |  |

**Composite foreign keys:** `(tenant_id, chunk_id, document_id) REFERENCES app.document_chunks(tenant_id, id, document_id) ON DELETE CASCADE`; `(tenant_id, run_id) REFERENCES ops.processing_runs(tenant_id, id)`; `(tenant_id, entity_id) REFERENCES app.entities(tenant_id, id)`

**Constraints:**
- `CHECK ((resolution_status = ANY (ARRAY['unresolved', 'auto', 'confirmed', 'rejected'])))`
- `CHECK ((resolution_method = ANY (ARRAY['identifier', 'verified_alias', 'fuzzy_name', 'model', 'human'])))`
- `UNIQUE (tenant_id, chunk_id, char_start, surface_text, entity_type_code)`
- `CHECK ((char_start >= 0))`
- `CHECK (((resolution_status <> ALL (ARRAY['auto', 'confirmed'])) OR ((entity_id IS NOT NULL) AND (resolution_method IS NOT NULL))))`

**Indexes** (besides keys):
- `USING btree (tenant_id, chunk_id, document_id)`
- `USING btree (tenant_id, entity_id)`
- `USING btree (tenant_id, run_id)`

**Access:** `saarthi_api` read, update (some columns); `saarthi_tenant_worker` read, insert, update (some columns)

**Row-level security:** follows_parent (restrictive, all), member_reads (restrictive, all), tenant_isolation (permissive, all), viewer_keeps (restrictive, delete), worker_holds_job (restrictive, all)

<a id="apptaxonomy_terms"></a>
## app.taxonomy_terms

**Why it exists:** The tenant's own classification tree, for example Strategic supplier. Extends Core without changing it.

**Used by:** app.entity_classifications

| Column | Type | Nullable | Default | Key | Notes |
|---|---|---|---|---|---|
| tenant_id | uuid | No | `app.current_tenant_id()` | PK; FK app.tenants.id |  |
| id | uuid | No | `core.uuid_v7()` | PK |  |
| parent_id | uuid | Yes |  | FK app.taxonomy_terms.id |  |
| entity_type_code | text | Yes |  | FK core.entity_types.code | Limits the term to one kind of entity. Null means any. |
| name | text | No |  |  |  |
| created_at | timestamp with time zone | No | `now()` |  |  |

**Composite foreign keys:** `(tenant_id, parent_id) REFERENCES app.taxonomy_terms(tenant_id, id)`

**Constraints:**
- `UNIQUE NULLS NOT DISTINCT (tenant_id, parent_id, name)`
- `CHECK ((parent_id <> id))`

**Access:** `saarthi_api` read, insert, update, delete; `saarthi_tenant_worker` read

**Row-level security:** member_reads (restrictive, all), tenant_isolation (permissive, all), viewer_keeps (restrictive, delete), worker_holds_job (restrictive, all)

<a id="appentity_classifications"></a>
## app.entity_classifications

**Why it exists:** Which taxonomy terms apply to which entity.

**Used by:** nothing references it

| Column | Type | Nullable | Default | Key | Notes |
|---|---|---|---|---|---|
| tenant_id | uuid | No | `app.current_tenant_id()` | PK; FK app.tenants.id |  |
| entity_id | uuid | No |  | PK; FK app.entities.id |  |
| term_id | uuid | No |  | PK; FK app.taxonomy_terms.id |  |
| created_at | timestamp with time zone | No | `now()` |  |  |

**Composite foreign keys:** `(tenant_id, term_id) REFERENCES app.taxonomy_terms(tenant_id, id) ON DELETE CASCADE`; `(tenant_id, entity_id) REFERENCES app.entities(tenant_id, id) ON DELETE CASCADE`

**Indexes** (besides keys):
- `USING btree (tenant_id, term_id)`

**Access:** `saarthi_api` read, insert, delete; `saarthi_tenant_worker` read

**Row-level security:** follows_parent (restrictive, all), member_reads (restrictive, all), tenant_isolation (permissive, all), viewer_keeps (restrictive, delete), worker_holds_job (restrictive, all)

<a id="appentity_relationships"></a>
## app.entity_relationships

**Why it exists:** The tenant's business graph. "Z supplies chlorine to us" is one row with three parties, so we never lose who supplies what.

**Used by:** app.relationship_evidence, app.tenant_global_matches, app.match_path_steps, app.card_evidence

| Column | Type | Nullable | Default | Key | Notes |
|---|---|---|---|---|---|
| tenant_id | uuid | No | `app.current_tenant_id()` | PK; FK app.tenants.id |  |
| id | uuid | No | `core.uuid_v7()` | PK |  |
| relationship_type_code | text | No |  | FK core.relationship_types.code |  |
| subject_entity_id | uuid | No |  | FK app.entities.id |  |
| object_entity_id | uuid | No |  | FK app.entities.id |  |
| counterparty_entity_id | uuid | Yes |  | FK app.entities.id |  |
| share_pct | numeric(5,2) | Yes |  |  | Share of the counterparty's need for the object that this relationship covers. |
| criticality | integer | No | `3` |  |  |
| valid_from | date | Yes |  |  |  |
| valid_to | date | Yes |  |  |  |
| status | text | No | `'proposed'` |  |  |
| confidence | core.confidence | Yes |  |  |  |
| circle_id | uuid | Yes |  | FK app.circles.id |  |
| required_circle_ids | uuid[] | No | `'{}'::uuid[]` |  | Computed by trigger from the entities and evidence. A reader must belong to all of these circles. Values sent by clients are ignored. |
| confirmed_by | uuid | Yes |  |  |  |
| confirmed_at | timestamp with time zone | Yes |  |  |  |
| run_id | uuid | Yes |  | FK ops.processing_runs.id |  |
| created_at | timestamp with time zone | No | `now()` |  |  |
| updated_at | timestamp with time zone | No | `now()` |  |  |

**Composite foreign keys:** `(tenant_id, circle_id) REFERENCES app.circles(tenant_id, id)`; `(tenant_id, counterparty_entity_id) REFERENCES app.entities(tenant_id, id)`; `(tenant_id, object_entity_id) REFERENCES app.entities(tenant_id, id)`; `(tenant_id, run_id) REFERENCES ops.processing_runs(tenant_id, id)`; `(tenant_id, subject_entity_id) REFERENCES app.entities(tenant_id, id)`

**Constraints:**
- `CHECK (((criticality >= 1) AND (criticality <= 5)))`
- `CHECK (((share_pct >= (0)::numeric) AND (share_pct <= (100)::numeric)))`
- `UNIQUE NULLS NOT DISTINCT (tenant_id, subject_entity_id, relationship_type_code, object_entity_id, counterparty_entity_id, valid_from, circle_id)`
- `CHECK ((status = ANY (ARRAY['proposed', 'confirmed', 'rejected', 'expired'])))`
- `CHECK ((valid_to >= valid_from))`
- `CHECK ((subject_entity_id <> object_entity_id))`
- `CHECK (((status <> 'confirmed') OR ((confirmed_by IS NOT NULL) AND (confirmed_at IS NOT NULL))))`

**Indexes** (besides keys):
- `USING btree (tenant_id, circle_id)`
- `USING btree (tenant_id, counterparty_entity_id)`
- `USING btree (tenant_id, object_entity_id)`
- `USING btree (tenant_id, run_id)`

**Triggers:** audit (`ops.audit_row`), needs_evidence (`core.require_evidence`), prepare (`app.prepare_relationship`), propagate_access (`app.propagate_access`), touch (`core.touch_updated_at`)

**Access:** `saarthi_api` read, insert, update; `saarthi_tenant_worker` read, insert

**Row-level security:** circle_access (restrictive, all), member_reads (restrictive, all), tenant_isolation (permissive, all), viewer_keeps (restrictive, delete), worker_holds_job (restrictive, all), worker_proposes (restrictive, insert)

<a id="apprelationship_evidence"></a>
## app.relationship_evidence

**Why it exists:** Why we believe a relationship: a private passage, a public passage, or a named person's statement. Exactly one per row.

**Used by:** nothing references it

| Column | Type | Nullable | Default | Key | Notes |
|---|---|---|---|---|---|
| tenant_id | uuid | No | `app.current_tenant_id()` | PK; FK app.tenants.id |  |
| id | uuid | No | `core.uuid_v7()` | PK |  |
| relationship_id | uuid | No |  | FK app.entity_relationships.id |  |
| chunk_id | uuid | Yes |  | FK app.document_chunks.id |  |
| global_chunk_id | uuid | Yes |  | FK global.document_chunks.id |  |
| stated_by | uuid | Yes |  |  | The user who vouches for the fact when there is no document. The quote is their statement. |
| quote | text | No |  |  |  |
| run_id | uuid | Yes |  | FK ops.processing_runs.id |  |
| created_at | timestamp with time zone | No | `now()` |  |  |

**Composite foreign keys:** `(tenant_id, run_id) REFERENCES ops.processing_runs(tenant_id, id)`; `(tenant_id, chunk_id) REFERENCES app.document_chunks(tenant_id, id)`; `(tenant_id, relationship_id) REFERENCES app.entity_relationships(tenant_id, id) ON DELETE CASCADE`

**Constraints:**
- `CHECK ((num_nonnulls(chunk_id, global_chunk_id, stated_by) = 1))`
- `CHECK ((length(quote) > 0))`

**Indexes** (besides keys):
- `USING btree (tenant_id, chunk_id)`
- `USING btree (tenant_id, relationship_id)`
- `USING btree (tenant_id, run_id)`

**Triggers:** refresh_access (`app.refresh_parent_access`), verify_private_quote (`core.verify_quote`), verify_public_quote (`core.verify_quote`)

**Access:** `saarthi_api` read, insert; `saarthi_tenant_worker` read, insert

**Row-level security:** follows_parent (restrictive, all), member_reads (restrictive, all), own_statement (restrictive, insert), tenant_isolation (permissive, all), viewer_keeps (restrictive, delete), worker_holds_job (restrictive, all), worker_no_statement (restrictive, insert)

<a id="apptenant_global_matches"></a>
## app.tenant_global_matches

**Why it exists:** A public event touching one thing this tenant cares about. Refers to the event; never copies it.

**Used by:** app.match_path_steps, app.card_evidence

| Column | Type | Nullable | Default | Key | Notes |
|---|---|---|---|---|---|
| tenant_id | uuid | No | `app.current_tenant_id()` | PK; FK app.tenants.id |  |
| id | uuid | No | `core.uuid_v7()` | PK |  |
| event_id | uuid | No |  | FK global.events.id |  |
| entry_relationship_id | uuid | No |  | FK app.entity_relationships.id |  |
| exposed_entity_id | uuid | No |  | FK app.entities.id |  |
| match_basis | text | No |  |  | How the event reached us. supplier_and_product is the strongest; product alone is only a market signal. |
| depth | integer | No |  |  |  |
| score | core.confidence | No |  |  |  |
| status | text | No | `'new'` |  |  |
| required_circle_ids | uuid[] | No | `'{}'::uuid[]` |  |  |
| run_id | uuid | Yes |  | FK ops.processing_runs.id |  |
| created_at | timestamp with time zone | No | `now()` |  |  |
| updated_at | timestamp with time zone | No | `now()` |  |  |

**Composite foreign keys:** `(tenant_id, entry_relationship_id) REFERENCES app.entity_relationships(tenant_id, id)`; `(tenant_id, run_id) REFERENCES ops.processing_runs(tenant_id, id)`; `(tenant_id, exposed_entity_id) REFERENCES app.entities(tenant_id, id)`

**Constraints:**
- `CHECK ((status = ANY (ARRAY['new', 'relevant', 'not_relevant'])))`
- `CHECK ((match_basis = ANY (ARRAY['supplier_and_product', 'supplier', 'product', 'customer', 'direct'])))`
- `CHECK ((depth >= 0))`
- `UNIQUE (tenant_id, event_id, entry_relationship_id, exposed_entity_id)`

**Indexes** (besides keys):
- `USING btree (tenant_id, entry_relationship_id)`
- `USING btree (tenant_id, exposed_entity_id)`
- `USING btree (tenant_id, run_id)`

**Triggers:** prepare (`app.prepare_match`), propagate_access (`app.propagate_access`), touch (`core.touch_updated_at`)

**Access:** `saarthi_api` read, update (some columns); `saarthi_tenant_worker` read, insert

**Row-level security:** circle_access (restrictive, all), member_reads (restrictive, all), tenant_isolation (permissive, all), viewer_keeps (restrictive, delete), worker_holds_job (restrictive, all)

<a id="appmatch_path_steps"></a>
## app.match_path_steps

**Why it exists:** The chain of relationships behind a match, in order. Answers "why am I seeing this?"

**Used by:** nothing references it

| Column | Type | Nullable | Default | Key | Notes |
|---|---|---|---|---|---|
| tenant_id | uuid | No | `app.current_tenant_id()` | PK; FK app.tenants.id |  |
| match_id | uuid | No |  | PK; FK app.tenant_global_matches.id |  |
| step_no | integer | No |  | PK |  |
| relationship_id | uuid | No |  | FK app.entity_relationships.id |  |

**Composite foreign keys:** `(tenant_id, relationship_id) REFERENCES app.entity_relationships(tenant_id, id)`; `(tenant_id, match_id) REFERENCES app.tenant_global_matches(tenant_id, id) ON DELETE CASCADE`

**Constraints:**
- `CHECK ((step_no > 0))`

**Indexes** (besides keys):
- `USING btree (tenant_id, relationship_id)`

**Triggers:** refresh_access (`app.refresh_parent_access`)

**Access:** `saarthi_api` read; `saarthi_tenant_worker` read, insert

**Row-level security:** follows_parent (restrictive, all), member_reads (restrictive, all), tenant_isolation (permissive, all), viewer_keeps (restrictive, delete), worker_holds_job (restrictive, all)

<a id="appcards"></a>
## app.cards

**Why it exists:** What a person reads: an impact brief about a public event, or an insight from internal information.

**Used by:** app.card_entities, app.card_evidence, app.card_reviews

| Column | Type | Nullable | Default | Key | Notes |
|---|---|---|---|---|---|
| tenant_id | uuid | No | `app.current_tenant_id()` | PK; FK app.tenants.id |  |
| id | uuid | No | `core.uuid_v7()` | PK |  |
| kind | text | No |  |  |  |
| event_id | uuid | Yes |  | FK global.events.id |  |
| title | text | No |  |  |  |
| summary | text | No |  |  |  |
| body | text | No |  |  |  |
| severity | integer | No |  |  |  |
| confidence | core.confidence | Yes |  |  |  |
| reliability_grade | text | Yes |  |  |  |
| status | text | No | `'draft'` |  |  |
| supersedes_card_id | uuid | Yes |  | FK app.cards.id | A corrected card is a new row. The text a decision was based on is never rewritten. |
| circle_id | uuid | Yes |  | FK app.circles.id |  |
| required_circle_ids | uuid[] | No | `'{}'::uuid[]` |  |  |
| published_by | uuid | Yes |  |  |  |
| published_at | timestamp with time zone | Yes |  |  |  |
| run_id | uuid | Yes |  | FK ops.processing_runs.id |  |
| created_at | timestamp with time zone | No | `now()` |  |  |
| updated_at | timestamp with time zone | No | `now()` |  |  |

**Composite foreign keys:** `(tenant_id, circle_id) REFERENCES app.circles(tenant_id, id)`; `(tenant_id, run_id) REFERENCES ops.processing_runs(tenant_id, id)`; `(tenant_id, supersedes_card_id) REFERENCES app.cards(tenant_id, id)`

**Constraints:**
- `CHECK ((kind = ANY (ARRAY['impact_brief', 'internal_insight'])))`
- `CHECK (((status <> 'published') OR ((published_by IS NOT NULL) AND (published_at IS NOT NULL))))`
- `CHECK (((kind = 'impact_brief') = (event_id IS NOT NULL)))`
- `CHECK (((severity >= 1) AND (severity <= 5)))`
- `CHECK ((status = ANY (ARRAY['draft', 'published', 'withdrawn', 'archived'])))`
- `CHECK ((reliability_grade = ANY (ARRAY['A', 'B', 'C', 'D'])))`

**Indexes** (besides keys):
- `USING btree (tenant_id, circle_id)`
- `USING btree (tenant_id, event_id)`
- `USING btree (tenant_id, run_id)`
- `USING btree (tenant_id, status, created_at DESC)`
- `USING btree (tenant_id, supersedes_card_id)`

**Triggers:** audit (`ops.audit_row`), needs_evidence (`core.require_evidence`), prepare (`app.prepare_card`), touch (`core.touch_updated_at`)

**Access:** `saarthi_api` read, update (some columns); `saarthi_tenant_worker` read, insert, update (some columns)

**Row-level security:** circle_access (restrictive, all), member_reads (restrictive, all), tenant_isolation (permissive, all), viewer_keeps (restrictive, delete), viewer_sees_published (restrictive, read), worker_drafts (restrictive, insert), worker_holds_job (restrictive, all), worker_withdraws (restrictive, update)

<a id="appcard_entities"></a>
## app.card_entities

**Why it exists:** Which of the tenant's entities a card is about.

**Used by:** nothing references it

| Column | Type | Nullable | Default | Key | Notes |
|---|---|---|---|---|---|
| tenant_id | uuid | No | `app.current_tenant_id()` | PK; FK app.tenants.id |  |
| card_id | uuid | No |  | PK; FK app.cards.id |  |
| entity_id | uuid | No |  | PK; FK app.entities.id |  |
| role | text | No |  |  |  |

**Composite foreign keys:** `(tenant_id, entity_id) REFERENCES app.entities(tenant_id, id)`; `(tenant_id, card_id) REFERENCES app.cards(tenant_id, id) ON DELETE CASCADE`

**Constraints:**
- `CHECK ((role = ANY (ARRAY['subject', 'exposed', 'mentioned'])))`

**Indexes** (besides keys):
- `USING btree (tenant_id, entity_id)`

**Triggers:** refresh_access (`app.refresh_parent_access`)

**Access:** `saarthi_api` read; `saarthi_tenant_worker` read, insert

**Row-level security:** follows_parent (restrictive, all), member_reads (restrictive, all), tenant_isolation (permissive, all), viewer_keeps (restrictive, delete), worker_holds_job (restrictive, all)

<a id="appcard_evidence"></a>
## app.card_evidence

**Why it exists:** Everything a card rests on: public evidence, private passages, relationships and matches. Exactly one per row.

**Used by:** nothing references it

| Column | Type | Nullable | Default | Key | Notes |
|---|---|---|---|---|---|
| tenant_id | uuid | No | `app.current_tenant_id()` | PK; FK app.tenants.id |  |
| id | uuid | No | `core.uuid_v7()` | PK |  |
| card_id | uuid | No |  | FK app.cards.id |  |
| usage | text | No | `'cited'` |  | cited appears in the card. context was given to the model but not cited; it must still be recorded, because it can still influence the text and so must restrict who reads it. |
| event_evidence_id | uuid | Yes |  | FK global.event_evidence.id |  |
| chunk_id | uuid | Yes |  | FK app.document_chunks.id |  |
| relationship_id | uuid | Yes |  | FK app.entity_relationships.id |  |
| match_id | uuid | Yes |  | FK app.tenant_global_matches.id |  |
| quote | text | Yes |  |  |  |
| created_at | timestamp with time zone | No | `now()` |  |  |

**Composite foreign keys:** `(tenant_id, match_id) REFERENCES app.tenant_global_matches(tenant_id, id)`; `(tenant_id, relationship_id) REFERENCES app.entity_relationships(tenant_id, id)`; `(tenant_id, card_id) REFERENCES app.cards(tenant_id, id) ON DELETE CASCADE`; `(tenant_id, chunk_id) REFERENCES app.document_chunks(tenant_id, id)`

**Constraints:**
- `CHECK ((usage = ANY (ARRAY['cited', 'context'])))`
- `CHECK (((usage <> 'cited') OR (chunk_id IS NULL) OR (quote IS NOT NULL)))`
- `CHECK ((num_nonnulls(event_evidence_id, chunk_id, relationship_id, match_id) = 1))`

**Indexes** (besides keys):
- `USING btree (tenant_id, card_id)`
- `USING btree (tenant_id, chunk_id)`
- `USING btree (tenant_id, match_id)`
- `USING btree (tenant_id, relationship_id)`

**Triggers:** refresh_access (`app.refresh_parent_access`), verify_quote (`core.verify_quote`)

**Access:** `saarthi_api` read; `saarthi_tenant_worker` read, insert

**Row-level security:** follows_parent (restrictive, all), member_reads (restrictive, all), tenant_isolation (permissive, all), viewer_keeps (restrictive, delete), worker_holds_job (restrictive, all)

<a id="appcard_reviews"></a>
## app.card_reviews

**Why it exists:** What people thought of a card, what they decided, and how it turned out. The raw material for tuning scores.

**Used by:** nothing references it

| Column | Type | Nullable | Default | Key | Notes |
|---|---|---|---|---|---|
| tenant_id | uuid | No | `app.current_tenant_id()` | PK; FK app.tenants.id |  |
| id | uuid | No | `core.uuid_v7()` | PK |  |
| card_id | uuid | No |  | FK app.cards.id |  |
| user_id | uuid | No | `app.current_user_id()` |  |  |
| verdict | text | No |  |  |  |
| decision | text | Yes |  |  |  |
| outcome | text | Yes |  |  |  |
| outcome_recorded_at | timestamp with time zone | Yes |  |  |  |
| created_at | timestamp with time zone | No | `now()` |  |  |
| updated_at | timestamp with time zone | No | `now()` |  |  |

**Composite foreign keys:** `(tenant_id, card_id) REFERENCES app.cards(tenant_id, id) ON DELETE CASCADE`

**Constraints:**
- `UNIQUE (tenant_id, card_id, user_id)`
- `CHECK ((verdict = ANY (ARRAY['useful', 'not_relevant', 'incorrect'])))`
- `CHECK (((outcome IS NULL) = (outcome_recorded_at IS NULL)))`

**Triggers:** touch (`core.touch_updated_at`)

**Access:** `saarthi_api` read, insert, update

**Row-level security:** follows_parent (restrictive, all), member_reads (restrictive, all), own_review_insert (restrictive, insert), own_review_update (restrictive, update), tenant_isolation (permissive, all), viewer_keeps (restrictive, delete), worker_holds_job (restrictive, all)

# Schema `ops`

<a id="opsprocessing_stages"></a>
## ops.processing_stages

**Why it exists:** The fixed steps of the pipeline, in order.

**Used by:** ops.processing_versions

| Column | Type | Nullable | Default | Key | Notes |
|---|---|---|---|---|---|
| code | text | No |  | PK |  |
| sort_order | integer | No |  |  |  |
| description | text | No |  |  |  |

**Constraints:**
- `UNIQUE (sort_order)`
- `CHECK ((code ~ '^[a-z_]+$'))`

**Access:** `saarthi_api` read; `saarthi_curator` read; `saarthi_ingest` read; `saarthi_tenant_worker` read

**Row-level security:** readable (permissive, read)

<a id="opsprocessing_versions"></a>
## ops.processing_versions

**Why it exists:** An exact recipe: code, model, prompt, settings and ontology. Answers "what produced this?" and makes reprocessing selective.

**Used by:** ops.processing_runs

| Column | Type | Nullable | Default | Key | Notes |
|---|---|---|---|---|---|
| id | uuid | No | `core.uuid_v7()` | PK |  |
| stage_code | text | No |  | FK ops.processing_stages.code |  |
| code_version | text | No |  |  |  |
| provider | text | Yes |  |  |  |
| model_name | text | Yes |  |  |  |
| prompt_version | text | Yes |  |  |  |
| prompt_sha256 | core.sha256 | Yes |  |  |  |
| config | jsonb | No | `'{}'::jsonb` |  |  |
| ontology_version | integer | Yes |  | FK core.ontology_versions.version |  |
| created_at | timestamp with time zone | No | `now()` |  |  |

**Constraints:**
- `CHECK ((jsonb_typeof(config) = 'object'))`
- `UNIQUE NULLS NOT DISTINCT (stage_code, code_version, provider, model_name, prompt_version, prompt_sha256, config, ontology_version)`

**Access:** `saarthi_api` read; `saarthi_curator` read; `saarthi_ingest` read, insert; `saarthi_tenant_worker` read, insert

**Row-level security:** readable (permissive, read), register (permissive, insert)

<a id="opsjobs"></a>
## ops.jobs

**Why it exists:** The work queue. A null tenant_id means public pipeline work.

**Used by:** ops.processing_runs

| Column | Type | Nullable | Default | Key | Notes |
|---|---|---|---|---|---|
| id | bigint | No | identity | PK |  |
| tenant_id | uuid | Yes |  | FK app.tenants.id |  |
| parent_job_id | bigint | Yes |  | FK ops.jobs.id |  |
| kind | text | No |  |  |  |
| payload | jsonb | No | `'{}'::jsonb` |  | Ids and options only. A worker reads this before it takes on a tenant, so it must never hold private text. |
| idempotency_key | text | No |  |  |  |
| status | text | No | `'queued'` |  |  |
| priority | integer | No | `100` |  |  |
| attempts | integer | No | `0` |  |  |
| max_attempts | integer | No | `5` |  |  |
| run_after | timestamp with time zone | No | `now()` |  |  |
| lease_token | text | Yes |  |  | Random per claim. Proves the holder still owns the job and unlocks that tenant's rows for the worker. |
| leased_until | timestamp with time zone | Yes |  |  |  |
| last_error_code | text | Yes |  |  |  |
| created_at | timestamp with time zone | No | `now()` |  |  |
| finished_at | timestamp with time zone | Yes |  |  |  |

**Constraints:**
- `UNIQUE NULLS NOT DISTINCT (tenant_id, kind, idempotency_key)`
- `CHECK ((status = ANY (ARRAY['queued', 'running', 'succeeded', 'dead'])))`
- `CHECK ((jsonb_typeof(payload) = 'object'))`
- `CHECK ((max_attempts > 0))`
- `CHECK ((length(last_error_code) <= 100))`
- `CHECK (((status = 'running') = ((lease_token IS NOT NULL) AND (leased_until IS NOT NULL))))`

**Indexes** (besides keys):
- `USING btree (parent_job_id)`
- `USING btree (priority, run_after, id) WHERE (status = ANY (ARRAY['queued', 'running']))`

**Access:** `saarthi_api` read, insert; `saarthi_dispatcher` insert; `saarthi_ingest` read, insert, update (some columns); `saarthi_tenant_worker` read, insert, update (some columns)

**Row-level security:** dispatch (permissive, insert), own_jobs (permissive, all), public_jobs (permissive, all), tenant_jobs (permissive, all), worker_enqueues (restrictive, insert)

<a id="opsprocessing_runs"></a>
## ops.processing_runs

**Why it exists:** One row per attempt at one step on one input, for every stage. Carries outcome, error code, tokens and cost.

**Used by:** ops.review_items, global.document_versions, global.document_chunks, global.chunk_embeddings, global.extraction_outputs, global.entity_mentions, global.events, global.event_evidence, app.document_versions, app.document_chunks, app.chunk_embeddings, app.extraction_outputs, app.entities, app.entity_global_mappings, app.entity_mentions, app.entity_relationships, app.relationship_evidence, app.tenant_global_matches, app.cards

| Column | Type | Nullable | Default | Key | Notes |
|---|---|---|---|---|---|
| id | uuid | No | `core.uuid_v7()` | PK |  |
| tenant_id | uuid | Yes |  | FK app.tenants.id |  |
| job_id | bigint | Yes |  | FK ops.jobs.id |  |
| parent_run_id | uuid | Yes |  | FK ops.processing_runs.id |  |
| processing_version_id | uuid | No |  | FK ops.processing_versions.id |  |
| input_kind | text | No |  |  |  |
| input_id | uuid | No |  |  |  |
| input_sha256 | core.sha256 | No |  |  | Fingerprint of everything the step read. The same recipe on the same input can succeed only once. |
| status | text | No | `'running'` |  |  |
| error_code | text | Yes |  |  |  |
| input_tokens | integer | Yes |  |  |  |
| output_tokens | integer | Yes |  |  |  |
| cost_usd | numeric(12,6) | Yes |  |  |  |
| started_at | timestamp with time zone | No | `now()` |  |  |
| finished_at | timestamp with time zone | Yes |  |  |  |

**Constraints:**
- `CHECK ((status = ANY (ARRAY['running', 'succeeded', 'failed'])))`
- `CHECK ((input_kind = ANY (ARRAY['source', 'document', 'document_version', 'chunk', 'entity_mention', 'event', 'relationship', 'card'])))`
- `CHECK ((length(error_code) <= 100))`
- `UNIQUE (tenant_id, id)`

**Indexes** (besides keys):
- `USING btree (input_id)`
- `USING btree (job_id)`
- `UNIQUE USING btree (tenant_id, processing_version_id, input_id, input_sha256) NULLS NOT DISTINCT WHERE (status = 'succeeded')`
- `USING btree (parent_run_id)`
- `USING btree (processing_version_id)`

**Access:** `saarthi_curator` read; `saarthi_ingest` read, insert, update (some columns); `saarthi_tenant_worker` read, insert, update (some columns)

**Row-level security:** curator_reads (permissive, read), public_runs (permissive, all), tenant_runs (permissive, all)

<a id="opsreview_items"></a>
## ops.review_items

**Why it exists:** Queue of AI proposals waiting for a person. Points at the record; the record holds the content and its access rules.

**Used by:** nothing references it

| Column | Type | Nullable | Default | Key | Notes |
|---|---|---|---|---|---|
| id | uuid | No | `core.uuid_v7()` | PK |  |
| tenant_id | uuid | Yes |  | FK app.tenants.id |  |
| subject_table | text | No |  |  |  |
| subject_id | uuid | No |  |  |  |
| reason_code | text | No |  |  |  |
| priority | integer | No | `100` |  |  |
| status | text | No | `'open'` |  |  |
| assigned_to | uuid | Yes |  |  |  |
| resolution | text | Yes |  |  |  |
| resolved_by | uuid | Yes |  |  |  |
| resolved_at | timestamp with time zone | Yes |  |  |  |
| run_id | uuid | Yes |  | FK ops.processing_runs.id |  |
| created_at | timestamp with time zone | No | `now()` |  |  |

**Constraints:**
- `CHECK ((subject_table = ANY (ARRAY['global.entities', 'global.events', 'global.entity_mentions', 'app.entities', 'app.entity_global_mappings', 'app.entity_relationships', 'app.cards'])))`
- `CHECK ((status = ANY (ARRAY['open', 'claimed', 'resolved'])))`
- `CHECK (((status = 'resolved') = (resolution IS NOT NULL)))`
- `CHECK ((length(reason_code) <= 100))`
- `CHECK ((resolution = ANY (ARRAY['approved', 'rejected', 'edited'])))`

**Indexes** (besides keys):
- `UNIQUE USING btree (tenant_id, subject_table, subject_id) NULLS NOT DISTINCT WHERE (status <> 'resolved')`
- `USING btree (run_id)`
- `USING btree (tenant_id, status, priority, created_at)`

**Access:** `saarthi_api` read, update (some columns); `saarthi_curator` read, insert, update; `saarthi_ingest` insert; `saarthi_tenant_worker` insert

**Row-level security:** analyst_queue (permissive, all), curator_queue (permissive, all), public_queue (permissive, insert), tenant_queue (permissive, insert)

<a id="opsaudit_log"></a>
## ops.audit_log

**Why it exists:** Append-only record of who changed what. Column names and status only, so it can outlive an offboarded tenant.

**Used by:** nothing references it

| Column | Type | Nullable | Default | Key | Notes |
|---|---|---|---|---|---|
| id | bigint | No | identity | PK |  |
| occurred_at | timestamp with time zone | No | `now()` |  |  |
| tenant_id | uuid | Yes |  |  |  |
| actor_role | text | No |  |  |  |
| actor_user_id | uuid | Yes |  |  |  |
| table_name | text | No |  |  |  |
| row_id | text | Yes |  |  |  |
| action | text | No |  |  |  |
| changed_columns | text[] | Yes |  |  |  |
| old_status | text | Yes |  |  |  |
| new_status | text | Yes |  |  |  |

**Constraints:**
- `CHECK ((action = ANY (ARRAY['insert', 'update', 'delete'])))`

**Indexes** (besides keys):
- `USING btree (row_id)`
- `USING btree (tenant_id, occurred_at DESC)`

**Access:** `saarthi_api` read; `saarthi_curator` read

**Row-level security:** admin_reads (permissive, read), curator_reads (permissive, read)
