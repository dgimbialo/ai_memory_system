/**
 * graph.js - entries that depend on each other, drawn with vis-network.
 * The library is loaded from its CDN when this page is opened for the first time.
 */
import { API, go, fail } from './app.js';
import { t } from './translations.js';
import { $, TYPES, esc, typeMark, typeName, typeKey, trust } from './common.js';

const LIB = 'https://unpkg.com/vis-network@9.1.9/standalone/umd/vis-network.min.js';
let lib = null, net = null, nodes = [], edges = [];
const hiddenTypes = new Set();

const loadLib = () => (lib ??= new Promise((ok, no) => {
  const s = document.createElement('script');
  s.src = LIB; s.onload = ok; s.onerror = () => { lib = null; no(new Error('vis-network')); };
  document.head.append(s);
}));
const color = name => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
const wrap = s => {      // two short lines are easier to read than one long
  const lines = [''];
  for (const w of String(s || '').split(' ')) {
    if (lines.at(-1) && (lines.at(-1) + w).length > 24) lines.push('');
    lines[lines.length - 1] += (lines.at(-1) ? ' ' : '') + w;
  }
  return lines.slice(0, 2).join('\n') + (lines.length > 2 ? '...' : '');
};

function draw() {
  const box = $('graphCanvas');
  $('graphTypes').innerHTML = TYPES.map(x =>
    `<button class="chip ${hiddenTypes.has(x) ? 'off' : ''}" data-type="${x}"><i class="dot t-${x}"></i>${esc(typeName(x))}</button>`).join('');
  const wanted = nodes.filter(n => !hiddenTypes.has(typeKey(n.type)) && ($('graphReplaced').checked || n.status !== 'superseded'));
  const left = new Set(wanted.map(n => n.id));
  const linked = new Set(edges.filter(e => left.has(e.from) && left.has(e.to)).flatMap(e => [e.from, e.to]));
  const shown = wanted.filter(n => linked.has(n.id));      // a lone dot tells nothing
  net?.destroy(); net = null;
  $('graphDetail').classList.add('hidden');
  if (!shown.length) { box.innerHTML = `<div class="empty">${t(edges.length ? 'graph.noMatch' : 'graph.empty')}</div>`; return; }
  const ids = new Set(shown.map(n => n.id));
  box.innerHTML = '';
  net = new vis.Network(box, {
    nodes: shown.map(n => {
      const c = color(`--t-${typeKey(n.type)}`);
      return { id: n.id, label: wrap(n.description || n.label), color: { background: c, border: c, highlight: { background: c, border: '#fff' }, hover: { background: c, border: '#fff' } } };
    }),
    edges: edges.filter(e => ids.has(e.from) && ids.has(e.to)).map(e => ({ from: e.from, to: e.to })),
  }, {
    nodes: { shape: 'dot', size: 12, borderWidth: 2, font: { size: 15, color: color('--text'), face: 'Segoe UI', strokeWidth: 4, strokeColor: color('--card') } },
    edges: { arrows: { to: { enabled: true, scaleFactor: .6 } }, color: { color: '#465262', highlight: '#7db3f5', hover: '#7db3f5' }, width: 1.5, smooth: false },
    physics: { solver: 'forceAtlas2Based', forceAtlas2Based: { gravitationalConstant: -110, springLength: 130, avoidOverlap: .5 }, stabilization: { iterations: 400 } },
    interaction: { hover: true },
    layout: { randomSeed: 7 },
  });
  net.once('stabilizationIterationsDone', () => { net.setOptions({ physics: false }); net.fit(); });
  net.on('click', p => (p.nodes.length ? detail(nodes.find(n => n.id === p.nodes[0])) : $('graphDetail').classList.add('hidden')));
}

function detail(n) {
  const box = $('graphDetail');
  box.classList.remove('hidden');
  box.innerHTML = `<div class="head">${typeMark(n.type)}${trust(n.confidence)}</div><h3>${esc(n.description || n.label)}</h3>
    <div class="field">${(n.files || []).map(f => `<div><code>${esc(f)}</code></div>`).join('')}</div>
    <div class="actions"><button class="btn main" data-open>${t('graph.open')}</button><button class="btn" data-suggest>${t('graph.suggest')}</button></div><div id="graphSimilar"></div>`;
  box.onclick = async e => {
    const d = e.target.closest('button')?.dataset || {};
    if ('open' in d) go('entries', { id: n.id });
    else if (d.id) go('entries', { id: d.id });
    else if ('suggest' in d) {
      const list = await API.get(`suggest_links/${n.id}`).catch(err => { fail(err); return []; });
      $('graphSimilar').innerHTML = list.map(s => `<button class="row" data-id="${esc(s.id)}"><span class="grow">${esc(s.description)}</span></button>`).join('') || `<div class="empty">${t('graph.noSuggest')}</div>`;
    }
  };
}

export async function showGraph() {
  const [data] = await Promise.all([API.get('graph'), loadLib()]);
  ({ nodes, edges } = data);
  draw();
  $('graphTypes').onclick = e => {
    const x = e.target.closest('[data-type]')?.dataset.type;
    if (x) { hiddenTypes.has(x) ? hiddenTypes.delete(x) : hiddenTypes.add(x); draw(); }
  };
  $('graphReplaced').onchange = draw;
  $('graphFit').onclick = () => net?.fit({ animation: true });
}
