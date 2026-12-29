// Loads the migrations and the walkthrough into real Postgres 17 (PGlite, in-process).
import { readFile, readdir } from 'node:fs/promises';
import { PGlite } from '@electric-sql/pglite';
import { vector } from '@electric-sql/pglite/vector';
import { pg_trgm } from '@electric-sql/pglite/contrib/pg_trgm';

const root = new URL('../', import.meta.url);
export async function open() {
  const db = new PGlite({ extensions: { vector, pg_trgm } });
  // Hosted platforms ship roles like these; create them so the revokes are exercised.
  await db.exec('create role anon nologin; create role authenticated nologin; create role service_role nologin bypassrls;');
  for (const f of (await readdir(new URL('migrations/', root))).sort()) await db.exec(await readFile(new URL('migrations/' + f, root), 'utf8'));
  await db.exec(await readFile(new URL('examples/supplier_z_walkthrough.sql', root), 'utf8'));
  return db;
}

const undo = new Error('undo');
export function helpers(db) {
  const rows = async (sql, params) => (await db.query(sql, params)).rows;
  // One transaction, rolled back unless keep. setup runs as owner first; commit-time checks are forced at the end.
  async function tx({ role, ctx = {}, setup, keep = false }, fn) {
    let out;
    try {
      await db.transaction(async (t) => {
        const q = async (sql, params) => (await t.query(sql, params)).rows;
        if (setup) await setup(q);
        for (const [k, v] of Object.entries(ctx)) await q('select set_config($1, $2, true)', ['app.' + k, v]);
        if (role) await t.exec(`set local role ${role}`);
        out = await fn(q);
        await t.exec('set constraints all immediate');
        if (!keep) throw undo;
      });
    } catch (e) { if (e !== undo) throw e; }
    return out;
  }
  const api = (tenant, user, fn, setup) => tx({ role: 'saarthi_api', ctx: { tenant_id: tenant, user_id: user }, setup }, fn);
  // A worker holding a live lease on a job of this tenant
  const worker = (tenant, fn, setup) => tx({ role: 'saarthi_tenant_worker', setup: async (q) => {
    if (setup) await setup(q);
    const [j] = await q(`insert into ops.jobs (tenant_id, kind, idempotency_key, status, attempts, lease_token, leased_until)
      values ($1,'test','lease','running',1,'lease-token', now() + interval '5 minutes') returning id`, [tenant]);
    await q(`select ops.enter_job($1,'lease-token')`, [j.id]);
  } }, fn);
  const role = (name, fn, setup) => tx({ role: name, setup }, fn);
  return { rows, tx, api, worker, role };
}
