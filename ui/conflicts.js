/**
 * conflicts.js - pairs of entries that contradict each other: read both, pick one.
 */
import { API, toast, fail, refreshBadge } from './app.js';
import { t } from './translations.js';
import { local, translationState, translateEntry, translationClick } from './translate.js';
import { $, esc, typeMark, trust, fullDate, translationNote } from './common.js';
import { entryBody } from './entries.js';

function side(e, action) {
  if (!e || e.error) return `<div class="side-box"><p class="muted">${t('conflicts.missing')}</p></div>`;
  e = local(e);
  return `<div class="side-box" data-entry="${esc(e.id)}"><div class="head type">${typeMark(e.type)}${trust(e.confidence)}<span class="muted">${fullDate(e.timestamp)}</span></div>
    <h3>${esc(e.description)}</h3>${translationNote(translationState(e.id))}${entryBody(e)}
    <button class="btn main" data-action="${action}">${t('conflicts.keep')}</button></div>`;
}

/** The program's own wording of a reason, in plain words. */
function reason(text) {
  const files = text.match(/shared files \[(.*?)\]/)?.[1].replace(/'/g, '');
  return [/duplicate/.test(text) && t('conflicts.same'), files && t('conflicts.fixes', { files }),
    /opposite/.test(text) && t('conflicts.opposite')].filter(Boolean).join(' ') || text;
}

const sides = c => side(c.entry_a, 'supersede_b') + side(c.entry_b, 'supersede_a');
let watcher = null;

/** Translate a pair when the reader gets near it, not all pairs at once. */
function translateSeen(page, open) {
  watcher?.disconnect();
  watcher = new IntersectionObserver(seen => seen.filter(x => x.isIntersecting).forEach(({ target }) => {
    watcher.unobserve(target);
    const c = open.find(x => x.id === target.dataset.id);
    for (const e of [c.entry_a, c.entry_b].filter(x => x && !x.error)) {
      translateEntry(e.id).then(changed => { if (changed && target.isConnected) target.querySelector('.sides').innerHTML = sides(c); });
    }
  }), { rootMargin: '300px' });
  page.querySelectorAll('.conflict').forEach(card => watcher.observe(card));
}

export async function showConflicts() {
  const page = $('tab-conflicts');
  const open = (await API.get('conflicts')).filter(c => c.status !== 'resolved');
  page.innerHTML = open.map(c => `<div class="card conflict" data-id="${esc(c.id)}">
    <div class="card-head"><h2>${esc(reason(c.reason || ''))}</h2>${c.similarity ? `<span class="muted small">${t('conflicts.similar', { n: Math.round(c.similarity * 100) })}</span>` : ''}</div>
    <div class="sides">${sides(c)}</div>
    <div class="actions"><button class="btn" data-action="merge">${t('conflicts.merge')}</button>
      <button class="btn" data-action="dismiss">${t('conflicts.dismiss')}</button></div>
  </div>`).join('') || `<div class="card"><div class="empty">${t('conflicts.none')}</div></div>`;

  translateSeen(page, open);

  page.onclick = async e => {
    const tr = e.target.closest('[data-tr]');
    if (tr && translationClick(tr, tr.closest('[data-entry]').dataset.entry)) {
      page.querySelectorAll('.conflict').forEach(card => { card.querySelector('.sides').innerHTML = sides(open.find(c => c.id === card.dataset.id)); });
      translateSeen(page, open);
      return;
    }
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
}
