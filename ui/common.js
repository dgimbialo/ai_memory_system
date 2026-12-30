/**
 * common.js - small pieces every page uses: escaping, pills, dates, numbers, tooltip.
 */
import { t, getLanguage } from './translations.js';

export const TYPES = ['bug_fix', 'decision', 'feature', 'rule', 'note'];
export const $ = id => document.getElementById(id);

const ESC = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
/** Entry texts are plain text: they must never become markup. */
export const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ESC[c]);

export const num = n => String(Math.round(n || 0)).replace(/\B(?=(\d{3})+(?!\d))/g, '\u00a0');
export const pct = x => `${Math.round((x || 0) * 100)}%`;
export const compact = n => (n >= 10000 ? `${num(n / 1000)}K` : num(n));
export const typeName = type => (TYPES.includes(type) ? t(`type.${type}`) : String(type || 'note'));
export const typeKey = type => (TYPES.includes(type) ? type : 'note');
export const isArchived = e => (e.tags || []).includes('archived');
export const isLive = e => (e.status === 'active' || e.status === 'conflict') && !isArchived(e);
export const shortFile = f => String(f || '').replace(/\\/g, '/').split('/').slice(-2).join('/');

const spin = '<i class="spin"></i>';
/** The line under a title that says where the text comes from. */
export const translationNote = state => (state ? `<div class="tr-note">${{
  busy: () => `${spin}${t('tr.busy')}`,
  done: () => `${t('tr.done')} <button class="link" data-tr="original">${t('tr.showOriginal')}</button>`,
  original: () => `${t('tr.original')} <button class="link" data-tr="translated">${t('tr.showTranslated')}</button>`,
  failed: () => `${esc(state.error)} <button class="link" data-tr="retry">${t('tr.retry')}</button>`,
}[state.name]()}</div>` : '');

export const typeMark = type =>
  `<span class="type"><i class="dot t-${typeKey(type)}"></i>${esc(typeName(type))}</span>`;

/** Only an unusual status is worth a word: "active" is the normal case. */
export function statusMark(e) {
  const s = isArchived(e) ? 'archived' : e.status;
  return !s || s === 'active' ? '' : `<span class="status s-${esc(s)}">${esc(t(`status.${s}`))}</span>`;
}

export function trust(conf) {
  const c = conf ?? 0.5;
  return `<span class="trust"><span class="meter"><i style="width:${pct(c)}"></i></span>${pct(c)}</span>`;
}

export function ago(ts) {
  const d = new Date(ts);
  if (!ts || isNaN(d)) return '';
  const days = Math.round((new Date().setHours(0, 0, 0, 0) - new Date(d).setHours(0, 0, 0, 0)) / 864e5);
  if (days <= 0) return t('common.today');
  if (days === 1) return t('common.yesterday');
  if (days < 7) return t('common.daysAgo', { n: days });
  return d.toLocaleDateString(getLanguage() === 'uk' ? 'uk-UA' : 'en-GB',
    { day: 'numeric', month: 'short', ...(d.getFullYear() !== new Date().getFullYear() && { year: 'numeric' }) });
}

export function fullDate(ts) {
  const d = new Date(ts);
  return !ts || isNaN(d) ? '' : d.toLocaleString(getLanguage() === 'uk' ? 'uk-UA' : 'en-GB', { dateStyle: 'medium', timeStyle: 'short' });
}

/** One tooltip for everything that carries data-tip. */
export function initTooltip() {
  const tip = document.createElement('div');
  tip.className = 'tip hidden';
  document.body.append(tip);
  const show = el => {
    tip.textContent = el.dataset.tip;
    tip.classList.remove('hidden');
    const r = el.getBoundingClientRect(), w = tip.offsetWidth, h = tip.offsetHeight;
    tip.style.left = `${Math.max(8, Math.min(innerWidth - w - 8, r.left + r.width / 2 - w / 2))}px`;
    tip.style.top = `${r.top - h - 8 < 8 ? r.bottom + 8 : r.top - h - 8}px`;
  };
  const over = e => {
    const el = e.target.closest?.('[data-tip]');
    if (el?.dataset.tip) show(el); else tip.classList.add('hidden');
  };
  document.addEventListener('mouseover', over);
  document.addEventListener('focusin', over);
  document.addEventListener('scroll', () => tip.classList.add('hidden'), true);
}
