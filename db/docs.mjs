// Generates docs/table-dictionary.md and docs/erd.md from the migrated database, so they cannot disagree with the SQL.
// Run: npm run docs
import { readFile, readdir, writeFile, mkdir } from 'node:fs/promises';
import { PGlite } from '@electric-sql/pglite';
import { vector } from '@electric-sql/pglite/vector';
import { pg_trgm } from '@electric-sql/pglite/contrib/pg_trgm';

const db = new PGlite({ extensions: { vector, pg_trgm } });
for (const f of (await readdir(new URL('migrations/', import.meta.url))).sort()) await db.exec(await readFile(new URL('migrations/' + f, import.meta.url), 'utf8'));
const rows = async (sql) => (await db.query(sql)).rows;
const schemas = ['core', 'global', 'app', 'ops'];
const inOurs = `in ('core'::regnamespace,'global'::regnamespace,'app'::regnamespace,'ops'::regnamespace)`;

const tables = await rows(`select c.oid::int as oid, c.relnamespace::regnamespace::text as schema, c.relname as name, c.relkind as kind, obj_description(c.oid) as about
  from pg_class c where c.relnamespace ${inOurs} and c.relkind in ('r','v') order by c.oid`);
const cols = await rows(`select a.attrelid::int as oid, a.attnum as n, a.attname as name, format_type(a.atttypid, a.atttypmod) as type, a.attnotnull as nn,
  pg_get_expr(d.adbin, d.adrelid) as def, a.attidentity <> '' as ident, a.attgenerated <> '' as gen, col_description(a.attrelid, a.attnum) as about
  from pg_attribute a join pg_class c on c.oid = a.attrelid left join pg_attrdef d on d.adrelid = a.attrelid and d.adnum = a.attnum
  where c.relnamespace ${inOurs} and c.relkind in ('r','v') and a.attnum > 0 and not a.attisdropped order by a.attrelid, a.attnum`);
const cons = await rows(`select conrelid::int as oid, contype as t, conname as name, conkey as key, confrelid::int as ref, confkey as refkey, confrelid::regclass::text as reft, pg_get_constraintdef(oid) as def
  from pg_constraint where connamespace ${inOurs} and contype in ('p','f','u','c') and conrelid <> 0 order by oid`);
const idx = await rows(`select i.indrelid::int as oid, i.indexrelid::regclass::text as name, pg_get_indexdef(i.indexrelid) as def, i.indisunique as uniq, i.indpred is not null as part, (i.indkey::int2[])::int[] as key,
  exists (select 1 from pg_constraint k where k.conindid = i.indexrelid and k.contype in ('p','u')) as fromcon from pg_index i join pg_class c on c.oid = i.indrelid where c.relnamespace ${inOurs} order by 2`);
const pols = await rows(`select polrelid::int as oid, polname as name, polpermissive as perm, polcmd as cmd, array(select rolname from pg_roles r where r.oid = any(polroles) order by 1) as roles from pg_policy order by polname`);
const grants = await rows(`select c.oid::int as oid, r.rolname as role, concat_ws(', ', case when has_table_privilege(r.oid,c.oid,'select') then 'read' when has_any_column_privilege(r.oid,c.oid,'select') then 'read (some columns)' end,
  case when has_table_privilege(r.oid,c.oid,'insert') then 'insert' end, case when has_table_privilege(r.oid,c.oid,'update') then 'update' when has_any_column_privilege(r.oid,c.oid,'update') then 'update (some columns)' end,
  case when has_table_privilege(r.oid,c.oid,'delete') then 'delete' end) as can from pg_class c, pg_roles r where c.relnamespace ${inOurs} and c.relkind in ('r','v') and r.rolname like 'saarthi%' order by 2`);
const trg = await rows(`select tgrelid::int as oid, tgname as name, tgfoid::regproc::text as fn from pg_trigger where not tgisinternal order by 2`);

const of = (list, oid) => list.filter((x) => x.oid === oid);
const colName = (oid, n) => cols.find((c) => c.oid === oid && c.n === n)?.name;
const esc = (s) => String(s ?? '').replaceAll('|', '\\|').replaceAll('\n', ' ');
const shorten = (s) => s.replaceAll('extensions.', '').replaceAll('::text', '').replaceAll('::regconfig', '');
const cmd = { '*': 'all', r: 'read', a: 'insert', w: 'update', d: 'delete' };
const full = (t) => `${t.schema}.${t.name}`;
const byOid = Object.fromEntries(tables.map((t) => [t.oid, t]));

// ---------------------------------------------------------------- dictionary
let out = `# SAARTHI table dictionary\n\nGenerated from the migrations by \`npm run docs\` in \`db/\`. Do not edit by hand.\n
How to read it:
- **Key** column: PK is primary key, FK is foreign key (with its target).
- **Child of tenant** tables have \`tenant_id\` first in every key, so rows cannot reference another tenant.
- **Access** combines grants and row-level security. A service needs both. Restrictive policies must all pass; permissive ones let a row in.\n\n## Contents\n`;
for (const s of schemas) out += `\n**${s}**: ` + tables.filter((t) => t.schema === s).map((t) => `[${t.name}](#${s}${t.name.replaceAll('.', '')})`).join(', ') + '\n';
for (const s of schemas) {
  out += `\n# Schema \`${s}\`\n`;
  for (const t of tables.filter((x) => x.schema === s)) {
    const c = of(cons, t.oid), used = cons.filter((x) => x.t === 'f' && x.ref === t.oid && x.oid !== t.oid);
    out += `\n<a id="${s}${t.name}"></a>\n## ${full(t)}${t.kind === 'v' ? ' (view)' : ''}\n\n**Why it exists:** ${t.about}\n\n`;
    if (t.kind === 'r') out += `**Used by:** ${[...new Set(used.map((x) => full(byOid[x.oid])))].join(', ') || 'nothing references it'}\n\n`;
    out += `| Column | Type | Nullable | Default | Key | Notes |\n|---|---|---|---|---|---|\n`;
    for (const k of of(cols, t.oid)) {
      const key = [c.some((x) => x.t === 'p' && x.key.includes(k.n)) && 'PK',
        ...c.filter((x) => x.t === 'f' && x.key.includes(k.n) && !(k.name === 'tenant_id' && x.key.length > 1)).map((x) => `FK ${x.reft}.${colName(x.ref, x.refkey[x.key.indexOf(k.n)])}`)].filter(Boolean).join('; ');
      out += `| ${k.name} | ${esc(shorten(k.type))} | ${t.kind === 'v' ? '' : k.nn ? 'No' : 'Yes'} | ${k.ident ? 'identity' : k.gen ? 'generated' : k.def ? '`' + esc(shorten(k.def)) + '`' : ''} | ${key} | ${esc(k.about)} |\n`;
    }
    const multi = c.filter((x) => x.t === 'f' && x.key.length > 1);
    if (multi.length) out += `\n**Composite foreign keys:** ` + multi.map((x) => `\`${esc(x.def.replace('FOREIGN KEY ', ''))}\``).join('; ') + '\n';
    const rules = c.filter((x) => x.t === 'u' || x.t === 'c');
    if (rules.length) out += `\n**Constraints:**\n` + rules.map((x) => `- \`${esc(shorten(x.def))}\``).join('\n') + '\n';
    const ix = of(idx, t.oid).filter((x) => !x.fromcon);
    if (ix.length) out += `\n**Indexes** (besides keys):\n` + ix.map((x) => `- \`${esc(shorten(x.def.replace(/^CREATE (UNIQUE )?INDEX \S+ ON \S+ /, (m, u) => u || '')))}\``).join('\n') + '\n';
    const tr = of(trg, t.oid);
    if (tr.length) out += `\n**Triggers:** ` + tr.map((x) => `${x.name} (\`${x.fn}\`)`).join(', ') + '\n';
    out += `\n**Access:** ` + (of(grants, t.oid).filter((g) => g.can).map((g) => `\`${g.role}\` ${g.can}`).join('; ') || 'no service role') + '\n';
    const ps = of(pols, t.oid);
    if (ps.length) out += `\n**Row-level security:** ` + ps.map((p) => `${p.name} (${p.perm ? 'permissive' : 'restrictive'}, ${cmd[p.cmd]})`).join(', ') + '\n';
  }
}

// ---------------------------------------------------------------- ERD
const type = (s) => shorten(s).replace(/\(.*\)/, '').replace('timestamp with time zone', 'timestamptz').replace('double precision', 'float8').replaceAll('core.', '').replaceAll('[]', '_array').replaceAll(' ', '_');
const ent = (t) => `${t.schema}_${t.name}`;
function relations(filter) {
  const seen = new Map();
  for (const f of cons.filter((x) => x.t === 'f' && byOid[x.oid] && byOid[x.ref] && filter(byOid[x.oid], byOid[x.ref]))) {
    const own = f.key.filter((n) => colName(f.oid, n) !== 'tenant_id');
    const k = f.key.map((n) => colName(f.oid, n)).filter((n) => n !== 'tenant_id' || f.key.length === 1);
    const uniq = idx.some((i) => i.oid === f.oid && i.uniq && !i.part && i.key.length <= f.key.length && i.key.every((n) => f.key.includes(n)));
    const optional = own.some((n) => !cols.find((c) => c.oid === f.oid && c.n === n).nn);
    const id = f.oid + ':' + f.ref; const label = k.join('+');
    if (!seen.has(id)) seen.set(id, []);
    seen.get(id).push(`  ${ent(byOid[f.ref])} ${optional ? '|o' : '||'}--${uniq ? 'o|' : 'o{'} ${ent(byOid[f.oid])} : "${label}"`);
  }
  return [...new Set([...seen.values()].flat())];
}
function box(t, keysOnly = false) {
  const c = of(cons, t.oid);
  const lines = of(cols, t.oid).map((k) => {
    const pk = c.some((x) => x.t === 'p' && x.key.includes(k.n)), fk = c.some((x) => x.t === 'f' && x.key.includes(k.n)), uk = c.some((x) => x.t === 'u' && x.key.length === 1 && x.key[0] === k.n);
    const tag = [pk && 'PK', fk && 'FK', uk && 'UK'].filter(Boolean).join(', ');
    return keysOnly && !tag ? null : `    ${type(k.type)} ${k.name}${tag ? ' ' + tag : ''}`;
  }).filter(Boolean);
  return `  ${ent(t)} {\n${lines.join('\n')}\n  }`;
}
const diagram = (title, note, list, filter, keysOnly) => `\n## ${title}\n\n${note}\n\n\`\`\`mermaid\nerDiagram\n${relations(filter).join('\n')}\n${list.map((t) => box(t, keysOnly)).join('\n')}\n\`\`\`\n`;
const T = tables.filter((t) => t.kind === 'r');
const pick = (s, names) => T.filter((t) => t.schema === s && names.includes(t.name));
const within = (list) => (a, b) => list.includes(a) && list.includes(b);
const groups = [
  ['App 1: tenancy and circles', 'Who belongs to which tenant, and who may see restricted information.', ['tenants', 'tenant_members', 'circles', 'circle_members']],
  ['App 2: private documents', 'A document has versions, a version has chunks, a chunk has one vector per model.', ['tenant_sources', 'documents', 'document_versions', 'document_chunks', 'chunk_embeddings', 'extraction_outputs', 'entity_mentions', 'circles']],
  ['App 3: entities and relationships', 'The business graph, its taxonomy and its evidence.', ['entities', 'entity_aliases', 'entity_global_mappings', 'taxonomy_terms', 'entity_classifications', 'entity_relationships', 'relationship_evidence', 'circles']],
  ['App 4: matches and cards', 'Tenant-specific results and everything they rest on.', ['tenant_global_matches', 'match_path_steps', 'cards', 'card_entities', 'card_evidence', 'card_reviews', 'entity_relationships']],
];
let erd = `# SAARTHI entity relationship diagrams\n\nGenerated from the migrations by \`npm run docs\` in \`db/\`. Do not edit by hand. The diagrams are Mermaid, so they render on GitHub and in most Markdown viewers.\n
Reading the lines: \`||--o{\` is one-to-many, \`||--o|\` is one-to-one (or none), and \`|o\` means the reference is optional. Tables whose primary key is made of two references, such as \`global.event_entities\`, are the many-to-many links. Every \`app\` table also belongs to \`app.tenants\` through \`tenant_id\`; those lines are left out to keep the diagrams readable.\n`;
for (const [s, title, note] of [['core', 'Core', 'The controlled vocabulary and platform rules.'], ['global', 'Global', 'Public documents on one side, public entities and events on the other, joined by evidence.']]) {
  const l = T.filter((t) => t.schema === s); erd += diagram(title, note, l, within(l));
}
for (const [title, note, names] of groups) { const l = pick('app', names); const noTenant = within(l); erd += diagram(title, note, l, (a, b) => noTenant(a, b) && (b.name !== 'tenants' || title.includes('tenancy'))); }
{ const l = T.filter((t) => t.schema === 'ops'); erd += diagram('Operations', '`review_items.subject_id` and `processing_runs.input_id` point at different tables depending on their kind, so they are not foreign keys.', l, within(l)); }
{ // cross-schema: only business tables, keys only
  const cross = (a, b) => (a.schema === 'app' && b.schema === 'global') || (a.schema === 'global' && b.schema === 'global' && ['event_evidence', 'event_entities'].includes(a.name)) ||
    (a.schema === 'app' && b.schema === 'app' && ['card_evidence', 'entity_global_mappings', 'relationship_evidence', 'tenant_global_matches', 'match_path_steps'].includes(a.name) && b.name !== 'tenants');
  const involved = new Set(cons.filter((x) => x.t === 'f' && byOid[x.oid] && byOid[x.ref] && cross(byOid[x.oid], byOid[x.ref])).flatMap((x) => [x.oid, x.ref]));
  erd += diagram('Cross-schema integration', 'Where private knowledge meets public knowledge. Every line between the two sides starts in `app` and ends in `global`, never the reverse. Only key columns are shown.', T.filter((t) => involved.has(t.oid)), cross, true);
}
await mkdir(new URL('../docs/', import.meta.url), { recursive: true });
await writeFile(new URL('../docs/table-dictionary.md', import.meta.url), out);
await writeFile(new URL('../docs/erd.md', import.meta.url), erd);
console.log(`${T.length} tables, ${cols.length} columns, ${cons.filter((c) => c.t === 'f').length} foreign keys, ${pols.length} policies`);
await db.close();
