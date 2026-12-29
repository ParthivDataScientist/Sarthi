-- End-to-end example: one public article, three tenants, three different outcomes.
-- Runs on a fresh database after the migrations. For development and tests only.
-- Each transaction takes on the role the real service uses. Ids are fixed so the steps can refer to each other.
-- Private keys: a… = Company A, b… = Company B, c… = Company C, 9… = global.

-- ============ 0. Setup by the platform operator (migration owner)
insert into app.tenants (id, name) values
  ('a0000000-0000-7000-8000-000000000001','Company A'),
  ('b0000000-0000-7000-8000-000000000001','Company B'),
  ('c0000000-0000-7000-8000-000000000001','Company C');
insert into app.tenant_members (tenant_id, user_id, role) values
  ('a0000000-0000-7000-8000-000000000001','a0000000-0000-7000-8000-0000000000a1','admin'),    -- admin, in Procurement
  ('a0000000-0000-7000-8000-000000000001','a0000000-0000-7000-8000-0000000000a2','analyst'),  -- not in Procurement
  ('a0000000-0000-7000-8000-000000000001','a0000000-0000-7000-8000-0000000000a3','viewer'),
  ('b0000000-0000-7000-8000-000000000001','b0000000-0000-7000-8000-0000000000b1','admin'),
  ('c0000000-0000-7000-8000-000000000001','c0000000-0000-7000-8000-0000000000c1','admin');
insert into core.embedding_models (id, provider, model_name, dimensions, status) values
  ('90000000-0000-7000-8000-0000000000e0','example','toy-model',4,'active');
insert into ops.processing_versions (id, stage_code, code_version, provider, model_name, prompt_version, ontology_version) values
  ('90000000-0000-7000-8000-0000000000f1','extract_events','1.0','example','toy-llm','events-v1',1),
  ('90000000-0000-7000-8000-0000000000f2','extract_relationships','1.0','example','toy-llm','rels-v1',1),
  ('90000000-0000-7000-8000-0000000000f3','generate_card','1.0','example','toy-llm','brief-v1',1);

-- ============ 1. A curator approves the sources and the entities we already know
begin; set local role saarthi_curator;
insert into global.sources (id, name, kind, homepage_url, license_code, trust_tier) values
  ('90000000-0000-7000-8000-000000000001','Chem News','news','https://chemnews.example','platform_licensed',2),
  ('90000000-0000-7000-8000-000000000002','Daily Industry','news','https://daily.example','platform_licensed',2),
  ('90000000-0000-7000-8000-000000000003','State Pollution Board','regulator','https://board.example','open_government',3);
insert into global.entities (id, entity_type_code, canonical_name, status) values
  ('90000000-0000-7000-8000-000000000011','company','Supplier Z','confirmed'),
  ('90000000-0000-7000-8000-000000000012','product','Chlorine','confirmed');
insert into global.entity_identifiers values ('cas','7782-50-5','90000000-0000-7000-8000-000000000012');
insert into global.entity_aliases (entity_id, alias, is_verified) values
  ('90000000-0000-7000-8000-000000000011','Supplier Z Ltd',true), ('90000000-0000-7000-8000-000000000012','Cl2',true);
commit;

-- ============ 2. The public pipeline fetches, versions, chunks and embeds two articles. The second is a syndicated copy.
begin; set local role saarthi_ingest;
insert into global.documents (id, source_id, canonical_url, license_code, allows_full_text) values
  ('90000000-0000-7000-8000-000000000021','90000000-0000-7000-8000-000000000001','https://chemnews.example/z-chlorine','platform_licensed',true);
insert into global.documents (id, source_id, canonical_url, license_code, allows_full_text, duplicate_of_document_id) values
  ('90000000-0000-7000-8000-000000000022','90000000-0000-7000-8000-000000000002','https://daily.example/chem/991','platform_licensed',true,'90000000-0000-7000-8000-000000000021');
insert into global.document_versions (id, document_id, allows_full_text, version_no, title, raw_object_key, raw_sha256, clean_text, clean_sha256)
select v.id::uuid, v.doc::uuid, true, 1, 'Supplier Z halts chlorine output', v.key, encode(sha256(v.key::bytea),'hex'), t.body, encode(sha256(t.body::bytea),'hex')
from (values ('90000000-0000-7000-8000-000000000031','90000000-0000-7000-8000-000000000021','global/chemnews/z.html'),
             ('90000000-0000-7000-8000-000000000032','90000000-0000-7000-8000-000000000022','global/daily/991.html')) v(id, doc, key),
     (values ('Supplier Z has suspended chlorine production for 30 days because of regulatory inspections.')) t(body);
insert into global.document_chunks (id, document_version_id, chunker_version, seq, char_start, char_end, token_count, content)
select c.id::uuid, v.id, '1.0', 0, 0, length(v.clean_text), 14, v.clean_text
from (values ('90000000-0000-7000-8000-000000000041','90000000-0000-7000-8000-000000000031'),
             ('90000000-0000-7000-8000-000000000042','90000000-0000-7000-8000-000000000032')) c(id, ver)
join global.document_versions v on v.id = c.ver::uuid;
insert into global.chunk_embeddings (chunk_id, embedding_model_id, dimensions, embedding) values
  ('90000000-0000-7000-8000-000000000041','90000000-0000-7000-8000-0000000000e0',4,'[0.9,0.1,0,0]');
commit;

-- ============ 3. Mentions are found and resolved; the event is proposed with its evidence
begin; set local role saarthi_ingest;
insert into ops.processing_runs (id, processing_version_id, input_kind, input_id, input_sha256, status, input_tokens, output_tokens, finished_at)
select '90000000-0000-7000-8000-000000000051','90000000-0000-7000-8000-0000000000f1','chunk', c.id, encode(sha256(c.content::bytea),'hex'),'succeeded',210,95,now()
from global.document_chunks c where c.id = '90000000-0000-7000-8000-000000000041';
insert into global.extraction_outputs (run_id, schema_version, output, is_valid) values
  ('90000000-0000-7000-8000-000000000051','events-1','{"events":[{"phrase":"suspended chlorine production","event_type":"production_disruption","actor":"Supplier Z","product":"chlorine","duration_days":30}]}',true);
insert into global.entity_mentions (chunk_id, entity_type_code, surface_text, char_start, entity_id, resolution_status, resolution_method, confidence, run_id) values
  ('90000000-0000-7000-8000-000000000041','company','Supplier Z',0,'90000000-0000-7000-8000-000000000011','auto','verified_alias',0.98,'90000000-0000-7000-8000-000000000051'),
  ('90000000-0000-7000-8000-000000000041','product','chlorine',25,'90000000-0000-7000-8000-000000000012','auto','verified_alias',0.99,'90000000-0000-7000-8000-000000000051');
insert into global.events (id, event_type_code, title, summary, starts_on, ends_on, severity, confidence, dedup_key, run_id) values
  ('90000000-0000-7000-8000-000000000061','production_disruption','Supplier Z suspends chlorine production','Chlorine output stopped for 30 days during regulatory inspections.',
   current_date, current_date + 30, 4, 0.950, 'production_disruption|supplier-z|chlorine|' || to_char(current_date,'IYYY-IW'), '90000000-0000-7000-8000-000000000051');
insert into global.event_entities values
  ('90000000-0000-7000-8000-000000000061','90000000-0000-7000-8000-000000000011','actor'),
  ('90000000-0000-7000-8000-000000000061','90000000-0000-7000-8000-000000000012','product');
insert into global.event_evidence (id, event_id, chunk_id, quote, run_id) values
  ('90000000-0000-7000-8000-000000000071','90000000-0000-7000-8000-000000000061','90000000-0000-7000-8000-000000000041','suspended chlorine production for 30 days','90000000-0000-7000-8000-000000000051'),
  ('90000000-0000-7000-8000-000000000072','90000000-0000-7000-8000-000000000061','90000000-0000-7000-8000-000000000042','suspended chlorine production for 30 days','90000000-0000-7000-8000-000000000051');
commit;

-- ============ 4. Company A's analyst describes the business. Procurement facts are restricted to a circle.
begin; set local role saarthi_api;
select set_config('app.tenant_id','a0000000-0000-7000-8000-000000000001',true), set_config('app.user_id','a0000000-0000-7000-8000-0000000000a1',true);
insert into app.circles (id, name) values ('a0000000-0000-7000-8000-0000000000c0','Procurement');
insert into app.circle_members (circle_id, user_id) values ('a0000000-0000-7000-8000-0000000000c0','a0000000-0000-7000-8000-0000000000a1');
insert into app.entities (id, entity_type_code, name, is_self, status) values
  ('a0000000-0000-7000-8000-000000000010','company','Company A',true,'confirmed'),
  ('a0000000-0000-7000-8000-000000000011','company','Supplier Z',false,'confirmed'),
  ('a0000000-0000-7000-8000-000000000012','product','Chlorine',false,'confirmed'),
  ('a0000000-0000-7000-8000-000000000013','product','Bromine',false,'confirmed'),
  ('a0000000-0000-7000-8000-000000000014','company','Customer X',false,'confirmed');
insert into app.entity_aliases (entity_id, alias, kind) values ('a0000000-0000-7000-8000-000000000012','RM-CL-01','internal_code');
insert into app.entity_global_mappings (entity_id, global_entity_id, status, method) values
  ('a0000000-0000-7000-8000-000000000011','90000000-0000-7000-8000-000000000011','confirmed','human'),
  ('a0000000-0000-7000-8000-000000000012','90000000-0000-7000-8000-000000000012','confirmed','identifier');
insert into app.taxonomy_terms (id, name, entity_type_code) values ('a0000000-0000-7000-8000-0000000000d0','Strategic supplier','company');
insert into app.entity_classifications (entity_id, term_id) values ('a0000000-0000-7000-8000-000000000011','a0000000-0000-7000-8000-0000000000d0');
insert into app.tenant_sources (id, name, kind) values ('a0000000-0000-7000-8000-000000000020','Contracts','internal');
insert into app.documents (id, tenant_source_id, title, kind, circle_id) values
  ('a0000000-0000-7000-8000-000000000021','a0000000-0000-7000-8000-000000000020','Chlorine supply contract','contract','a0000000-0000-7000-8000-0000000000c0');
insert into app.document_versions (id, document_id, raw_object_key, raw_sha256) values
  ('a0000000-0000-7000-8000-000000000031','a0000000-0000-7000-8000-000000000021','a0000000-0000-7000-8000-000000000001/raw/contract.pdf',encode(sha256('contract'),'hex'));
-- Facts the user states directly, with their name as the evidence
insert into app.entity_relationships (id, relationship_type_code, subject_entity_id, object_entity_id, counterparty_entity_id, criticality, status) values
  ('a0000000-0000-7000-8000-000000000042','input_to','a0000000-0000-7000-8000-000000000012','a0000000-0000-7000-8000-000000000013',null,5,'confirmed'),
  ('a0000000-0000-7000-8000-000000000043','supplies','a0000000-0000-7000-8000-000000000010','a0000000-0000-7000-8000-000000000013','a0000000-0000-7000-8000-000000000014',4,'confirmed');
insert into app.relationship_evidence (relationship_id, stated_by, quote) values
  ('a0000000-0000-7000-8000-000000000042','a0000000-0000-7000-8000-0000000000a1','Chlorine is consumed in our bromine process.'),
  ('a0000000-0000-7000-8000-000000000043','a0000000-0000-7000-8000-0000000000a1','Customer X buys bromine from us.');
insert into ops.jobs (tenant_id, kind, payload, idempotency_key) values
  ('a0000000-0000-7000-8000-000000000001','process_document','{"document_version_id":"a0000000-0000-7000-8000-000000000031"}','a0000000-0000-7000-8000-000000000031');
commit;

-- ============ 5. The tenant worker reads the contract and proposes a relationship
begin; set local role saarthi_tenant_worker;
select ops.enter_job(id, lease_token) from ops.claim_job('token-doc', array['process_document']);
update app.document_versions set clean_text = t.body, clean_sha256 = encode(sha256(t.body::bytea),'hex')
from (values ('Supplier Z shall supply liquid chlorine to Company A, covering 80% of annual demand.')) t(body)
where id = 'a0000000-0000-7000-8000-000000000031';
insert into app.document_chunks (id, document_id, document_version_id, chunker_version, seq, section_path, char_start, char_end, token_count, content)
select 'a0000000-0000-7000-8000-000000000032', document_id, id, '1.0', 0, '{"1. Supply"}', 0, length(clean_text), 17, clean_text
from app.document_versions where id = 'a0000000-0000-7000-8000-000000000031';
insert into app.chunk_embeddings (chunk_id, document_id, embedding_model_id, dimensions, embedding) values
  ('a0000000-0000-7000-8000-000000000032','a0000000-0000-7000-8000-000000000021','90000000-0000-7000-8000-0000000000e0',4,'[0.8,0.2,0,0]');
insert into ops.processing_runs (id, tenant_id, processing_version_id, input_kind, input_id, input_sha256, status, finished_at)
select 'a0000000-0000-7000-8000-000000000051', tenant_id, '90000000-0000-7000-8000-0000000000f2','chunk', id, encode(sha256(content::bytea),'hex'),'succeeded',now() from app.document_chunks;
insert into app.entity_relationships (id, relationship_type_code, subject_entity_id, object_entity_id, counterparty_entity_id, share_pct, criticality, confidence, run_id) values
  ('a0000000-0000-7000-8000-000000000041','supplies','a0000000-0000-7000-8000-000000000011','a0000000-0000-7000-8000-000000000012','a0000000-0000-7000-8000-000000000010',80,5,0.930,'a0000000-0000-7000-8000-000000000051');
insert into app.relationship_evidence (relationship_id, chunk_id, quote, run_id) values
  ('a0000000-0000-7000-8000-000000000041','a0000000-0000-7000-8000-000000000032','Supplier Z shall supply liquid chlorine to Company A','a0000000-0000-7000-8000-000000000051');
insert into ops.review_items (tenant_id, subject_table, subject_id, reason_code, run_id) values
  ('a0000000-0000-7000-8000-000000000001','app.entity_relationships','a0000000-0000-7000-8000-000000000041','ai_proposed','a0000000-0000-7000-8000-000000000051');
select ops.finish_job(current_setting('app.job_id')::bigint, 'token-doc');
commit;

-- ============ 6. A person confirms it
begin; set local role saarthi_api;
select set_config('app.tenant_id','a0000000-0000-7000-8000-000000000001',true), set_config('app.user_id','a0000000-0000-7000-8000-0000000000a1',true);
select app.review_relationship('a0000000-0000-7000-8000-000000000041','confirmed');
commit;

-- ============ 7. Company B has no link to Z or chlorine. Company C buys chlorine, but from someone else.
begin; set local role saarthi_api;
select set_config('app.tenant_id','b0000000-0000-7000-8000-000000000001',true), set_config('app.user_id','b0000000-0000-7000-8000-0000000000b1',true);
insert into app.entities (id, entity_type_code, name, is_self, status) values
  ('b0000000-0000-7000-8000-000000000010','company','Company B',true,'confirmed'),
  ('b0000000-0000-7000-8000-000000000011','company','Supplier Q',false,'confirmed'),
  ('b0000000-0000-7000-8000-000000000012','product','Urea',false,'confirmed');
insert into app.entity_relationships (id, relationship_type_code, subject_entity_id, object_entity_id, counterparty_entity_id, status) values
  ('b0000000-0000-7000-8000-000000000041','supplies','b0000000-0000-7000-8000-000000000011','b0000000-0000-7000-8000-000000000012','b0000000-0000-7000-8000-000000000010','confirmed');
insert into app.relationship_evidence (relationship_id, stated_by, quote) values
  ('b0000000-0000-7000-8000-000000000041','b0000000-0000-7000-8000-0000000000b1','We buy urea from Supplier Q.');
commit;
begin; set local role saarthi_api;
select set_config('app.tenant_id','c0000000-0000-7000-8000-000000000001',true), set_config('app.user_id','c0000000-0000-7000-8000-0000000000c1',true);
insert into app.entities (id, entity_type_code, name, is_self, status) values
  ('c0000000-0000-7000-8000-000000000010','company','Company C',true,'confirmed'),
  ('c0000000-0000-7000-8000-000000000011','company','Supplier W',false,'confirmed'),
  ('c0000000-0000-7000-8000-000000000012','product','Chlorine',false,'confirmed');
insert into app.entity_global_mappings (entity_id, global_entity_id, status, method) values
  ('c0000000-0000-7000-8000-000000000012','90000000-0000-7000-8000-000000000012','confirmed','identifier');
insert into app.entity_relationships (id, relationship_type_code, subject_entity_id, object_entity_id, counterparty_entity_id, criticality, status) values
  ('c0000000-0000-7000-8000-000000000041','supplies','c0000000-0000-7000-8000-000000000011','c0000000-0000-7000-8000-000000000012','c0000000-0000-7000-8000-000000000010',5,'confirmed');
insert into app.relationship_evidence (relationship_id, stated_by, quote) values
  ('c0000000-0000-7000-8000-000000000041','c0000000-0000-7000-8000-0000000000c1','We buy chlorine from Supplier W.');
commit;

-- ============ 8. An official notice arrives. Now the event meets the confirmation rule; before, two copies of one article did not.
begin; set local role saarthi_ingest;
insert into global.documents (id, source_id, canonical_url, license_code, allows_full_text) values
  ('90000000-0000-7000-8000-000000000023','90000000-0000-7000-8000-000000000003','https://board.example/notice/77','open_government',true);
insert into global.document_versions (id, document_id, allows_full_text, version_no, title, raw_object_key, raw_sha256, clean_text, clean_sha256)
select '90000000-0000-7000-8000-000000000033','90000000-0000-7000-8000-000000000023',true,1,'Notice 77','global/board/77.pdf',encode(sha256('77'),'hex'), b, encode(sha256(b::bytea),'hex')
from (values ('The Board directs Supplier Z to stop chlorine manufacture pending inspection.')) t(b);
insert into global.document_chunks (id, document_version_id, chunker_version, seq, char_start, char_end, token_count, content)
select '90000000-0000-7000-8000-000000000043', id, '1.0', 0, 0, length(clean_text), 12, clean_text from global.document_versions where id = '90000000-0000-7000-8000-000000000033';
insert into global.event_evidence (id, event_id, chunk_id, quote) values
  ('90000000-0000-7000-8000-000000000073','90000000-0000-7000-8000-000000000061','90000000-0000-7000-8000-000000000043','directs Supplier Z to stop chlorine manufacture');
select global.auto_confirm_event('90000000-0000-7000-8000-000000000061');
commit;

-- ============ 9. The dispatcher queues one job per tenant. It can see tenant ids and nothing else.
begin; set local role saarthi_dispatcher;
select ops.fan_out_event('90000000-0000-7000-8000-000000000061');
commit;

-- ============ 10. The worker handles each tenant in its own transaction (A, then B, then C)
begin; set local role saarthi_tenant_worker;
select ops.enter_job(id, lease_token) from ops.claim_job('token-a', array['match_event']);
select app.record_matches('90000000-0000-7000-8000-000000000061');
-- The model writes the text. Code decides what it may see and records all of it as evidence.
insert into ops.processing_runs (id, tenant_id, processing_version_id, input_kind, input_id, input_sha256, status, finished_at) values
  ('a0000000-0000-7000-8000-000000000052','a0000000-0000-7000-8000-000000000001','90000000-0000-7000-8000-0000000000f3','event','90000000-0000-7000-8000-000000000061',encode(sha256('a-context'),'hex'),'succeeded',now());
insert into app.cards (id, kind, event_id, title, summary, body, severity, confidence, reliability_grade, run_id) values
  ('a0000000-0000-7000-8000-000000000061','impact_brief','90000000-0000-7000-8000-000000000061','Chlorine supply at risk for 30 days',
   'Supplier Z, which covers 80% of our chlorine, has stopped production.','Bromine output and deliveries to Customer X may be affected.',5,0.900,'A','a0000000-0000-7000-8000-000000000052');
insert into app.card_entities (card_id, entity_id, role) values
  ('a0000000-0000-7000-8000-000000000061','a0000000-0000-7000-8000-000000000012','subject'),
  ('a0000000-0000-7000-8000-000000000061','a0000000-0000-7000-8000-000000000013','exposed'),
  ('a0000000-0000-7000-8000-000000000061','a0000000-0000-7000-8000-000000000014','exposed');
insert into app.card_evidence (card_id, event_evidence_id) values ('a0000000-0000-7000-8000-000000000061','90000000-0000-7000-8000-000000000071');
insert into app.card_evidence (card_id, chunk_id, quote) values ('a0000000-0000-7000-8000-000000000061','a0000000-0000-7000-8000-000000000032','covering 80% of annual demand');
insert into app.card_evidence (card_id, relationship_id) select distinct 'a0000000-0000-7000-8000-000000000061'::uuid, relationship_id from app.match_path_steps;
insert into app.card_evidence (card_id, match_id) select 'a0000000-0000-7000-8000-000000000061', id from app.tenant_global_matches;
select ops.finish_job(current_setting('app.job_id')::bigint, 'token-a');
commit;
begin; set local role saarthi_tenant_worker;
select ops.enter_job(id, lease_token) from ops.claim_job('token-b', array['match_event']);
select app.record_matches('90000000-0000-7000-8000-000000000061');
select ops.finish_job(current_setting('app.job_id')::bigint, 'token-b');
commit;
begin; set local role saarthi_tenant_worker;
select ops.enter_job(id, lease_token) from ops.claim_job('token-c', array['match_event']);
select app.record_matches('90000000-0000-7000-8000-000000000061');
select ops.finish_job(current_setting('app.job_id')::bigint, 'token-c');
commit;

-- ============ 11. A person publishes the brief
begin; set local role saarthi_api;
select set_config('app.tenant_id','a0000000-0000-7000-8000-000000000001',true), set_config('app.user_id','a0000000-0000-7000-8000-0000000000a1',true);
update app.cards set status = 'published' where id = 'a0000000-0000-7000-8000-000000000061';
commit;
