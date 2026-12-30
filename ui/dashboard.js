/**
 * dashboard.js — KPI cards + Chart.js charts.
 */
import { API, State, toast, t } from './app.js';

// Keep chart instances so we can destroy & recreate on project switch
const charts = {};

const CHART_DEFAULTS = {
  color: '#e6edf3',
  gridColor: 'rgba(48,54,61,0.8)',
};

// ── KPI cards ─────────────────────────────────────────────────────────────────
function renderKPIs(stats) {
  const set = (id, val) => {
    const el = document.querySelector(`#${id} .kpi-value`);
    if (el) el.textContent = val;
  };
  set('kpi-total',      stats.total ?? '—');
  set('kpi-bugs',       stats.by_type?.bug_fix  ?? 0);
  set('kpi-features',   stats.by_type?.feature   ?? 0);
  set('kpi-decisions',  stats.by_type?.decision  ?? 0);
  set('kpi-confidence', stats.avg_confidence != null
      ? `${Math.round(stats.avg_confidence * 100)}%` : '—');
  set('kpi-conflicts',  stats.open_conflicts ?? 0);
  set('kpi-linked',     stats.linked_entries ?? 0);
  set('kpi-active',     stats.by_status?.active ?? 0);
  set('kpi-recall',     `${stats.reads ?? 0} / ${stats.writes ?? 0}`);
  set('kpi-archived',   stats.archived ?? 0);

  // Conflict banner
  const n = stats.open_conflicts ?? 0;
  const banner = document.getElementById('conflictBanner');
  if (n > 0) {
    document.getElementById('bannerConflictCount').textContent = n;
    banner.style.display = 'block';
  } else {
    banner.style.display = 'none';
  }
}

// ── Chart helpers ─────────────────────────────────────────────────────────────
function destroyChart(id) {
  if (charts[id]) { charts[id].destroy(); delete charts[id]; }
}

function baseFont() {
  return { color: CHART_DEFAULTS.color, family: "'Segoe UI', sans-serif", size: 14 };
}

function labelFont() {
  return { color: CHART_DEFAULTS.color, family: "'Segoe UI', sans-serif", size: 12, weight: 500 };
}

function titleFont() {
  return { color: CHART_DEFAULTS.color, family: "'Segoe UI', sans-serif", size: 14, weight: 600 };
}

// Doughnut: entry types
function renderTypesChart(byType) {
  destroyChart('types');
  const ctx = document.getElementById('chartTypes').getContext('2d');
  const labels = Object.keys(byType);
  const data   = Object.values(byType);
  const colors = {
    bug_fix:  '#f85149', feature: '#3fb950',
    decision: '#58a6ff', note:    '#8b949e',
  };
  charts.types = new Chart(ctx, {
    type: 'doughnut',
    data: {
      labels,
      datasets: [{ data, backgroundColor: labels.map(l => colors[l] || '#8b949e'), borderWidth: 0 }],
    },
    options: {
      plugins: {
        legend: { labels: { color: CHART_DEFAULTS.color, font: baseFont(), padding: 12 } },
      },
      cutout: '60%',
      maintainAspectRatio: false,
    },
  });
}

// Line: entries per day
function renderTimelineChart(perDay) {
  destroyChart('timeline');
  const ctx = document.getElementById('chartTimeline').getContext('2d');
  charts.timeline = new Chart(ctx, {
    type: 'line',
    data: {
      labels: perDay.map(d => d.date.slice(5)),  // MM-DD
      datasets: [{
        label: t('chart.entries'),
        data:  perDay.map(d => d.count),
        borderColor:     '#58a6ff',
        backgroundColor: 'rgba(88,166,255,0.12)',
        fill: true,
        tension: 0.3,
        pointRadius: 2,
        borderWidth: 1.5,
      }],
    },
    options: {
      scales: {
        x: { ticks: { color: CHART_DEFAULTS.color, font: baseFont(), maxTicksLimit: 10 },
             grid: { color: CHART_DEFAULTS.gridColor } },
        y: { ticks: { color: CHART_DEFAULTS.color, font: baseFont(), stepSize: 1 },
             grid: { color: CHART_DEFAULTS.gridColor }, beginAtZero: true },
      },
      plugins: { legend: { display: false } },
      maintainAspectRatio: false,
    },
  });
}

// Horizontal bar: top files
function renderFilesChart(topFiles) {
  destroyChart('files');
  const ctx = document.getElementById('chartFiles').getContext('2d');
  const names = topFiles.map(f => {
    const parts = f.file.replace(/\\/g, '/').split('/');
    return parts.slice(-2).join('/');
  });
  charts.files = new Chart(ctx, {
    type: 'bar',
    data: {
      labels: names,
      datasets: [{
        label: t('chart.entries'),
        data: topFiles.map(f => f.count),
        backgroundColor: 'rgba(88,166,255,0.6)',
        borderColor: '#58a6ff',
        borderWidth: 1,
      }],
    },
    options: {
      indexAxis: 'y',
      scales: {
        x: { ticks: { color: CHART_DEFAULTS.color, font: baseFont() },
             grid: { color: CHART_DEFAULTS.gridColor }, beginAtZero: true },
        y: { ticks: { color: CHART_DEFAULTS.color, font: { ...baseFont(), size: 12 } },
             grid: { display: false } },
      },
      plugins: { legend: { display: false } },
      maintainAspectRatio: false,
    },
  });
}

// Bar: confidence histogram
function renderConfidenceChart(buckets) {
  destroyChart('confidence');
  const ctx = document.getElementById('chartConfidence').getContext('2d');
  const labels = [t('conf.0-10'), t('conf.10-20'), t('conf.20-30'), t('conf.30-40'), t('conf.40-50'),
                   t('conf.50-60'), t('conf.60-70'), t('conf.70-80'), t('conf.80-90'), t('conf.90-100')];
  const bgColors = buckets.map((_, i) => {
    const pct = (i + 0.5) / 10;
    if (pct >= 0.8) return 'rgba(63,185,80,0.7)';
    if (pct >= 0.5) return 'rgba(88,166,255,0.7)';
    if (pct >= 0.3) return 'rgba(210,153,34,0.7)';
    return 'rgba(248,81,73,0.7)';
  });
  charts.confidence = new Chart(ctx, {
    type: 'bar',
    data: {
      labels,
      datasets: [{ label: t('chart.entries'), data: buckets, backgroundColor: bgColors, borderWidth: 0 }],
    },
    options: {
      scales: {
        x: { ticks: { color: CHART_DEFAULTS.color, font: baseFont(), maxRotation: 45 },
             grid: { display: false } },
        y: { ticks: { color: CHART_DEFAULTS.color, font: baseFont(), stepSize: 1 },
             grid: { color: CHART_DEFAULTS.gridColor }, beginAtZero: true },
      },
      plugins: { legend: { display: false } },
      maintainAspectRatio: false,
    },
  });
}

// Horizontal bar: top tags
function renderTagsChart(topTags) {
  destroyChart('tags');
  const ctx = document.getElementById('chartTags').getContext('2d');
  const colors = ['#58a6ff','#3fb950','#d29922','#f85149','#8b949e',
                   '#a371f7','#39d353','#ffa657','#79c0ff','#56d364'];
  charts.tags = new Chart(ctx, {
    type: 'bar',
    data: {
      labels: topTags.map(tag => tag.tag),
      datasets: [{
        label: t('chart.count'),
        data:  topTags.map(tag => tag.count),
        backgroundColor: topTags.map((_, i) => colors[i % colors.length]),
        borderWidth: 0,
      }],
    },
    options: {
      scales: {
        x: { ticks: { color: CHART_DEFAULTS.color, font: baseFont() },
             grid: { color: CHART_DEFAULTS.gridColor }, beginAtZero: true },
        y: { ticks: { color: CHART_DEFAULTS.color, font: baseFont() },
             grid: { display: false } },
      },
      plugins: { legend: { display: false } },
      maintainAspectRatio: false,
      indexAxis: 'y',
    },
  });
}

// Doughnut: status breakdown
function renderStatusChart(byStatus) {
  destroyChart('status');
  const ctx = document.getElementById('chartStatus').getContext('2d');
  const labels = Object.keys(byStatus);
  const data   = Object.values(byStatus);
  const colors = { active: '#3fb950', resolved: '#8b949e', superseded: '#d29922', conflict: '#f85149' };
  charts.status = new Chart(ctx, {
    type: 'doughnut',
    data: {
      labels,
      datasets: [{ data, backgroundColor: labels.map(l => colors[l] || '#8b949e'), borderWidth: 0 }],
    },
    options: {
      plugins: { legend: { labels: { color: CHART_DEFAULTS.color, font: baseFont(), padding: 12 } } },
      cutout: '60%',
      maintainAspectRatio: false,
    },
  });
}

// ── Usefulness: what the memory showed, what was used, what it cost ───────────
const CHANNELS = ['session', 'prompt', 'file', 'query', 'get'];

function el(tag, cls, text) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== undefined) n.textContent = text;
  return n;
}
const num = n => String(n ?? 0).replace(/\B(?=(\d{3})+(?!\d))/g, '\u00a0');
const pct = x => `${Math.round((x || 0) * 100)}%`;

function renderUsefulness(r) {
  const tiles = document.getElementById('useTiles');
  tiles.replaceChildren(...[
    ['use.share',    pct(r.useful_share)],
    ['use.tokens',   `~${num(r.tokens)}`],
    ['use.surfaced', `${num(r.live_surfaced)} / ${num(r.live)}`],
    ['use.failed',   num(r.failed_attempts)],
    ['use.cards',    num(r.cards)],
  ].map(([key, value]) => {
    const box = el('div', 'use-tile');
    box.append(el('div', 'use-value', value), el('div', 'use-label', t(key)));
    return box;
  }));

  const table = document.getElementById('useTable');
  const head = el('tr');
  ['use.channel', 'use.times', 'use.shown', 'use.used', 'use.touched', 'use.share', 'use.tokens']
    .forEach(k => head.append(el('th', '', t(k))));
  const rows = CHANNELS.map(name => {
    const c = r.channels.find(x => x.channel === name) || {};
    const tr = el('tr');
    tr.append(el('td', '', t(`use.ch.${name}`)));
    [num(c.times), num(c.shown), name === 'get' ? '-' : num(c.used), name === 'get' ? '-' : num(c.touched)]
      .forEach(v => tr.append(el('td', 'n', v)));
    const share = el('td', 'n');
    if (name === 'get' || !c.shown) share.textContent = '-';
    else {
      const bar = el('span', 'use-bar'); const fill = el('i');
      fill.style.width = pct(c.used_share); bar.append(fill);
      share.append(bar, el('span', '', pct(c.used_share)));
    }
    tr.append(share, el('td', 'n', c.measured ? `~${num(c.tokens)}` : '-'));
    return tr;
  });
  table.replaceChildren(head, ...rows);

  const lists = document.getElementById('useLists');
  lists.replaceChildren(...[['use.best', r.best], ['use.noise', r.noise]].filter(([, l]) => l?.length).map(([key, list]) => {
    const box = el('div', 'use-list'); box.append(el('h4', '', t(key)));
    list.slice(0, 5).forEach(x => {
      const p = el('p'); p.append(el('code', '', x.id), ` ${x.description} `);
      p.append(el('span', 'use-count', key === 'use.best' ? `${x.used} / ${x.shown}` : `${x.shown}×`));
      box.append(p);
    });
    return box;
  }));
}

async function loadUsefulness() {
  const days = document.getElementById('useDays').value;
  renderUsefulness(await API.get('usefulness', API.withProject({ days })));
}

// ── Main ──────────────────────────────────────────────────────────────────────
async function loadAndRender() {
  try {
    const stats = await API.get('stats', API.withProject());
    renderKPIs(stats);
    if (stats.by_type)               renderTypesChart(stats.by_type);
    if (stats.entries_per_day)        renderTimelineChart(stats.entries_per_day);
    if (stats.top_files?.length)      renderFilesChart(stats.top_files);
    if (stats.confidence_histogram)   renderConfidenceChart(stats.confidence_histogram);
    if (stats.top_tags?.length)       renderTagsChart(stats.top_tags);
    if (stats.by_status)              renderStatusChart(stats.by_status);
    await loadUsefulness();
  } catch (err) {
    toast(`Dashboard error: ${err.message}`, 'error');
  }
}

export function initDashboard() {
  document.getElementById('useDays').onchange = () =>
    loadUsefulness().catch(err => toast(`Dashboard error: ${err.message}`, 'error'));
  loadAndRender();
}
export function refreshDashboard() { loadAndRender(); }
