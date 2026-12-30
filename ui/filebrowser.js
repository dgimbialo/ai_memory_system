/**
 * filebrowser.js - files on the left, what is known about one of them on the right.
 */
import { API, go } from './app.js';
import { t, tn } from './translations.js';
import { local } from './translate.js';
import { $, esc, num, typeMark, statusMark, trust, isLive, ago } from './common.js';

let files = [], open = null;

function render() {
  const q = $('fileSearch').value.trim().toLowerCase();
  const list = files.filter(f => f.name.toLowerCase().includes(q))
    .sort($('fileSort').value === 'name' ? (a, b) => a.name.localeCompare(b.name) : (a, b) => b.entries.length - a.entries.length || a.name.localeCompare(b.name));
  $('fileList').innerHTML = list.map(f => `<button class="item fileitem ${f.name === open ? 'on' : ''}" data-file="${esc(f.name)}">
    <code>${esc(f.name)}</code><span class="muted">${num(f.entries.length)}</span></button>`).join('') || `<div class="empty">${t('files.none')}</div>`;
  const f = files.find(x => x.name === open);
  $('fileDetail').innerHTML = !f ? `<div class="empty">${t('files.pick')}</div>` : `
    <h3><code>${esc(f.name)}</code></h3>
    <p class="muted small">${num(f.entries.length)} ${tn('n.entries', f.entries.length)}</p>
    ${f.entries.map(e => `<button class="row" data-id="${esc(e.id)}"><span class="grow">
      <span>${esc(local(e).description)}</span><br><span class="head" style="margin-top:3px">${typeMark(e.type)}${statusMark(e)}${trust(e.confidence)}<span>${ago(e.timestamp)}</span></span></span></button>`).join('')}`;
}

export async function showFiles(want) {
  const map = new Map();
  for (const e of (await API.get('entries')).filter(isLive)) {
    for (const f of new Set(e.files || [])) map.set(f, [...(map.get(f) || []), e]);
  }
  files = [...map].map(([name, entries]) => ({ name, entries }));
  if (want?.file) { open = want.file; $('fileSearch').value = ''; }
  if (!map.has(open)) open = files.reduce((a, b) => (b.entries.length > (a?.entries.length || 0) ? b : a), null)?.name;
  render();
  document.querySelector('#fileList .on')?.scrollIntoView({ block: 'center' });

  $('fileSearch').oninput = $('fileSort').onchange = render;
  $('fileList').onclick = e => {
    const b = e.target.closest('[data-file]');
    if (!b) return;
    const y = $('fileList').scrollTop;
    open = b.dataset.file; render();
    $('fileList').scrollTop = y; $('fileDetail').scrollTop = 0;
  };
  $('fileDetail').onclick = e => { const b = e.target.closest('[data-id]'); if (b) go('entries', { id: b.dataset.id }); };
}
