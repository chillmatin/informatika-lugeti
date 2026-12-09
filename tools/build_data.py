"""Stage 3: build/raw_entries.json + build/pages.json -> data/ (the editable dataset).

data/sections/<key>.json   entries of one dictionary section (symbols, a .. z), in book order
data/figures.json          figures with captions, image file, page and linked entry ids
data/figures/*.png         figure images cropped from the PDF at 200 dpi
data/manifest.json         section list, counts, source info

Head grammar (text before the first ' – ' outside brackets):
    term [(= alias, = alias)] [<pronunciation>] [(expansion [~ ru ~ tr ~ az])] [~ ru ~ tr ~ az]
"""
import html
import json
import os
import re
import shutil
import sys
import unicodedata
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(__file__))
from parse import split_head, SOFT, DASH   # noqa: E402

OPEN, CLOSE = '([<', ')]>'      # quotes are not brackets here (the book misuses “ as a closer)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUILD = os.path.join(ROOT, 'build')
DATA = os.path.join(ROOT, 'data')

CYR = re.compile(r'[А-Яа-яЁё]')
LABELS = {'Bax': 'see', 'Tut': 'compare', 'Sin': 'synonym'}
FIG_CODE = re.compile(r'^[A-ZƏÇŞÖÜĞİ]{1,2}-\d{2,3}[a-z]?$')
SECTION_KEYS = ['0'] + list('abcdefghijklmnopqrstuvwxyz')


# ------------------------------------------------------------------ helpers

def norm_space(s):
    return re.sub(r'\s+', ' ', s.replace(SOFT, '-')).strip()


def split_top(s, sep):
    """Split on `sep` at bracket depth 0."""
    out, cur, depth = [], '', 0
    for ch in s:
        if ch in OPEN:
            depth += 1
        elif ch in CLOSE:
            depth = max(0, depth - 1)
        if ch == sep and depth == 0:
            out.append(cur)
            cur = ''
        else:
            cur += ch
    out.append(cur)
    return out


def top_groups(s):
    """Yield (start, end, opener) of depth-0 bracket groups ( ... ) and < ... >."""
    depth, start = 0, None
    for i, ch in enumerate(s):
        if ch in OPEN:
            if depth == 0:
                start = i
            depth += 1
        elif ch in CLOSE and depth:
            depth -= 1
            if depth == 0 and start is not None:
                yield start, i + 1, s[start]
                start = None


def key(s):
    s = norm_space(s).casefold()
    s = s.strip(' .;,:')
    return re.sub(r'\s*-\s*', '-', s)


def loose(k):
    return re.sub(r'[\s\-]+', ' ', re.sub(r'[,.](?=\s|$)', '', k)).strip()


VOCAB = set()      # every word printed in the book (filled in main); real words are not misprints


def within_one(a, b):
    """Printed reference `a` is a misprint of head-word `b`: one transposition, one inserted or
    dropped letter inside a word / space / hyphen / plural 's', or one substituted letter when
    the printed word is not itself a word used anywhere in the book (XOR vs NOR stays apart)."""
    if a == b:
        return True
    la, lb = len(a), len(b)
    if abs(la - lb) > 1:
        return False
    i = 0
    while i < min(la, lb) and a[i] == b[i]:
        i += 1
    if any(x[i:i + 1].isdigit() for x in (a, b)):
        return False                                      # never fuzz numbers: WINDOWS 98 != Windows 8
    printed_word = (a[:i].split(' ')[-1] + a[i:].split(' ')[0]).casefold()
    if la == lb:
        if a[i + 2:] == b[i + 2:] and a[i:i + 2] == b[i:i + 2][::-1]:
            return True                                   # transposition
        if a[i + 1:] != b[i + 1:]:
            return False
        word = re.findall(r'[\w]+', a[:i + 1].split(' ')[-1] + a[i + 1:].split(' ')[0])
        start_of_word = i == 0 or a[i - 1] in ' -/'
        return bool(word) and word[0] not in VOCAB and not start_of_word
    long_, short = (a, b) if la > lb else (b, a)
    if long_[:i] + long_[i + 1:] != short:
        return False
    ch = long_[i]
    at_end = i == len(long_) - 1 or long_[i + 1] in ' -'
    if ch in ' -':
        return True
    if at_end:
        return ch == 's'                                  # plural only (not DIGITIZER -> digitize)
    return re.sub(r'[^\w]', '', printed_word) not in VOCAB   # SETTING is a word: not a misprint


SENSE_PREFIX = re.compile(r'^\s*(\d+)\.\s*')


def assign_langs(parts, issues):
    """parts after the term: Cyrillic -> ru; the rest -> tr then az (book order en~ru~tr~az)."""
    out = {}
    ru = [p for p in parts if CYR.search(p)]
    rest = [p for p in parts if not CYR.search(p)]
    if ru:
        out['ru'] = ' ~ '.join(ru)
    if len(rest) >= 2:
        out['tr'] = rest[0]
        out['az'] = ' ~ '.join(rest[1:])
        if len(rest) > 2:
            issues.append('more than 3 translation parts')
    elif len(rest) == 1:
        out['az'] = rest[0]
        issues.append('only one non-Russian translation: stored as az')
    if len(ru) > 1:
        issues.append('several Russian parts')
    return out


def parse_head(head, issues):
    e = {}
    parts = [p.strip() for p in split_top(head, '~')]
    if any(not p for p in parts[1:]):
        issues.append('empty part between ~ separators')
    parts = [p for p in parts if p] or ['']
    zone = parts[0]
    term = ''
    last = 0
    sense = None
    for a, b, op in list(top_groups(zone)):
        term += zone[last:a]
        last = b
        inner = zone[a + 1:b - 1].strip()
        if op == '<':
            e['pron'] = (e['pron'] + ', yaxud ' + inner) if 'pron' in e else inner
        elif op == '“':
            term += zone[a:b]          # quoted part of the term itself
        elif inner.startswith('='):
            e.setdefault('aliases', []).extend(
                norm_space(x.strip().lstrip('=').strip()) for x in split_top(inner, ',') if x.strip())
        else:
            chain = [x.strip() for x in split_top(inner, '~')]
            m = SENSE_PREFIX.match(chain[0])
            if m:
                sense = int(m.group(1))
                chain[0] = chain[0][m.end():]
            if len(chain) > 1:
                e['expansion'] = chain[0]
                e.update(assign_langs([c for c in chain[1:] if c], issues))
            elif 'expansion' in e:
                e['expansion'] += ' ' + zone[a:b]
            else:
                e['expansion'] = inner
    term += zone[last:]
    term = norm_space(re.sub(r'\s*,\s*yaxud\s*(?=,|$|\s)', ' ', term))   # '<bios>, yaxud <bayos>'
    term = norm_space(term)
    m = re.search(r'\s+(\d+)\.$', term)
    if m:
        sense = int(m.group(1))
        term = term[:m.start()]
    e['term'] = term
    rest = []
    for p in parts[1:]:
        m = SENSE_PREFIX.match(p)
        if m:
            sense = sense or int(m.group(1))
            p = p[m.end():]
        rest.append(p)
    if rest:
        langs = assign_langs(rest, issues)
        for k, v in langs.items():
            if k in e:
                issues.append(f'{k} given twice in head')
                e[k] += ' ~ ' + v
            else:
                e[k] = v
    if sense:
        e['head_sense'] = sense
    for k in ('expansion', 'pron', 'ru', 'tr', 'az'):
        if k in e:
            e[k] = norm_space(e[k])
    return e


# ------------------------------------------------------------------ body markup

TAGS = [('b', 'b'), ('i', 'i'), ('sc', 'sc'), ('code', 'code'), ('sup', 'sup'), ('sub', 'sub')]


def to_markup(runs):
    out = []
    for t, s in runs:
        if not t:
            continue
        st = set(s.split()) if ' ' in s else set(re.findall(r'code|sup|sub|sc|b|i', s))
        txt = html.escape(t, quote=False)
        if txt.strip() == '':
            out.append(txt)
            continue
        lead = txt[:len(txt) - len(txt.lstrip(' '))]
        trail = txt[len(txt.rstrip(' ')):]
        core = txt.strip(' ')
        for tag, flag in TAGS:
            if flag in st:
                core = f'<{tag}>{core}</{tag}>'
        out.append(lead + core + trail)
    s = ''.join(out)
    for tag, _ in TAGS:      # merge adjacent identical tags: </b><b> -> ''
        s = s.replace(f'</{tag}><{tag}>', '').replace(f'</{tag}> <{tag}>', ' ')
    s = re.sub(r'[ \t]+', ' ', s)
    s = re.sub(r' *\n *', '\n', s)
    return s.strip()


def style_set(s):
    return set(re.findall(r'code|sup|sub|sc|b|i', s))


def cut_runs(runs, start):
    """Runs from plain-text offset `start` on."""
    out, pos = [], 0
    for t, s in runs:
        if pos + len(t) <= start:
            pos += len(t)
            continue
        out.append([t[max(0, start - pos):], s])
        pos += len(t)
    return out


# ------------------------------------------------------------------ references

LABEL_RE = re.compile(r'\b(Bax|Tut|Sin)\s*:\s*')


def find_refs(plain, styles):
    """Return [(type, text, start, end)] for every target after Bax:/Tut:/Sin:."""
    refs = []
    for m in LABEL_RE.finditer(plain):
        i = m.end()
        depth = 0
        j = i
        while j < len(plain):
            ch = plain[j]
            if ch == '\n' or ch == ';':
                break
            if ch in '(':
                depth += 1
            elif ch == ')':
                if depth == 0:
                    break
                depth -= 1
            if ch == '.' and depth == 0:
                nxt = plain[j + 1:j + 2]
                if nxt == '' or nxt.isspace():
                    break
                if 'sc' not in styles[j] and not nxt.isalnum():
                    break
            if LABEL_RE.match(plain, j) and j > i:
                break
            j += 1
        seg = plain[i:j]
        pos = i
        for item in split_top(seg, ','):
            s = pos + len(item) - len(item.lstrip())
            txt = item.strip()
            pos += len(item) + 1
            if txt:
                refs.append((LABELS[m.group(1)], txt, s, s + len(txt)))
    return refs


# ------------------------------------------------------------------ main build

def slug(term, used):
    s = unicodedata.normalize('NFKC', term).casefold()
    s = re.sub(r'\s+', '-', s.strip())
    s = re.sub(r'[^\w\-.+#]', '', s)
    s = s.strip('-.') or 'sym-' + '-'.join(f'{ord(c):x}' for c in term.strip())[:40]
    base, n = s, 2
    while s in used:
        s = f'{base}-{n}'
        n += 1
    used.add(s)
    return s


def main():
    pages = json.load(open(f'{BUILD}/pages.json'))
    raw = json.load(open(f'{BUILD}/raw_entries.json'))
    page_info = {p['pdf_page']: p for p in pages}
    # sections from letter-opening pages
    openers = sorted(p['pdf_page'] for p in pages if p['letter_page'])
    assert len(openers) == 27, openers

    def section_of(pdf_page):
        return SECTION_KEYS[sum(1 for o in openers if o <= pdf_page) - 1]

    used = set()
    entries, issues_all = [], Counter()
    for r in raw:
        runs = r['runs']
        plain = ''.join(t for t, _ in runs)
        issues = []
        cut = split_head(plain)
        if cut is None:
            issues.append('no head dash')
            head, body_runs = plain, []
        else:
            head = plain[:cut]
            start = cut + 1
            while start < len(plain) and plain[start] in ' \n':
                start += 1
            body_runs = cut_runs(runs, start)
        e = parse_head(norm_space(head), issues)
        e['head'] = norm_space(head)
        e['_runs'] = body_runs
        e['pdf_page'] = r['first']['page']
        e['pdf_pages'] = r['pages']
        e['page'] = int(page_info[r['first']['page']]['printed_page'])
        e['_first'] = r['first']
        e['section'] = section_of(r['first']['page'])
        e['id'] = slug(e['term'], used)
        if issues:
            e['_issues'] = issues
            for i in issues:
                issues_all[i] += 1
        entries.append(e)

    vocab = Counter()
    for e in entries:     # running text only: small-caps reference targets may be the misprints
        vocab.update(w.casefold() for w in re.findall(r'\w+', e['head'] + ' ' +
                                                      ' '.join(t for t, st in e['_runs'] if 'sc' not in st)))
    VOCAB.update(w for w, n in vocab.items() if n >= 2)

    # ---- head-word index for cross references
    index = defaultdict(list)
    for e in entries:
        keys = {key(e['term'])}
        for a in e.get('aliases', []):
            keys.add(key(a))
        if 'expansion' in e:
            keys.add(key(e['term'] + ' (' + e['expansion'] + ')'))
            if re.fullmatch(r'[A-Z0-9\-/&.+]+', e['term']) and len(e['expansion']) > 3:
                keys.add(key(e['expansion']))          # 'CRT (cathode-ray tube)' <- CATHODE-RAY TUBE
            if re.fullmatch(r'[A-Z0-9][A-Z0-9\-/&.+ ]{0,12}', e['expansion']):
                keys.add(key(e['expansion']))          # 'first in, first out (FIFO)' <- FIFO
        for k in keys | {loose(k) for k in keys}:
            if e['id'] not in index[k]:
                index[k].append(e['id'])
    loose_keys = defaultdict(list)          # length bucket -> keys, for typo matching
    for k in index:
        if len(k) >= 8:
            loose_keys[len(k)].append(k)
    by_id = {e['id']: e for e in entries}

    def resolve(text):
        """Return (id, resolved_text, hyphen_choice). A deferred line-break hyphen (SOFT) is read
        both ways ('-' kept / dropped); the reading that names a head-word wins, else dropped."""
        variants = [('-', text.replace(SOFT, '-')), ('', text.replace(SOFT, ''))] if SOFT in text else [(None, text)]
        for ch, v in variants:
            k = key(v)
            for cand in (k, re.sub(r'\s*\(.*\)$', '', k), loose(k)):
                if cand in index:
                    return index[cand][0], v, ch
        return None, variants[-1][1], variants[-1][0]

    def resolve_typo(text):
        """Unique head-word within edit distance 1 (source misprints such as TRANSMISSON)."""
        k = loose(key(text))
        if len(k) < 8:
            return None
        hits = {index[c][0] for n in (len(k) - 1, len(k), len(k) + 1) for c in loose_keys.get(n, [])
                if within_one(k, c)}
        return hits.pop() if len(hits) == 1 else None

    figures_by_code = {}
    for p in pages:
        for f in p['figures']:
            if f.get('code'):
                figures_by_code.setdefault(f['code'], (p['pdf_page'], f))

    unresolved = Counter()
    ref_stats = Counter()
    for e in entries:
        runs = e.pop('_runs')
        plain = ''.join(t for t, _ in runs)
        styles = []
        for t, s in runs:
            styles.extend([s] * len(t))
        refs = []
        choice = {}                        # SOFT position -> '-' or ''
        found = find_refs(plain, styles)
        merged = []
        for item in found:
            # 'LAST IN, FIRST OUT' was split at its comma: re-join when only the whole resolves
            if merged and merged[-1][0] == item[0] and plain[merged[-1][3]:item[2]].strip() == ',':
                joined = plain[merged[-1][2]:item[3]]
                if resolve(joined.rstrip('.'))[0] and not (resolve(merged[-1][1].rstrip('.'))[0]
                                                           and resolve(item[1].rstrip('.'))[0]):
                    merged[-1] = (item[0], joined, merged[-1][2], item[3])
                    continue
            merged.append(item)
        for typ, txt, a, b in merged:
            clean = txt.rstrip('.')
            if FIG_CODE.match(norm_space(clean)) and norm_space(clean) in figures_by_code:
                e.setdefault('_fig_refs', []).append(norm_space(clean))
                ref_stats['figure'] += 1
                continue
            rid, resolved, ch = resolve(clean)
            if ch is not None:
                for p_ in range(a, b):
                    if plain[p_] == SOFT:
                        choice[p_] = ch
            ref = {'type': typ, 'text': norm_space(resolved)}
            if not rid:
                rid = resolve_typo(clean)
                if rid:
                    ref['match'] = 'fuzzy'          # printed target differs by one letter
                    ref_stats['resolved_fuzzy'] += 1
            if rid:
                ref['id'] = rid
                ref_stats['resolved'] += 1
            else:
                ref_stats['unresolved'] += 1
                unresolved[norm_space(resolved)] += 1
            refs.append(ref)
        newruns, pos = [], 0
        for t, s_ in runs:
            seg = list(t)
            for k_, c_ in enumerate(seg):
                if c_ == SOFT:
                    g = pos + k_
                    if g in choice:
                        seg[k_] = choice[g]
                    else:
                        # outside references: keep '-' only if the hyphenated word is a head-word
                        w = re.search(r'[^\s(),;:]*$', plain[:g]).group(0) + '-' + \
                            re.match(r'[^\s(),;:.]*', plain[g + 1:]).group(0)
                        seg[k_] = '-' if key(w) in index else ''
                        ref_stats['soft_outside_refs'] += 1
            pos += len(t)
            newruns.append([''.join(seg), s_])
        e['body'] = to_markup(newruns)
        if refs:
            e['refs'] = refs

    # ---- figures -> entries
    figs = []
    entry_lines = defaultdict(list)    # page -> [(col, y, entry_id)]
    lines_by_entry = json.load(open(f'{BUILD}/entry_lines.json'))
    for eid_idx, ls in enumerate(lines_by_entry):
        for (pg, col, y, top, bot) in ls:
            entry_lines[pg].append((col, y, top, bot, entries[eid_idx]['id']))
    link_stats = Counter()
    for p in pages:
        pg = p['pdf_page']
        for k, f in enumerate(p['figures']):
            fid = (f.get('code') or f'p{pg:03d}-{k + 1}').replace(' ', '')
            if any(x['id'] == fid for x in figs):
                fid = f'{fid}-p{pg:03d}'
            target, how = link_figure(pg, f, entry_lines, by_id, page_info)
            link_stats[how] += 1
            fig = {'id': fid, 'page': int(p['printed_page']), 'pdf_page': pg,
                   'file': 'figures/' + f['file'], 'caption': f['caption'], 'code': f.get('code'),
                   'text': f['text'], 'entries': [target] if target else [], 'link': how,
                   'bbox': f['bbox']}
            figs.append(fig)
    # one code on two pages (sub-figures a/b split over a page break, letters set apart):
    # a stray letter in the caption gives the suffix, else book order does
    by_code = defaultdict(list)
    for f in figs:
        if f['code']:
            by_code[f['code']].append(f)
    for code, fs in by_code.items():
        if len(fs) == 2 and not code[-1].islower():
            letters = []
            for f in fs:
                m = re.search(r'(?:^|\s)([ab])$', f['caption'])
                letters.append(m.group(1) if m else None)
                if m:
                    f['caption'] = f['caption'][:m.start()].strip()
            if letters[0] == letters[1]:
                letters = ['a', 'b']
            elif None in letters:
                known = next(x for x in letters if x)
                letters = [x or ('a' if known == 'b' else 'b') for x in letters]
            for f, x in zip(fs, letters):
                old_id = f['id']
                f['code'] = code + x
                f['id'] = f['code']
                for eid in f['entries']:
                    lst = by_id[eid].get('figures', [])
                    by_id[eid]['figures'] = [f['id'] if i == old_id else i for i in lst]
    fig_by_code = {f['code']: f for f in figs if f['code']}
    for e in entries:
        for c in e.pop('_fig_refs', []):
            f = fig_by_code.get(c)
            if f and e['id'] not in f['entries']:
                f['entries'].append(e['id'])
                link_stats['text_reference'] += 1
    for f in figs:
        for eid in f['entries']:
            by_id[eid].setdefault('figures', []).append(f['id'])

    write(entries, figs, issues_all, unresolved, ref_stats, link_stats)


def norm_words(s):
    s = unicodedata.normalize('NFKC', s).casefold()
    return set(w for w in re.findall(r'[\wə]+', s) if len(w) > 2)


SUFFIX_LETTERS = set('ləarnıiuüdsqğyçmkzş')    # letters Azerbaijani endings are made of


def word_match(w, c):
    """Entry word `w` matches caption word `c`: equal, or `c` is `w` plus an inflectional ending
    of at most 7 letters ('disk' ~ 'disklər', 'alqoritmi' ~ 'alqoritminin'; 'terminal' does not
    match 'terminator'). Returns 2 for exact, 1 for inflected, 0 for no match."""
    if w == c:
        return 2
    for base in (w, re.sub(r'(s?[ıiuü])$', '', w) if len(w) >= 6 else w):   # 'müstəvisi' -> 'müstəvi'
        rest = c[len(base):]
        if len(base) >= 4 and c.startswith(base) and 0 < len(rest) <= 7 and set(rest) <= SUFFIX_LETTERS:
            return 1
    return 0


def words_in(ww, cw):
    """(all entry words found in the caption words, number of exact matches)"""
    exact = 0
    for w in ww:
        m = max((word_match(w, c) for c in cw), default=0)
        if not m:
            return False, 0
        exact += m == 2
    return True, exact


def link_figure(pg, f, entry_lines, by_id, page_info):
    """Pick the entry a figure illustrates.
    1. caption match: an entry on this page (or the facing page) whose term / translation / expansion
       words are all contained in the caption (longest such entry wins);
    2. position: the entry whose text sits in the figure's column just above it (or below it if the
       figure tops the column); margin figures use the adjacent column.
    """
    cands = []
    for p in (pg, pg - 1, pg + 1):
        cands += [x for x in entry_lines.get(p, []) if x[4] not in [c[4] for c in cands]]
    cap = (f.get('caption') or '') + ' ' + (f.get('text') or '')[:200]
    cw = norm_words(cap)
    best, bl, weak = None, (0, 0), None
    if cw:
        for col, y, top, bot, eid in cands:
            e = by_id[eid]
            for fld in ('term', 'az', 'expansion', 'tr'):
                v = e.get(fld)
                if not v:
                    continue
                for alt in re.split(r',|~', v):
                    ww = norm_words(alt)
                    ok, exact = words_in(ww, cw) if ww else (False, 0)
                    if ok and len(ww) == 1 and not exact and len(next(iter(ww))) < 5:
                        # one short inflected word ('dövr' in 'dövri') is too weak to decide:
                        # kept as a fallback after the definition-phrase step, captions only
                        if f.get('caption') and weak is None:
                            weak = eid
                        ok = False
                    score = (len(' '.join(ww)), exact)
                    if ok and score > bl:
                        best, bl = eid, score
                    a = alt.strip()
                    # short symbol names (C#, C++, F#) glued to a suffix: 'C#dilində'
                    if fld == 'term' and len(a) <= 3 and re.search(r'[#+]', a) and (len(a), 9) > bl \
                            and re.search(r'(?<![\w#+])' + re.escape(a) + r'(?![#+])', cap):
                        best, bl = eid, (len(a), 9)
    if best:
        return best, 'caption'
    # caption phrase quoted in a nearby definition ('Klifford Berri' -> Atanasoff-Berry Computer):
    # the longest run of >= 2 consecutive caption words found in a body; ties are ambiguous
    # words are compared by their first 6 letters, so Azerbaijani case suffixes do not matter
    # ('Deykstra alqoritminin' ~ 'Deykstra alqoritmi')
    words = [w.casefold() for w in re.findall(r'\w[\w\-]*', re.sub(r'\([^)]*\)', ' ', f.get('caption') or ''), flags=re.U)]
    if len(words) >= 2:
        scores = {}
        for col, y, top, bot, eid in cands:
            bw = [w.casefold() for w in re.findall(r'\w[\w\-]*', re.sub(r'<[^>]+>', '', by_id[eid].get('body', '')))]

            def phrase_in(ph):
                # consecutive body words matching the caption phrase word by word, either side inflected
                return any(all(word_match(a, b) or word_match(b, a) for a, b in zip(ph, bw[j:j + len(ph)]))
                           for j in range(len(bw) - len(ph) + 1))
            for n in range(len(words), 1, -1):
                if any(phrase_in(words[i:i + n]) for i in range(len(words) - n + 1)):
                    scores[eid] = n
                    break
        if scores:
            top_n = max(scores.values())
            winners = [k for k, v in scores.items() if v == top_n]
            if len(winners) == 1:
                return winners[0], 'caption_in_body'
    if weak:
        return weak, 'caption_weak'
    x0, y0, x1, y1 = f['bbox']
    odd = pg % 2 == 1
    ranges = {'A': (170, 370), 'B': (370, 565)} if odd else {'A': (20, 215), 'B': (215, 410)}
    ov = {c: max(0, min(x1, b) - max(x0, a)) for c, (a, b) in ranges.items()}
    col = max(ov, key=ov.get)
    if ov[col] < 10:
        col = 'A' if odd else 'B'          # margin figure: the column beside the margin
    here = [x for x in entry_lines.get(pg, []) if x[0] == col]
    above = [x for x in here if x[3] <= y0 + 2]
    if above:
        return max(above, key=lambda x: x[1])[4], 'position_above'
    below = [x for x in here if x[2] >= y0 - 2]
    if below:
        return min(below, key=lambda x: x[1])[4], 'position_below'
    allp = entry_lines.get(pg, [])
    if allp:
        return min(allp, key=lambda x: abs(x[1] - y0))[4], 'position_page'
    return None, 'none'


def write(entries, figs, issues_all, unresolved, ref_stats, link_stats):
    if os.path.isdir(DATA):
        shutil.rmtree(DATA)
    os.makedirs(f'{DATA}/sections')
    os.makedirs(f'{DATA}/figures')
    order = ['id', 'term', 'aliases', 'pron', 'expansion', 'ru', 'tr', 'az', 'head_sense', 'body',
             'refs', 'figures', 'page', 'pdf_page']
    secs = defaultdict(list)
    for e in entries:
        o = {k: e[k] for k in order if k in e and e[k] not in (None, '', [])}
        o['head'] = e['head']
        if e.get('_issues'):
            o['issues'] = e['_issues']
        secs[e['section']].append(o)
    manifest = {'title': 'İnformatika terminlərinin izahlı lüğəti',
                'source': 'Informasiya_terminlerinin_izahli_lugeti.pdf (İsmayıl Calallı, 2017)',
                'sections': [], 'entries': len(entries), 'figures': len(figs)}
    for k in SECTION_KEYS:
        with open(f'{DATA}/sections/{k}.json', 'w') as fh:
            json.dump(secs[k], fh, ensure_ascii=False, indent=1)
        manifest['sections'].append({'key': k, 'file': f'sections/{k}.json', 'count': len(secs[k])})
    for f in figs:
        shutil.copy(f'{BUILD}/figures/{os.path.basename(f["file"])}', f'{DATA}/{f["file"]}')
    with open(f'{DATA}/figures.json', 'w') as fh:
        json.dump(figs, fh, ensure_ascii=False, indent=1)
    with open(f'{DATA}/manifest.json', 'w') as fh:
        json.dump(manifest, fh, ensure_ascii=False, indent=1)
    report = {'issues': issues_all, 'refs': ref_stats, 'figure_links': link_stats,
              'unresolved_refs': unresolved.most_common()}
    with open(f'{BUILD}/build_report.json', 'w') as fh:
        json.dump(report, fh, ensure_ascii=False, indent=1)
    print(json.dumps({k: v for k, v in report.items() if k != 'unresolved_refs'}, ensure_ascii=False, indent=1))
    print('unresolved distinct', len(unresolved), unresolved.most_common(40))


if __name__ == '__main__':
    main()
