import { createHash } from 'node:crypto';
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = dirname(fileURLToPath(import.meta.url));
const failures = [];
const fail = (msg) => failures.push(msg);
const eq = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const assert = (cond, msg) => { if (!cond) fail(msg); };
const readText = (f) => readFileSync(join(root, f), 'utf8');
const readJson = (f) => {
  try { return JSON.parse(readText(f)); }
  catch (e) { fail('JSON parse failed: ' + f + ': ' + e.message); return null; }
};

const allFiles = readdirSync(root).filter((f) => statSync(join(root, f)).isFile()).sort();
const jsonFiles = allFiles.filter((f) => f.endsWith('.json'));
const parsed = new Map();
for (const f of jsonFiles) parsed.set(f, readJson(f));

// ---- 1. manifest.sha256 ----
const manifestName = 'manifest.sha256';
const manifestEntries = new Map();
if (!allFiles.includes(manifestName)) fail('missing manifest.sha256');
else {
  const lines = readText(manifestName).split(/\r?\n/).filter(Boolean);
  for (const line of lines) {
    const m = line.match(/^([0-9a-f]{64})  (.+)$/);
    if (!m) { fail('malformed manifest line: ' + line); continue; }
    if (manifestEntries.has(m[2])) fail('duplicate manifest entry: ' + m[2]);
    manifestEntries.set(m[2], m[1]);
  }
  const expected = allFiles.filter((f) => f !== manifestName);
  for (const f of expected) {
    const actual = createHash('sha256').update(readFileSync(join(root, f))).digest('hex');
    if (!manifestEntries.has(f)) fail('missing from manifest: ' + f);
    else if (manifestEntries.get(f) !== actual) fail('sha256 mismatch: ' + f);
  }
  for (const f of manifestEntries.keys()) {
    if (!expected.includes(f)) fail('manifest entry without file: ' + f);
  }
}

// ---- 2. expectations reference completeness ----
const exp = parsed.get('expectations.json');
const referenced = new Set();
const ref = (f) => {
  referenced.add(f);
  if (!allFiles.includes(f)) fail('expectations references missing file: ' + f);
};
if (exp) {
  assert(exp.contract_version === '2026-12-31.2', 'contract_version must be 2026-12-31.2');
  assert(exp.schema_version === 2, 'schema_version must be 2');
  assert(exp.history_write_owner && exp.history_write_owner.decision === 'server_detail_get_is_single_owner', 'history_write_owner decision missing');
  assert(exp.idempotency && exp.idempotency.header === 'Idempotency-Key', 'idempotency rules missing');
  for (const e of exp.errors || []) ref(e.file);
  for (const e of exp.pagination || []) ref(e.file);
  for (const e of exp.responses || []) ref(e.file);
  for (const e of exp.batch_delete.fixtures || []) ref(e.file);
  ref(exp.batch_delete.error_fixture);
  for (const e of exp.jobs || []) ref(e.file);
  for (const e of exp.search || []) ref(e.file);
  for (const f of jsonFiles.filter((x) => x !== 'expectations.json')) {
    if (!referenced.has(f)) fail('fixture not referenced in expectations.json: ' + f);
  }
}

// ---- 3. error fixtures and recovery classes ----
function parseErrorEnvelope(fx) {
  const status = fx.http_status;
  const headers = fx.headers || {};
  const body = fx.body || {};
  const legacyTop = body.code !== undefined && body.msg !== undefined;
  const nested = body.error && typeof body.error === 'object' ? body.error : null;
  const code = legacyTop ? body.code : (nested ? nested.status : null);
  const machine = nested ? nested.code : null;
  const message = legacyTop ? body.msg : (nested ? nested.message : (typeof body.detail === 'string' ? body.detail : null));
  const retryable = nested && typeof nested.retryable === 'boolean' ? nested.retryable : false;
  let retrySeconds = nested && nested.retry_after_seconds !== undefined && nested.retry_after_seconds !== null ? nested.retry_after_seconds : null;
  if (retrySeconds === null && headers['Retry-After'] !== undefined) {
    const parsed = Number(headers['Retry-After']);
    if (Number.isFinite(parsed)) retrySeconds = parsed;
  }
  return { status, headers, body, legacyTop, nested, code, machine, message, retryable, retrySeconds };
}
function classifyRecovery(err) {
  if (err.code === 0) return 'none';
  if (err.status === 401) return 'reauth';
  if (err.status === 403) return 'permission';
  if (err.status === 404) return 'not_found';
  if (err.status === 409) return 'conflict';
  if (err.status === 400 || err.status === 422) return 'validation';
  if ((err.status === 429 || err.status === 503 || err.status === 504) && err.retryable === true && err.retrySeconds !== null) return 'retry_wait';
  if (err.status === 429 || err.status >= 500) return 'retry_later';
  return 'validation';
}
for (const e of (exp && exp.errors) || []) {
  const fx = parsed.get(e.file);
  if (!fx) continue;
  assert(fx.http_status === e.http_status, e.file + ': http_status mismatch');
  const err = parseErrorEnvelope(fx);
  assert(fx.headers && typeof fx.headers === 'object', e.file + ': headers object required');
  if (e.legacy_top_level_present) {
    assert(err.legacyTop, e.file + ': top-level code/msg required');
    assert(err.body.code === e.business_code, e.file + ': business_code mismatch');
    assert(err.body.msg === e.display_message, e.file + ': top-level msg mismatch');
    assert(err.body.data === null, e.file + ': error body data must be null');
  } else {
    assert(!err.legacyTop, e.file + ': top-level envelope should be absent in legacy shape');
    if (e.business_code !== null) assert(err.body.code === e.business_code, e.file + ': unexpected business_code');
  }
  if (e.nested_error_present) {
    assert(err.nested !== null, e.file + ': error object required');
    assert(err.nested.status === e.http_status, e.file + ': error.status mismatch');
    if (e.machine_code !== null) assert(err.nested.code === e.machine_code, e.file + ': machine code mismatch');
    if (!e.legacy_top_level_present && e.display_message !== null) {
      assert(err.nested.message === e.display_message, e.file + ': error.message mismatch');
    }
    assert(err.nested.retryable === e.retryable, e.file + ': error.retryable mismatch');
  } else {
    assert(err.nested === null, e.file + ': error object should be absent in legacy shape');
    assert(e.retryable === false, e.file + ': legacy shape expected retryable false');
  }
  if (e.retry_after_seconds !== null) {
    assert(err.nested && err.nested.retry_after_seconds === e.retry_after_seconds, e.file + ': error.retry_after_seconds mismatch');
    assert(err.nested && err.nested.retry_after_at === e.retry_after_at, e.file + ': error.retry_after_at mismatch');
  }
  if (e.retry_after_header !== null) {
    assert(String(fx.headers['Retry-After']) === String(e.retry_after_header), e.file + ': Retry-After header mismatch');
    assert(Number(fx.headers['Retry-After']) === e.retry_after_seconds, e.file + ': Retry-After header must equal retry_after_seconds');
  } else {
    assert(fx.headers['Retry-After'] === undefined, e.file + ': unexpected Retry-After header');
  }
  if (e.details_path) {
    assert(err.nested && err.nested.details !== null && err.nested.details !== undefined, e.file + ': error.details required');
  }
  assert(exp.recovery_classes[e.recovery_class] !== undefined, e.file + ': unknown recovery_class ' + e.recovery_class);
  const derived = classifyRecovery(err);
  assert(derived === e.recovery_class, e.file + ': recovery_class expected ' + e.recovery_class + ' derived ' + derived);
  assert(err.retryable === e.retryable, e.file + ': effective retryable mismatch');
  if (e.retry_after_seconds !== null) assert(err.retrySeconds === e.retry_after_seconds, e.file + ': effective retry_after mismatch');
  if (e.auto_retry_get) assert(e.retryable === true, e.file + ': auto_retry_get requires retryable=true');
  assert(e.auto_retry_write === false, e.file + ': writes must never auto retry');
}

// ---- 4. pagination ----
for (const e of (exp && exp.pagination) || []) {
  const body = parsed.get(e.file);
  if (!body) continue;
  const meta = e.meta_path.split('.').reduce((o, k) => (o == null ? o : o[k]), body);
  assert(meta && typeof meta === 'object', e.file + ': meta object missing');
  for (const key of ['total_scope', 'total', 'count', 'limit', 'offset', 'has_more']) {
    assert(meta[key] === e[key], e.file + ': meta.' + key + ' mismatch (expected ' + e[key] + ', got ' + (meta && meta[key]) + ')');
  }
  if (e.as_of) assert(meta.as_of === e.as_of, e.file + ': meta.as_of mismatch');
  if (e.sort) assert(meta.sort === e.sort, e.file + ': meta.sort mismatch');
  const data = e.data_path.split('.').reduce((o, k) => (o == null ? o : o[k]), body);
  assert(Array.isArray(data), e.file + ': data array missing');
  assert(meta.count === data.length, e.file + ': meta.count must equal data length');
  assert(eq(data.map((x) => x.article_id), e.expected_ids), e.file + ': expected_ids mismatch');
  assert(meta.total_scope === 'exact' || meta.total_scope === 'lower_bound', e.file + ': invalid total_scope');
  if (meta.total_scope === 'exact') {
    const expectedHasMore = meta.offset + meta.count < meta.total;
    assert(meta.has_more === expectedHasMore, e.file + ': has_more formula mismatch');
  } else {
    assert(meta.has_more === true || meta.offset + meta.count >= meta.total, e.file + ': conservative has_more violated');
  }
  if (e.assertions && e.assertions.body_field_absent_on_list) {
    for (const row of data) assert(row.content === undefined && row.raw_content === undefined, e.file + ': list must not include full content');
  }
}

// ---- 5. responses ----
for (const e of (exp && exp.responses) || []) {
  const body = parsed.get(e.file);
  if (!body) continue;
  const data = e.data_path.split('.').reduce((o, k) => (o == null ? o : o[k]), body);
  assert(data && data.article_id === e.assertions.article_id, e.file + ': article_id mismatch');
  assert(data.is_favorite === e.assertions.is_favorite, e.file + ': is_favorite mismatch');
  assert(typeof data.content === 'string' && data.content.length > 0, e.file + ': content expected for detail');
  assert(typeof data.body_html === 'string', e.file + ': body_html expected');
}

// ---- 6. search ----
for (const e of (exp && exp.search) || []) {
  const body = parsed.get(e.file);
  if (!body) continue;
  const data = e.data_path.split('.').reduce((o, k) => (o == null ? o : o[k]), body);
  for (const key of ['mode', 'semantic_status', 'fallback_reason', 'fallback_message', 'truncated', 'semantic_candidates_truncated', 'total_scope', 'has_more', 'total', 'count']) {
    assert(data[key] === e[key], e.file + ': data.' + key + ' mismatch (expected ' + JSON.stringify(e[key]) + ', got ' + JSON.stringify(data[key]) + ')');
  }
  assert(['ok', 'fallback', 'not_requested'].includes(data.semantic_status), e.file + ': invalid semantic_status');
  const rendered = (data.groups || []).reduce((n, g) => n + (g.items ? g.items.length : 0), 0);
  assert(rendered === data.count, e.file + ': data.count must equal rendered items');
  if (data.total_scope === 'exact') {
    assert(data.has_more === (data.count < data.total), e.file + ': exact search has_more mismatch');
  } else {
    assert(data.truncated === true || data.has_more === true, e.file + ': lower_bound should be conservative');
  }
  for (const [key, val] of Object.entries(e.embedding_coverage || {})) {
    assert(data.embedding_coverage && data.embedding_coverage[key] === val, e.file + ': embedding_coverage.' + key + ' mismatch');
  }
  assert(data.embedding_coverage && typeof data.embedding_coverage.coverage === 'number', e.file + ': embedding_coverage.coverage number required');
  for (const [key, val] of Object.entries(e.semantic || {})) {
    assert(data.semantic && data.semantic[key] === val, e.file + ': semantic.' + key + ' mismatch');
  }
  if (e.retrieval_present) {
    const found = [];
    for (const g of data.groups || []) for (const it of g.items || []) if (it.retrieval) found.push(it.retrieval);
    const uniqueFound = [...new Set(found)].sort();
    assert(eq(uniqueFound, [...new Set(e.retrieval_present)].sort()), e.file + ': retrieval markers mismatch');
  }
  if (data.semantic_status === 'fallback') {
    assert(data.semantic && data.semantic.fallback_code === e.fallback_reason, e.file + ': semantic.fallback_code must equal fallback_reason');
  }
}

// ---- 7. batch delete ----
if (exp) {
  const fixtures = exp.batch_delete.fixtures;
  let successData = null;
  for (const e of fixtures) {
    const body = parsed.get(e.file);
    if (!body) continue;
    const data = body.data;
    const ex = e.expected;
    for (const key of ['requested_count', 'unique_count', 'removed_count', 'not_removed_count', 'failed_count', 'favorite_total']) {
      assert(data[key] === ex[key], e.file + ': data.' + key + ' mismatch');
    }
    assert(data.idempotent_replay === e.idempotent_replay, e.file + ': idempotent_replay mismatch');
    assert(data.results.length === data.unique_count, e.file + ': results length must equal unique_count');
    assert(eq(data.results.map((r) => r.status), ex.result_statuses), e.file + ': result statuses mismatch');
    assert(eq(data.results.filter((r) => r.removed === true).map((r) => r.article_id), ex.removed_article_ids), e.file + ': removed_article_ids mismatch');
    assert(eq(data.results.filter((r) => r.removed === false).map((r) => r.article_id), ex.not_removed_article_ids), e.file + ': not_removed_article_ids mismatch');
    assert(data.results.reduce((n, r) => n + r.removed_count, 0) === data.removed_count, e.file + ': sum results.removed_count mismatch');
    assert(data.removed_count + data.not_removed_count === data.unique_count, e.file + ': removed+not_removed != unique');
    assert(body.meta && body.meta.favorite_total === data.favorite_total, e.file + ': meta.favorite_total mismatch');
    assert(body.meta && body.meta.count === data.results.length, e.file + ': meta.count mismatch');
    for (const r of data.results) {
      assert(['removed', 'already_absent', 'invalid', 'failed'].includes(r.status), e.file + ': invalid item status ' + r.status);
      assert(r.removed === (r.status === 'removed'), e.file + ': removed flag inconsistent with status ' + r.status);
      assert(r.removed === true ? (r.code === null && r.retryable === false) : (typeof r.code === 'string' && r.retryable === false), e.file + ': item code/retryable inconsistent');
    }
    if (e.replay_of) {
      assert(successData !== null, e.file + ': replay must follow success fixture');
      assert(eq(data.results, successData.data.results), e.file + ': replay results must equal original');
      assert(data.removed_count === successData.data.removed_count && data.favorite_total === successData.data.favorite_total, e.file + ': replay counts must equal original');
    } else {
      successData = body;
    }
  }
  assert(exp.batch_delete.error_fixture === 'batch-delete-error-503.json', 'batch error fixture mapping mismatch');
}

// ---- 8. jobs ----
function deriveJobViewState(job) {
  const status = job && job.status;
  if (status === 'cancelled') return 'cancelled';
  if (status === 'failed') return 'failed';
  if (status === 'partial' || (status === 'succeeded' && job.partial === true)) return 'partial';
  if (status === 'succeeded' && job.degraded === true) return 'degraded';
  if (status === 'succeeded') return 'succeeded';
  const cat = job && job.error_category;
  const pausedByFields = status === 'queued' && (
    ['budget', 'circuit_open', 'kill_switch'].includes(cat) ||
    (job.recovery && job.recovery.paused === true) ||
    (job.retry_after_seconds !== null && job.retry_after_seconds !== undefined && job.retry_after_seconds > 0 && !!cat)
  );
  if (pausedByFields) return 'paused';
  if (status === 'queued') return 'queued';
  if (status === 'running') return 'running';
  return 'unknown';
}
let submitJobId = null;
for (const e of (exp && exp.jobs) || []) {
  const body = parsed.get(e.file);
  if (!body) continue;
  const data = body.data;
  assert(data.id === undefined ? false : typeof data.id === 'string', e.file + ': data.id required');
  assert(data.status === e.source_status, e.file + ': source_status mismatch');
  assert(data.status !== 'paused', e.file + ': paused must never be persisted in status');
  assert(['queued', 'running', 'succeeded', 'failed', 'cancelled'].includes(data.status), e.file + ': status outside frozen legacy set');
  assert(data.partial === e.expected_partial, e.file + ': partial flag mismatch');
  assert(data.degraded === e.expected_degraded, e.file + ': degraded flag mismatch');
  assert(data.error_category === e.expected_error_category, e.file + ': error_category mismatch');
  assert((data.retry_after_seconds ?? null) === e.expected_retry_after_seconds, e.file + ': retry_after_seconds mismatch');
  const rec = data.recovery;
  assert(rec && typeof rec === 'object', e.file + ': data.recovery required');
  for (const [k, v] of Object.entries(e.expected_recovery)) {
    assert(rec[k] === v, e.file + ': recovery.' + k + ' mismatch (expected ' + JSON.stringify(v) + ', got ' + JSON.stringify(rec[k]) + ')');
  }
  const view = deriveJobViewState(data);
  assert(view === e.expected_view_state, e.file + ': expected_view_state ' + e.expected_view_state + ' derived ' + view);
  assert(exp.derive_job_view_state_rules.length === 9, 'derive_job_view_state_rules must have 9 rules');
  if (e.expected_view_state === 'paused') {
    assert(data.status === 'queued', e.file + ': paused view requires status queued');
    assert(['budget', 'circuit_open'].includes(data.error_category), e.file + ': paused fixture needs budget/circuit_open category');
  }
  if (e.expected_idempotent_replay !== undefined) {
    assert(data.idempotent_replay === e.expected_idempotent_replay, e.file + ': idempotent_replay mismatch');
  }
  if (e.file === 'jobs-submit-accepted.json') submitJobId = data.id;
  if (e.file === 'jobs-submit-replay.json') {
    assert(data.id === submitJobId, e.file + ': replay must return same job_id as accepted submission');
    assert(data.idempotent_replay === true, e.file + ': replay idempotent_replay must be true');
  }
  const safeText = JSON.stringify(data);
  for (const bad of ['Traceback', 'sk-secret', 'LLMCircuitOpen', 'LLMBudgetExceeded']) {
    assert(!safeText.includes(bad), e.file + ': internal/provider detail leaked: ' + bad);
  }
}
if (exp) {
  assert(exp.jobs.some((j) => j.expected_view_state === 'paused'), 'jobs must cover paused');
  for (const state of ['queued', 'running', 'succeeded', 'partial', 'degraded', 'paused', 'failed', 'cancelled']) {
    assert(exp.jobs.some((j) => j.expected_view_state === state), 'jobs must cover view_state ' + state);
  }
}

// ---- 9. result ----
const summary = {
  ok: failures.length === 0,
  files: allFiles.length,
  json_files: jsonFiles.length,
  manifest_entries: manifestEntries.size,
  errors_checked: (exp && exp.errors || []).length,
  pagination_checked: (exp && exp.pagination || []).length,
  search_checked: (exp && exp.search || []).length,
  batch_checked: (exp && exp.batch_delete.fixtures || []).length,
  jobs_checked: (exp && exp.jobs || []).length,
  history_owner: exp && exp.history_write_owner && exp.history_write_owner.owner
};
if (failures.length) {
  process.stderr.write('VERIFY FAILED (' + failures.length + ' issue(s))\n');
  for (const f of failures) process.stderr.write(' - ' + f + '\n');
  process.exit(1);
}
process.stdout.write(JSON.stringify(summary, null, 2) + '\n');
process.stdout.write('ALL CHECKS PASSED\n');
