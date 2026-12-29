// Evidence, licensing, deduplication, matching, search and the job queue.
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { open, helpers } from './harness.mjs';
let db, rows, tx, api, worker, role;
before(async () => { db = await open(); ({ rows, tx, api, worker, role } = helpers(db)); });
after(() => db?.close());

const id = (p, n) => `${p}0000000-0000-7000-8000-${n.padStart(12, '0')}`;
const A = id('a', '1'), B = id('b', '1'), C = id('c', '1'), admin = id('a', 'a1');
const event = id('9', '61'), model = id('9', 'e0'), src = id('9', '1');
const check = { code: '23514' }, fk = { code: '23503' }, unique = { code: '23505' };
const names = { [id('a', '12')]: 'Chlorine', [id('a', '13')]: 'Bromine', [id('a', '14')]: 'Customer X', [id('c', '12')]: 'Chlorine' };
const match = (tenant, setup) => worker(tenant, async (q) => (await q('select * from app.match_event($1) order by depth', [event]))
  .map((r) => [names[r.exposed_entity_id], r.match_basis, r.depth, Number(r.score)]), setup);

test('one event, three tenants, three results', async () => {
  assert.deepEqual(await match(A), [['Chlorine', 'supplier_and_product', 0, 1], ['Bromine', 'supplier_and_product', 1, 0.8], ['Customer X', 'supplier_and_product', 2, 0.64]]);
  assert.deepEqual(await match(B), []);
  assert.deepEqual(await match(C), [['Chlorine', 'product', 0, 0.3]]);
});

test('the stored path explains the exposure step by step', async () => {
  assert.deepEqual((await rows(`select r.relationship_type_code as t from app.match_path_steps s
    join app.tenant_global_matches m on m.tenant_id = s.tenant_id and m.id = s.match_id and m.exposed_entity_id = $1
    join app.entity_relationships r on r.tenant_id = s.tenant_id and r.id = s.relationship_id order by s.step_no`, [id('a', '14')])).map((r) => r.t), ['supplies', 'input_to', 'supplies']);
});

test('only confirmed, current knowledge creates exposure', async () => {
  for (const sql of [`update app.entity_relationships set status = 'proposed' where id = '${id('a', '41')}'`,
    `update app.entity_relationships set valid_to = current_date - 1 where id = '${id('a', '41')}'`,
    `update app.entity_global_mappings set status = 'proposed' where tenant_id = '${A}'`,
    `update global.events set status = 'retracted'`]) assert.deepEqual(await match(A, (q) => q(sql)), [], sql);
  assert.deepEqual((await match(A, (q) => q(`update app.entity_relationships set status = 'expired' where id = '${id('a', '42')}'`))).map((r) => r[0]), ['Chlorine']);
});

test('a loop in the value chain terminates', async () => {
  assert.equal((await match(A, (q) => q(`insert into app.entity_relationships (tenant_id, relationship_type_code, subject_entity_id, object_entity_id, status, confirmed_by)
    values ($1,'input_to',$2,$3,'confirmed',$4)`, [A, id('a', '13'), id('a', '12'), admin]).then(() =>
    q(`insert into app.relationship_evidence (tenant_id, relationship_id, stated_by, quote) select $1, id, $2, 'recycled' from app.entity_relationships where subject_entity_id = $3 and relationship_type_code = 'input_to'`, [A, admin, id('a', '13')])))).length, 3);
});

test('events reach a tenant through a merged public entity', async () => {
  assert.equal((await match(A, async (q) => {
    const [g] = await q(`insert into global.entities (entity_type_code, canonical_name, status) values ('company','Supplier Z Limited','confirmed') returning id`);
    await q(`update global.entities set status = 'merged', merged_into_id = $1 where id = $2`, [g.id, id('9', '11')]);
  })).length, 3);
});

test('recording matches twice adds nothing', () => worker(A, async (q) => assert.equal((await q('select app.record_matches($1) as n', [event]))[0].n, 0)));

test('syndicated copies do not count as independent sources', () => tx({}, async (q) => {
  await q(`update global.events set status = 'proposed', reliability_grade = null`);
  await q('delete from global.event_evidence where id = $1', [id('9', '73')]);                 // drop the official notice
  assert.equal((await q('select independent_sources::int as n from global.event_support'))[0].n, 1);
  assert.equal((await q('select global.auto_confirm_event($1) as ok', [event]))[0].ok, false);
  await q('update global.documents set duplicate_of_document_id = null');                      // had it been independent
  assert.equal((await q('select global.auto_confirm_event($1) as ok', [event]))[0].ok, true);
}));

test('a contradicting source blocks automatic confirmation', () => tx({}, async (q) => {
  await q(`update global.events set status = 'proposed'`);
  await q(`update global.event_evidence set stance = 'contradicts' where id = $1`, [id('9', '71')]);
  assert.equal((await q('select global.auto_confirm_event($1) as ok', [event]))[0].ok, false);
}));

test('facts without evidence do not commit', async () => {
  await assert.rejects(role('saarthi_ingest', (q) => q(`insert into global.events (event_type_code, title, summary, confidence, dedup_key) values ('price_change','t','s',0.5,'k')`)), check);
  await assert.rejects(api(A, admin, (q) => q(`insert into app.entity_relationships (relationship_type_code, subject_entity_id, object_entity_id) values ('manufactures',$1,$2)`, [id('a', '10'), id('a', '13')])), check);
  await assert.rejects(worker(A, (q) => q(`insert into app.cards (kind, title, summary, body, severity) values ('internal_insight','t','s','b',1)`)), check);
});

test('invented quotes are refused; spacing differences are not', async () => {
  const cite = (quote) => tx({}, (q) => q(`update global.event_evidence set quote = $1 where id = $2`, [quote, id('9', '71')]));
  await assert.rejects(cite('has permanently closed its plant'), check);
  await cite('suspended   chlorine\nproduction');
  await assert.rejects(tx({}, (q) => q(`update app.card_evidence set quote = 'covering 95% of annual demand' where chunk_id is not null`)), check);
});

test('a card resting only on internal links cannot be published', () => assert.rejects(tx({}, async (q) => {
  await q(`update app.cards set status = 'draft'`);
  await q('delete from app.card_evidence where event_evidence_id is not null or chunk_id is not null');
  await q(`update app.cards set status = 'published'`);
}), check));

test('the ontology is enforced', async () => {
  const rel = (type, s, o, c = null) => api(A, admin, (q) => q(`insert into app.entity_relationships (relationship_type_code, subject_entity_id, object_entity_id, counterparty_entity_id) values ($1,$2,$3,$4)`, [type, s, o, c]));
  await assert.rejects(rel('buys', id('a', '10'), id('a', '12')), /canonical form "supplies"/);
  await assert.rejects(rel('supplies', id('a', '11'), id('a', '12')), /needs a counterparty/);
  await assert.rejects(rel('input_to', id('a', '11'), id('a', '12')), /company cannot "input_to" product/);
  await assert.rejects(rel('halted_manufacturing', id('a', '11'), id('a', '12')), fk);
  await assert.rejects(api(A, admin, (q) => q(`insert into core.event_types values ('mine','supply','x','x','{}',1,null)`)), { code: '42501' });
});

test('restricted licences cannot enter global, and excerpt-only sources cannot store full text', async () => {
  const doc = (lic, full) => tx({}, async (q) => (await q(`insert into global.documents (source_id, canonical_url, license_code, allows_full_text) values ($1,'https://x.example/' || $2,$2,$3) returning id`, [src, lic, full]))[0].id);
  for (const lic of ['tenant_licensed', 'tenant_owned', 'unknown']) await assert.rejects(doc(lic, lic !== 'unknown'), fk);
  await assert.rejects(tx({}, (q) => q(`insert into global.documents (source_id, canonical_url, license_code, allows_global, allows_full_text) values ($1,'https://x.example/p','tenant_licensed',false,true)`, [src])), check);
  await assert.rejects(doc('public_web_excerpt', true), fk);
  await doc('public_web_excerpt', false);
  // Tightening a licence is refused while the full text is still stored
  await assert.rejects(tx({}, (q) => q(`update global.documents set license_code = 'public_web_excerpt', allows_full_text = false where id = $1`, [id('9', '21')])), check);
});

test('documents and versions deduplicate; a changed article keeps its history', async () => {
  const add = (body, no) => tx({}, async (q) => {
    await q(`update global.document_versions set is_current = false where document_id = $1`, [id('9', '21')]);
    await q(`insert into global.document_versions (document_id, allows_full_text, version_no, title, raw_object_key, raw_sha256, clean_text, clean_sha256)
      values ($1,true,$2,'t','k',encode(sha256('r'),'hex'),$3::text,encode(sha256(convert_to($3::text,'UTF8')),'hex'))`, [id('9', '21'), no, body]);
    return (await q(`select count(*)::int as n from global.document_versions where document_id = $1`, [id('9', '21')]))[0].n;
  });
  await assert.rejects(add('Supplier Z has suspended chlorine production for 30 days because of regulatory inspections.', 2), unique);
  assert.equal(await add('Correction: production is suspended for 45 days.', 2), 2);
  await assert.rejects(role('saarthi_ingest', (q) => q(`insert into global.documents (source_id, canonical_url, license_code, allows_full_text) values ($1,'https://chemnews.example/z-chlorine','platform_licensed',true)`, [src])), unique);
});

test('embeddings: any dimension the registry allows, never a mismatch, two models side by side', () => tx({}, async (q) => {
  const [m] = await q(`insert into core.embedding_models (provider, model_name, dimensions) values ('example','other',3) returning id`);
  await q(`insert into global.chunk_embeddings (chunk_id, embedding_model_id, dimensions, embedding) values ($1,$2,3,'[1,0,0]')`, [id('9', '41'), m.id]);
  await q('savepoint s');
  await assert.rejects(q(`insert into global.chunk_embeddings (chunk_id, embedding_model_id, dimensions, embedding) values ($1,$2,3,'[1,0]')`, [id('9', '43'), m.id]), check);
  await q('rollback to s');
  await assert.rejects(q(`insert into global.chunk_embeddings (chunk_id, embedding_model_id, dimensions, embedding) values ($1,$2,2,'[1,0]')`, [id('9', '43'), m.id]), fk);
  await q('rollback to s');
}));

test('hybrid search uses the vector index, and the current text only', () => tx({}, async (q) => {
  await q('select global.create_embedding_index($1)', [model]);
  const hit = (await q(`select * from global.search_chunks('chlorine inspections','[0.9,0.1,0,0]',$1)`, [model]));
  assert.equal(hit[0].chunk_id, id('9', '41'));
  assert.ok(!hit.some((h) => h.chunk_id === id('9', '42')));                                   // the syndicated copy is left out
  assert.equal((await q(`select * from global.search_chunks('pending inspection', null, null)`)).length, 1);   // keyword only
  await q('set local enable_seqscan = off'); await q('set local enable_sort = off');
  const plan = (await q(`explain select chunk_id from global.chunk_embeddings where embedding_model_id = '${model}'
    order by embedding::extensions.halfvec(4) operator(extensions.<=>) '[1,0,0,0]'::extensions.halfvec(4) limit 5`)).map((r) => r['QUERY PLAN']).join('\n');
  assert.match(plan, /hnsw/);
}));

test('the queue: idempotent, exclusive, fenced, and it gives up', async () => {
  assert.equal((await role('saarthi_dispatcher', (q) => q('select ops.fan_out_event($1) as n', [event])))[0].n, 0);     // already queued once
  await role('saarthi_tenant_worker', async (q) => {
    const claim = async (t) => (await q(`select * from ops.claim_job($1, array['q'])`, [t]))[0];
    const finish = async (j, t, e = null) => (await q('select ops.finish_job($1,$2,$3) as ok', [j, t, e]))[0].ok;
    const j1 = await claim('w1');
    assert.equal(await claim('w2'), undefined);
    assert.equal(await finish(j1.id, 'someone-else'), false);
    assert.equal(await finish(j1.id, 'w1', 'llm_timeout'), true);
    assert.equal(await claim('w2'), undefined);                                                 // backing off
    await q(`update ops.jobs set run_after = now() where id = $1`, [j1.id]);
    await claim('w3');
    await q(`update ops.jobs set leased_until = now() - interval '1 second' where id = $1`, [j1.id]);   // crash on the last attempt
    assert.equal(await claim('w4'), undefined);
    assert.equal((await q('select status from ops.jobs where id = $1', [j1.id]))[0].status, 'dead');
  }, (q) => q(`insert into ops.jobs (tenant_id, kind, idempotency_key, max_attempts) values ($1,'q','k',2)`, [A]));
});

test('the same recipe on the same input succeeds only once', () => assert.rejects(tx({}, (q) => q(`insert into ops.processing_runs
  (processing_version_id, input_kind, input_id, input_sha256, status) select processing_version_id, input_kind, input_id, input_sha256, 'succeeded'
  from ops.processing_runs where tenant_id is null`)), unique));

test('a card traces back to the original file', async () => {
  const r = await rows(`select distinct gv.raw_object_key as public_file, pv.model_name, pv.prompt_version
    from app.cards k join app.card_evidence ce on ce.tenant_id = k.tenant_id and ce.card_id = k.id
    join global.event_evidence ee on ee.id = ce.event_evidence_id join global.document_chunks gc on gc.id = ee.chunk_id
    join global.document_versions gv on gv.id = gc.document_version_id
    join ops.processing_runs pr on pr.id = k.run_id join ops.processing_versions pv on pv.id = pr.processing_version_id`);
  assert.deepEqual(r, [{ public_file: 'global/chemnews/z.html', model_name: 'toy-llm', prompt_version: 'brief-v1' }]);
});
