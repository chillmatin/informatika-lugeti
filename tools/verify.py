"""Deterministic checks that data/ matches the PDF. Writes build/verify_report.json and prints a
summary. Exit status 1 if a hard check fails.

 1. glyph accounting   every glyph on the dictionary pages went to exactly one bucket
 2. poppler cross-check per page, the multiset of characters seen by an independent PDF engine
                       (poppler's pdftotext) equals the multiset our pipeline read
 3. entry fidelity     each entry's stored text (head + body, markup removed) is, character for
                       character, the text of the source lines it was built from (only spaces and
                       line-break hyphens may differ)
 4. glossary check     the book's own RU/TR/AZ -> EN indexes (pages 832-993) are matched against the
                       translations parsed from the entry heads
 5. order              head-words follow the book's alphabetical order
 6. integrity          every reference id / figure id / image file exists; codes have no gaps
"""
import glob
import html
import json
import os
import re
import subprocess
import sys
import unicodedata
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(__file__))
from stext import load_chars, build_lines           # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUILD = os.path.join(ROOT, 'build')
DATA = os.path.join(ROOT, 'data')
FIRST, LAST = 13, 832
GLOSSARIES = {'ru': (833, 890), 'tr': (891, 940), 'az': (941, 994)}

report = {}
hard_fail = []


def load_entries():
    man = json.load(open(f'{DATA}/manifest.json'))
    out = []
    for s in man['sections']:
        for e in json.load(open(f'{DATA}/{s["file"]}')):
            e['_section'] = s['key']
            out.append(e)
    return out


def strip_markup(s):
    return html.unescape(re.sub(r'<[^>]+>', '', s))


# ---------------------------------------------------------------- 1 + 2

def check_glyphs():
    acc = json.load(open(f'{BUILD}/glyph_accounting.json'))
    parts = sum(v for k, v in acc.items() if k.startswith('glyphs_') and k != 'glyphs_total')
    ok = parts == acc['glyphs_total']
    report['1_glyph_accounting'] = {'total': acc['glyphs_total'], 'sum_of_buckets': parts, 'ok': ok,
                                    'buckets': {k: v for k, v in acc.items() if k.startswith('glyphs_')}}
    if not ok:
        hard_fail.append('glyph accounting')

    # Independent engine: poppler's pdftotext on the same repaired PDF. Characters are compared
    # as multisets per page after NFKC (so the ligature ﬁ equals f+i and Arabic presentation
    # forms equal their base letters) and without invisible format characters (zero-width
    # space, bidi marks). Raw mode keeps a few overprinted duplicate glyphs that layout mode,
    # like MuPDF, removes: a page passes if either mode agrees, and the mode is recorded.
    SYM = ('SymbolMT', 'Wingdings-Regular', 'Wingdings2', 'Wingdings3')
    import xml.etree.ElementTree as ET

    def norm(counter_src):
        out = Counter()
        for c in counter_src:
            for k in unicodedata.normalize('NFKC', c):
                if not k.isspace() and k != '\f' and unicodedata.category(k) != 'Cf':
                    out[k] += 1
        return out

    diffs, modes = [], Counter()
    total_ours = total_pop = 0
    for p in range(FIRST, LAST + 1):
        W, H, chars = load_chars(f'{BUILD}/stext/{p}.xml')
        # glyphs we remapped on purpose (symbol fonts, see stext.map_glyph) are left out on both sides
        ours = norm(c.c for c in chars if c.font.split('+')[-1] not in SYM)
        raw_sym = norm(ch.get('c') for f in ET.parse(f'{BUILD}/stext/{p}.xml').getroot().iter('font')
                       if f.get('name').split('+')[-1] in SYM for ch in f.iter('char')
                       if not int(ch.get('flags', '0')) & 512)
        best = None
        for mode in (['-raw'], []):
            txt = subprocess.run(['pdftotext', *mode, '-f', str(p), '-l', str(p), f'{BUILD}/fixed.pdf', '-'],
                                 capture_output=True, text=True).stdout
            pop = norm(txt)
            pop.subtract(raw_sym)
            pop = +pop
            if best is None or pop == ours:
                best = (mode, pop)
            if pop == ours:
                break
        mode, pop = best
        total_ours += sum(ours.values())
        total_pop += sum(pop.values())
        if pop == ours:
            modes['raw' if mode else 'layout'] += 1
        else:
            diffs.append({'page': p, 'only_pdftotext': dict((pop - ours).most_common(8)),
                          'only_ours': dict((ours - pop).most_common(8))})
    report['2_poppler_crosscheck'] = {'pages': LAST - FIRST + 1, 'pages_identical': LAST - FIRST + 1 - len(diffs),
                                      'matched_mode': dict(modes),
                                      'chars_ours': total_ours, 'chars_pdftotext': total_pop,
                                      'differences': diffs[:50]}


# ---------------------------------------------------------------- 3

def check_fidelity(entries):
    raw_lines = json.load(open(f'{BUILD}/entry_lines.json'))
    pages = {p['pdf_page']: p for p in json.load(open(f'{BUILD}/pages.json'))}
    index = {}
    for p in pages.values():
        for l in p['flow']:
            index[(p['pdf_page'], l['col'], l['y'])] = ''.join(t for t, _ in l['runs'])
    assert len(raw_lines) == len(entries), (len(raw_lines), len(entries))

    def squash(s):
        return re.sub(r'[\s\-­]', '', s)

    bad = []
    for e, ls in zip(entries, raw_lines):
        src = ''.join(index[(pg, col, y)] for pg, col, y, _, _ in ls)
        mine = e['head'] + ('–' if e.get('body') or e['head'] else '') + strip_markup(e.get('body', ''))
        a, b = squash(src), squash(mine)
        if a != b:
            # heads printed without a dash ('WAP <vəp> 1. Bax:') have no dash in the source
            if squash(e['head'] + strip_markup(e.get('body', ''))) == a:
                continue
            i = next((k for k in range(min(len(a), len(b))) if a[k] != b[k]), min(len(a), len(b)))
            bad.append({'id': e['id'], 'at': i, 'source': a[max(0, i - 30):i + 30], 'stored': b[max(0, i - 30):i + 30]})
    report['3_entry_fidelity'] = {'entries': len(entries), 'mismatches': len(bad), 'examples': bad[:30]}
    if bad:
        hard_fail.append('entry fidelity')


# ---------------------------------------------------------------- 4

def parse_glossary(first, last):
    pairs = []
    for p in range(first, last + 1):
        W, H, chars = load_chars(f'{BUILD}/stext/{p}.xml')
        chars = [c for c in chars if 60 < c.y < 686 and c.size < 12]
        occ = Counter()
        for c in chars:
            for x in range(int(c.x0), int(c.x1) + 1):
                occ[x] += 1
        runs, cur = [], []
        for x in range(150, 450):
            if occ[x] == 0:
                cur.append(x)
            elif cur:
                runs.append(cur)
                cur = []
        if cur:
            runs.append(cur)
        best = max(runs, key=len) if runs else None
        mid = (best[0] + best[-1]) / 2 if best else W / 2
        for side in (0, 1):
            cs = [c for c in chars if (c.x0 < mid) == (side == 0) and c.x0 < 505 and c.x0 > 22]
            cur = None
            for l in build_lines(cs):
                t = re.sub(r'\s+', ' ', l.text).strip()
                if not t:
                    continue
                bold_start = l.chars[0].bold if l.chars else False
                if bold_start and re.search(r'\s–(\s|$)', t):
                    if cur:
                        pairs.append(cur)
                    cur = t
                elif cur is not None:
                    cur = (cur[:-1] if cur.endswith('-') and not cur.endswith(' -') else cur + ' ') + t
            if cur:
                pairs.append(cur)
    out = []
    for t in pairs:
        foreign, _, en = t.partition(' – ')
        out.append((foreign.strip(), en.strip()))
    return out


def fold(s):
    s = unicodedata.normalize('NFKC', s).casefold().replace('ё', 'е')
    s = re.sub(r'[“”"«»„]', '', s)
    s = re.sub(r'\s*-\s*', '-', s)
    return re.sub(r'\s+', ' ', s).strip(' .,;')


def check_glossaries(entries):
    by_en = defaultdict(list)
    for e in entries:
        for k in {fold(e['term'])} | {fold(a) for a in e.get('aliases', [])} | \
                ({fold(e['term'] + ' (' + e['expansion'] + ')'), fold(e['expansion'])} if e.get('expansion') else set()):
            by_en[k].append(e)
    res = {}
    for lang, (a, b) in GLOSSARIES.items():
        pairs = parse_glossary(a, b)
        found = fuzzy = 0
        missing = []
        for foreign, en in pairs:
            # 'term – 1) a; 2) b' lists several English heads
            ens = [x.strip() for x in re.split(r'\d\)\s*|;', en) if x.strip()]
            ok = False
            hits = []
            for x in ens:
                hits += by_en.get(fold(x), []) + by_en.get(fold(re.sub(r'\s*\(.*\)$', '', x)), [])
            ff = fold(foreign)
            for e in hits:
                fields = ' ~ '.join(fold(e.get(lang, '')) for _ in [0]) + ' ' + fold(strip_markup(e.get('body', ''))[:400])
                alts = [fold(v) for v in re.split(r'[,~;]', e.get(lang, ''))]
                if ff == fold(e.get(lang, '')) or ff in alts or all(fold(v) in alts for v in ff.split(', ')):
                    ok = True
                    break
            if ok:
                found += 1
                continue
            if any(ff and ff in fold(e.get(lang, '') + ' ' + e['head'] + ' ' + strip_markup(e.get('body', ''))[:600]) for e in hits):
                fuzzy += 1
                continue
            missing.append({'glossary': foreign, 'en': en, 'entry_found': bool(hits),
                            'entry_value': hits[0].get(lang) if hits else None})
        res[lang] = {'pairs': len(pairs), 'exact': found, 'found_in_head_or_body': fuzzy,
                     'not_found': len(missing), 'not_found_examples': missing[:40]}
    report['4_glossary_crosscheck'] = res


# ---------------------------------------------------------------- 5 + 6

AZ_ORDER = 'aäbcçdeəfgğhxıiİjkqlmnoöprsştuüvyz'


def sort_key(s):
    s = unicodedata.normalize('NFKD', s.casefold())
    s = ''.join(c for c in s if c.isalnum())
    return s


def check_order(entries):
    inv = []
    by_sec = defaultdict(list)
    for e in entries:
        by_sec[e['_section']].append(e)
    for sec, es in by_sec.items():
        if sec == '0':
            continue
        for a, b in zip(es, es[1:]):
            if sort_key(a['term']) > sort_key(b['term']) and not sort_key(b['term']).startswith(sort_key(a['term'])):
                inv.append(f"{a['term']}  >  {b['term']}  (p{b['page']})")
    first_letter_bad = [e['term'] for e in entries if e['_section'] != '0'
                        and sort_key(e['term'])[:1] != e['_section']]
    report['5_order'] = {'adjacent_inversions': len(inv), 'examples': inv[:60],
                         'wrong_section_letter': first_letter_bad[:40], 'wrong_section_count': len(first_letter_bad)}


def check_integrity(entries):
    ids = {e['id'] for e in entries}
    figs = json.load(open(f'{DATA}/figures.json'))
    fids = {f['id'] for f in figs}
    dangling = [(e['id'], r['id']) for e in entries for r in e.get('refs', []) if 'id' in r and r['id'] not in ids]
    unresolved = [(e['id'], r['text']) for e in entries for r in e.get('refs', []) if 'id' not in r]
    badfig = [(e['id'], f) for e in entries for f in e.get('figures', []) if f not in fids]
    missing_files = [f['file'] for f in figs if not os.path.exists(f'{DATA}/{f["file"]}')]
    unlinked = [f['id'] for f in figs if not f['entries']]
    dup_ids = [k for k, v in Counter(e['id'] for e in entries).items() if v > 1]
    # every resolved reference must be findable in its entry's small caps (the UI links it there)
    unlocatable = []
    for e in entries:
        body = e.get('body', '')
        sc = ' '.join(html.unescape(re.sub(r'<[^>]+>', '', m)) for m in re.findall(r'<sc>(.*?)</sc>', body, re.S))
        lab = re.search(r'<i>(Bax|Tut|Sin)</i>', body)
        tail = html.unescape(re.sub(r'<[^>]+>', '', body[lab.start():])) if lab else ''
        for r in e.get('refs', []):
            if 'id' in r and r['text'] not in sc and r['text'] not in tail:
                unlocatable.append((e['id'], r['text']))
    codes = defaultdict(list)
    for f in figs:
        if f['code']:
            m = re.match(r'^([A-ZƏÇŞÖÜĞİ]{1,2})-(\d+)([a-z])?', f['code'])
            if m:
                codes[m.group(1)].append((int(m.group(2)), m.group(3) or ''))
    gaps = {}
    for k, v in codes.items():
        nums = [n for n, _ in v]
        miss = sorted(set(range(1, max(nums) + 1)) - set(nums))
        dup = [f'{n}{s}' for (n, s), c in Counter(v).items() if c > 1]
        if miss or dup:
            gaps[k] = {'max': max(nums), 'missing': miss, 'duplicated': dup}
    report['6_integrity'] = {
        'entries': len(entries), 'figures': len(figs), 'duplicate_ids': dup_ids,
        'dangling_refs': dangling, 'refs_total': sum(len(e.get('refs', [])) for e in entries),
        'refs_unresolved': len(unresolved), 'unresolved_examples': unresolved[:80],
        'figure_ids_missing': badfig, 'figure_files_missing': missing_files,
        'figures_without_entry': unlinked, 'figure_code_gaps': gaps,
        'refs_not_in_small_caps': unlocatable}
    if dangling or badfig or missing_files or dup_ids:
        hard_fail.append('integrity')


def main():
    entries = load_entries()
    check_glyphs()
    check_fidelity(entries)
    check_glossaries(entries)
    check_order(entries)
    check_integrity(entries)
    report['hard_failures'] = hard_fail
    json.dump(report, open(f'{BUILD}/verify_report.json', 'w'), ensure_ascii=False, indent=1)
    r = report
    print('1 glyph accounting:', r['1_glyph_accounting']['ok'], r['1_glyph_accounting']['total'])
    pc = r['2_poppler_crosscheck']
    print('2 poppler: identical pages', pc['pages_identical'], '/', pc['pages'], 'chars', pc['chars_ours'], pc['chars_pdftotext'])
    print('3 fidelity mismatches:', r['3_entry_fidelity']['mismatches'], '/', r['3_entry_fidelity']['entries'])
    for k, v in r['4_glossary_crosscheck'].items():
        print('4 glossary', k, {x: v[x] for x in ('pairs', 'exact', 'found_in_head_or_body', 'not_found')})
    print('5 order inversions:', r['5_order']['adjacent_inversions'], 'wrong section:', r['5_order']['wrong_section_count'])
    i = r['6_integrity']
    print('6 integrity: dangling', len(i['dangling_refs']), 'unresolved', i['refs_unresolved'], '/', i['refs_total'],
          'fig missing', len(i['figure_ids_missing']), 'files missing', len(i['figure_files_missing']),
          'unlinked figs', len(i['figures_without_entry']), 'code gaps', len(i['figure_code_gaps']),
          'refs not in small caps', len(i['refs_not_in_small_caps']))
    print('HARD FAILURES:', hard_fail or 'none')
    sys.exit(1 if hard_fail else 0)


if __name__ == '__main__':
    main()
