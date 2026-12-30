/**
 * log.js - what happens in the memory, as it happens.
 * The past comes from /api/log/entries, new events from the stream /api/log/stream.
 */
import { API, State, go, fail } from './app.js';
import { t, tn } from './translations.js';
import { $, esc, num, typeMark } from './common.js';

const SOURCES = ['hook', 'mcp', 'memory', 'http'];
const KEEP = 1000;
let events = [], ids = new Set(), stream = null, retry = null, paused = false, source = '', openId = null, loadedFor = null, clearedAt = '';
let entries = new Map();     // id -> entry: an event names entries only by id

const what = e => (e.source === 'http' ? `${e.method} ${e.path}` : t(`act.${e.action}`).replace(/^act\./, ''));

function details(e) {
  const b = e.body || {};
  if (e.source === 'http') return [e.status, `${num(e.duration_ms)} ms`, b.prompt].filter(Boolean).join(' · ');
  const known = affected(e), n = (b.affected || []).length;
  if (known.length === 1) return known[0].description;
  if (known.length) return `${n} ${tn('n.entries', n)}: ${known.map(x => x.description).join('; ')}`;
  return b.query || b.reason || '';
}
const affected = e => (e.body?.affected || []).map(id => entries.get(id)).filter(Boolean);

function info(e) {
  const b = e.body || {};
  return `<div class="more-info">${b.query ? `<p>${esc(b.query)}</p>` : ''}
    ${affected(e).map(x => `<button class="row" data-entry="${esc(x.id)}">${typeMark(x.type)}<span class="text">${esc(x.description)}</span></button>`).join('')}
    <details><summary>${esc(b.reason || t('log.details'))}</summary><pre>${esc(JSON.stringify(e, null, 2))}</pre></details></div>`;
}

function add(list) {
  for (const e of list) if (!ids.has(e.id) && e.ts > clearedAt) { ids.add(e.id); events.push(e); }
  while (events.length > KEEP) ids.delete(events.shift().id);
}

function visible() {
  const q = $('logSearch').value.trim().toLowerCase();
  return events.filter(e => (!e.project || e.project === State.project) &&
    (source ? e.source === source : e.source !== 'http') &&      // page requests only on demand
    (!q || `${what(e)} ${JSON.stringify(e)}`.toLowerCase().includes(q)));
}

function time(ts) {
  const d = new Date(ts), p = n => String(n).padStart(2, '0');
  const day = d.toDateString() === new Date().toDateString() ? '' : `${p(d.getDate())}.${p(d.getMonth() + 1)} `;
  return `${day}${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
}

function render() {
  $('logSources').innerHTML = ['', ...SOURCES].map(s =>
    `<button data-src="${s}" class="${s === source ? 'on' : ''}" ${s && `data-tip="${esc(t(`log.srcTip.${s}`))}"`}>${t(`log.${s || 'all'}`)}</button>`).join('');
  $('logPause').textContent = t(paused ? 'log.resume' : 'log.pause');
  $('logPause').classList.toggle('on', paused);
  const list = visible().reverse();
  $('logRows').innerHTML = !list.length ? `<div class="empty">${t('log.empty')}</div>` :
    `<div class="line head"><span>${t('log.time')}</span><span>${t('log.source')}</span><span>${t('log.what')}</span><span>${t('log.details')}</span></div>` +
    list.map(e => `<button class="line ${e.id === openId ? 'on' : ''}" data-id="${esc(e.id)}"><span class="muted">${time(e.ts)}</span>
      <span class="muted">${t(`log.${e.source}`)}</span><span>${esc(what(e))}</span><span class="muted">${esc(details(e))}</span></button>
      ${e.id === openId ? info(e) : ''}`).join('');
}

const refreshEntries = async () => {
  entries = new Map((await API.get('entries').catch(() => [...entries.values()])).map(e => [e.id, e]));
  if (State.tab === 'log') render();
};

function state(s) {
  $('logState').className = `state ${s}`;
  $('logState').textContent = t(`log.${s}`);
}

function connect() {
  clearTimeout(retry);
  stream?.close();
  state('connecting');
  stream = new EventSource('/api/log/stream');
  stream.onopen = () => state('connected');
  stream.onmessage = m => {
    if (paused) return;
    const e = JSON.parse(m.data);
    add([e]);
    if (e.project === State.project && e.body?.affected?.some(id => !entries.has(id))) refreshEntries();
    if (State.tab === 'log') render();
  };
  stream.onerror = () => { state('disconnected'); stream.close(); stream = null; retry = setTimeout(connect, 4000); };
}

export async function showLog() {
  if (loadedFor !== State.project) { events = []; ids = new Set(); openId = null; clearedAt = ''; loadedFor = State.project; }
  if (!stream) connect(); else state(stream.readyState === EventSource.OPEN ? 'connected' : 'connecting');
  const [past, list] = await Promise.all([API.get('log/entries', { limit: 300 }), API.get('entries')]);
  entries = new Map(list.map(e => [e.id, e]));
  add(past);
  events.sort((a, b) => (a.ts < b.ts ? -1 : 1));
  render();

  $('logSources').onclick = e => { const b = e.target.closest('button'); if (b) { source = b.dataset.src; render(); } };
  $('logSearch').oninput = render;
  $('logPause').onclick = () => { paused = !paused; render(); if (!paused) showLog().catch(fail); };
  $('logClear').onclick = () => { clearedAt = events.at(-1)?.ts || ''; events = []; ids = new Set(); render(); };
  $('logRows').onclick = e => {
    const entry = e.target.closest('[data-entry]')?.dataset.entry;
    if (entry) { go('entries', { id: entry }); return; }
    const id = e.target.closest('button.line')?.dataset.id;
    if (id) { openId = openId === id ? null : id; const y = $('logRows').scrollTop; render(); $('logRows').scrollTop = y; }
  };
  $('logExport').onclick = () => {
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([JSON.stringify(visible(), null, 2)], { type: 'application/json' }));
    a.download = `memory-log-${new Date().toISOString().slice(0, 10)}.json`;
    a.click();
    URL.revokeObjectURL(a.href);
  };
}
