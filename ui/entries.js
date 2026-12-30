/**
 * entries.js - all entries: search on the left, the full entry on the right.
 */
import { API, State, go, toast, fail } from './app.js';
import { t, tn } from './translations.js';
import { local, translationState, translateEntry, translationClick } from './translate.js';
import { $, TYPES, translationNote, esc, num, pct, typeMark, typeName, statusMark, trust, isLive, isArchived, shortFile, ago, fullDate } from './common.js';

const PAGE = 60;
const REJECTED = 0.25;     // the lowest reliability, see core/decay.py
let all = [], found = [], limit = PAGE, openId = null, loadedFor = null;

const byId = id => all.find(e => e.id === id || e.id.startsWith(id));

// ── List ─────────────────────────────────────────────────────────────────────
function filter() {
  const q = $('entrySearch').value.trim().toLowerCase();
  const type = $('entryType').value, status = $('entryStatus').value, sort = $('entrySort').value;
  const inStatus = e => !status || (status === 'live' ? isLive(e) : status === 'archived' ? isArchived(e) : e.status === status);
  const words = e => [e.description, e.cause, e.fix, e.task, ...(e.decisions || []), ...(e.tried || [])];
  const text = e => [e.id, ...words(e), ...words(local(e)), ...(e.files || []), ...(e.tags || [])].join('\n').toLowerCase();
  const fits = q.startsWith('#') ? e => (e.tags || []).some(x => x.toLowerCase() === q.slice(1))
    : e => q.split(/\s+/).every(w => text(e).includes(w));
  found = all.filter(e => (!type || e.type === type) && inStatus(e) && (!q || fits(e)));
  if (sort === 'trust') found.sort((a, b) => (b.confidence ?? 0) - (a.confidence ?? 0));
  if (sort === 'used') found.sort((a, b) => (b.usage_count || 0) - (a.usage_count || 0));
  limit = PAGE;
  $('entryClear').classList.toggle('hidden', !q && !type && status === 'live');
  renderList();
}

function renderList() {
  $('entryCount').textContent = `${num(found.length)} ${tn('n.entries', found.length)}`;
  $('entryList').innerHTML = found.slice(0, limit).map(e => `
    <button class="item ${e.id === openId ? 'on' : ''}" data-id="${esc(e.id)}">
      <span class="title">${esc(local(e).description)}</span>
      <span class="meta">${typeMark(e.type)}${statusMark(e)}<span class="file">${esc(shortFile(e.files?.[0]))}</span>
        ${trust(e.confidence)}<span>${ago(e.timestamp)}</span></span>
    </button>`).join('') + (found.length > limit ? `<button class="btn more" data-more>${t('home.all')}</button>` : '')
    || `<div class="empty">${t('entries.none')}</div>`;
}

// ── One entry ────────────────────────────────────────────────────────────────
export function entryBody(e) {
  const field = (key, html) => (html ? `<div class="field"><span>${t(key)}</span>${html}</div>` : '');
  const text = s => (s ? `<p>${esc(s)}</p>` : '');
  const bullets = a => (a?.length ? `<ul>${a.map(x => `<li>${esc(x)}</li>`).join('')}</ul>` : '');
  return field('detail.cause', text(e.cause)) + field('detail.fix', text(e.fix)) +
    field('detail.tried', bullets(e.tried)) + field('detail.decisions', bullets(e.decisions)) +
    field('detail.files', (e.files || []).map(f => `<button class="link" data-file="${esc(f)}"><code>${esc(f)}</code></button>`).join(''));
}

function links(key, ids) {
  ids = [ids].flat().filter(Boolean);
  return ids.length ? `<div class="field"><span>${t(key)}</span>${ids.map(id =>
    `<button class="link" data-id="${esc(id)}">${esc(local(byId(id))?.description || id)}</button>`).join('')}</div>` : '';
}

function renderDetail() {
  const box = $('entryDetail'), e = openId && local(byId(openId));
  if (!e) { box.innerHTML = `<div class="empty">${t('entries.pick')}</div>`; return; }
  const pinned = (e.tags || []).includes('pinned');
  const code = a => (a?.length ? `<code>${a.map(esc).join(', ')}</code>` : '');
  const plain = (key, html) => (html ? `<div class="field"><span>${t(key)}</span>${html}</div>` : '');
  const act = (name, label, cls = '', tip = '') => `<button class="btn ${cls}" data-act="${name}" ${tip && `data-tip="${esc(tip)}"`}>${label}</button>`;
  box.innerHTML = `
    <div class="head">${typeMark(e.type)}${statusMark(e)}${trust(e.confidence)}
      ${e.usage_count ? `<span>${t('detail.usedTimes', { n: e.usage_count })}</span>` : ''}</div>
    <h3>${esc(e.description)}</h3>
    <div class="head"><span>${fullDate(e.timestamp)}</span><code>${esc(e.id.slice(0, 8))}</code>
      ${e.branch ? `<code>${esc(e.branch)}${e.commit ? ` @ ${esc(e.commit.slice(0, 7))}` : ''}</code>` : ''}</div>
    ${translationNote(translationState(e.id))}
    ${entryBody(e)}
    ${plain('detail.functions', code(e.functions))}
    ${plain('detail.task', e.task ? `<p>${esc(e.task)}</p>` : '')}
    ${plain('detail.tests', code(e.test_ids))}
    ${links('detail.dependsOn', e.depends_on)}${links('detail.requiredBy', e.required_by)}
    ${links('detail.supersedes', e.supersedes)}${links('detail.supersededBy', e.superseded_by)}
    ${links('detail.summarizes', e.summarizes)}
    <div class="field"><span>${t('detail.tags')}</span><div class="chips">
      ${(e.tags || []).map(x => `<button class="chip" data-tag="${esc(x)}">${esc(x)}</button>`).join('')}
      <input id="newTag" placeholder="${esc(t('detail.addTag'))}"></div></div>
    <div class="actions">
      ${act('pin', t(pinned ? 'detail.unpin' : 'detail.pin'), pinned ? 'on' : '', t('detail.pinTip'))}
      ${e.type === 'rule' ? act('scope', t(e.scope === 'topic' ? 'detail.always' : 'detail.topic')) : ''}
      ${act('correct', t('detail.correct'))}${act('wrong', t('detail.wrong'), '', t('detail.archiveTip'))}
      ${e.status === 'active' ? act('superseded', t('detail.replaced')) : act('active', t('detail.restore'))}
    </div>`;
}

/** Ask for the translation of the open entry, unless the reader has already moved on. */
function translateOpen() {
  const id = openId;
  if (!id) return;
  setTimeout(async () => {
    if (openId !== id || !(await translateEntry(id))) return;
    renderList();
    if (openId !== id) return;
    const box = $('entryDetail'), y = box.scrollTop, tag = $('newTag')?.value;
    renderDetail();
    box.scrollTop = y;
    if (tag) { $('newTag').value = tag; $('newTag').focus(); }
  }, 300);
}

function openEntry(id) {
  openId = byId(id)?.id || null;
  document.querySelectorAll('#entryList .item').forEach(el => el.classList.toggle('on', el.dataset.id === openId));
  renderDetail();
  $('entryDetail').scrollTop = 0;
  translateOpen();
  document.querySelector('#entryList .item.on')?.scrollIntoView({ block: 'nearest' });
}

async function change(body) {
  await API.patch(`entry/${openId}`, body);
  const fresh = await API.get(`entry/${openId}`);
  all[all.findIndex(e => e.id === openId)] = fresh;
  found = found.map(e => (e.id === openId ? fresh : e));
  renderList(); renderDetail();
  toast(t('detail.saved'));
}

function act(name) {
  const e = byId(openId);
  const body = {
    pin: { pinned: !(e.tags || []).includes('pinned') },
    scope: { scope: e.scope === 'topic' ? 'always' : 'topic' },
    correct: { confidence: Math.min(1, (e.confidence ?? 0.5) + 0.15) },
    wrong: { confidence: REJECTED },
    superseded: { status: 'superseded' },
    active: { status: 'active' },
  }[name];
  change(body).catch(fail);
}

export async function showEntries(want) {
  $('entryType').innerHTML = `<option value="">${t('entries.allTypes')}</option>` +
    TYPES.map(x => `<option value="${x}">${esc(typeName(x))}</option>`).join('');
  all = await API.get('entries');
  if (loadedFor !== State.project || want) {
    $('entrySearch').value = want?.q || '';
    $('entryType').value = want?.type || '';
    $('entryStatus').value = want?.id ? '' : 'live';
    if (loadedFor !== State.project) openId = null;
    loadedFor = State.project;
  }
  filter();
  openEntry(want?.id || openId || found[0]?.id || '');

  $('entrySearch').oninput = filter;
  $('entryType').onchange = $('entryStatus').onchange = $('entrySort').onchange = filter;
  $('entryClear').onclick = () => { $('entrySearch').value = $('entryType').value = ''; $('entryStatus').value = 'live'; filter(); };
  $('entryList').onclick = e => {
    if (e.target.closest('[data-more]')) { limit += 200; renderList(); return; }
    const item = e.target.closest('[data-id]');
    if (item) openEntry(item.dataset.id);
  };
  $('entryDetail').onclick = e => {
    const b = e.target.closest('button'), d = b?.dataset || {};
    if (translationClick(b, openId)) { renderList(); renderDetail(); translateOpen(); }
    else if (d.id) openEntry(d.id);
    else if (d.file) go('files', { file: d.file });
    else if (d.tag) { $('entrySearch').value = `#${d.tag}`; filter(); }
    else if (d.act) act(d.act);
  };
  $('entryDetail').onkeydown = e => {
    const tag = e.target.id === 'newTag' && e.key === 'Enter' && e.target.value.trim();
    if (tag) change({ tags: [...new Set([...(byId(openId).tags || []), tag])] }).catch(fail);
  };
}
