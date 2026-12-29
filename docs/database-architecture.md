# SAARTHI database architecture (V1)

Status: for review, 30 December 2026. No application feature should be built on this until it is approved.

| Deliverable | Where |
|---|---|
| A. Architecture overview | Section 2 |
| B. Entity-relationship diagrams | [erd.md](erd.md), generated from the database |
| C. Specification of every table and column | [table-dictionary.md](table-dictionary.md), generated from the database |
| D. SQL migrations | [db/migrations](../db/migrations), explained in section 5 |
| E. Security architecture | Section 8 |
| F. End-to-end data processing example | Section 9, runnable as [supplier_z_walkthrough.sql](../db/examples/supplier_z_walkthrough.sql) |
| G. Roadmap | Section 12 |

## 1. Summary

SAARTHI turns one public event into a different answer for each customer, using that customer's private business relationships. The database must make that easy to compute, and make leaking one customer's data to another very hard.

The design is one PostgreSQL database with pgvector, four schemas and 52 tables. Five rules carry most of the weight:

1. **References go one way.** `app` may point to `global`. `global` never points to `app`, so public data cannot reveal who is watching what.
2. **AI proposes, people confirm.** Private relationships affect results only after a person confirms them.
3. **Every AI-made fact has evidence.** An event, relationship or card without evidence cannot be committed, and a quote must really occur in the passage it cites.
4. **SQL finds the exposure and the language model explains it.** Matching follows confirmed relationships. Vector similarity is never treated as proof of a relationship.
5. **Restrictions follow the evidence.** Anything built from a restricted document is restricted in the same way.

## 2. Architecture overview (Deliverable A)

### 2.1 High-level diagram

```mermaid
flowchart TB
  subgraph EXT["Outside"]
    PUB["Public sources"]
    USER["Tenant users"]
  end
  subgraph SVC["Services (Python, FastAPI)"]
    ING["Public pipeline<br/>role: saarthi_ingest"]
    API["API<br/>role: saarthi_api"]
    WRK["Tenant worker<br/>role: saarthi_tenant_worker"]
    DSP["Dispatcher<br/>role: saarthi_dispatcher"]
    CUR["Curator tool<br/>role: saarthi_curator"]
  end
  subgraph DB["One PostgreSQL database"]
    CORE["core<br/>definitions"]
    GLOBAL["global<br/>public knowledge"]
    APP["app<br/>tenant knowledge"]
    OPS["ops<br/>jobs, runs, review, audit"]
  end
  OBJ["Object storage<br/>original files"]
  AI["LLM and embedding providers<br/>replaceable"]
  PUB --> ING
  USER --> API
  ING --> GLOBAL
  CUR --> GLOBAL
  API --> APP
  WRK --> APP
  APP -->|"refers to"| GLOBAL
  GLOBAL --> CORE
  APP --> CORE
  DSP -->|"one job per tenant"| OPS
  WRK --> OPS
  ING --> OBJ
  API --> OBJ
  ING --> AI
  WRK --> AI
```

### 2.2 The four schemas

| Schema | Responsibility | Owner of the data | Written by | Must never contain |
|---|---|---|---|---|
| `core` (9 tables) | Ontology, licence rules, embedding model registry | Platform | Migrations only | Customer-specific types |
| `global` (13) | Approved public documents, entities, events, evidence | Platform | Public pipeline and curators | Tenant ids, private aliases, or any hint of who uses what |
| `app` (24) | Each tenant's documents, business graph, matches, cards | The tenant | API and tenant worker | Copies of public articles or events |
| `ops` (6) | Queue, processing runs, review queue, audit | Platform | All services, narrowly | Business text. It holds ids, codes and counts only |

### 2.3 Lifecycle of external information

1. A curator approves a source, its licence and its trust level.
2. The pipeline fetches a page, stores the untouched original in object storage, and records its hash.
3. Cleaned text becomes a **version**. An edited article adds a new version and the old one stays, so evidence always points at the text that was actually read.
4. The version is split into chunks, embedded, and searched for entities and events.
5. An event starts as `proposed`. It becomes `confirmed` by a fixed rule (section 13) or by a curator, and may later be `retracted`.

**External does not mean Global.** The licence decides. `global.documents` refers to `core.license_policies` through a composite key that includes `allows_global`, so the database rejects a document under a restricted or unknown licence. Paid reports a customer uploads go to `app.documents`.

### 2.4 Lifecycle of internal information

1. A user uploads a file or types a statement, and may restrict it to an **information circle** such as Procurement.
2. The tenant worker extracts text, chunks, embeddings and mentions inside that tenant only.
3. Relationships are proposed with a quote. A person confirms or rejects them.
4. Confirmed, currently valid relationships form the tenant's business graph.
5. Matches and cards built on them inherit every restriction.

Internal information never moves to Global. No service role can read `app` and write `global`.

### 2.5 AI processing

Each step has one job and one kind of tool. Deterministic code is used wherever it is enough.

| Step | Done by | Not done by |
|---|---|---|
| Clean, version, chunk, deduplicate | Code | LLM |
| Find names, events and relationships in text | LLM with a fixed output schema | |
| Validate types, quotes and licences | Database constraints and triggers | LLM |
| Decide which known entity a name means | Identifiers and verified aliases first; fuzzy match or LLM only suggests | Embeddings alone |
| Decide which tenants are affected | SQL over confirmed relationships | LLM or vectors |
| Write the brief | LLM, using only evidence that code selected | |

Every AI step records a **processing version** (code, model, prompt, settings, ontology version) and a **processing run** (input, outcome, tokens, cost).

## 3. What changed, and what I challenged

### 3.1 Conflicts with earlier documents

Two older documents were inspected: `data-architecture.html` and `schema-design.html` in `Documents\Market-Intel`. The latest decisions win in every conflict.

| Earlier design | Decision here | Reason |
|---|---|---|
| Snowflake and SAP sync, `internal_metrics` | Removed | Excluded from V1 |
| WhatsApp and email intake | Removed | V1 is native upload only |
| Redis with Celery or ARQ | `ops.jobs` table | No measured need for another system |
| TimescaleDB and `global_metrics` | Removed | No V1 requirement for time series |
| `halfvec(1536)` written into tables | Model registry with any dimension | The model must stay replaceable |
| Specific cloud hosting | Hosting-neutral PostgreSQL 15+ | You are deciding hosting separately |
| Roles leadership, curator, viewer | admin, analyst, viewer; curators are platform staff | Curators work on public data, not tenant data |
| Client, supplier and competitor as entity types | One `company` type; the role comes from relationships | One company can be both supplier and competitor |
| Two-party links such as `buys_product` | Three-party `supplies` | See 3.2 |
| One source per card | Many evidence rows per card | Cards combine sources |
| `global_entity_id` column on private entities | `app.entity_global_mappings` table | A mapping has its own status, method and confirmer |
| Circle copied down from one parent | Computed from all evidence | A card may rest on several restricted sources |
| Unique file hash per tenant | No such constraint | The error would reveal that a hidden document exists |
| Events as JSON on a document | `global.events` with evidence | One event has many articles |
| No licence model, no document versions | Both added | Needed for provenance and reuse rights |
| Old and new values in the audit log | Column names and status only | The log should not become a second copy of private data |

Kept from the earlier work: the A–D reliability grade, corroboration by several sources, sensitive circles, the value-chain graph, and tracking of decisions and outcomes.

Not reviewed: any Google Drive material, because no Drive connection was available, and one blueprint PDF in `Downloads` that appeared to belong to a named company. It was left unopened to keep this product separate from other organisations' information.

### 3.2 Decisions that differ from the obvious choice

| Choice | Why |
|---|---|
| **"A buys P from Z" is stored as "Z supplies P to A"** | Two ways to store one fact would double every query and allow contradictions. `buys` exists in the ontology only so that wording can be normalised |
| **`supplies` has three parties in one row** | Two-party links ("Z supplies A", "A uses chlorine") lose which supplier provides which product |
| **No search indexes on private chunks** | We checked the query plan: under row-level security PostgreSQL does not use the text-search index, and a shared vector index would rank all tenants' chunks together. Exact search inside one tenant is simpler and misses nothing |
| **Row-level security is enabled but not forced** | Forcing it would hide rows from the owner's own access triggers. Those would then compute "no restriction", which fails open. The replacement rule is that services never connect as the owner |
| **One matching job per tenant** | A single query for "all affected tenants" would need a process that can read every tenant's relationships |
| **One `processing_runs` table for all stages** | Extraction, embedding and resolution runs share the same columns, so errors, cost and retries are reported in one place |
| **Raw AI output is in `global` and `app`, not `ops`** | It contains business text, so it needs the same protection as its source |
| **Feedback, decision and outcome share `app.card_reviews`** | One person's response to one card is one record. Split it when decisions need a workflow of their own |

## 4. Diagrams and table reference (Deliverables B and C)

[erd.md](erd.md) has eight diagrams covering core, global, private, ops and cross-schema links. [table-dictionary.md](table-dictionary.md) lists, for each of the 52 tables, its purpose, columns, types, defaults, keys, indexes, constraints, row-level security and dependents.

Both files are generated from the migrated database by `npm run docs`, so they cannot drift from the SQL. Do not edit them by hand.

| Area | Tables |
|---|---|
| Ontology (`core`) | `ontology_versions`, `entity_types`, `identifier_schemes`, `relationship_types`, `relationship_type_rules`, `event_categories`, `event_types` |
| Platform rules (`core`) | `license_policies`, `embedding_models` |
| Public content (`global`) | `sources`, `documents`, `document_versions`, `document_chunks`, `chunk_embeddings`, `extraction_outputs` |
| Public knowledge (`global`) | `entities`, `entity_aliases`, `entity_identifiers`, `entity_mentions`, `events`, `event_entities`, `event_evidence` |
| Tenancy (`app`) | `tenants`, `tenant_members`, `circles`, `circle_members` |
| Private content (`app`) | `tenant_sources`, `documents`, `document_versions`, `document_chunks`, `chunk_embeddings`, `extraction_outputs` |
| Private knowledge (`app`) | `entities`, `entity_aliases`, `entity_global_mappings`, `entity_mentions`, `taxonomy_terms`, `entity_classifications`, `entity_relationships`, `relationship_evidence` |
| Intelligence (`app`) | `tenant_global_matches`, `match_path_steps`, `cards`, `card_entities`, `card_evidence`, `card_reviews` |
| Operations (`ops`) | `processing_stages`, `processing_versions`, `jobs`, `processing_runs`, `review_items`, `audit_log` |

## 5. Migrations (Deliverable D)

Run in order as the migration owner. Each file depends on the ones before it.

| File | Creates | Why here |
|---|---|---|
| [0001_platform](../db/migrations/0001_platform.sql) | Extensions, schemas, service roles, shared checks | Everything uses these |
| [0002_core](../db/migrations/0002_core.sql) | Ontology, licences, model registry, seed rows | Other schemas refer to these types |
| [0003_tenancy](../db/migrations/0003_tenancy.sql) | Tenants, members, circles, session context | `ops` needs tenants |
| [0004_ops](../db/migrations/0004_ops.sql) | Queue, runs, review queue, audit | Content tables record the run that made them |
| [0005_global](../db/migrations/0005_global.sql) | Public documents, entities, events | `app` refers to them |
| [0006_app_knowledge](../db/migrations/0006_app_knowledge.sql) | Private documents, entities, relationships | Matching needs them |
| [0007_app_intelligence](../db/migrations/0007_app_intelligence.sql) | Matches, cards, inherited access, matching, search | Uses everything above |
| [0008_security](../db/migrations/0008_security.sql) | All policies and grants | Last, so nothing is reachable until it runs |

Requirements: PostgreSQL 15 or later, with the `vector` and `pg_trgm` extensions. The owner needs permission to create roles, or the five roles must already exist.

The migrations have been run only on empty test databases. For later changes on live tables: build indexes with `CONCURRENTLY`, add constraints as `NOT VALID` and validate them afterwards, and set a `lock_timeout`.

### Reference tables, ENUM or CHECK

| Kind of list | Used for | Reason |
|---|---|---|
| **Reference table** | Entity, relationship and event types, licences, stages | A type has behaviour and history: allowed subjects, how impact spreads, example wording, the version that introduced or deprecated it. Adding one is an `INSERT`, and foreign keys protect it |
| **CHECK constraint** | Short closed lists such as `status` | The code must change with the list anyway, and a check is easy to alter |
| **ENUM** | Nothing | Values cannot be removed or carry attributes, and changing one means changing a type used by several tables |

## 6. How the AI and search parts work together

| Part | Role in SAARTHI | What it must not do |
|---|---|---|
| **LLM** | Reads text into structured proposals; writes briefs | Decide who is affected, or confirm facts |
| **Embedding model** | Turns a chunk into numbers so that similar meaning is close together | Prove that two things are related |
| **pgvector** | Stores and compares those numbers inside PostgreSQL | Replace permissions |
| **Keyword search** | Finds exact terms: CAS numbers, product codes, names | Understand paraphrase |
| **Semantic search** | Finds the same meaning in other words | Be trusted for exact codes |
| **Hybrid search** | Merges both ranked lists | |
| **RAG** | Gives the LLM selected passages to answer from, with citations | Pass passages the reader may not see |
| **Ontology** | Fixed vocabulary, so "halted output" and "stopped production" are one event type | Grow a new type for each new wording |
| **Entity resolution** | Decides that "Cl2" and "Chlorine" are the same thing | Merge on a similar name alone |
| **Event extraction** | Turns many articles into one event with evidence | Count copies of one article as separate sources |
| **Relationship traversal** | Follows confirmed links: chlorine → bromine → Customer X | Follow proposed or expired links |

### 6.1 Order in the pipeline

```mermaid
flowchart LR
  T["Text"] --> C["Chunks"]
  C --> E["Embeddings"]
  C --> X["LLM extraction<br/>using the ontology"]
  X --> R["Entity resolution"]
  R --> V["Event with evidence"]
  V --> M["SQL matching<br/>per tenant"]
  M --> H["Evidence retrieval<br/>hybrid search"]
  E --> H
  H --> B["LLM writes brief"]
  B --> P["Person publishes"]
```

Search helps people explore, helps find candidate duplicates, and finds supporting passages for a brief. It does **not** decide which tenants are affected.

### 6.2 Entity resolution order

1. Official identifier (CAS, CIN, LEI): link automatically.
2. Exact match on a **verified** alias of the same type: link automatically.
3. Fuzzy name match or LLM suggestion: create a review item.
4. Nothing found: propose a new entity, or leave the mention unresolved.

The order is a rule for the pipeline code. The database supports it with unique identifiers, the `is_verified` flag, and a recorded `resolution_method`.

### 6.3 Hybrid search

`global.search_chunks` and `app.search_chunks` take the 50 best keyword results and the 50 best vector results and merge them by rank (reciprocal rank fusion). Rank is used because keyword and vector scores are not on the same scale. Both functions run with the caller's permissions, so a user cannot find passages they may not read.

Two behaviours to plan for in the application:

- Vector search always returns something, even when nothing is relevant. In our test the third result for a chlorine question was about cricket. Add a relevance cut-off or a reranker.
- Keyword search requires all the words to be present. Semantic search covers paraphrase.

### 6.4 Embedding model

For development: **Qwen3-Embedding-0.6B in local Ollama**, registered by [register_dev_embedding_model.sql](../db/dev/register_dev_embedding_model.sql). We measured 1024 dimensions. In a small test, "factory output halted by government checks" found the two correct chlorine passages, which share no search words with it, where keyword search returned nothing. This shows the plumbing works; it is not a quality evaluation.

No dimension is fixed in any table. Changing model takes five steps:

1. Register the new model in `core.embedding_models`.
2. Embed existing chunks with it. Both sets of vectors can coexist.
3. Run `global.create_embedding_index(model_id)`.
4. Compare the two on real questions.
5. Switch the model id the application passes, then retire the old one.

Never compare vectors from two different models.

### 6.5 Is recursive SQL enough, or do we need Neo4j?

Recursive SQL is enough for V1. A tenant's graph is expected to have hundreds to a few thousand relationships, the question is fixed ("what is downstream of this?"), and the search is limited to five steps. Keeping the graph in PostgreSQL also keeps it behind the same security and in the same transaction. A second database would need its own tenant isolation and constant synchronisation.

Reconsider when users need open-ended exploration across many steps, or when a measured query on a real tenant is too slow after indexing. Cytoscape.js only draws the graph and works with SQL results.

## 7. Global to private flow: Supplier Z and chlorine

One public event: Supplier Z suspends chlorine production for 30 days.

| Tenant | Private facts | Result |
|---|---|---|
| A | Buys 80% of its chlorine from Supplier Z, uses it to make bromine, sells bromine to Customer X | Chlorine 1.0, bromine 0.8, Customer X 0.64 |
| B | Buys urea from Supplier Q | Nothing |
| C | Buys chlorine from Supplier W | Chlorine 0.3: a market signal, not a stoppage |

### 7.1 Tables involved

```mermaid
flowchart LR
  EV["global.events"] --> EE["global.event_entities"]
  EE --> GE["global.entities"]
  MAP["app.entity_global_mappings"] --> GE
  MAP --> AE["app.entities"]
  REL["app.entity_relationships"] --> AE
  M["app.tenant_global_matches"] --> EV
  M --> REL
  ST["app.match_path_steps"] --> M
  CE["app.card_evidence"] --> M
  CE --> CARD["app.cards"]
```

Arrows show which table holds the reference. The public tables have no arrow into `app`.

### 7.2 Queries

These run as the API role for one signed-in user. Every transaction starts by setting who is asking:

```sql
-- context
select set_config('app.tenant_id', 'a0000000-0000-7000-8000-000000000001', true),
       set_config('app.user_id',   'a0000000-0000-7000-8000-0000000000a1', true);
```

**Step 1. Which of our own things is this event about?**

```sql
-- expect A=2 B=0 C=1
select e.name as our_entity, ge.canonical_name as public_entity, ee.role
from global.event_entities ee
join global.entities ge            on ge.id = ee.entity_id
join app.entity_global_mappings m  on m.global_entity_id = ge.id and m.status = 'confirmed'
join app.entities e                on e.tenant_id = m.tenant_id and e.id = m.entity_id
where ee.event_id = '90000000-0000-7000-8000-000000000061'
order by e.name;
```

For Company A this returns Chlorine and Supplier Z. There is no tenant filter in the query because row-level security adds it. Application queries should still include one, for clarity and speed.

**Step 2. What does it reach through our relationships?**

```sql
-- expect A=3 B=0 C=1
select e.name as exposed, x.match_basis, x.depth, x.score
from app.match_event('90000000-0000-7000-8000-000000000061') x
join app.entities e on e.id = x.exposed_entity_id
order by x.score desc;
```

| exposed | match_basis | depth | score |
|---|---|---|---|
| Chlorine | supplier_and_product | 0 | 1.000 |
| Bromine | supplier_and_product | 1 | 0.800 |
| Customer X | supplier_and_product | 2 | 0.640 |

The core of `app.match_event`, simplified. The full version is in [0007_app_intelligence.sql](../db/migrations/0007_app_intelligence.sql):

```sql
-- illustration
with recursive walk as (
  -- start: supply relationships where we are the buyer and the event names the supplier or the product
  select r.id as entry_id, r.object_entity_id as entity_id, 0 as depth, array[r.id] as path
  from purchases_hit_by_event r
  union all
  -- step: what the product is turned into, then who we sell that to
  select w.entry_id, e.to_id, w.depth + 1, w.path || e.relationship_id
  from walk w join value_chain e on e.from_id = w.entity_id
  where w.depth < 5
)
select * from walk;
```

**Step 3. Why am I seeing this?** The path is stored with each match:

```sql
-- expect A=6 B=0 C=1
select x.name as exposed, s.step_no, sub.name as subject, r.relationship_type_code, obj.name as object, cp.name as counterparty
from app.tenant_global_matches m
join app.entities x             on x.tenant_id = m.tenant_id and x.id = m.exposed_entity_id
join app.match_path_steps s     on s.tenant_id = m.tenant_id and s.match_id = m.id
join app.entity_relationships r on r.tenant_id = s.tenant_id and r.id = s.relationship_id
join app.entities sub           on sub.tenant_id = r.tenant_id and sub.id = r.subject_entity_id
join app.entities obj           on obj.tenant_id = r.tenant_id and obj.id = r.object_entity_id
left join app.entities cp       on cp.tenant_id = r.tenant_id and cp.id = r.counterparty_entity_id
order by m.depth, s.step_no;
```

For Customer X the steps are: Supplier Z supplies chlorine to Company A; chlorine is an input to bromine; Company A supplies bromine to Customer X.

**Step 4. Where did the card's claims come from?**

```sql
-- expect A=2 B=0 C=0
select k.title, 'private' as origin, d.title as document, ev.quote, v.raw_object_key as original_file
from app.cards k
join app.card_evidence ev    on ev.tenant_id = k.tenant_id and ev.card_id = k.id
join app.document_chunks c   on c.tenant_id = ev.tenant_id and c.id = ev.chunk_id
join app.document_versions v on v.tenant_id = c.tenant_id and v.id = c.document_version_id
join app.documents d         on d.tenant_id = v.tenant_id and d.id = v.document_id
union all
select k.title, 'public', v.title, ge.quote, v.raw_object_key
from app.cards k
join app.card_evidence ev       on ev.tenant_id = k.tenant_id and ev.card_id = k.id
join global.event_evidence ge   on ge.id = ev.event_evidence_id
join global.document_chunks c   on c.id = ge.chunk_id
join global.document_versions v on v.id = c.document_version_id;
```

**Search inside our own documents** (keyword only here; pass a vector and model id for hybrid):

```sql
-- expect A=1 B=0 C=0
select content, score from app.search_chunks('chlorine demand', null, null, 5);
```

An analyst at Company A who is not in the Procurement circle gets no rows from steps 2, 3 and 4 or from the search. The supply contract and everything derived from it are restricted to that circle.

## 8. Security architecture (Deliverable E)

Row-level security is one layer among several. It does not protect files, model providers, logs or caches, or a service that lies about who is signed in.

### 8.1 Layers

| Layer | Stops | Does not stop |
|---|---|---|
| Separate database role per service, with narrow grants | A service touching a schema it has no business in | Misuse within its own grants |
| Row-level security on all 52 tables | Reading or writing another tenant's rows. With no context set, nothing is returned | A role that bypasses it, or the table owner |
| Membership check inside the policies | A request naming a tenant the user does not belong to | A stolen login |
| Composite keys on `(tenant_id, id)` | Linking two tenants' records, even by a role that bypasses RLS | Reading |
| Worker lease check | A worker touching a tenant whose job it does not hold | A fully compromised worker (section 14) |
| Circle checks | Colleagues reading restricted material or anything derived from it | Someone in the circle sharing it |
| Checks in the API | Everything specific to the application, such as rate limits and file access | |

Hiding something in the frontend is never counted as protection.

### 8.2 From login to tenant

1. The auth provider verifies the user and issues a token.
2. The API verifies the token and takes the **user id** from it, never from the request body.
3. The request names a tenant. The API sets both values for the current transaction, as in section 7.2.
4. Policies call `app.member_role()`, which looks up `app.tenant_members`. If that user is not an active member of that tenant, no rows are visible.

The third argument of `set_config`, `true`, limits the setting to the transaction. This makes it safe with a connection pooler in transaction mode. A test confirms that nothing carries over to the next transaction.

Tenant roles: **viewer** reads published cards and unrestricted content; **analyst** also edits and confirms; **admin** also manages members and circles and reads the audit log. An admin gets no automatic access to circles. They can add themselves, and that is audited.

### 8.3 Service roles

| Role | Can | Cannot |
|---|---|---|
| `saarthi_api` | Act for one signed-in user in one tenant | Write `global` or `core` |
| `saarthi_ingest` | Add public content, propose entities and events | Read anything in `app`; confirm facts except through the fixed rule |
| `saarthi_tenant_worker` | Read one leased tenant; propose relationships; draft or withdraw cards | Write `global`; confirm; publish; read members or reviews |
| `saarthi_dispatcher` | Read tenant ids and status; add jobs | Read tenant names or any business data |
| `saarthi_curator` | Approve public sources, entities and events | Read anything in `app` |

**Owner and bypass privileges**

- Services connect directly as their own role, never as the migration owner or a superuser. The owner is not limited by row-level security.
- Some hosting platforms provide an all-powerful role, for example `service_role`. It bypasses row-level security but still needs grants, so the migrations give it, `anon` and `authenticated` none.
- Roles are created without login. Set passwords outside the migrations and keep them in a secrets manager.
- Eleven functions run with owner rights, mostly because access must be computed from evidence the user cannot see. All have a fixed search path, and a test fails if a new one appears unreviewed.

### 8.4 Information circles and inherited restrictions

A circle can be set on a document, an entity, a relationship or a card. The database then computes `required_circle_ids` for relationships, matches and cards:

- It is the **combination** of all circles behind the record. A reader must be in **all** of them.
- It is recomputed when evidence is added or a source's restriction changes, including on cards already published.
- Clients cannot set it. A value they send is overwritten.
- Passages, evidence rows and match steps are visible exactly when their parent is.

**`card_evidence.usage` matters for security.** Text given to the model can shape the brief even when it is not cited. Everything in the prompt must therefore be recorded, as `cited` or `context`, and both restrict readers. The database cannot tell what was in a prompt, so the worker must build prompts only from evidence it records.

Consequences to accept:

- A brief based on a Procurement contract is hidden from everyone else. To inform the wider company, create a second card from public evidence only.
- Adding a restricted document as extra evidence to an open relationship restricts that relationship. To avoid this, record it as a separate relationship with its circle set.

### 8.5 Keeping private information out of Global

| Route | Prevention |
|---|---|
| Foreign key or column in `global` naming a tenant | None exists; a test checks it |
| Process that reads private and writes public | No role has both permissions |
| Private aliases reaching public aliases | Separate tables; the tenant worker cannot write `global` |
| Restricted document stored as public | The licence key rejects it |
| Private entity with no public match | Stays private. Do not send its name to curators |
| Web searches using private names | Application rule: collect by public topic, never from one tenant's customer list |
| Job payloads, error messages and logs | Ids and codes only. Never log document text or prompts |

### 8.6 Untrusted text and prompt injection

Articles and uploads may contain instructions aimed at the model. The damage is limited: the public pipeline has no route to private data; extraction models should be given no tools; output must fit a schema and the ontology; quotes must exist in the source; and results are only proposals. Text in a public article can still influence a draft brief, which is why a person publishes it.

### 8.7 Files, model providers and other systems

- **Files:** the database requires private paths to start with the tenant id. The API must check document access and then issue a short-lived link. The bucket must not be public.
- **Model providers:** private text sent to an outside provider leaves your control. Agree terms on retention and training first, or use a local model for private documents.
- **Caches:** any future cache key must include tenant, user and circles.

### 8.8 Test scenarios

The suite has 50 tests over three tenants. Main security scenarios:

| Scenario | Expected |
|---|---|
| No context set | No rows in any tenant table |
| Company A's user asks for Company B | No rows, and writes are refused |
| Disabled member | Access ends at once |
| Insert, move or link a row across tenants | Refused |
| Public pipeline reads `app`, or tenant worker writes `global` | Permission denied |
| Worker without a live lease | No rows |
| Same connection, next transaction | Nothing carried over |
| Analyst outside the circle | Cannot see the document, its chunks, vectors, relationship, matches or card |
| Card built from two circles | Reader needs both |
| Restriction added after publishing | Card disappears for those outside the circle |
| Uncited context from a restricted document | Card is still restricted |
| Client sends an empty `required_circle_ids` | Ignored |
| Viewer edits or reads drafts | Refused |
| Worker tries to confirm or publish | Refused |
| Tenant deleted | Its rows are gone and others are untouched |

## 9. End-to-end example (Deliverable F)

This is the example that runs in the tests, with each step using its real service role. The complete SQL is in [supplier_z_walkthrough.sql](../db/examples/supplier_z_walkthrough.sql). Ids below are shortened, for example `…21`.

**1. Receive the article.** *Public pipeline.* The original goes to object storage.

| Table | Record |
|---|---|
| `global.documents` | `…21`, source Chem News, licence `platform_licensed` |
| `global.documents` | `…22`, source Daily Industry, `duplicate_of_document_id = …21` (syndicated copy) |

**2. Clean and chunk.**

| Table | Record |
|---|---|
| `global.document_versions` | `…31`, version 1, current, with hashes of the original and the clean text |
| `global.document_chunks` | `…41`, characters 0–91, "Supplier Z has suspended chlorine production for 30 days because of regulatory inspections." |

**3. Create embeddings.** `global.chunk_embeddings`: chunk `…41`, model id, dimensions, vector. The example uses a tiny 4-number vector so that it can run without a model.

**4. Extract entities.**

| Table | Record |
|---|---|
| `ops.processing_runs` | `…51`, recipe `extract_events` with prompt `events-v1`, 210 tokens in, 95 out |
| `global.extraction_outputs` | The raw JSON answer, kept so it can be checked again without paying again |
| `global.entity_mentions` | "Supplier Z" at 0, "chlorine" at 25 |

**5. Resolve entities.** Both mentions match a verified alias and link to `global.entities` `…11` and `…12`, with `resolution_method = 'verified_alias'` and a confidence.

**6. Extract and classify the event.** "Suspended chlorine production" becomes the canonical type `production_disruption`.

| Table | Record |
|---|---|
| `global.events` | `…61`, `proposed`, today to 30 days from now, severity 4 |
| `global.event_entities` | Supplier Z as `actor`, Chlorine as `product` |
| `global.event_evidence` | Two quotes, one from each article |

The event is **not** confirmed yet. The second article is a copy, so there is still only one independent source. Later the State Pollution Board publishes a notice, and `global.auto_confirm_event` confirms the event with grade A:

```sql
-- expect A=1 B=1 C=1
select independent_sources, contradicting_sources, best_trust_tier
from global.event_support where event_id = '90000000-0000-7000-8000-000000000061';
```

Result: 2 independent sources, 0 contradicting, best trust level 3.

**7. Propose a relationship.** *Tenant worker, holding a lease on Company A's job.* It reads the contract, which is restricted to Procurement.

| Table | Record |
|---|---|
| `app.document_chunks` | `…32`, "Supplier Z shall supply liquid chlorine to Company A, covering 80% of annual demand." |
| `app.entity_relationships` | `…41`, `supplies`, Supplier Z → Chlorine → Company A, 80%, `proposed` |
| `ops.review_items` | Points to `…41`, reason `ai_proposed` |

**8. Human confirmation.** *API, Company A's admin.*

```sql
-- illustration
select app.review_relationship('a0000000-0000-7000-8000-000000000041', 'confirmed');
```

The relationship becomes `confirmed`, `confirmed_by` is set from the signed-in user, and the review item closes as `approved`.

**9. Store evidence.** `app.relationship_evidence` was written in the same transaction as the proposal, with the exact quote. Without it, or with a quote that is not in the chunk, the transaction fails. Facts a user types directly use `stated_by` instead of a document.

**10. Match the event with each tenant.** *Dispatcher, then tenant worker.* `ops.fan_out_event` adds one job per tenant. Each worker transaction locks onto one tenant:

```sql
-- illustration
begin;
select ops.enter_job(id, lease_token) from ops.claim_job('random-token', array['match_event']);
select app.record_matches('90000000-0000-7000-8000-000000000061');
select ops.finish_job(current_setting('app.job_id')::bigint, 'random-token');
commit;
```

Company A gets three matches, Company B none and Company C one.

**11. Generate the impact brief.** The worker gives the model the matches, their paths and the evidence passages, then stores:

| Table | Record |
|---|---|
| `app.cards` | "Chlorine supply at risk for 30 days", `draft`, grade A, restricted to Procurement |
| `app.card_entities` | Chlorine as subject; Bromine and Customer X as exposed |
| `app.card_evidence` | 1 public passage, 1 private passage, 3 relationships, 3 matches |

A person publishes it. Later, `app.card_reviews` records whether it was useful, what was decided and how it turned out.

In production, split step 11 in two. Claim the job and read the context in one short transaction, call the model **outside** any transaction, then store the result in a second. If the lease expired in between, `enter_job` returns null and the late result is dropped.

### 9.1 Why repeating a step is safe

| Repeat | Protection |
|---|---|
| Same article fetched again | Unique URL; unique clean-text hash per document |
| Same job queued twice | Unique tenant, kind and idempotency key |
| Same recipe on the same input | Only one successful run is allowed |
| Same event from another article | Unique `dedup_key`; new evidence joins the existing event |
| Same match recorded twice | Unique key; the second attempt adds nothing |
| Worker crashes | The lease expires, another worker takes over, and the first can no longer finish the job |
| Step keeps failing | Growing delays between retries, then status `dead` for a person to examine |

## 10. Infrastructure

Hosting is your decision and nothing here depends on a provider. The host must offer PostgreSQL 15+, `vector`, `pg_trgm`, custom roles and point-in-time recovery.

| Component | V1 decision | Add it when |
|---|---|---|
| Object storage | **Needed** for original files | Now |
| Connection pooler | **Needed** when several API processes run | Before launch |
| Vector database | No, pgvector | The vector index no longer fits in memory after limiting what is embedded |
| Redis or Kafka | No, `ops.jobs` | Measured queue load is too high for PostgreSQL |
| Graph database | No, recursive SQL | See 6.5 |
| Search engine | No, PostgreSQL full-text search | Measured relevance is poor |
| LangChain or LangGraph | No, plain Python steps driven by the queue | A step needs loops, branches and pauses that the queue handles badly |
| Table partitioning | Not yet | A very large table makes maintenance slow |

**Growth estimate, by calculation only:** 500 relevant articles a day at 4 chunks each is about 730,000 vectors a year. At 1024 dimensions each takes about 2 KB, so roughly 1.5 GB of vectors a year, plus an index of at least similar size that should stay in memory. The cheapest control is to embed only articles that pass a relevance filter.

**Private search** compares every chunk in one tenant. Measure it when a tenant approaches 50,000 chunks. That figure is a starting estimate, not a tested limit.

## 11. Operating the database

- **New tenant tables** must call `ops.protect_tenant_table()`. The tests fail if one is missed.
- **Backups:** turn on point-in-time recovery before the first customer, and rehearse a restore. To restore one tenant, recover to a separate database and copy that tenant's rows.
- **Removing a customer:** deleting the tenant row removes its database rows. The audit log stays, without business content. Files, backups and provider logs need separate deletion.
- **Withdrawing a document:** set `status = 'withdrawn'`. Evidence keeps it from being deleted while a card or relationship depends on it.
- **Watch:** dead jobs, age of the oldest queued job, open review items, slow queries, vector index size, and model cost per tenant from `ops.processing_runs`.

Local commands, run in `db`: `npm test`, `npm run docs`, `npm run db:start`, `npm run db:stop`.

## 12. Roadmap (Deliverable G)

Phases follow dependencies. No durations are given because team size is not known.

| Phase | Build | Depends on | Exit criteria |
|---|---|---|---|
| 1. Database foundation | Approve this design; apply migrations to a new environment; backups; tests in CI | Your approval | All tests pass on the chosen host using an ordinary owner role; one restore rehearsed |
| 2. Identity and API shell | Login, context setting, members, circles | 1 | API tests repeat the cross-tenant scenarios over HTTP |
| 3. Public ingestion | A few approved sources: fetch, version, chunk, deduplicate, embed | 1 | A second run adds nothing; an edited article keeps both versions |
| 4. Public understanding | Entity and event extraction, resolution, curator review | 3 | Precision and recall measured on about 100 hand-labelled articles and accepted by you |
| 5. Private knowledge | Upload, extraction, relationship review, manual entry, mappings | 2 | A new tenant can build a usable graph; restricted material stays hidden end to end |
| 6. Tenant matching | Fan-out, matching, "why am I seeing this?", handling of retractions | 4, 5 | Correct results for at least three test tenants, reviewed by a domain expert |
| 7. Impact briefs | Drafting, citations, publishing, feedback | 6 | Every sentence of fact in a sample has a citation; no prompt uses unrecorded evidence |
| 8. Pilot hardening | Load test, security review, monitoring, score tuning, legal review of sources | 7 | Agreed speed at expected volume; no open serious security finding |

Phases 3–4 and 5 can run in parallel after phase 2.

**Start with the riskiest assumption.** Before building phase 4 in full, run extraction on 100 real articles. If entity and event quality is poor, everything after it is wrong.

### Deferred on purpose

| Item | Add when |
|---|---|
| Private events reported by field teams | Users need matching on internal events. Until then, use an `internal_insight` card |
| Public relationships between public companies | Matching needs supply links that tenants do not enter themselves |
| Location hierarchy (city in state in country) | Events about regions must reach sites inside them |
| Rematching recent events after a relationship is confirmed | Phase 6. It is a new job kind and needs no new table |
| Billing, notifications, retention periods | Business rules exist |

## 13. Assumptions and their consequences

| Assumption | If it is wrong |
|---|---|
| An event is confirmed by one official source, or by two independent ones, with no contradiction | Change one function. Too loose gives false alarms; too strict gives late alerts |
| Impact scores start at 1.0 (supplier and product), 0.8 (direct), 0.7 (customer), 0.5 (supplier), 0.3 (product), times criticality, reduced by 20% per step | Order and thresholds change. Tune from `card_reviews` |
| Public web pages allow facts, a link and a short excerpt | Needs legal advice. A stricter answer means fewer usable sources |
| A person publishes every brief | Automatic publishing needs a new rule and a separate role |
| Readers need all circles behind a record | If any one circle were enough, information would leak between circles |
| Text is mainly English | Other languages need their own keyword-search configuration. The embedding model may still work |
| Tens of tenants and hundreds of relevant articles a day in the pilot | Section 10 lists what changes first |
| A user may belong to several tenants, and works in one at a time | None; already supported |
| Private relationships are at company and product level, not contract line items | More detail would need volumes, prices and dates in new tables |

## 14. Known limits and risks

### Limits of the database design

- **The API is trusted to state the user id honestly.** Someone who fully controls the API process can impersonate any user. Keep it small and its credentials short-lived.
- **The tenant worker can take a lease on any tenant's job.** That is how it finds work. Normal bugs are contained to one tenant, but an attacker who controls the worker's database login could move from tenant to tenant. Tighter option: a separate worker login per sensitive customer.
- **The database cannot see prompts.** Recording all context is the worker's duty (8.4).
- **Some metadata is visible inside a tenant.** Members can see job ids, and analysts can see review items that point to a restricted record. They see ids and codes, not the content.
- **Excerpt limits are only partly enforced.** The database refuses full text for excerpt-only sources, but `max_quote_chars` and the total size of stored chunks are the pipeline's responsibility.
- **A name found in a restricted document must be created in that document's circle.** The worker has to do this; the database does not check it.
- **Retraction needs code.** The queue can notify each tenant, but the job that withdraws the affected cards belongs to phase 6.

### Risks

| Risk | Severity | Response |
|---|---|---|
| A wrong entity match gives confident, wrong alerts | High | Official identifiers, verified aliases, human confirmation, measurement before phase 4 |
| Customers do not enter relationships, so nothing matches | High | Propose them from uploaded documents and make confirming quick. This is a product risk more than a database one |
| Publisher terms are breached | High | Licence policies default to "not allowed"; get legal advice before launch |
| Private text reaches a model provider without suitable terms | High | Contract, or a local model for private documents |
| Scores are hand-set | Medium | Collect feedback, then tune |
| Performance at volume is unknown | Medium | No load test has been run. Do it in phase 8, or sooner if the pilot is large |

## 15. What was checked

| Check | Result |
|---|---|
| Test suite on PostgreSQL 17 (embedded) | 50 of 50 pass |
| Test suite on PostgreSQL 16 server with an ordinary, non-superuser owner | 50 of 50 pass |
| 16 protections deliberately broken, one at a time | All 16 caught by the tests |
| SQL examples in sections 7 and 9 marked with an expected result | Run for all three companies |
| Qwen embeddings through the real search function and index | Work, 1024 dimensions |
| Load, real articles, real users, chosen hosting | **Not tested** |

## 16. Decisions needed from you

1. **Approve or change this design.** Application work waits for this.
2. **Event confirmation rule** (section 13): is one official source, or two independent ones, right for your customers?
3. **Strict circles** (8.4): is it acceptable that a brief using a Procurement contract is visible only to Procurement?
4. **Private text and model providers:** may customer documents go to an outside provider, or must they stay on a model you run?
5. **Public web content:** who will give legal advice on storing and quoting it?
