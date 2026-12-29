// Tenant isolation, circles, workers and the public/private boundary. At least two tenants in every scenario.
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { open, helpers } from './harness.mjs';
let db, rows, tx, api, worker, role;
before(async () => { db = await open(); ({ rows, tx, api, worker, role } = helpers(db)); });
after(() => db?.close());

const id = (p, n) => `${p}0000000-0000-7000-8000-${n.padStart(12, '0')}`;
const A = id('a', '1'), B = id('b', '1'), C = id('c', '1');
const admin = id('a', 'a1'), analyst = id('a', 'a2'), viewer = id('a', 'a3'), adminB = id('b', 'b1');
const circle = id('a', 'c0'), contract = id('a', '21'), chunk = id('a', '32'), zSupplies = id('a', '41'), inputTo = id('a', '42'), card = id('a', '61');
const event = id('9', '61');
const denied = { code: '42501' }, fk = { code: '23503' }, check = { code: '23514' };
const n = async (q, table) => (await q(`select count(*)::int as n from ${table}`))[0].n;
const tables = ['documents', 'document_versions', 'document_chunks', 'chunk_embeddings', 'entities', 'entity_aliases', 'entity_global_mappings', 'entity_classifications',
  'taxonomy_terms', 'entity_relationships', 'relationship_evidence', 'tenant_global_matches', 'match_path_steps', 'cards', 'card_entities', 'card_evidence'];

test('no context, no rows', async () => {
  for (const r of ['saarthi_api', 'saarthi_tenant_worker'])
    await role(r, async (q) => { for (const t of tables) assert.equal(await n(q, 'app.' + t), 0, `${r} ${t}`); });
});

test('each tenant sees only itself, in every table', async () => {
  for (const [t, u] of [[A, admin], [B, adminB]])
    await api(t, u, async (q) => { for (const x of tables) assert.deepEqual((await q(`select distinct tenant_id from app.${x} where tenant_id <> $1`, [t])), [], x); });
  await api(A, admin, async (q) => { for (const x of tables) assert.ok(await n(q, 'app.' + x) > 0, `${x} should have data for A`); });
});

test('a signed-in user who names another tenant gets nothing and can write nothing', async () => {
  await api(B, admin, async (q) => { for (const t of tables) assert.equal(await n(q, 'app.' + t), 0, t); });
  await assert.rejects(api(B, admin, (q) => q(`insert into app.entities (entity_type_code, name) values ('product','x')`)), denied);
  await assert.rejects(api(B, admin, (q) => q(`insert into app.tenant_members values ($1,$2,'admin')`, [B, admin])), denied);
});

test('a disabled member loses access at once', () => api(A, admin, async (q) => assert.equal(await n(q, 'app.entities'), 0),
  (q) => q(`update app.tenant_members set status = 'disabled' where user_id = $1`, [admin])));

test('rows cannot be written into, moved to, or linked with another tenant', async () => {
  await assert.rejects(api(A, admin, (q) => q(`insert into app.entities (tenant_id, entity_type_code, name) values ($1,'product','x')`, [B])), denied);
  await assert.rejects(api(A, admin, (q) => q(`update app.entities set tenant_id = $1 where name = 'Bromine'`, [B])), denied);
  // Even the owner, who bypasses RLS, is stopped by the composite keys. Each of the three links on its own.
  const [b1, b2, b3] = [id('b', '11'), id('b', '12'), id('b', '10')];
  for (const [s, o, c] of [[id('a', '11'), b2, b3], [b1, id('a', '12'), b3], [b1, b2, id('a', '10')]])
    await assert.rejects(tx({}, (q) => q(`insert into app.entity_relationships (tenant_id, relationship_type_code, subject_entity_id, object_entity_id, counterparty_entity_id)
      values ($1,'supplies',$2,$3,$4)`, [B, s, o, c])), fk);
});

test('leaked platform keys read nothing', async () => {
  for (const r of ['service_role', 'authenticated', 'anon'])
    for (const t of ['app.entities', 'global.documents', 'ops.jobs']) await assert.rejects(role(r, (q) => q(`select * from ${t}`)), denied);
});

test('the public and private sides cannot cross', async () => {
  await assert.rejects(role('saarthi_ingest', (q) => q('select * from app.entities')), denied);
  await assert.rejects(role('saarthi_curator', (q) => q('select * from app.entities')), denied);
  for (const sql of [`insert into global.entities (entity_type_code, canonical_name) values ('product','secret')`,
    `insert into global.entity_aliases (entity_id, alias) values ('${id('9', '12')}','RM-CL-01')`, `update global.events set title = 'x'`]) {
    await assert.rejects(worker(A, (q) => q(sql)), denied);
    await assert.rejects(api(A, admin, (q) => q(sql)), denied);
  }
  await assert.rejects(role('saarthi_dispatcher', (q) => q('select name from app.tenants')), denied);
});

test('the pipeline proposes public facts; it cannot confirm them itself', async () => {
  await assert.rejects(role('saarthi_ingest', (q) => q(`insert into global.entities (entity_type_code, canonical_name, status) values ('product','x','confirmed')`)), denied);
  await assert.rejects(role('saarthi_ingest', (q) => q(`update global.events set status = 'retracted'`)), denied);
  await assert.rejects(role('saarthi_ingest', (q) => q(`insert into global.entity_aliases (entity_id, alias, is_verified) values ($1,'x',true)`, [id('9', '12')])), denied);
});

test('a worker reaches only the tenant whose job it holds', async () => {
  await worker(A, async (q) => assert.deepEqual(await q('select distinct tenant_id from app.entities'), [{ tenant_id: A }]));
  // Holding A's job but switching the context to B, the bug this layer exists for
  await worker(A, async (q) => { await q(`select set_config('app.tenant_id',$1,true)`, [B]); assert.equal(await n(q, 'app.entities'), 0); });
  await tx({ role: 'saarthi_tenant_worker', ctx: { tenant_id: A } }, async (q) => assert.equal(await n(q, 'app.entities'), 0));   // no job at all
  await worker(A, async (q) => { await q(`select set_config('app.job_token','wrong',true)`); assert.equal(await n(q, 'app.entities'), 0); });
});

test('context ends with the transaction, so a pooled connection carries nothing over', async () => {
  await tx({ role: 'saarthi_api', ctx: { tenant_id: A, user_id: admin }, keep: true }, (q) => q('select 1'));
  assert.equal((await rows('select app.current_tenant_id() as t'))[0].t, null);
});

test('a restricted document hides everything derived from it', async () => {
  const see = (user) => api(A, user, async (q) => ({
    doc: await n(q, 'app.documents'), ver: await n(q, 'app.document_versions'), chunk: await n(q, 'app.document_chunks'), vec: await n(q, 'app.chunk_embeddings'),
    rel: (await q('select id from app.entity_relationships where id = $1', [zSupplies])).length,
    ev: (await q('select 1 from app.relationship_evidence where relationship_id = $1', [zSupplies])).length,
    match: await n(q, 'app.tenant_global_matches'), steps: await n(q, 'app.match_path_steps'),
    card: await n(q, 'app.cards'), cardEv: await n(q, 'app.card_evidence'),
    found: (await q(`select * from app.search_chunks('chlorine', '[0.9,0.1,0,0]', $1)`, [id('9', 'e0')])).length }));
  assert.deepEqual(await see(admin), { doc: 1, ver: 1, chunk: 1, vec: 1, rel: 1, ev: 1, match: 3, steps: 6, card: 1, cardEv: 8, found: 1 });
  const nothing = { doc: 0, ver: 0, chunk: 0, vec: 0, rel: 0, ev: 0, match: 0, steps: 0, card: 0, cardEv: 0, found: 0 };
  assert.deepEqual(await see(analyst), nothing);
  assert.deepEqual(await see(viewer), nothing);
  await api(A, analyst, async (q) => assert.equal(await n(q, 'app.entity_relationships'), 2));     // the unrestricted facts remain
});

test('changing a restriction reaches the finished card, both ways', async () => {
  const cards = (setup) => api(A, viewer, (q) => n(q, 'app.cards'), setup);
  assert.equal(await cards((q) => q('update app.documents set circle_id = null where id = $1', [contract])), 1);
  // and restricting an ordinary entity afterwards hides the card again
  assert.equal(await cards(async (q) => {
    await q('update app.documents set circle_id = null where id = $1', [contract]);
    await q('update app.entities set circle_id = $1 where id = $2', [circle, id('a', '14')]);
  }), 0);
});

test('a client cannot lift a restriction by writing the computed column', () => api(A, admin, async (q) => {
  await q(`update app.entity_relationships set required_circle_ids = '{}' where id = $1`, [zSupplies]);
  assert.deepEqual((await q('select required_circle_ids as r from app.entity_relationships where id = $1', [zSupplies]))[0].r, [circle]);
}));

test('a card needs every circle its evidence needs, not just one', () => api(A, admin, async (q) => assert.equal(await n(q, 'app.cards'), 0), async (q) => {
  const [c2] = await q(`insert into app.circles (tenant_id, name) values ($1,'M&A') returning id`, [A]);
  await q('update app.entities set circle_id = $1 where id = $2', [c2.id, id('a', '14')]);
}));

test('context given to the model restricts the card even when it is not cited', () => tx({}, async (q) => {
  const [k] = await q(`insert into app.cards (tenant_id, kind, title, summary, body, severity) values ($1,'internal_insight','t','s','b',2) returning id`, [A]);
  await q(`insert into app.card_evidence (tenant_id, card_id, usage, chunk_id) values ($1,$2,'context',$3)`, [A, k.id, chunk]);
  assert.deepEqual((await q('select required_circle_ids as r from app.cards where id = $1', [k.id]))[0].r, [circle]);
}));

test('someone outside the circle cannot cite what they cannot read', () => assert.rejects(api(A, analyst, (q) =>
  q(`insert into app.relationship_evidence (relationship_id, chunk_id, quote) values ($1,$2,'annual demand')`, [inputTo, chunk])), check));

test('roles: viewers read published cards only, and change nothing', async () => {
  const open = (q) => q('update app.documents set circle_id = null where id = $1', [contract]);
  await api(A, viewer, async (q) => assert.equal(await n(q, 'app.cards'), 0), async (q) => { await open(q); await q(`update app.cards set status = 'draft'`); });
  await assert.rejects(api(A, viewer, (q) => q(`insert into app.entities (entity_type_code, name) values ('product','x')`)), denied);
  await api(A, viewer, async (q) => assert.equal((await q(`delete from app.entity_aliases returning 1`)).length, 0));
  await api(A, viewer, async (q) => assert.equal((await q(`update app.tenant_members set role = 'admin' returning 1`)).length, 0));
});

test('roles: only admins manage circles and read the audit log', async () => {
  await assert.rejects(api(A, analyst, (q) => q('insert into app.circle_members (circle_id, user_id) values ($1,$2)', [circle, analyst])), denied);
  await assert.rejects(api(A, analyst, (q) => q(`insert into app.circles (name) values ('Mine')`)), denied);
  await api(A, analyst, async (q) => assert.equal((await q('delete from app.circle_members returning 1')).length, 0));
  await api(A, analyst, async (q) => assert.equal(await n(q, 'ops.audit_log'), 0));
  await api(A, admin, async (q) => assert.deepEqual(await q('select distinct tenant_id from ops.audit_log'), [{ tenant_id: A }]));
  await assert.rejects(api(A, admin, (q) => q('delete from ops.audit_log')), denied);
});

test('AI proposes, people decide, and decisions carry the real name', async () => {
  const propose = (status) => worker(A, async (q) => {
    const [r] = await q(`insert into app.entity_relationships (relationship_type_code, subject_entity_id, object_entity_id, status, confirmed_by) values ('manufactures',$1,$2,$3,$4) returning id`,
      [id('a', '10'), id('a', '13'), status, status === 'confirmed' ? admin : null]);
    await q(`insert into app.relationship_evidence (relationship_id, chunk_id, quote) values ($1,$2,'annual demand')`, [r.id, chunk]);
  });
  await propose('proposed');
  await assert.rejects(propose('confirmed'), denied);
  await assert.rejects(worker(A, (q) => q(`update app.entity_relationships set status = 'confirmed'`)), denied);
  await assert.rejects(worker(A, (q) => q(`update app.cards set status = 'published'`)), denied);
  await api(A, admin, async (q) => {
    await q(`update app.entity_relationships set status = 'proposed', confirmed_by = null where id = $1`, [inputTo]);
    await q(`update app.entity_relationships set status = 'confirmed', confirmed_by = $1 where id = $2`, [adminB, inputTo]);
    assert.equal((await q('select confirmed_by from app.entity_relationships where id = $1', [inputTo]))[0].confirmed_by, admin);
  });
  await assert.rejects(api(A, admin, (q) => q(`insert into app.relationship_evidence (relationship_id, stated_by, quote) values ($1,$2,'said so')`, [inputTo, analyst])), denied);
});

test('confirming an AI proposal was recorded and closed its queue item', async () => {
  const [r] = await rows(`select r.status, r.confirmed_by, i.status as item, i.resolution, i.resolved_by from app.entity_relationships r
    join ops.review_items i on i.subject_id = r.id where r.id = $1`, [zSupplies]);
  assert.deepEqual(r, { status: 'confirmed', confirmed_by: admin, item: 'resolved', resolution: 'approved', resolved_by: admin });
});

test('file paths must sit under the tenant folder', () => assert.rejects(api(A, admin, (q) => q(`insert into app.document_versions (document_id, version_no, is_current, raw_object_key, raw_sha256)
  values ($1,2,false,$2,$3)`, [contract, B + '/raw/x.pdf', 'a'.repeat(64)])), check));

test('offboarding removes one tenant completely and nothing else', () => tx({}, async (q) => {
  await q('delete from app.tenants where id = $1', [A]);
  for (const t of tables) assert.equal((await q(`select count(*)::int as n from app.${t} where tenant_id = $1`, [A]))[0].n, 0, t);
  assert.equal((await q('select count(*)::int as n from app.tenant_global_matches where tenant_id = $1', [C]))[0].n, 1);
  assert.equal(await n(q, 'global.events'), 1);
}));
