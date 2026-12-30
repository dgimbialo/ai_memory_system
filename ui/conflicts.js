/**
 * conflicts.js - pairs of entries that contradict each other: read both, pick one.
 */
import { API, toast, fail, refreshBadge } from './app.js';
import { t } from './translations.js';
import { $, esc, typeMark, trust, fullDate } from './common.js';
import { entryBody } from './entries.js';

function side(e, action) {
  if (!e) return `<div class="side-box"><p class="muted">${t('conflicts.missing')}</p></div>`;
  return `<div class="side-box"><div class="head type">${typeMark(e.type)}${trust(e.confidence)}<span class="muted">${fullDate(e.timestamp)}</span></div>
    <h3>${esc(e.description)}</h3>${entryBody(e)}
    <button class="btn main" data-action="${action}">${t('conflicts.keep')}</button></div>`;
}

export async function showConflicts() {
  const page = $('tab-conflicts');
  const open = (await API.get('conflicts')).filter(c => c.status !== 'resolved');
  page.innerHTML = open.map(c => `<div class="card conflict" data-id="${esc(c.id)}">
    <div class="card-head"><h2>${esc(c.reason)}</h2>${c.similarity ? `<span class="muted small">${t('conflicts.similar', { n: Math.round(c.similarity * 100) })}</span>` : ''}</div>
    <div class="sides">${side(c.entry_a, 'supersede_b')}${side(c.entry_b, 'supersede_a')}</div>
    <div class="actions"><button class="btn" data-action="merge">${t('conflicts.merge')}</button>
      <button class="btn" data-action="dismiss">${t('conflicts.dismiss')}</button></div>
  </div>`).join('') || `<div class="card"><div class="empty">${t('conflicts.none')}</div></div>`;

  page.onclick = async e => {
    const btn = e.target.closest('[data-action]');
    if (!btn) return;
    const card = btn.closest('[data-id]');
    card.querySelectorAll('button').forEach(b => { b.disabled = true; });
    try {
      await API.post(`conflicts/${card.dataset.id}/resolve`, { action: btn.dataset.action });
      toast(t('conflicts.done'));
      refreshBadge();
      await showConflicts();
    } catch (err) { fail(err); card.querySelectorAll('button').forEach(b => { b.disabled = false; }); }
  };
  page.oncontextmenu = translateMenu;
}

// ── Right click on a selected text: translate it in place ────────────────────
function translateMenu(e) {
  const sel = getSelection(), text = sel.toString().trim();
  if (!text) return;
  e.preventDefault();
  document.querySelector('.menu')?.remove();
  const range = sel.getRangeAt(0).cloneRange();
  const menu = document.createElement('div');
  menu.className = 'menu';
  menu.style.cssText = `left:${e.clientX}px;top:${e.clientY}px`;
  menu.innerHTML = `<button>${t('ui.translate')}<small>${t('ui.translateNote')}</small></button>`;
  menu.firstChild.onclick = () => translate(text, range).catch(fail);
  document.body.append(menu);
  setTimeout(() => document.addEventListener('click', () => menu.remove(), { once: true }));
}

async function translate(text, range) {
  const res = await fetch(`https://translate.googleapis.com/translate_a/single?client=gtx&sl=en&tl=uk&dt=t&q=${encodeURIComponent(text)}`);
  if (!res.ok) throw new Error(res.statusText);
  const span = document.createElement('span');
  span.className = 'translated';
  span.dataset.tip = text;
  span.textContent = (await res.json())[0].map(x => x[0]).join('');
  range.deleteContents();
  range.insertNode(span);
}
