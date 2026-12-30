/**
 * app.js - entry point: state, server calls, page switching, project and language.
 */
import { t, setLanguage, getLanguage } from './translations.js';
import { $, initTooltip } from './common.js';
import { showDashboard }   from './dashboard.js';
import { showEntries }     from './entries.js';
import { showFiles }       from './filebrowser.js';
import { showGraph }       from './graph.js';
import { showConflicts }   from './conflicts.js';
import { showLog }         from './log.js';
import { showMaintenance } from './maintenance.js';
import { loadTranslations } from './translate.js';

const PAGES = {
  dashboard: showDashboard, entries: showEntries, files: showFiles, graph: showGraph,
  conflicts: showConflicts, log: showLog, maintenance: showMaintenance,
};

export const State = { project: null, tab: 'dashboard' };

// ── Server ───────────────────────────────────────────────────────────────────
async function call(method, endpoint, params = {}, body) {
  const url = new URL(`/api/${endpoint}`, location.origin);
  if (State.project) url.searchParams.set('project', State.project);
  for (const [k, v] of Object.entries(params)) if (v != null && v !== '') url.searchParams.set(k, v);
  const res = await fetch(url, method === 'GET' ? {} : {
    method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}),
  });
  const data = await res.json().catch(() => null);
  if (!res.ok) throw new Error(data?.error || res.statusText);
  return data;
}
export const API = {
  hasProject: () => !!State.project,
  get:   (endpoint, params) => call('GET', endpoint, params),
  post:  (endpoint, body)   => call('POST', endpoint, {}, body),
  patch: (endpoint, body)   => call('PATCH', endpoint, {}, body),
};

export function toast(message, isError = false) {
  const el = document.createElement('div');
  el.className = `toast${isError ? ' error' : ''}`;
  el.textContent = message;
  $('toasts').append(el);
  setTimeout(() => el.remove(), isError ? 6000 : 2500);
}
export const fail = err => toast(`${t('common.error')}: ${err.message}`, true);

// ── Pages ────────────────────────────────────────────────────────────────────
/** Open a page; `want` tells it what to show, e.g. {id}, {type}, {q}, {file}. */
export function go(tab, want) {
  if (!PAGES[tab]) tab = 'dashboard';
  State.tab = tab;
  document.querySelectorAll('#tabNav button').forEach(b => b.classList.toggle('on', b.dataset.tab === tab));
  document.querySelectorAll('.page').forEach(p => p.classList.toggle('hidden', p.id !== `tab-${tab}`));
  history.replaceState(null, '', `#${encodeURIComponent(State.project || '')}/${tab}`);
  Promise.resolve(PAGES[tab](want)).catch(fail);
}

export async function refreshBadge() {
  const n = (await API.get('stats').catch(() => ({}))).open_conflicts || 0;
  $('conflictBadge').textContent = n;
  $('conflictBadge').classList.toggle('hidden', !n);
}

function translatePage() {
  document.documentElement.lang = getLanguage();
  document.querySelectorAll('[data-i18n]').forEach(el => { el.textContent = t(el.dataset.i18n); });
  document.querySelectorAll('[data-i18n-placeholder]').forEach(el => { el.placeholder = t(el.dataset.i18nPlaceholder); });
  document.querySelectorAll('[data-i18n-tip]').forEach(el => { el.dataset.tip = t(el.dataset.i18nTip); });
  document.querySelectorAll('#langSwitch button').forEach(b => b.classList.toggle('on', b.dataset.lang === getLanguage()));
}

async function loadProjects(wanted) {
  const projects = await API.get('projects');
  const sel = $('projectSelect');
  sel.replaceChildren(...projects.map(p => new Option(`${p.name} (${p.entry_count})`, p.name)));
  if (!projects.length) sel.append(new Option(t('header.noProjects'), ''));
  State.project = (projects.find(p => p.name === wanted) || projects[0])?.name || null;
  sel.value = State.project || '';
}

async function start() {
  const [project, tab] = location.hash.slice(1).split('?')[0].split('/').map(decodeURIComponent);
  translatePage();
  initTooltip();
  await loadProjects(project).catch(fail);
  await loadTranslations().catch(fail);

  $('tabNav').onclick = e => { const b = e.target.closest('button'); if (b) go(b.dataset.tab); };
  $('projectSelect').onchange = async e => { State.project = e.target.value; await loadTranslations().catch(fail); go(State.tab); refreshBadge(); };
  $('refreshBtn').onclick = async () => { await loadTranslations().catch(fail); go(State.tab); refreshBadge(); };
  $('langSwitch').onclick = async e => {
    const b = e.target.closest('button');
    if (b) { setLanguage(b.dataset.lang); translatePage(); await loadTranslations().catch(fail); go(State.tab); }
  };
  go(tab || 'dashboard');
  refreshBadge();
  setInterval(refreshBadge, 60_000);
}
start();
