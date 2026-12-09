// Fuzzy search over head-words and their EN / AZ / TR / RU forms.
// Matching is accent- and case-insensitive (ə→e, ı→i, ş→s, ё→е …) and tolerates typos
// (bounded Damerau–Levenshtein distance). Falls back to full-text search in definitions.
'use strict';

const FOLD = { 'ə': 'e', 'ı': 'i', 'ё': 'е', 'ß': 'ss' };

function fold(s) {
  return s.toLowerCase()
    .replace(/[əıёß]/g, c => FOLD[c])
    .normalize('NFD').replace(/[̀-ͯ]/g, '')
    .replace(/[“”"«»'’`]/g, '')
    .replace(/[\s\-_/]+/g, ' ')
    .trim();
}

// Optimal string alignment distance, abandoned once it exceeds `max`.
function editDistance(a, b, max) {
  if (Math.abs(a.length - b.length) > max) return max + 1;
  let prev2 = null, prev = Array.from({ length: b.length + 1 }, (_, j) => j);
  for (let i = 1; i <= a.length; i++) {
    const cur = [i];
    let rowMin = i;
    for (let j = 1; j <= b.length; j++) {
      const cost = a[i - 1] === b[j - 1] ? 0 : 1;
      let v = Math.min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost);
      if (prev2 && i > 1 && j > 1 && a[i - 1] === b[j - 2] && a[i - 2] === b[j - 1]) v = Math.min(v, prev2[j - 2] + 1);
      cur.push(v);
      if (v < rowMin) rowMin = v;
    }
    if (rowMin > max) return max + 1;
    prev2 = prev; prev = cur;
  }
  return prev[b.length];
}

const FIELD_WEIGHT = { term: 1, alias: .97, expansion: .95, az: .93, tr: .9, ru: .9 };

class Search {
  constructor(entries) {
    this.entries = entries;
    this.keys = [];               // {e, field, text, f(olded), words}
    for (const e of entries) {
      const add = (field, text) => {
        for (const part of String(text).split(/\s*[~;]\s*|,\s+/)) {
          const t = part.trim();
          if (!t) continue;
          const f = fold(t);
          if (f) this.keys.push({ e, field, text: t, f, words: f.split(' ') });
        }
      };
      add('term', e.term);
      (e.aliases || []).forEach(a => add('alias', a));
      if (e.expansion) add('expansion', e.expansion);
      for (const l of ['az', 'tr', 'ru']) if (e[l]) add(l, e[l]);
    }
    this.bodies = null;
  }

  bodyIndex() {
    if (!this.bodies) {
      const div = document.createElement('div');
      this.bodies = this.entries.map(e => { div.innerHTML = e.body || ''; return fold(div.textContent); });
    }
    return this.bodies;
  }

  query(q, limit = 60) {
    const fq = fold(q);
    if (!fq) return [];
    const qWords = fq.split(' ');
    const maxEd = fq.length < 4 ? 0 : fq.length < 7 ? 1 : 2;
    const best = new Map();       // entry -> {score, key}
    for (const k of this.keys) {
      let s = 0;
      if (k.f === fq) s = 100;
      else if (k.f.startsWith(fq)) s = 85 - Math.min(15, (k.f.length - fq.length) / 2);
      else if (qWords.every(w => k.words.some(x => x.startsWith(w)))) s = 65 - Math.min(10, k.words.length);
      else if (k.f.includes(fq)) s = 50;
      else if (maxEd) {
        // typo tolerance: whole key, or the key's leading part of the query's length
        const d = Math.min(editDistance(fq, k.f, maxEd),
          k.f.length > fq.length ? editDistance(fq, k.f.slice(0, fq.length), maxEd) + .5 : 99);
        if (d <= maxEd) s = 40 - 12 * d;
      }
      if (!s) continue;
      s *= FIELD_WEIGHT[k.field];
      const cur = best.get(k.e);
      if (!cur || s > cur.score) best.set(k.e, { score: s, key: k });
    }
    if (best.size < 15 && fq.length >= 3) {
      const bodies = this.bodyIndex();
      this.entries.forEach((e, i) => {
        if (!best.has(e) && bodies[i].includes(fq)) best.set(e, { score: 5, key: null });
      });
    }
    return [...best.entries()]
      .sort((a, b) => b[1].score - a[1].score || a[0].term.localeCompare(b[0].term))
      .slice(0, limit)
      .map(([e, m]) => ({ e, ...m }));
  }
}

window.Search = Search;
window.fold = fold;
