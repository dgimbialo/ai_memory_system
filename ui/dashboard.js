/**
 * dashboard.js - the first page: is all well, what needs a decision, what is known.
 */
import { API, go, fail } from './app.js';
import { t, tn } from './translations.js';
import { local } from './translate.js';
import { $, TYPES, esc, num, pct, compact, typeMark, typeName, isLive, shortFile, ago } from './common.js';

const CHANNELS = ['session', 'prompt', 'file', 'query', 'get'];
const NOISE_MIN = 5;     // shown at least this often without any use
// Tags the system sets for itself: they say nothing about the project.
const SERVICE = new Set(['agent', 'auto', 'merged', 'deduplicated', 'archived', 'pinned', 'durable', 'carded', 'card',
  'unstable', 'session-summary', 'native-memory', 'high-confidence', ...TYPES]);
let days = 30;

const count = (list, keys) => {
  const m = new Map();
  for (const e of list) for (const k of keys(e)) m.set(k, (m.get(k) || 0) + 1);
  return [...m].sort((a, b) => b[1] - a[1]);
};
const none = () => `<div class="empty">${t('home.none')}</div>`;

function hello(entries, use, conflicts) {
  const times = use.channels.reduce((s, c) => s + c.times, 0);
  const noise = use.noise.filter(x => x.shown >= NOISE_MIN);
  const todo = [];
  if (conflicts) todo.push(`<div class="todo"><span><b>${conflicts}</b> ${tn('home.conflicts', conflicts)}</span>
    <button class="btn main" data-go="conflicts">${t('home.conflictsBtn')}</button></div>`);
  if (noise.length) todo.push(`<div class="todo"><span><b>${noise.length}</b> ${tn('home.noise', noise.length)}</span>
    <button class="btn" data-noise>${t('home.noiseBtn')}</button></div>`);
  const [title, text] = !entries.length ? ['home.emptyTitle', 'home.emptyText']
    : conflicts ? ['home.attentionTitle', 'home.usedText']
    : times ? ['home.okTitle', 'home.usedText'] : ['home.idleTitle', 'home.idleText'];
  return `<div class="card hello ${conflicts ? 'warn' : ''}">
    <span class="sign">${conflicts ? '!' : '✓'}</span>
    <div class="grow"><h1>${t(title)}</h1><p class="muted">${t(text, { days, times: num(times) })}</p>${todo.join('')}</div>
    <div class="seg" id="homeDays">${[7, 30, 90].map(d =>
      `<button data-days="${d}" class="${d === days ? 'on' : ''}">${t('home.days', { n: d })}</button>`).join('')}</div>
  </div>`;
}

function tiles(live, added, use) {
  const times = use.channels.reduce((s, c) => s + c.times, 0);
  const measured = use.channels.reduce((s, c) => s + (c.measured || 0), 0);   // older events carry no size
  const tile = (name, value, sub, tip = '') => `<div class="card tile" ${tip && `data-tip="${esc(tip)}"`}>
    <div class="name">${name}</div><div class="value">${value}</div><div class="sub">${sub}</div></div>`;
  return `<div class="tiles">
    ${tile(t('home.entries'), num(live.length), t('home.entriesSub', { n: num(added), days }))}
    ${tile(t('home.given'), num(times), t('home.givenSub', { days }))}
    ${tile(t('home.useful'), use.shown ? pct(use.useful_share) : '-', t('home.usefulSub', { a: num(use.useful), b: num(use.shown) }), t('home.usefulTip'))}
    ${tile(t('home.cost'), measured ? compact(use.tokens) : '-', measured ? t('home.costSub', { n: num(use.tokens / measured) }) : t('home.costNone'), t('home.costTip'))}
  </div>`;
}

function latest(live) {
  return `<div class="card"><div class="card-head"><h2>${t('home.latest')}</h2>
      <button class="link" data-go="entries">${t('home.all')}</button></div>
    ${live.slice(0, 9).map(e => `<button class="row" data-entry="${esc(e.id)}">
      ${typeMark(e.type)}<span class="text">${esc(local(e).description)}</span><span class="when">${ago(e.timestamp)}</span></button>`).join('') || none()}
  </div>`;
}

const bar = (name, value, max, attr, mark = '') => `<button class="row" ${attr}>${mark}
  <span class="name">${name}</span><span class="track"><i style="width:${(100 * value) / max}%"></i></span>
  <span class="val">${num(value)}</span></button>`;

function stored(live) {
  const types = count(live, e => [TYPES.includes(e.type) ? e.type : 'note']);
  const max = types[0]?.[1] || 1;
  const conf = e => e.confidence ?? 0.5;
  const levels = [
    ['strong', live.filter(e => conf(e) >= 0.7).length],
    ['medium', live.filter(e => conf(e) >= 0.4 && conf(e) < 0.7).length],
    ['weak', live.filter(e => conf(e) < 0.4).length],
  ];
  return `<div class="card"><div class="card-head"><h2>${t('home.stored')}</h2></div>
    <div class="bars">${types.map(([k, n]) =>
      bar(esc(typeName(k)), n, max, `data-type="${k}"`, `<i class="dot t-${k}"></i>`)).join('') || none()}</div>
    <div class="sub-head">${t('home.trust')}</div>
    <div class="parts">${levels.filter(l => l[1]).map(([k, n]) => `<i class="o-${k}" style="flex:${n}" data-tip="${esc(t(`home.${k}`))}: ${n}"></i>`).join('')}</div>
    ${levels.map(([k, n]) => `<div class="key"><i class="dot o-${k}"></i>${t(`home.${k}`)}<b>${num(n)}</b></div>`).join('')}
  </div>`;
}

function activity(entries) {
  const step = days > 31 ? 7 : 1, bins = Math.ceil(days / step), start = new Date().setHours(0, 0, 0, 0);
  const got = Array(bins).fill(0);
  for (const e of entries) {
    const back = Math.round((start - new Date(e.timestamp).setHours(0, 0, 0, 0)) / 864e5);
    if (back >= 0 && back < bins * step) got[bins - 1 - Math.floor(back / step)]++;
  }
  const max = Math.max(2, ...got), total = got.reduce((a, b) => a + b, 0);
  const day = i => ago(new Date(start - (bins - 1 - i) * step * 864e5));
  return `<div class="card"><div class="card-head"><h2>${t('home.activity')}</h2>
      <span class="muted small">${t(step > 1 ? 'home.perWeek' : 'home.perDay')}</span></div>
    ${total ? `<div class="columns">${got.map((n, i) =>
      `<div data-tip="${esc(day(i))}: ${n} ${tn('n.entries', n)}"><i style="height:${(100 * n) / max}%"></i></div>`).join('')}</div>
    <div class="axis"><span>${day(0)}</span><span>${day(bins - 1)}</span></div>` : `<div class="empty">${t('home.noActivity')}</div>`}
  </div>`;
}

function files(live) {
  const top = count(live, e => new Set(e.files || [])).slice(0, 6);
  return `<div class="card"><div class="card-head"><h2>${t('home.files')}</h2>
      <button class="link" data-go="files">${t('home.all')}</button></div>
    <div class="bars files">${top.map(([f, n]) =>
      bar(`&lrm;${esc(shortFile(f))}`, n, top[0][1], `data-file="${esc(f)}" data-tip="${esc(f)}"`)).join('') || none()}</div></div>`;
}

function topics(live) {
  const top = count(live, e => new Set((e.tags || []).filter(x => !SERVICE.has(x) && !x.includes(':')))).slice(0, 14);
  return `<div class="card"><div class="card-head"><h2>${t('home.topics')}</h2></div>
    <div class="chips">${top.map(([tag, n]) =>
      `<button class="chip" data-tag="${esc(tag)}">${esc(tag)} <small>${n}</small></button>`).join('') || none()}</div></div>`;
}

function details(use) {
  const row = name => {
    const c = use.channels.find(x => x.channel === name) || {};
    const rated = name !== 'get' && c.shown;
    return `<tr><td>${t(`use.ch.${name}`)}</td><td>${num(c.times)}</td><td>${num(c.shown)}</td>
      <td>${rated ? num(c.used) : '-'}</td><td>${rated ? num(c.touched) : '-'}</td>
      <td>${rated ? pct(c.used_share) : '-'}</td><td>${c.measured ? num(c.tokens) : '-'}</td></tr>`;
  };
  const list = (key, rows, val) => `<div><div class="sub-head">${t(key)}</div>${rows.slice(0, 6).map(x =>
    `<button class="row" data-entry="${esc(x.id)}"><span class="text">${esc(local(x).description)}</span><span class="when">${val(x)}</span></button>`).join('') || none()}</div>`;
  return `<details class="card" id="homeDetails"><summary>${t('home.details')}</summary>
    <div class="scroll"><table><tr>${['channel', 'times', 'shown', 'used', 'touched', 'share', 'tokens'].map(k => `<th>${t(`use.${k}`)}</th>`).join('')}</tr>
      ${CHANNELS.map(row).join('')}</table></div>
    <p class="muted small" style="margin-top:10px">${t('home.usefulTip')} ${t('home.costTip')}</p>
    <div class="two">${list('use.best', use.best, x => t('use.ofShown', { a: x.used, b: x.shown }))}
      ${list('use.noise', use.noise, x => `${x.shown}×`)}</div></details>`;
}

export async function showDashboard() {
  const page = $('tab-dashboard');
  const [entries, use, stats] = await Promise.all([API.get('entries'), API.get('usefulness', { days }), API.get('stats')]);
  const live = entries.filter(isLive);
  const since = Date.now() - days * 864e5;
  const added = live.filter(e => new Date(e.timestamp) >= since).length;
  page.innerHTML = hello(entries, use, stats.open_conflicts || 0) + (entries.length ? tiles(live, added, use) +
    `<div class="cols">${latest(live)}${stored(live)}</div>
     <div class="cols three">${activity(entries)}${files(live)}${topics(live)}</div>${details(use)}` : '');

  page.onclick = e => {
    const el = e.target.closest('button');
    if (!el) return;
    const d = el.dataset;
    if (d.days) { days = +d.days; showDashboard().catch(fail); }
    else if (d.entry) go('entries', { id: d.entry });
    else if (d.type) go('entries', { type: d.type });
    else if (d.tag) go('entries', { q: `#${d.tag}` });
    else if (d.file) go('files', { file: d.file });
    else if ('noise' in d) { $('homeDetails').open = true; $('homeDetails').scrollIntoView({ behavior: 'smooth' }); }
    else if (d.go) go(d.go);
  };
}
