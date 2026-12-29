-- 0008 Security: row-level security, then grants. Nothing is reachable until this file grants it.
-- Tables are ENABLEd but not FORCEd: FORCE would hide rows from the SECURITY DEFINER access triggers when
-- the owner is an ordinary role, and required_circle_ids would silently come out empty (fail open).
-- The rule that replaces FORCE: services never connect as the owner.

-- ------------------------------------------------------------ app

-- Call for every new tenant table. The test suite fails if one is missed.
create function ops.protect_tenant_table(p_table regclass) returns void language plpgsql set search_path = '' as $$
begin
  execute format('alter table %s enable row level security', p_table);
  execute format($p$create policy tenant_isolation on %s to saarthi_api, saarthi_tenant_worker
    using (tenant_id = (select app.current_tenant_id())) with check (tenant_id = (select app.current_tenant_id()))$p$, p_table);
  -- API: the signed-in user must really belong to the tenant the request names.
  execute format($p$create policy member_reads on %s as restrictive to saarthi_api
    using ((select app.member_role()) is not null) with check ((select app.member_role()) in ('admin','analyst'))$p$, p_table);
  -- DELETE is checked against USING only, so it needs its own policy.
  execute format($p$create policy viewer_keeps on %s as restrictive for delete to saarthi_api
    using ((select app.member_role()) in ('admin','analyst'))$p$, p_table);
  -- Worker: only the tenant whose job it holds a live lease on.
  execute format($p$create policy worker_holds_job on %s as restrictive to saarthi_tenant_worker
    using (tenant_id = (select app.job_tenant_id())) with check (tenant_id = (select app.job_tenant_id()))$p$, p_table);
end $$;

select ops.protect_tenant_table(c.oid) from pg_class c
where c.relnamespace = 'app'::regnamespace and c.relkind = 'r' and c.relname not in ('tenants','tenant_members');

alter table app.tenants enable row level security;
create policy own_tenants on app.tenants for select to saarthi_api
  using (id in (select m.tenant_id from app.tenant_members m where m.user_id = (select app.current_user_id()) and m.status = 'active'));
create policy job_tenant on app.tenants for select to saarthi_tenant_worker using (id = (select app.job_tenant_id()));
create policy list_for_fan_out on app.tenants for select to saarthi_dispatcher using (true);

alter table app.tenant_members enable row level security;
create policy own_memberships on app.tenant_members for select to saarthi_api using (user_id = (select app.current_user_id()));
create policy team_read on app.tenant_members for select to saarthi_api
  using (tenant_id = (select app.current_tenant_id()) and (select app.member_role()) is not null);
create policy admin_manages on app.tenant_members to saarthi_api
  using (tenant_id = (select app.current_tenant_id()) and (select app.member_role()) = 'admin')
  with check (tenant_id = (select app.current_tenant_id()) and (select app.member_role()) = 'admin');

-- Circles are managed by admins only.
create policy admin_inserts on app.circles        as restrictive for insert to saarthi_api with check ((select app.member_role()) = 'admin');
create policy admin_updates on app.circles        as restrictive for update to saarthi_api using ((select app.member_role()) = 'admin');
create policy admin_inserts on app.circle_members as restrictive for insert to saarthi_api with check ((select app.member_role()) = 'admin');
create policy admin_deletes on app.circle_members as restrictive for delete to saarthi_api using ((select app.member_role()) = 'admin');

-- Restricted information: the reader must be in the circle, or in every circle a derived record requires.
create policy circle_access on app.documents as restrictive to saarthi_api
  using (circle_id is null or circle_id = any ((select app.my_circles())::uuid[]));
create policy circle_access on app.entities as restrictive to saarthi_api
  using (circle_id is null or circle_id = any ((select app.my_circles())::uuid[]));
create policy circle_access on app.entity_relationships as restrictive to saarthi_api
  using (required_circle_ids <@ (select app.my_circles()));
create policy circle_access on app.tenant_global_matches as restrictive to saarthi_api
  using (required_circle_ids <@ (select app.my_circles()));
create policy circle_access on app.cards as restrictive to saarthi_api
  using (required_circle_ids <@ (select app.my_circles()));
create policy viewer_sees_published on app.cards as restrictive for select to saarthi_api
  using (status = 'published' or (select app.member_role()) in ('admin','analyst'));

-- Children are visible exactly when their parent is: the subquery is itself filtered by the parent's policies.
do $$ declare x record; begin
  for x in select * from (values
    ('document_versions','documents','document_id'), ('document_chunks','documents','document_id'),
    ('chunk_embeddings','documents','document_id'), ('entity_mentions','documents','document_id'),
    ('extraction_outputs','documents','document_id'),
    ('entity_aliases','entities','entity_id'), ('entity_global_mappings','entities','entity_id'), ('entity_classifications','entities','entity_id'),
    ('relationship_evidence','entity_relationships','relationship_id'), ('match_path_steps','tenant_global_matches','match_id'),
    ('card_entities','cards','card_id'), ('card_evidence','cards','card_id'), ('card_reviews','cards','card_id')) v(child, parent, col)
  loop
    execute format('create policy follows_parent on app.%1$I as restrictive to saarthi_api using (exists (
      select 1 from app.%2$I p where p.tenant_id = %1$I.tenant_id and p.id = %1$I.%3$I))', x.child, x.parent, x.col);
  end loop;
end $$;

-- AI proposes, people decide.
create policy worker_proposes on app.entities               as restrictive for insert to saarthi_tenant_worker with check (status = 'proposed' and not is_self);
create policy worker_proposes on app.entity_global_mappings as restrictive for insert to saarthi_tenant_worker with check (status = 'proposed');
create policy worker_proposes on app.entity_relationships   as restrictive for insert to saarthi_tenant_worker with check (status = 'proposed');
create policy worker_drafts   on app.cards                  as restrictive for insert to saarthi_tenant_worker with check (status = 'draft');
create policy worker_withdraws on app.cards                 as restrictive for update to saarthi_tenant_worker with check (status = 'withdrawn');
-- Nobody can put a statement or a review in someone else's name.
create policy worker_no_statement on app.relationship_evidence as restrictive for insert to saarthi_tenant_worker with check (stated_by is null);
create policy own_statement on app.relationship_evidence as restrictive for insert to saarthi_api
  with check (stated_by is null or stated_by = (select app.current_user_id()));
create policy own_review_insert on app.card_reviews as restrictive for insert to saarthi_api with check (user_id = (select app.current_user_id()));
create policy own_review_update on app.card_reviews as restrictive for update to saarthi_api using (user_id = (select app.current_user_id()));

-- ------------------------------------------------------------ global and core

do $$ declare t record; begin
  for t in select c.oid::regclass as name, c.relnamespace::regnamespace::text as ns from pg_class c
           where c.relnamespace in ('global'::regnamespace,'core'::regnamespace) and c.relkind = 'r' loop
    execute format('alter table %s enable row level security', t.name);
    execute format('create policy readable on %s for select to saarthi_api, saarthi_ingest, saarthi_tenant_worker, saarthi_curator, saarthi_dispatcher using (true)', t.name);
    if t.ns = 'global' then
      execute format('create policy pipeline_inserts on %s for insert to saarthi_ingest with check (true)', t.name);
      execute format('create policy curator_writes on %s to saarthi_curator using (true) with check (true)', t.name);
    end if;
  end loop;
end $$;
create policy pipeline_updates on global.documents         for update to saarthi_ingest using (true) with check (true);
create policy pipeline_updates on global.document_versions for update to saarthi_ingest using (true) with check (true);
create policy pipeline_updates on global.entity_mentions   for update to saarthi_ingest using (resolution_status in ('unresolved','auto')) with check (resolution_status in ('unresolved','auto'));
create policy pipeline_proposes on global.entities         as restrictive for insert to saarthi_ingest with check (status = 'proposed');
create policy pipeline_proposes on global.events           as restrictive for insert to saarthi_ingest with check (status = 'proposed');
create policy pipeline_proposes on global.entity_aliases   as restrictive for insert to saarthi_ingest with check (not is_verified);
create policy pipeline_proposes on global.entity_mentions  as restrictive for insert to saarthi_ingest with check (resolution_status in ('unresolved','auto'));

-- ------------------------------------------------------------ ops

alter table ops.processing_stages   enable row level security;
alter table ops.processing_versions enable row level security;
create policy readable on ops.processing_stages   for select to saarthi_ingest, saarthi_tenant_worker, saarthi_curator, saarthi_api using (true);
create policy readable on ops.processing_versions for select to saarthi_ingest, saarthi_tenant_worker, saarthi_curator, saarthi_api using (true);
create policy register on ops.processing_versions for insert to saarthi_ingest, saarthi_tenant_worker with check (true);

alter table ops.jobs enable row level security;
create policy public_jobs on ops.jobs to saarthi_ingest using (tenant_id is null) with check (tenant_id is null);
create policy tenant_jobs on ops.jobs to saarthi_tenant_worker using (tenant_id is not null) with check (tenant_id is not null);
create policy worker_enqueues on ops.jobs as restrictive for insert to saarthi_tenant_worker with check (tenant_id = (select app.job_tenant_id()));
create policy dispatch on ops.jobs for insert to saarthi_dispatcher with check (tenant_id is not null);
create policy own_jobs on ops.jobs to saarthi_api
  using (tenant_id = (select app.current_tenant_id()) and (select app.member_role()) is not null)
  with check (tenant_id = (select app.current_tenant_id()) and (select app.member_role()) in ('admin','analyst'));

alter table ops.processing_runs enable row level security;
create policy public_runs on ops.processing_runs to saarthi_ingest using (tenant_id is null) with check (tenant_id is null);
create policy tenant_runs on ops.processing_runs to saarthi_tenant_worker
  using (tenant_id = (select app.job_tenant_id())) with check (tenant_id = (select app.job_tenant_id()));
create policy curator_reads on ops.processing_runs for select to saarthi_curator using (tenant_id is null);

alter table ops.review_items enable row level security;
create policy public_queue on ops.review_items for insert to saarthi_ingest with check (tenant_id is null and status = 'open');
create policy curator_queue on ops.review_items to saarthi_curator using (tenant_id is null) with check (tenant_id is null);
create policy tenant_queue on ops.review_items for insert to saarthi_tenant_worker with check (tenant_id = (select app.job_tenant_id()) and status = 'open');
create policy analyst_queue on ops.review_items to saarthi_api
  using (tenant_id = (select app.current_tenant_id()) and (select app.member_role()) in ('admin','analyst'))
  with check (tenant_id = (select app.current_tenant_id()) and (select app.member_role()) in ('admin','analyst'));

alter table ops.audit_log enable row level security;
create policy admin_reads on ops.audit_log for select to saarthi_api
  using (tenant_id = (select app.current_tenant_id()) and (select app.member_role()) = 'admin');
create policy curator_reads on ops.audit_log for select to saarthi_curator using (tenant_id is null);

-- ------------------------------------------------------------ grants
-- A role with BYPASSRLS skips every policy above but still needs grants, so platform roles get none.

revoke all on schema core, global, app, ops from public;
revoke all on all tables in schema core, global, app, ops from public;
revoke execute on all functions in schema core, global, app, ops from public;
do $$ declare r text; begin
  foreach r in array array['anon','authenticated','service_role'] loop
    if exists (select 1 from pg_roles where rolname = r) then
      execute format('revoke all on schema core, global, app, ops from %I', r);
      execute format('revoke all on all tables in schema core, global, app, ops from %I', r);
      execute format('revoke all on all functions in schema core, global, app, ops from %I', r);
    end if;
  end loop;
end $$;

grant usage on schema core, global, ops to saarthi_api, saarthi_ingest, saarthi_tenant_worker, saarthi_curator;
grant select on all tables in schema core, global to saarthi_api, saarthi_ingest, saarthi_tenant_worker, saarthi_curator;
grant select on ops.processing_stages, ops.processing_versions to saarthi_api, saarthi_ingest, saarthi_tenant_worker, saarthi_curator;
grant execute on function core.uuid_v7() to saarthi_api, saarthi_ingest, saarthi_tenant_worker, saarthi_curator;
grant execute on function global.search_chunks(text, extensions.halfvec, uuid, integer) to saarthi_api, saarthi_tenant_worker, saarthi_ingest, saarthi_curator;

-- Public pipeline: adds to global, has no path to app.
grant insert on all tables in schema global to saarthi_ingest;
revoke insert on global.sources, global.entity_identifiers from saarthi_ingest;
grant update (duplicate_of_document_id, status, first_published_at) on global.documents to saarthi_ingest;
grant update (is_current) on global.document_versions to saarthi_ingest;
grant update (entity_id, resolution_status, resolution_method, confidence) on global.entity_mentions to saarthi_ingest;
grant execute on function global.auto_confirm_event(uuid) to saarthi_ingest;

-- Curators: platform staff who approve public knowledge. No access to app.
grant insert, update on global.sources, global.entities, global.entity_aliases, global.entity_identifiers, global.entity_mentions,
  global.events, global.event_entities, global.event_evidence to saarthi_curator;
grant update on global.documents to saarthi_curator;
grant delete on global.entity_aliases, global.entity_identifiers, global.event_entities to saarthi_curator;
grant select, insert, update on ops.review_items to saarthi_curator;
grant select on ops.audit_log, ops.processing_runs to saarthi_curator;

-- Queue and runs for the two worker kinds.
grant select, insert on ops.jobs, ops.processing_runs to saarthi_ingest, saarthi_tenant_worker;
grant update (status, attempts, run_after, lease_token, leased_until, last_error_code, finished_at) on ops.jobs to saarthi_ingest, saarthi_tenant_worker;
grant update (status, error_code, input_tokens, output_tokens, cost_usd, finished_at) on ops.processing_runs to saarthi_ingest, saarthi_tenant_worker;
grant insert on ops.processing_versions, ops.review_items to saarthi_ingest, saarthi_tenant_worker;
grant execute on function ops.claim_job(text, text[], interval), ops.finish_job(bigint, text, text) to saarthi_ingest, saarthi_tenant_worker;

-- Tenant worker: one tenant at a time, proposes only, cannot touch members, circles or confirmations.
grant usage on schema app to saarthi_tenant_worker, saarthi_api, saarthi_dispatcher;
grant select on all tables in schema app to saarthi_tenant_worker;
revoke select on app.tenant_members, app.circle_members, app.card_reviews from saarthi_tenant_worker;
grant insert on app.document_versions, app.document_chunks, app.chunk_embeddings, app.extraction_outputs, app.entities, app.entity_global_mappings,
  app.entity_mentions, app.entity_relationships, app.relationship_evidence, app.tenant_global_matches, app.match_path_steps,
  app.cards, app.card_entities, app.card_evidence to saarthi_tenant_worker;
grant update (clean_text, clean_sha256, language_code, run_id, is_current) on app.document_versions to saarthi_tenant_worker;
grant update (entity_id, resolution_status, resolution_method, confidence) on app.entity_mentions to saarthi_tenant_worker;
grant update (status) on app.cards to saarthi_tenant_worker;
grant execute on function app.current_tenant_id(), app.current_user_id(), app.job_tenant_id(), ops.enter_job(bigint, text),
  app.match_event(uuid, integer), app.record_matches(uuid, uuid), app.search_chunks(text, extensions.halfvec, uuid, integer) to saarthi_tenant_worker;

-- API: one signed-in user in one tenant.
grant select on all tables in schema app to saarthi_api;
revoke select on app.extraction_outputs from saarthi_api;
grant insert, update on app.tenant_sources, app.documents, app.entities, app.entity_global_mappings, app.taxonomy_terms,
  app.entity_relationships, app.card_reviews, app.circles, app.tenant_members to saarthi_api;
grant insert on app.document_versions, app.entity_aliases, app.entity_classifications, app.relationship_evidence, app.circle_members to saarthi_api;
grant delete on app.entity_aliases, app.entity_classifications, app.taxonomy_terms, app.circle_members, app.tenant_members to saarthi_api;
grant update (entity_id, resolution_status, resolution_method) on app.entity_mentions to saarthi_api;
grant update (status) on app.tenant_global_matches to saarthi_api;
grant update (status, circle_id) on app.cards to saarthi_api;
grant select, insert on ops.jobs to saarthi_api;
grant select, update (status, assigned_to, resolution, resolved_by, resolved_at) on ops.review_items to saarthi_api;
grant select on ops.audit_log to saarthi_api;
grant execute on function app.current_tenant_id(), app.current_user_id(), app.member_role(), app.my_circles(),
  app.review_relationship(uuid, text), app.match_event(uuid, integer), app.search_chunks(text, extensions.halfvec, uuid, integer) to saarthi_api;

-- Dispatcher: sees tenant ids and enqueues. Nothing else.
grant usage on schema global, ops to saarthi_dispatcher;
grant select (id, status) on app.tenants to saarthi_dispatcher;
grant select (id, status) on global.events to saarthi_dispatcher;
grant insert on ops.jobs to saarthi_dispatcher;
grant execute on function ops.fan_out_event(uuid, text) to saarthi_dispatcher;
