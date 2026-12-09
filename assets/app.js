'use strict';

const $ = s => document.querySelector(s);
const qEl = $('#q'), resEl = $('#results'), entEl = $('#entry'), letEl = $('#letters');
const LABEL = { az: 'AZ', tr: 'TR', ru: 'RU' };
let DB = null;          // {entries, byId, figures, sections, search}
let sel = -1;

const esc = s => String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

async function load() {
  const man = await (await fetch('data/manifest.json')).json();
  const parts = await Promise.all(man.sections.map(s => fetch('data/' + s.file).then(r => r.json())));
  const figures = await (await fetch('data/figures.json')).json();
  const entries = [], sections = {};
  man.sections.forEach((s, i) => { sections[s.key] = parts[i]; entries.push(...parts[i]); });
  const byId = new Map(entries.map(e => [e.id, e]));
  const figById = new Map(figures.map(f => [f.id, f]));
  DB = { entries, byId, figById, sections, search: new Search(entries) };
  letEl.innerHTML = man.sections.map(s =>
    `<a href="#/letter/${s.key}" data-k="${s.key}">${s.key === '0' ? '#' : s.key.toUpperCase()}</a>`).join('');
  route();
}

// ---------------------------------------------------------------- results list

function gloss(e) { return e.az || e.expansion || (e.body ? strip(e.body).slice(0, 90) : ''); }
function strip(h) { const d = document.createElement('div'); d.innerHTML = h; return d.textContent; }

function showList(items, more) {
  entEl.hidden = true;
  sel = -1;
  resEl.innerHTML = items.map(e =>
    `<li role="option" data-id="${esc(e.id)}"><span class="t">${esc(e.term)}</span>` +
    `<span class="g">${esc(gloss(e))}</span></li>`).join('') +
    (more ? `<li class="more">${more}</li>` : '');
}

function runQuery() {
  const q = qEl.value;
  if (!q.trim()) { resEl.innerHTML = ''; if (!location.hash) hint(); return; }
  const hits = DB.search.query(q);
  showList(hits.map(h => h.e), hits.length ? '' : 'Nəticə yoxdur');
  if (hits.length) move(0);
}

function hint() {
  resEl.innerHTML = '';
  entEl.hidden = false;
  entEl.innerHTML = `<p class="hint">${DB.entries.length} termin</p>`;
}

function move(i) {
  const lis = resEl.querySelectorAll('li[data-id]');
  if (!lis.length) return;
  sel = (i + lis.length) % lis.length;
  lis.forEach((li, k) => li.setAttribute('aria-selected', k === sel));
  lis[sel].scrollIntoView({ block: 'nearest' });
}

// ---------------------------------------------------------------- entry page

function bodyHtml(e) {
  // paragraphs; runs of <code> lines become a <pre>
  const lines = (e.body || '').split('\n');
  let html = '', code = [];
  const flush = () => { if (code.length) { html += `<pre>${code.join('\n')}</pre>`; code = []; } };
  for (const l of lines) {
    const t = l.trim();
    if (/^<code>[\s\S]*<\/code>$/.test(t) && !/<\/code>.+<code>/.test(t)) { code.push(t.slice(6, -7)); continue; }
    flush();
    if (t) html += `<p>${t}</p>`;
  }
  flush();
  return html.replace(/<sc>/g, '<span class="sc">').replace(/<\/sc>/g, '</span>');
}

// Turn the reference targets (Bax / Tut / Sin) and figure codes into links, in place. A target
// is searched in the body's text from the first reference label on (figure codes: from the
// start) and may span several nodes, e.g. small-caps "HACK" + roman " (4)".
function linkRefs(root, e) {
  const targets = (e.refs || []).filter(r => r.id).map(r => ({ text: r.text, href: '#/' + r.id, ref: true }));
  for (const f of e.figures || []) {
    const fig = DB.figById.get(f);
    if (fig && fig.code) targets.push({ text: fig.code, href: '#fig-' + fig.id, local: true });
  }
  for (const t of targets) {
    const nodes = [], starts = [];
    let full = '';
    const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    for (let n; (n = w.nextNode());) { nodes.push(n); starts.push(full.length); full += n.data; }
    const lab = t.ref ? full.search(/(?<!\p{L})(Bax|Tut|Sin)\s*:/u) : 0;
    const locate = pos => { let k = starts.length - 1; while (starts[k] > pos) k--; return [nodes[k], pos - starts[k]]; };
    for (let i = full.indexOf(t.text, Math.max(lab, 0)); i >= 0; i = full.indexOf(t.text, i + 1)) {
      const [sn, so] = locate(i), [en, eo] = locate(i + t.text.length - 1);
      if (sn.parentElement.closest('a') || en.parentElement.closest('a')) continue;
      const r = document.createRange();
      r.setStart(sn, so);
      r.setEnd(en, eo + 1);
      const a = document.createElement('a');
      a.href = t.href;
      if (t.local) a.dataset.local = '1';
      a.appendChild(r.extractContents());
      r.insertNode(a);
      break;
    }
  }
}

function showEntry(id) {
  const e = DB.byId.get(id);
  if (!e) { showList([], 'Tapılmadı'); return; }
  resEl.innerHTML = '';
  entEl.hidden = false;
  document.title = e.term + ' — İnformatika lüğəti';
  const sub = [];
  if (e.pron) sub.push(`&lt;${esc(e.pron)}&gt;`);
  if (e.expansion) sub.push(esc(e.expansion));
  if (e.aliases) sub.push('= ' + e.aliases.map(esc).join(', '));
  const dl = ['az', 'tr', 'ru'].filter(k => e[k]).map(k => `<dt>${LABEL[k]}</dt><dd>${esc(e[k])}</dd>`).join('');
  const figs = (e.figures || []).map(f => DB.figById.get(f)).filter(Boolean).map(f =>
    `<figure id="fig-${esc(f.id)}"><img loading="lazy" src="data/${esc(f.file)}" alt="${esc(f.caption || f.code || '')}"` +
    // shown at 1.6x its printed size (1pt = 1/72in), never upscaled past the column
    ` style="width:${Math.round((f.bbox[2] - f.bbox[0] + 4) * 1.6)}px">` +
    ((f.code || f.caption) ? `<figcaption>${f.code ? `<b>${esc(f.code)}.</b> ` : ''}${esc(f.caption || '')}</figcaption>` : '') +
    `</figure>`).join('');
  entEl.innerHTML =
    `<h1>${esc(e.term)}</h1>` +
    (sub.length ? `<div class="sub">${sub.join(' · ')}</div>` : '') +
    (dl ? `<dl>${dl}</dl>` : '') +
    `<div class="body">${bodyHtml(e)}</div>` + figs +
    `<div class="src">s. ${e.page}</div>`;
  linkRefs(entEl.querySelector('.body'), e);
  window.scrollTo(0, 0);
}

function showLetter(k) {
  const list = DB.sections[k] || [];
  letEl.querySelectorAll('a').forEach(a => a.classList.toggle('on', a.dataset.k === k));
  showList(list);
  document.title = (k === '0' ? '#' : k.toUpperCase()) + ' — İnformatika lüğəti';
}

function route() {
  const h = decodeURIComponent(location.hash.slice(1));
  letEl.querySelectorAll('a').forEach(a => a.classList.remove('on'));
  if (h.startsWith('/letter/')) return showLetter(h.slice(8));
  if (h.startsWith('/')) return showEntry(h.slice(1));
  if (qEl.value.trim()) return runQuery();
  hint();
}

// ---------------------------------------------------------------- events

let timer;
qEl.addEventListener('input', () => {
  clearTimeout(timer);
  timer = setTimeout(() => {
    if (location.hash) history.replaceState(null, '', location.pathname);
    runQuery();
  }, 60);
});
qEl.addEventListener('keydown', ev => {
  if (ev.key === 'ArrowDown') { move(sel + 1); ev.preventDefault(); }
  else if (ev.key === 'ArrowUp') { move(sel - 1); ev.preventDefault(); }
  else if (ev.key === 'Enter') {
    const li = resEl.querySelectorAll('li[data-id]')[Math.max(sel, 0)];
    if (li) location.hash = '/' + li.dataset.id;
  } else if (ev.key === 'Escape') { qEl.value = ''; runQuery(); }
});
resEl.addEventListener('click', ev => {
  const li = ev.target.closest('li[data-id]');
  if (li) location.hash = '/' + li.dataset.id;
});
entEl.addEventListener('click', ev => {
  const a = ev.target.closest('a[data-local]');
  if (a) { ev.preventDefault(); document.getElementById(a.getAttribute('href').slice(1))?.scrollIntoView(); }
});
document.addEventListener('keydown', ev => {
  if (ev.key === '/' && document.activeElement !== qEl) { ev.preventDefault(); qEl.focus(); qEl.select(); }
});
window.addEventListener('hashchange', route);
load();
