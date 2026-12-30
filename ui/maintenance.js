/**
 * maintenance.js - the daily upkeep by hand: check first, then apply.
 */
import { API, fail, refreshBadge } from './app.js';
import { t, tn } from './translations.js';
import { $, esc, num, pct } from './common.js';

const JOBS = [
  { id: 'decay', op: 'decay', button: 'mt.check' },
  { id: 'dedup', op: 'deduplicate', button: 'mt.check' },
  { id: 'lint', op: 'lint', button: 'mt.check' },
  { id: 'wiki', op: 'render_wiki', button: 'mt.run' },
];
const SHOWN = 8;

const rows = list => `<ul>${list.slice(0, SHOWN).map(([a, b]) => `<li><span>${esc(a)}</span><span>${esc(b)}</span></li>`).join('')}</ul>` +
  (list.length > SHOWN ? `<span class="muted">${t('mt.more', { n: num(list.length - SHOWN) })}</span>` : '');
const found = (n, key, list = [], canApply = false) => (!n ? t('mt.nothing') :
  `<b>${num(n)}</b> ${tn(key, n)}${rows(list)}${canApply ? `<br><button class="btn main" data-apply>${t('mt.apply')}</button>` : ''}`);

/** The answer of the server in words; `applied` means the change was written. */
const REPORT = {
  decay(r, applied) {
    const n = applied ? r.changed_count : r.would_change;
    return found(n, applied ? 'mt.decayDone' : 'mt.decayFound',
      (r.changes || []).map(c => [c.description, `${pct(c.old)} → ${pct(c.new)}`]), !applied);
  },
  dedup: (r, applied) => (applied ? found(r.superseded_count || r.merged_count, 'mt.dedupDone')
    : found(r.clusters_found, 'mt.dedupFound', (r.cluster_details || []).map(c =>
      [c.descriptions?.[0], `×${c.cluster_size}`]), true)),
  lint(r) {
    const list = Object.keys(r).filter(k => Array.isArray(r[k])).flatMap(k =>
      r[k].map(x => [x.description || x.id || `${x.entry_a} = ${x.entry_b}`, t(`lint.${k}`)]));
    return found(r.summary?.total_issues ?? list.length, 'mt.lintFound', list);
  },
  wiki: () => t('mt.wikiDone'),
};

async function run(job, apply) {
  const box = $(`job-${job.id}`), out = box.querySelector('.result');
  box.querySelectorAll('button').forEach(b => { b.disabled = true; });
  out.classList.remove('hidden');
  out.textContent = t('common.loading');
  try {
    out.innerHTML = REPORT[job.id](await API.post(`ops/${job.op}`, { dry_run: !apply }), apply);
    if (apply) refreshBadge();
  } catch (err) { out.classList.add('hidden'); fail(err); }
  box.querySelectorAll('button').forEach(b => { b.disabled = false; });
}

export function showMaintenance() {
  const page = $('tab-maintenance');
  page.innerHTML = `<p class="muted" style="margin-bottom:14px">${t('mt.note')}</p><div class="card" style="padding:0">
    ${JOBS.map(j => `<div class="job" id="job-${j.id}"><div class="job-top">
      <div><b>${t(`mt.${j.id}`)}</b><p>${t(`mt.${j.id}Text`)}</p></div>
      <button class="btn" data-run="${j.id}">${t(j.button)}</button></div>
      <div class="result hidden"></div></div>`).join('')}</div>`;
  page.onclick = e => {
    const btn = e.target.closest('button');
    if (!btn) return;
    const id = btn.dataset.run || btn.closest('.job').id.slice(4);
    run(JOBS.find(j => j.id === id), 'apply' in btn.dataset);
  };
}
