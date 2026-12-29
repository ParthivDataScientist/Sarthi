// Rules every table must follow, checked against the catalog so new tables cannot slip through.
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { open, helpers } from './harness.mjs';
let db, rows;
before(async () => { db = await open(); ({ rows } = helpers(db)); });
after(() => db?.close());
const none = async (sql) => assert.deepEqual(await rows(sql), []);
const ours = `('core'::regnamespace,'global'::regnamespace,'app'::regnamespace,'ops'::regnamespace)`;

test('every table has row-level security and at least one policy', () => none(`
  select c.oid::regclass::text from pg_class c where c.relnamespace in ${ours} and c.relkind in ('r','p')
    and (not c.relrowsecurity or not exists (select 1 from pg_policy p where p.polrelid = c.oid))`));

test('every tenant table carries tenant_id, isolation, membership and worker-lease policies', () => none(`
  select c.relname from pg_class c where c.relnamespace = 'app'::regnamespace and c.relkind = 'r' and c.relname not in ('tenants','tenant_members') and (
    not exists (select 1 from pg_attribute a where a.attrelid = c.oid and a.attname = 'tenant_id' and a.attnotnull)
    or 4 > (select count(*) from pg_policy p where p.polrelid = c.oid and p.polname in ('tenant_isolation','member_reads','viewer_keeps','worker_holds_job')))`));

test('every table with a circle column, or built from one, has a circle policy', () => none(`
  select c.relname, a.attname from pg_class c join pg_attribute a on a.attrelid = c.oid
  where c.relnamespace = 'app'::regnamespace and c.relkind = 'r' and a.attname in ('circle_id','required_circle_ids') and c.relname <> 'circle_members'
    and not exists (select 1 from pg_policy p where p.polrelid = c.oid and p.polname = 'circle_access' and not p.polpermissive)`));

test('app keys and in-schema references all start with tenant_id', async () => {
  await none(`select i.indexrelid::regclass::text from pg_index i join pg_class c on c.oid = i.indrelid
    where c.relnamespace = 'app'::regnamespace and c.relname <> 'tenants' and i.indisunique
      and i.indkey[0] <> (select attnum from pg_attribute where attrelid = c.oid and attname = 'tenant_id')`);
  await none(`select f.conname from pg_constraint f join pg_class c on c.oid = f.conrelid join pg_class t on t.oid = f.confrelid
    where f.contype = 'f' and c.relnamespace = 'app'::regnamespace and (t.relnamespace = 'app'::regnamespace or t.relname = 'processing_runs')
      and f.conkey[1] <> (select attnum from pg_attribute where attrelid = c.oid and attname = 'tenant_id')`);
});

test('global and core never reference app', () => none(`
  select f.conname from pg_constraint f join pg_class c on c.oid = f.conrelid join pg_class t on t.oid = f.confrelid
  where f.contype = 'f' and c.relnamespace in ('global'::regnamespace,'core'::regnamespace) and t.relnamespace = 'app'::regnamespace
  union all select a.attname from pg_attribute a join pg_class c on c.oid = a.attrelid
  where c.relnamespace in ('global'::regnamespace,'core'::regnamespace) and a.attname ~ 'tenant'`));

test('references between app, global and ops tables are indexed', () => none(`
  select f.conrelid::regclass::text, f.conname from pg_constraint f
  join pg_class c on c.oid = f.conrelid join pg_class t on t.oid = f.confrelid
  where f.contype = 'f' and c.relnamespace = t.relnamespace and c.relnamespace in ${ours} and c.relnamespace <> 'core'::regnamespace
    and not exists (select 1 from pg_index i where i.indrelid = f.conrelid and i.indpred is null
      and (i.indkey::int2[])[0:cardinality(f.conkey)-1] @> f.conkey)`));

test('service roles cannot bypass security and nothing is public', async () => {
  await none(`select rolname from pg_roles where rolname like 'saarthi%' and (rolbypassrls or rolsuper or rolcreaterole)`);
  await none(`select p.oid::regprocedure::text from pg_proc p where p.pronamespace in ${ours} and has_function_privilege('anon', p.oid, 'execute')`);
  await none(`select c.oid::regclass::text, r.rolname from pg_class c, pg_roles r where c.relnamespace in ${ours} and c.relkind in ('r','v')
    and r.rolname in ('anon','authenticated','service_role') and has_table_privilege(r.rolname, c.oid, 'select,insert,update,delete')`);
});

test('functions that run with owner rights are exactly the reviewed ones, with a fixed search path', async () => {
  const f = await rows(`select p.oid::regprocedure::text as f, coalesce(array_to_string(p.proconfig,','),'') as cfg from pg_proc p where p.pronamespace in ${ours} and p.prosecdef order by 1`);
  assert.deepEqual(f.map((x) => x.f), ['app.job_tenant_id()', 'app.member_role()', 'app.my_circles()', 'app.prepare_card()', 'app.prepare_match()',
    'app.prepare_relationship()', 'app.propagate_access()', 'app.refresh_parent_access()', 'core.require_evidence()', 'global.auto_confirm_event(uuid)', 'ops.audit_row()']);
  assert.ok(f.every((x) => x.cfg.startsWith('search_path=')));
});

test('every table explains itself and timestamps carry a time zone', async () => {
  await none(`select c.oid::regclass::text from pg_class c where c.relnamespace in ${ours} and c.relkind in ('r','v') and obj_description(c.oid) is null`);
  await none(`select c.oid::regclass::text, a.attname from pg_attribute a join pg_class c on c.oid = a.attrelid
    where c.relnamespace in ${ours} and a.atttypid = 'timestamp'::regtype`);
});
