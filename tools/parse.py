"""Stage 2: build/pages.json -> entries.

Reading order: page by page, column A then B, top to bottom. An entry starts at a paragraph whose
first line opens with a bold head-word and whose head (text before the first ' – ' outside
brackets) is set mostly in bold. Paragraph breaks are measured from line spacing (body leading is
12.2pt, entries are separated by an empty line, ~24pt).
"""
import json
import os
import re
import sys
import unicodedata
from collections import Counter, defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUILD = os.path.join(ROOT, 'build')

DASH = '–'
OPEN, CLOSE = '([<“', ')]>”'
SOFT = '\u00ad'      # line-break hyphen between capitals, resolved against head-words
TERMINAL = set('.!?;:)”»"\'')


# ---------------------------------------------------------------- line stream

def line_text(l):
    return ''.join(t for t, _ in l['runs'])


def load_stream(pages):
    lines, figs = [], []
    for pg in pages:
        p = pg['pdf_page']
        for col in ('A', 'B'):
            for l in sorted((l for l in pg['flow'] if l['col'] == col), key=lambda l: l['y']):
                l = dict(l)
                l['page'] = p
                lines.append(l)
        for k, f in enumerate(pg['figures']):
            f = dict(f)
            f['page'] = p
            f['idx'] = k
            figs.append(f)
    return lines, figs


def col_range(page, col):
    if page % 2 == 1:
        return (170, 370) if col == 'A' else (370, 565)
    return (20, 215) if col == 'A' else (215, 410)


def figure_between(figs_by_page, a, b):
    lo, hi = col_range(a['page'], a['col'])
    for f in figs_by_page.get(a['page'], []):
        x0, y0, x1, y1 = f['bbox']
        if min(x1, hi) - max(x0, lo) > 20 and y0 >= a['bot'] - 2 and y1 <= b['top'] + 2:
            return True
    return False


# ---------------------------------------------------------------- header detection

def bracket_depths(text):
    """Per-character nesting depth for ( [ < and a separate 'inside quotes' flag. The book
    sometimes closes a quote with “ instead of ”, so a second “ inside a quote closes it."""
    depth, quoted, out = 0, False, []
    for ch in text:
        if ch in '([<':
            depth += 1
        elif ch in ')]>':
            depth = max(0, depth - 1)
        elif ch == '“':
            quoted = not quoted
        elif ch == '”':
            quoted = False
        out.append((depth, quoted))
    return out


def split_head(text):
    """Index of the ' – ' that ends the head (outside brackets/quotes). Heads printed without
    the dash ("WAP <vəp> 1. Bax: ...") end at the first ' 1. ' sense number. None if neither."""
    d = bracket_depths(text)
    for i, ch in enumerate(text):
        if ch == DASH and d[i] == (0, False) and i > 0 and text[i - 1] in ' \n”"':
            return i
    m = re.search(r'\s1\.\s', text)
    if m and d[m.start()] == (0, False):
        return m.start()
    return None


SENSE_RE = re.compile(r'^\s*\d+\.(\s|$)')


def header_like(par_lines):
    """True if a paragraph opens with a dictionary head-word."""
    first = par_lines[0]['runs']
    lead = next(((t, s) for t, s in first if t.strip()), None)
    if lead is None or 'b' not in lead[1]:
        return False
    if SENSE_RE.match(lead[0]) or SENSE_RE.match(line_text(par_lines[0])) or lead[0].lstrip()[:1] in '·•':
        return False
    runs = [r for l in par_lines[:14] for r in l['runs'] + [[' ', '']]]
    text = ''.join(t for t, _ in runs)
    cut = split_head(text)
    if cut is None or cut > 400:
        return False
    # share of bold characters in the head, ignoring bracketed parts and the joiner 'yaxud'
    flat = ''.join(t for t, _ in runs)
    d = bracket_depths(flat)
    sty = [s for t, s in runs for _ in t]
    skip = set()
    for m in re.finditer(r'\byaxud\b', flat[:cut]):
        skip.update(range(m.start(), m.end()))
    bold = tot = 0
    for i in range(cut):
        ch = flat[i]
        if d[i][0] == 0 and not ch.isspace() and ch not in '~,()<>' and i not in skip:
            tot += 1
            bold += 'b' in sty[i]
    return tot > 0 and bold / tot >= 0.6


# ---------------------------------------------------------------- segmentation

def segment(lines, figs):
    figs_by_page = defaultdict(list)
    for f in figs:
        figs_by_page[f['page']].append(f)
    # paragraphs
    pars = []
    for i, l in enumerate(lines):
        if i == 0:
            pars.append({'lines': [l], 'brk': 'yes'})
            continue
        p = lines[i - 1]
        if p['page'] == l['page'] and p['col'] == l['col']:
            if figure_between(figs_by_page, p, l):
                brk = 'unknown'
            elif l['y'] - p['y'] > 16:
                brk = 'yes'
            elif re.search(r'[.;)]\s*$', line_text(p)) and header_like(lines[i:i + 14]) \
                    and strict_head(lines[i:i + 14]):
                brk = 'tight'    # entry set without the blank line before it
            else:
                brk = 'no'
        else:
            brk = 'unknown'
        if brk == 'no':
            pars[-1]['lines'].append(l)
        else:
            pars.append({'lines': [l], 'brk': brk})
    # paragraphs -> entries
    entries = []
    for k, par in enumerate(pars):
        prev_end = line_text(pars[k - 1]['lines'][-1]).rstrip() if k else ''
        look = par['lines'] + [l for q in pars[k + 1:k + 4] if q['brk'] != 'yes' for l in q['lines']]
        hl = header_like(look)
        head_open = bool(entries) and split_head(entry_text(entries[-1])) is None
        if entries and par['brk'] != 'yes' and (open_depth(entry_text(entries[-1])) > 0
                                                 or prev_end.endswith(('~', ','))):
            head_open = True     # text ends inside brackets or mid-list: cannot be a new entry
        if head_open:
            new = False          # previous head not finished yet (head broken across columns)
        elif par['brk'] in ('yes', 'tight'):
            new = hl
        else:   # column/page top or across a figure: continue unless it is clearly a new head
            new = hl and not prev_end.endswith('-')
        if new or not entries:
            entries.append({'pars': [par]})
        else:
            entries[-1]['pars'].append(par)
    return entries


def strict_head(lines):
    """A line-initial head without a preceding blank line is accepted only in the book's full
    form: bold term, then '~' translations or '– Bax:' / '<pron>' / '(= alias)'."""
    t = ' '.join(line_text(l) for l in lines[:6])
    runs = lines[0]['runs']
    if not runs or 'b' not in runs[0][1] or re.match(r'\s*\d+\.', runs[0][0]):
        return False
    h = split_head(t)
    head = t[:h] if h is not None else t[:200]
    return bool(re.search(r'~|^[^–]{1,80}–\s*(Bax|Sin|Tut)\s*:|^[^<]{1,60}<[^>]+>|\(=', head + t[h:h + 12] if h else head))


def open_depth(text):
    """Bracket depth at the end of `text`. '<' opens only a pronunciation-style '<word…>' with its
    '>' within 40 characters (or at the very end), so 'cout << x' and 'a < b' do not count."""
    d, in_quote = 0, False
    for i, ch in enumerate(text):
        if ch in '“”':
            # the book sometimes closes a quote with “ as well: treat quotes as a toggle
            if in_quote or ch == '”':
                if in_quote:
                    d = max(0, d - 1)
                in_quote = False
            else:
                in_quote = True
                d += 1
        elif ch == '<':
            nxt = text[i + 1:i + 41]
            if nxt[:1].isalpha() and ('>' in nxt or len(nxt) < 40):
                d += 1
        elif ch == '>':
            d = max(0, d - 1)
        elif ch in '([':
            d += 1
        elif ch in ')]':
            d = max(0, d - 1)
    return d


def entry_text(e):
    return ' '.join(line_text(l) for p in e['pars'] for l in p['lines'])


# ---------------------------------------------------------------- text assembly

AZ_SUFFIXES = ('lar', 'lər', 'dak', 'dək', 'lam', 'ləm', 'mal', 'məl', 'may', 'məy', 'man', 'mən',
               'nın', 'nin', 'dan', 'dən', 'lik', 'lık', 'luq', 'lük')
WORD_TAIL = re.compile(r'([\wəƏıİ]+)-$')
WORD_HEAD = re.compile(r'^([\wəƏıİ]+)')


class Hyphenation:
    """Decide whether a line-final hyphen is a soft (typesetting) hyphen or a real one, using the
    book's own vocabulary: words that occur unbroken inside lines."""

    def __init__(self, lines):
        self.plain = Counter()
        self.hyph = Counter()
        for l in lines:
            t = line_text(l)
            toks = re.findall(r'[\wəƏıİ]+(?:-[\wəƏıİ]+)*', t)
            if toks and t.rstrip().endswith('-'):
                toks = toks[:-1]
            toks = toks[1:]                                  # first token may be a fragment
            for tok in toks:
                low = tok.lower()
                if '-' in low:
                    self.hyph[low] += 1
                else:
                    self.plain[low] += 1
        self.plain_prefix = Counter()
        for w, n in self.plain.items():
            for k in range(4, min(len(w), 12) + 1):
                self.plain_prefix[w[:k]] += n
        self.hyph_pairs = Counter()
        for w, n in self.hyph.items():
            parts = w.split('-')
            for a, b in zip(parts, parts[1:]):
                self.hyph_pairs[(a, b[:4])] += n
        self.decisions = Counter()
        self.undecided = []

    def keep_hyphen(self, left, right, ctx):
        a, b = left.lower(), right.lower()
        joined = a + b
        if left.isupper() and right.isupper():
            self.decisions['deferred_caps'] += 1
            return None                         # cross-reference capitals: resolved against head-words
        j = self.plain.get(joined, 0) or self.plain_prefix.get(joined[:min(len(joined), len(a) + 3, 12)], 0)
        h = self.hyph.get(a + '-' + b, 0) + self.hyph_pairs.get((a, b[:4]), 0)
        if h and not j:
            self.decisions['kept'] += 1
            return True
        if j and not h:
            self.decisions['joined'] += 1
            return False
        if j and h:
            self.decisions['both_seen'] += 1
            return h > j
        if right[:1].isupper() and left[-1:].islower():
            self.decisions['kept_case'] += 1
            return True
        if left.isupper() and len(left) > 1 and right[:1].islower():
            self.decisions['kept_acronym_suffix'] += 1      # LISP-də, IBM-совместимый
            return True
        if a[-1:].isdigit():
            self.decisions['kept_digit'] += 1                 # 3-bitli, 16-rəngli
            return True
        if b.startswith(AZ_SUFFIXES):
            self.decisions['joined_suffix'] += 1           # şirkət-|lərdən, dünya-|dakı
            return False
        if (len(a) >= 3 and len(b) >= 4 and self.plain.get(a, 0) >= 1 and self.plain.get(b, 0) >= 1):
            self.decisions['kept_two_words'] += 1            # iqtisadi-statistik
            self.undecided.append(ctx + '  [kept]')
            return True
        self.decisions['default_joined'] += 1
        self.undecided.append(ctx)
        return False


def assemble(entry, hyph):
    """Join an entry's lines into styled runs: [[text, style], ...] with '\n' between paragraphs
    and between code lines."""
    out = []
    pages = []
    for pi, par in enumerate(entry['pars']):
        if pi and out and par['brk'] == 'yes':
            out.append(['\n', ''])         # real paragraph break inside the entry
        for li, l in enumerate(par['lines']):
            if l['page'] not in pages:
                pages.append(l['page'])
            runs = [list(r) for r in l['runs']]
            if out and out[-1][0] != '\n':
                prev_style = out[-1][1]
                cur_style = runs[0][1] if runs else ''
                prev_t = ''.join(t for t, _ in out[-12:])
                is_code = 'code' in prev_style and 'code' in cur_style
                m1 = WORD_TAIL.search(prev_t)
                m2 = WORD_HEAD.match(''.join(t for t, _ in runs))
                if is_code:
                    out.append(['\n', ''])
                elif m1 and m2:
                    ctx = f"{l['page']}: {m1.group(1)}-|{m2.group(1)}"
                    k = hyph.keep_hyphen(m1.group(1), m2.group(1), ctx)
                    if k is None:
                        out[-1][0] = out[-1][0][:-1] + SOFT    # decided later (see resolve_soft)
                    elif not k:
                        out[-1][0] = out[-1][0][:-1]           # drop soft hyphen
                elif prev_t.endswith('-') and re.search(r'[\wəƏ]-$', prev_t):
                    pass                                    # e.g. 'Ethernet-' + digit: keep, no space
                elif not prev_t.endswith((' ', '\n')):
                    out.append([' ', ''])
            out.extend(runs)
    # merge and normalise spaces
    merged = []
    for t, s in out:
        if merged and merged[-1][1] == s:
            merged[-1][0] += t
        else:
            merged.append([t, s])
    return merged, pages


def runs_plain(runs):
    return ''.join(t for t, _ in runs)


def main():
    pages = json.load(open(f'{BUILD}/pages.json'))
    lines, figs = load_stream(pages)
    entries = segment(lines, figs)
    hyph = Hyphenation(lines)
    out, pos = [], []
    for e in entries:
        pos.append([(l['page'], l['col'], l['y'], l['top'], l['bot']) for par in e['pars'] for l in par['lines']])
        runs, pgs = assemble(e, hyph)
        out.append({'runs': runs, 'pages': pgs,
                    'first': {k: e['pars'][0]['lines'][0][k] for k in ('page', 'col', 'y')}})
    json.dump(out, open(f'{BUILD}/raw_entries.json', 'w'), ensure_ascii=False)
    json.dump(pos, open(f'{BUILD}/entry_lines.json', 'w'))
    json.dump({'decisions': hyph.decisions, 'undecided': hyph.undecided},
              open(f'{BUILD}/hyphenation.json', 'w'), ensure_ascii=False, indent=1)
    print('entries', len(out), dict(hyph.decisions))


if __name__ == '__main__':
    main()
