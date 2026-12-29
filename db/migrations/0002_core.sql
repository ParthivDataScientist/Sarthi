-- 0002 Core: the controlled ontology and platform rules. Reference tables, not ENUMs: adding a type is
-- an INSERT, each type carries behaviour, and a type can be deprecated without rewriting history.

create table core.ontology_versions (
  version     integer primary key check (version > 0),
  released_at timestamptz not null default now(),
  notes       text not null
);
comment on table core.ontology_versions is 'Releases of the controlled vocabulary. Every AI run records the version it used, so old extractions stay interpretable.';

create table core.entity_types (
  code          text primary key check (code ~ '^[a-z_]+$'),
  label         text not null,
  description   text not null,
  introduced_in integer not null references core.ontology_versions,
  deprecated_in integer references core.ontology_versions
);
comment on table core.entity_types is 'Fundamental kinds of thing the platform recognises. Tenants refine these with their own taxonomy instead of adding types.';

create table core.identifier_schemes (
  code             text primary key check (code ~ '^[a-z_]+$'),
  label            text not null,
  entity_type_code text not null references core.entity_types,
  pattern          text not null
);
comment on table core.identifier_schemes is 'Official identifier systems such as CAS and CIN. The safest basis for entity resolution.';

create table core.relationship_types (
  code                  text primary key check (code ~ '^[a-z_]+$'),
  label                 text not null,
  description           text not null,
  inverse_of            text references core.relationship_types,
  requires_counterparty boolean not null default false,
  traversal             text not null default 'none' check (traversal in ('supply','transform','direct','none')),
  example_phrases       text[] not null default '{}',
  introduced_in         integer not null references core.ontology_versions,
  deprecated_in         integer references core.ontology_versions
);
comment on table  core.relationship_types is 'Stable, typed relationships. Wording variants go in example_phrases, never in new types.';
comment on column core.relationship_types.inverse_of is 'Set when this code is only another way to say a canonical type. Such codes are normalised on extraction and never stored.';
comment on column core.relationship_types.traversal is 'How impact spreads: supply (inbound to us, or outbound to a customer), transform (input to output), direct (touches us directly), none.';
comment on column core.relationship_types.example_phrases is 'Source wording that maps to this type. Feeds prompts and tests.';

create table core.relationship_type_rules (
  relationship_type_code text not null references core.relationship_types,
  subject_type_code      text not null references core.entity_types,
  object_type_code       text not null references core.entity_types,
  primary key (relationship_type_code, subject_type_code, object_type_code)
);
comment on table core.relationship_type_rules is 'Which entity types each relationship may connect. Rejects nonsense such as a region manufacturing a person.';

create table core.event_categories (
  code  text primary key check (code ~ '^[a-z_]+$'),
  label text not null
);
comment on table core.event_categories is 'Groups event types for filtering and reporting.';

create table core.event_types (
  code            text primary key check (code ~ '^[a-z_]+$'),
  category_code   text not null references core.event_categories,
  label           text not null,
  description     text not null,
  example_phrases text[] not null default '{}',
  introduced_in   integer not null references core.ontology_versions,
  deprecated_in   integer references core.ontology_versions
);
comment on table core.event_types is 'Canonical business events, independent of source wording.';

create table core.license_policies (
  code             text primary key check (code ~ '^[a-z_]+$'),
  label            text not null,
  allows_global    boolean not null,
  allows_full_text boolean not null,
  max_quote_chars  integer check (max_quote_chars >= 0),
  notes            text not null,
  unique (code, allows_global, allows_full_text)
);
comment on table  core.license_policies is 'What each licence lets us do with content. Global documents reference it through a composite key, so restricted content cannot be stored as Global.';
comment on column core.license_policies.max_quote_chars is 'Longest quote we may show. Null means no platform limit.';

create table core.embedding_models (
  id         uuid primary key default core.uuid_v7(),
  provider   text not null,
  model_name text not null,
  version    text not null default '1',
  dimensions integer not null check (dimensions between 1 and 4000),
  status     text not null default 'candidate' check (status in ('candidate','active','retired')),
  created_at timestamptz not null default now(),
  unique (provider, model_name, version, dimensions),
  unique (id, dimensions)
);
comment on table  core.embedding_models is 'Registered embedding models. Several can coexist while a new one is evaluated or rolled out.';
comment on column core.embedding_models.dimensions is 'Capped at 4000, the pgvector HNSW limit for halfvec.';

insert into core.ontology_versions values (1, now(), 'Initial ontology');

insert into core.entity_types (code, label, description, introduced_in) values
  ('company','Company','Legal entity or operating business',1),
  ('product','Product','Chemical, material or finished product',1),
  ('person','Person','Named individual in a business role',1),
  ('facility','Facility','Plant, warehouse, port or mine',1),
  ('geography','Geography','Country, state, city or economic zone',1),
  ('event','Occasion','Named occasion such as a trade fair or meeting. Business events are stored in global.events, not here.',1),
  ('regulation','Regulation','Law, notification, standard or duty',1),
  ('regulator','Regulator','Government body or authority',1);

insert into core.identifier_schemes values
  ('cas','CAS Registry Number','product','^\d{2,7}-\d{2}-\d$'),
  ('cin','Corporate Identification Number (India)','company','^[LU]\d{5}[A-Z]{2}\d{4}[A-Z]{3}\d{6}$'),
  ('lei','Legal Entity Identifier','company','^[A-Z0-9]{18}\d{2}$'),
  ('iso_country','ISO 3166-1 alpha-2','geography','^[A-Z]{2}$');

insert into core.relationship_types (code, label, description, requires_counterparty, traversal, example_phrases, introduced_in) values
  ('supplies','Supplies','Subject company supplies object product to counterparty company',true,'supply','{"supplies","sells to","sources from","is our vendor for"}',1),
  ('manufactures','Manufactures','Subject makes object product',false,'direct','{"produces","makes"}',1),
  ('input_to','Input to','Subject product is consumed to make object product',false,'transform','{"raw material for","feedstock for","used to make"}',1),
  ('operates','Operates','Subject company runs object facility',false,'direct','{"runs","owns the plant at"}',1),
  ('located_at','Located at','Subject is located at object',false,'direct','{"based in","situated at"}',1),
  ('competes_with','Competes with','Subject company competes with object company',false,'direct','{"rival of"}',1),
  ('works_at','Works at','Person works at company',false,'none','{"is employed by","heads procurement at"}',1),
  ('attended','Attended','Person or company took part in an occasion',false,'none','{"was present at","exhibited at"}',1);
insert into core.relationship_types (code, label, description, inverse_of, example_phrases, introduced_in) values
  ('buys','Buys','Another way to state supplies: "A buys P from Z" is stored as "Z supplies P to A"','supplies','{"buys","purchases","procures"}',1);

insert into core.relationship_type_rules values
  ('supplies','company','product'), ('manufactures','company','product'), ('manufactures','facility','product'),
  ('input_to','product','product'), ('operates','company','facility'),
  ('located_at','company','geography'), ('located_at','facility','geography'), ('located_at','person','geography'), ('located_at','event','geography'),
  ('competes_with','company','company'), ('works_at','person','company'), ('works_at','person','regulator'),
  ('attended','person','event'), ('attended','company','event');

insert into core.event_categories values
  ('operations','Operations'), ('supply','Supply'), ('commercial','Commercial'), ('regulatory','Regulatory'), ('corporate','Corporate');
insert into core.event_types (code, category_code, label, description, example_phrases, introduced_in) values
  ('production_disruption','operations','Production disruption','Output of a product is reduced or stopped for a time','{"suspended production","halted manufacturing","stopped production","ceased operations"}',1),
  ('facility_shutdown','operations','Facility shutdown','A whole site closes, temporarily or for good','{"plant closed","site shut"}',1),
  ('supply_disruption','supply','Supply disruption','Deliveries are interrupted although production may continue','{"force majeure","shipments delayed"}',1),
  ('price_change','commercial','Price change','A material change in price','{"raised prices","cut the price"}',1),
  ('regulatory_change','regulatory','Regulatory change','A new or changed rule, ban, duty or registration','{"banned","imposed anti-dumping duty"}',1),
  ('acquisition','corporate','Acquisition','One company takes control of another or of its assets','{"acquired","took over"}',1);

insert into core.license_policies values
  ('open_government','Open government data',true,true,null,'Government publications whose terms allow reuse'),
  ('platform_licensed','Licensed to the platform',true,true,null,'A contract lets us reuse the text for all customers'),
  ('public_web_excerpt','Public web, excerpt only',true,false,300,'Facts, link and a short excerpt. ASSUMPTION: needs legal review'),
  ('tenant_licensed','Licensed to one customer',false,true,null,'Paid reports and subscriptions a customer holds'),
  ('tenant_owned','Owned by the customer',false,true,null,'Internal documents'),
  ('unknown','Unknown terms',false,false,0,'Default until someone has checked the terms');
