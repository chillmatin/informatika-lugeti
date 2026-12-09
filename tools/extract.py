"""Stage 1: PDF pages -> build/pages.json (styled flow lines, figures, captions) + figure crops.

Every glyph on pages 13-832 is assigned to exactly one bucket (flow, figure, caption, margin,
furniture, decoration); the counts are written to build/glyph_accounting.json so the checker can
prove nothing was silently dropped.
"""
import json
import os
from PIL import Image, ImageDraw
from collections import Counter
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(__file__))
from stext import Line, load_chars, build_lines          # noqa: E402
from layout import zone_of                         # noqa: E402
from regions import detect                         # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUILD = os.path.join(ROOT, 'build')
FIRST, LAST = 13, 832          # PDF pages holding the dictionary (printed pages 12-831)
CAPTION_RE = re.compile(r"^(?:[a-z] )?([A-ZƏÇŞÖÜĞİ0-9]{1,2}-\d{2,3})(?: ?[a-z])?\.\s*")
ALPHABET = 'abcdefghijklmnopqrstuvwxyz'
FIG_REF_RE = re.compile(r'^[A-ZƏÇŞÖÜĞİ]{1,2}-\d{2,3}[a-z]?[.,;]?$')


def body_like(c):
    fam = c.font.split('+')[-1]
    return not fam.startswith(('Arial', 'Tahoma', 'Candara')) and 8.5 <= c.size <= 12.5


def is_deco_font(c):
    return c.font.split('+')[-1].startswith(('Tahoma-Bold', 'Candara'))


def alphabet_strip_bottom(lines):
    """On a letter-opening page the masthead ends with an a..z strip; return its bottom y."""
    for l in lines:
        if l.text.replace(' ', '').lower() in (ALPHABET, '0123456789'):
            return l.bot
    return None


def style_of(c, base_y):
    fam = c.font.split('+')[-1]
    st = set()
    if c.bold:
        st.add('b')
    if c.italic:
        st.add('i')
    if fam.startswith('Courier'):
        st.add('code')
    if c.size < 8.5 and c.y < base_y - 1.5:
        st.add('sup')
    elif c.size < 8.5 and c.y > base_y + 1.0:
        st.add('sub')
    elif 8.5 <= c.size < 9.6 and not fam.startswith('Courier') and (c.c.isupper() or not c.c.isalpha()):
        st.add('sc')        # small caps: cross-reference targets are set in 8.8pt capitals
    return st


def runs_of(line, stats):
    """Turn a rebuilt line into [[text, style], ...], inserting a space at wide un-spaced gaps."""
    out = []

    def push(t, st):
        st = ''.join(sorted(st))
        if out and out[-1][1] == st:
            out[-1][0] += t
        else:
            out.append([t, st])

    chars = line.chars
    keep = []
    for i, c in enumerate(chars):
        if c.c == ' ':
            # a space glyph that the next glyph is drawn on top of is invisible in print: drop it
            p = next((x for x in reversed(chars[:i]) if x.c != ' '), None)
            n = next((x for x in chars[i + 1:] if x.c != ' '), None)
            if p is not None and n is not None and n.x0 - p.x1 < 0.07 * c.size:
                stats['invisible_spaces'] += 1
                continue
        keep.append(c)
    prev = prev_st = None
    for c in keep:
        st = style_of(c, line.y)
        if prev is not None and c.c != ' ' and prev.c != ' ' and c.x0 - prev.x1 > 0.25 * max(c.size, prev.size):
            push(' ', prev_st & st & {'b', 'i'})
            stats['gap_spaces'] += 1
        push(c.c, st)
        prev, prev_st = c, st
    return out


def center_in(c, b, pad=1.0):
    cx, cy = (c.x0 + c.x1) / 2, (c.top + c.bot) / 2
    return b[0] - pad <= cx <= b[2] + pad and b[1] - pad <= cy <= b[3] + pad


def process_page(pno, stats):
    W, H, chars = load_chars(f'{BUILD}/stext/{pno}.xml')
    boxes, inline = detect(BUILD, pno, chars)
    stats['inline_graphics'] += len(inline)
    buckets = {k: [] for k in ('flow_A', 'flow_B', 'margin', 'head', 'foot', 'sidebar', 'deco')}
    fig_chars = [[] for _ in boxes]

    letter_page = any(is_deco_font(c) for c in chars) or pno == FIRST
    strip = alphabet_strip_bottom(build_lines(chars)) if letter_page else None
    deco_boxes = []
    if strip is not None:
        deco_boxes = [b for b in boxes if b[1] < strip]
        boxes = [b for b in boxes if b[1] >= strip]
        fig_chars = [[] for _ in boxes]

    col_labels = set()     # ids of small-Arial glyphs that sit inside a text column
    # Figure membership is decided per line segment, not per glyph: running text that wraps
    # around an irregular figure overlaps the figure's bounding box, and a segment (a run of
    # glyphs without a >12pt gap) only goes to a figure if most of its glyphs lie inside it.
    seg_fig = {}
    body_chars = [c for c in chars if zone_of(pno, c) in ('A', 'B', 'margin') and not is_deco_font(c)
                  and not (strip is not None and c.bot <= strip + 0.5)]
    left = {}
    for zname in ('A', 'B'):
        zl = build_lines([c for c in body_chars if zone_of(pno, c) == zname])
        m = Counter(round(l.x0) for l in zl if body_like(l.chars[0])).most_common(1)
        left[zname] = m[0][0] if m else None
    last_flow_left_y = {}        # zone -> baseline of the last running-text line starting at its margin
    # Segments (runs without a >12pt gap) are cut from lines over all text zones together, so a
    # caption that starts a few points inside a column is not split from its continuation.
    for l in build_lines(body_chars):
        seg, segs = [], []
        for c in l.chars + [None]:
            if c is None or (seg and c.x0 - seg[-1].x1 > 12):
                segs.append(seg)
                seg = []
            if c is not None:
                seg.append(c)
        for seg in segs:
            ink = [g for g in seg if g.c != ' ']
            if not ink:
                continue
            zname = zone_of(pno, ink[0])
            lz = left.get(zname)
            at_margin = lz is not None and abs(ink[0].x0 - lz) <= 1.5 and body_like(ink[0])
            ly = last_flow_left_y.get(zname)
            continues_flow = at_margin and ly is not None and 9 <= l.y - ly <= 14
            # chart labels (axis values, axis titles) are small non-Arial text next to a region
            small_label = all(g.size < 8.5 and not g.font.split('+')[-1].startswith('Arial') for g in ink)
            sb = [min(g.x0 for g in ink), min(g.top for g in ink), max(g.x1 for g in ink), max(g.bot for g in ink)]
            home = {id(g): next((i for i, b in enumerate(boxes) if center_in(g, b)), None) for g in ink}
            inside = sum(1 for v in home.values() if v is not None)
            hit = None
            if inside * 2 > len(ink) and not continues_flow:
                # each glyph to the region holding it; the rest to the most common region
                common = Counter(v for v in home.values() if v is not None).most_common(1)[0][0]
                hit = common
                for g in seg:
                    seg_fig[id(g)] = home.get(id(g)) if home.get(id(g)) is not None else common
            else:
                for i, b in enumerate(boxes):
                    if small_label and box_dist(sb, b) <= 30:
                        hit = i
                        for g in seg:
                            seg_fig[id(g)] = i
                        break
            if hit is None:
                if at_margin:
                    last_flow_left_y[zname] = l.y
    for c in chars:
        z = zone_of(pno, c)
        if z in ('head', 'foot', 'sidebar'):
            buckets[z].append(c)
            continue
        if is_deco_font(c) or (strip is not None and c.bot <= strip + 0.5):
            buckets['deco'].append(c)
            continue
        hit = seg_fig.get(id(c))
        if hit is not None:
            fig_chars[hit].append(c)
            continue
        if z == 'margin':
            buckets['margin'].append(c)
        else:
            # Arial below 9.5pt in a column is caption/label text, not running text
            if c.font.split('+')[-1].startswith('Arial') and c.size < 9.5:
                buckets['margin'].append(c)
                col_labels.add(id(c))
            else:
                buckets['flow_' + z].append(c)

    # coded captions printed inside a figure's box (e.g. over a photo's white margin)
    for i in range(len(fig_chars)):
        moved = set()
        last = None
        for seg in sorted((s_ for l in build_lines(fig_chars[i]) for s_ in split_segments(l)),
                          key=lambda s_: (s_.y, s_.x0)):
            t = seg.text.strip()
            arial = all(c.font.split('+')[-1].startswith('Arial') for c in seg.chars if c.c != ' ')
            if arial and (CAPTION_RE.match(t) or (last is not None and 0 < seg.y - last.y <= 12.5
                                                  and abs(seg.x0 - last.x0) < 30)):
                moved.update(id(c) for c in seg.chars)
                last = seg
                stats['captions_inside_figure'] += CAPTION_RE.match(t) is not None
            else:
                last = None if last is None or seg.y - last.y > 12.5 else last
        if moved:
            buckets['margin'].extend(c for c in fig_chars[i] if id(c) in moved)
            fig_chars[i] = [c for c in fig_chars[i] if id(c) not in moved]

    # only bare figure-code references ("Bax: H-09.") may rejoin the running text
    col_labels = {id(c) for l in build_lines([c for c in buckets['margin'] if id(c) in col_labels])
                  if FIG_REF_RE.match(l.text.strip()) for c in l.chars}
    pull_caption_lines(buckets, stats)
    rejoin_overflow(buckets, stats, col_labels)
    for k, v in buckets.items():
        stats['glyphs_' + k] += sum(1 for c in v if c.c != ' ')
    stats['glyphs_figure'] += sum(1 for fc in fig_chars for c in fc if c.c != ' ')
    stats['glyphs_total'] += sum(1 for c in chars if c.c != ' ')

    # captions: margin/label lines grouped into blocks and attached to the nearest region
    cap_lines = [s_ for l in build_lines(buckets['margin']) for s_ in split_segments(l)]
    blocks = []
    for l in sorted(cap_lines, key=lambda l: (l.y, l.x0)):
        for bl in reversed(blocks):        # most recent block first
            last = bl[-1]
            if (0 < l.y - last.y <= 12.5 and min(l.x1, last.x1) - max(l.x0, last.x0) > 0
                    and not CAPTION_RE.match(l.text.strip()) and len(last.text.strip()) > 1):
                bl.append(l)
                break
        else:
            blocks.append([l])
    figures = []
    for i, b in enumerate(boxes):
        ink = [c for c in fig_chars[i] if c.c != ' ']
        if ink:     # labels set just outside the drawn region belong in the picture too
            b = [min(b[0], min(c.x0 for c in ink)), min(b[1], min(c.top for c in ink)),
                 max(b[2], max(c.x1 for c in ink)), max(b[3], max(c.bot for c in ink))]
        figures.append({'bbox': [round(float(v), 1) for v in b], 'caption': '', 'code': None,
                        'text': lines_text(build_lines(fig_chars[i])), 'caption_bbox': None,
                        '_chars': fig_chars[i]})
    orphan_captions = []
    cap_blocks = []
    for bl in blocks:
        text = re.sub(r'\s+', ' ', ' '.join(l.text.strip() for l in bl)).strip()
        if text:
            bb = [min(l.x0 for l in bl), min(l.top for l in bl), max(l.x1 for l in bl), max(l.bot for l in bl)]
            cap_blocks.append({'text': text, 'bbox': bb, 'code': parse_code(text)[0]})
    # Greedy by distance: a figure takes at most one coded caption block (uncoded label lines
    # may join any figure). A coded block whose nearest figure is taken goes to the next
    # nearest free one within 60pt; otherwise it stays an orphan for adopt_text_figures.
    # Blocks whose code is printed twice on the page (a stray hidden copy) are placed last.
    code_n = Counter(cb['code'] for cb in cap_blocks if cb['code'])
    def cap_dist(cb, b):
        # the book sets captions under their figure: a figure lying below the caption is a
        # worse match than one of equal distance above it
        d = box_dist(cb, b)
        return d if b[1] < cb[1] else d + 20

    pairs = sorted((code_n[cb['code']] > 1 if cb['code'] else False, cap_dist(cb['bbox'], b), k, i)
                   for k, cb in enumerate(cap_blocks) for i, b in enumerate(boxes))
    taken_code, placed = set(), {}
    for limit in (60, 150):     # second pass: coded captions set further from a free figure
        for dup, d, k, i in pairs:
            if d > limit or k in placed or (limit > 60 and not cap_blocks[k]['code']):
                continue
            if cap_blocks[k]['code']:
                if i in taken_code:
                    continue
                taken_code.add(i)
            placed[k] = i
    for k, cb in enumerate(cap_blocks):
        if k not in placed:
            orphan_captions.append({'text': cb['text'], 'bbox': [round(v, 1) for v in cb['bbox']]})
            continue
        f, bb = figures[placed[k]], cb['bbox']
        fb = f['bbox']
        has_coded = any(cap_blocks[j]['code'] and placed.get(j) == placed[k] for j in placed)
        subletter = re.fullmatch(r'[a-e]', cb['text'].strip()) is not None    # 'a' / 'b' of a sub-figure
        # a line right under the figure's numbered caption continues that caption
        continues = any(cap_blocks[j]['code'] and placed.get(j) == placed[k]
                        and 0 <= bb[1] - cap_blocks[j]['bbox'][3] <= 6
                        and bb[0] < cap_blocks[j]['bbox'][2] and bb[2] > cap_blocks[j]['bbox'][0]
                        for j in placed)
        subletter = subletter or continues
        if not cb['code'] and not subletter and (has_coded or (bb[0] < fb[2] and bb[2] > fb[0] and bb[1] < fb[3] and bb[3] > fb[1])):
            # an uncoded label printed on (or beside) a numbered illustration is part of its
            # text, not its caption (and the picture is widened to show it, if it is close)
            f['text'] = (f['text'] + '\n' + cb['text']).strip()
            if box_dist(bb, fb) <= 20:
                f['bbox'] = [round(min(fb[0], bb[0]), 1), round(min(fb[1], bb[1]), 1),
                             round(max(fb[2], bb[2]), 1), round(max(fb[3], bb[3]), 1)]
            continue
        if cb['code']:
            f['caption'] = (cb['text'] + ' ' + f['caption']).strip()   # coded part first
        else:
            f['caption'] = (f['caption'] + ' ' + cb['text']).strip()
        cbx = f['caption_bbox'] or bb
        f['caption_bbox'] = [round(min(cbx[0], bb[0]), 1), round(min(cbx[1], bb[1]), 1),
                             round(max(cbx[2], bb[2]), 1), round(max(cbx[3], bb[3]), 1)]
    for f in figures:
        code, rest = parse_code(f['caption'])
        if code:
            f['code'], f['caption'] = code, rest
    # sub-figures: 'L-04. İlk LaserJet printeri a' -- the letter is set apart from the code
    same = Counter(f['code'] for f in figures if f['code'])
    for f in figures:
        if f['code'] and same[f['code']] > 1 and not f['code'][-1].islower():
            m = re.search(r'(?:^|\s)([a-e])(?=\s|$)', f['caption'])
            if m:
                f['code'] += m.group(1)
                f['caption'] = (f['caption'][:m.start()] + f['caption'][m.end():]).strip()
                f['caption'] = re.sub(r'\s+', ' ', f['caption'])
    # a pair where only one sub-figure letter was found: the other takes the remaining one
    for base in {f['code'][:-1] for f in figures if f['code'] and f['code'][-1] in 'ab'}:
        pair = [f for f in figures if f['code'] in (base, base + 'a', base + 'b')]
        bare = [f for f in pair if f['code'] == base]
        if len(pair) == 2 and len(bare) == 1:
            other = next(f for f in pair if f is not bare[0])
            bare[0]['code'] = base + ('b' if other['code'].endswith('a') else 'a')
            stats['subfigure_letter_inferred'] += 1

    flow = []
    for col in ('A', 'B'):
        for l in build_lines(buckets['flow_' + col]):
            if not l.text.strip():
                continue
            flow.append({'col': col, 'y': round(l.y, 2), 'x0': round(l.x0, 1), 'x1': round(l.x1, 1),
                         'top': round(l.top, 1), 'bot': round(l.bot, 1),
                         'runs': runs_of(l, stats),
                         '_small': all(c.size < 10.0 for c in l.chars if c.c != ' ')})
    split_by_captions(pno, figures, orphan_captions, inline, stats)
    adopt_label_figures(figures, orphan_captions, inline, stats)
    absorb_fragments(figures, flow, stats)
    # small-type lines (axis values, point labels) lying inside a figure belong to it
    # (a diagram rebuilt from its labels also grows to small lines within 15pt of it)
    grew = True
    while grew:
        grew = False
        for l in [l for l in flow if l['_small']]:
            cx, cy = (l['x0'] + l['x1']) / 2, (l['top'] + l['bot']) / 2
            lb = [l['x0'], l['top'], l['x1'], l['bot']]
            f = next((f for f in figures if (f['bbox'][0] <= cx <= f['bbox'][2] and f['bbox'][1] <= cy <= f['bbox'][3])
                      or (f.get('_label') and box_dist(lb, f['bbox']) <= 15)), None)
            if not f:
                continue
            if f.get('_label'):
                b = f['bbox']
                f['bbox'] = [round(min(b[0], lb[0]), 1), round(min(b[1], lb[1]), 1),
                             round(max(b[2], lb[2]), 1), round(max(b[3], lb[3]), 1)]
            grew = True
            flow.remove(l)
            t = ''.join(t for t, _ in l['runs']).strip()
            f['text'] = (f['text'] + '\n' + t).strip()
            n = sum(1 for t, _ in l['runs'] for ch in t if ch != ' ')
            stats['glyphs_flow_' + l['col']] -= n
            stats['glyphs_figure'] += n
            stats['small_lines_into_figure'] += 1
    for l in flow:
        l.pop('_small')
    for f in figures:
        f.pop('_label', None)
    adopt_text_figures(flow, figures, orphan_captions, stats)
    for f in figures:
        f.pop('_chars', None)
    head = ''.join(l.text for l in build_lines(buckets['head'])).strip()
    foot = ''.join(l.text for l in build_lines(buckets['foot'])).strip()
    return {'pdf_page': pno, 'printed_page': foot, 'running_head': head,
            'flow': flow, 'figures': figures, 'orphan_captions': orphan_captions,
            'letter_page': strip is not None,
            'deco_boxes': [[round(float(v), 1) for v in b] for b in deco_boxes]}


def pull_caption_lines(buckets, stats):
    """Captions set in Arial >= 9.5pt inside a column ("C-03. C# dilində proqram") are captions,
    not running text: move such lines, and Arial lines continuing them, to the caption pool."""
    for col in ('flow_A', 'flow_B'):
        lines = build_lines(buckets[col])
        moved, last_y = set(), None
        for l in lines:
            first = next((c for c in l.chars if c.c != ' '), None)
            if first is None:
                continue
            arial = all(c.font.split('+')[-1].startswith('Arial') for c in l.chars if c.c != ' ')
            if arial and (CAPTION_RE.match(l.text.strip()) or (last_y is not None and l.y - last_y < 12.5)):
                moved.update(id(c) for c in l.chars)
                last_y = l.y
                stats['caption_lines_pulled'] += 1
            else:
                last_y = None
        if moved:
            buckets['margin'] += [c for c in buckets[col] if id(c) in moved]
            buckets[col] = [c for c in buckets[col] if id(c) not in moved]


def rejoin_overflow(buckets, stats, col_labels):
    """Glyphs that continue a column line on the same baseline belong to that line: wide code
    lines overflowing into the margin, and inline figure references set in small Arial inside a
    column ("Bax: H-09.")."""
    moved = True
    while moved:
        moved = False
        rest = []
        for c in sorted(buckets['margin'], key=lambda c: c.x0):
            fam = c.font.split('+')[-1]
            target = None
            label = fam.startswith('Arial') and c.size < 9.5
            reach = 40 if fam.startswith('Courier') else 8
            if not label or id(c) in col_labels:
                for col in ('flow_A', 'flow_B'):
                    for o in buckets[col]:
                        if abs(o.y - c.y) < 1.0 and (0 <= c.x0 - o.x1 < reach or 0 <= o.x0 - c.x1 < reach):
                            target = col
                            break
                    if target:
                        break
            if target:
                buckets[target].append(c)
                stats['overflow_rejoined'] += 1
                moved = True
            else:
                rest.append(c)
        buckets['margin'] = rest


def split_by_captions(pno, figures, orphans, inline, stats):
    """Two side-by-side illustrations touching each other form one region but keep two coded
    captions underneath. If a coded orphan caption sits under a coded figure, beside that
    figure's caption, and the render has an ink-free vertical gap between the two captions'
    x ranges, split the region there."""
    import cv2
    from regions import SCALE
    img = None
    for o in [o for o in orphans if parse_code(o['text'])[0]]:
        ob = o['bbox']
        for f in figures:
            b, cb = f['bbox'], f['caption_bbox']
            if not f['code'] or not cb or not (b[0] <= ob[0] and ob[2] <= b[2] + 2) or not (0 <= ob[1] - b[3] <= 25):
                continue
            left, right = (o['bbox'], cb) if ob[0] < cb[0] else (cb, o['bbox'])
            if left[2] >= right[0]:
                continue
            if img is None:
                img = cv2.imread(f'{BUILD}/r144/{pno}.png', 0)
            y0, y1 = int(b[1] * SCALE), int(b[3] * SCALE)
            cols = [x for x in range(int(left[2] * SCALE), int(right[0] * SCALE) + 1)
                    if (img[y0:y1, x] < 235).sum() == 0]
            if not cols:
                continue
            cut = (cols[0] + cols[-1]) / 2 / SCALE
            code, rest = parse_code(o['text'])
            new = {'bbox': list(b), 'code': code, 'caption': rest, 'caption_bbox': ob, 'text': ''}
            mine_left = cb[0] < cut
            f['bbox'] = [b[0], b[1], round(cut, 1), b[3]] if mine_left else [round(cut, 1), b[1], b[2], b[3]]
            new['bbox'] = [round(cut, 1), b[1], b[2], b[3]] if mine_left else [b[0], b[1], round(cut, 1), b[3]]
            # figure-internal text follows its glyphs
            fc = f.pop('_chars', [])
            mine = [c for c in fc if ((c.x0 + c.x1) / 2 < cut) == mine_left]
            f['_chars'], new['_chars'] = mine, [c for c in fc if c not in mine]
            f['text'] = lines_text(build_lines(mine))
            new['text'] = lines_text(build_lines(new['_chars']))
            # uncaptioned fragments and small marks lying beside either half join that half
            # (repeated until nothing more is within 14pt)
            in_rows = lambda bb: bb[1] >= b[1] - 2 and bb[3] <= b[3] + 2
            right_half = new if mine_left else f
            for half in (f, new):
                side = (lambda bb: bb[0] >= cut - 1) if half is right_half else (lambda bb: bb[2] <= cut + 1)
                grew = True
                while grew:
                    grew = False
                    for g in [g for g in figures if g is not f and not g['code'] and not g.get('caption')] + list(inline):
                        gb = g['bbox'] if isinstance(g, dict) else g
                        if side(gb) and in_rows(gb) and box_dist(gb, half['bbox']) <= 14:
                            hb = half['bbox']
                            half['bbox'] = [min(hb[0], gb[0]), min(hb[1], gb[1]), max(hb[2], gb[2]), max(hb[3], gb[3])]
                            if isinstance(g, dict):
                                half['text'] = '\n'.join(t for t in (half['text'], g['text']) if t)
                                figures.remove(g)
                            else:
                                inline.remove(g)
                            grew = True
            figures.append(new)
            orphans.remove(o)
            stats['figures_split_by_caption'] += 1
            break


def absorb_fragments(figures, flow, stats):
    """An uncaptioned region beside or above a captioned figure, aligned with it (>= 70% overlap
    across the gap) and at most 20pt away, is a piece of that figure (separate stars of one
    illustration, line samples stacked above their caption) -- unless the merged box would
    cover a line of running text."""
    def overlap(a0, a1, b0, b1):
        return max(0, min(a1, b1) - max(a0, b0)) / max(1e-6, min(a1 - a0, b1 - b0))
    changed = True
    while changed:
        changed = False
        for g in [g for g in figures if not g['code'] and not g['caption']]:
            for f in [f for f in figures if f['code']]:
                a, b = g['bbox'], f['bbox']
                side = max(a[0], b[0]) - min(a[2], b[2]) <= 20 and overlap(a[1], a[3], b[1], b[3]) >= 0.7
                stack = max(a[1], b[1]) - min(a[3], b[3]) <= 20 and overlap(a[0], a[2], b[0], b[2]) >= 0.7
                if not (side or stack):
                    continue
                u = [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]
                if any(u[0] <= (l['x0'] + l['x1']) / 2 <= u[2] and u[1] <= (l['top'] + l['bot']) / 2 <= u[3]
                       and not l.get('_small') for l in flow):
                    continue
                f['bbox'] = [round(v, 1) for v in u]
                f['text'] = '\n'.join(t for t in (g['text'], f['text']) if t)
                f['_chars'] = g.get('_chars', []) + f.get('_chars', [])
                figures.remove(g)
                stats['fragments_absorbed'] += 1
                changed = True
                break
            if changed:
                break


def adopt_label_figures(figures, orphans, inline, stats):
    """A diagram drawn only with hairlines (filtered out as 'inline' marks) still leaves its
    labels as orphan caption lines. A coded orphan caption with >= 3 uncoded orphan labels
    within 200pt becomes a figure spanning those labels, the caption and the hairlines
    touching them."""
    for o in [o for o in orphans if parse_code(o['text'])[0]]:
        labels = [x for x in orphans if x is not o and not parse_code(x['text'])[0]
                  and box_dist(x['bbox'], o['bbox']) <= 200]
        if len(labels) < 3:
            continue
        bb = [min(v['bbox'][0] for v in labels), min(v['bbox'][1] for v in labels),
              max(v['bbox'][2] for v in labels), max(v['bbox'][3] for v in labels)]
        for ib in inline:
            if box_dist(ib, bb) <= 12:
                bb = [min(bb[0], ib[0]), min(bb[1], ib[1]), max(bb[2], ib[2]), max(bb[3], ib[3])]
        code, rest = parse_code(o['text'])
        figures.append({'bbox': [round(float(v), 1) for v in bb], 'code': code, 'caption': rest,
                        'caption_bbox': o['bbox'], 'text': '\n'.join(v['text'] for v in labels),
                        '_label': True})
        for x in labels + [o]:
            orphans.remove(x)
        stats['label_figures'] += 1


def adopt_text_figures(flow, figures, orphans, stats):
    """A numbered caption with no graphic region above it labels a figure made only of text
    (bullet list sample, box-drawing frame). Take the tight block of flow lines right above the
    caption (same column, <25pt above, inter-line gaps <8pt) as that figure."""
    keep = []
    for o in orphans:
        m = CAPTION_RE.match(o['text'])
        cb = o['bbox']
        above = [l for l in flow if l['bot'] <= cb[1] + 1 and min(l['x1'], cb[2]) - max(l['x0'], cb[0]) > 0]
        above.sort(key=lambda l: -l['y'])
        block = []
        if m and above and cb[1] - above[0]['bot'] < 25:
            block = [above[0]]
            for l in above[1:]:
                if block[-1]['top'] - l['bot'] < 8 and l['col'] == block[0]['col']:
                    block.append(l)
                else:
                    break
        if not block:
            keep.append(o)
            continue
        for l in block:
            flow.remove(l)
            n = sum(1 for t, _ in l['runs'] for ch in t if ch != ' ')
            stats['glyphs_flow_' + l['col']] -= n
            stats['glyphs_figure'] += n
        block.reverse()
        bbox = [min(l['x0'] for l in block), min(l['top'] for l in block),
                max(l['x1'] for l in block), max(l['bot'] for l in block)]
        code, rest = parse_code(o['text'])
        figures.append({'bbox': [round(v, 1) for v in bbox], 'code': code or m.group(1),
                        'caption': rest if code else o['text'][m.end():].strip(), 'caption_bbox': cb,
                        'text': '\n'.join(''.join(t for t, _ in l['runs']).strip() for l in block),
                        'text_only': True})
        stats['text_only_figures'] += 1
    orphans[:] = keep


SUBFIG_CODE = re.compile(r"^(?:([a-z]) )?([A-ZƏÇŞÖÜĞİ0-9]{1,2}-\d{2,3})(?: ?([a-z]))? ?\.\s*")


def parse_code(caption):
    """'C-03. Text' -> ('C-03', 'Text'); sub-figures 'a L-04. Text', 'S-17a. Text' and
    'L-04 a. Text' -> ('L-04a', 'Text'). Returns (None, caption) when no code starts it."""
    m = SUBFIG_CODE.match(caption)
    if not m or (m.group(1) and m.group(3)):
        return None, caption
    return m.group(2) + (m.group(1) or m.group(3) or ''), caption[m.end():].strip()


def split_segments(line, gap=6.0):
    """Split a line where two side-by-side captions share a baseline: at a horizontal gap
    wider than `gap`, or where a figure code starts right after other text ('…monitoruH-11.')."""
    chars = sorted(line.chars, key=lambda c: c.x0)
    cuts = set()
    for k in range(1, len(chars)):
        if chars[k].x0 - chars[k - 1].x1 > gap:
            cuts.add(k)
    text = ''.join(c.c for c in chars)
    for m in re.finditer(r'(?<=\S)(?=[A-ZƏÇŞÖÜĞİ]{1,2}-\d{2,3}(?: [a-z])?\.\s)', text):
        if m.start() > 0 and not text[m.start() - 1].isspace():
            cuts.add(m.start())
    for m in re.finditer(r'(?<=\s)(?=[A-ZƏÇŞÖÜĞİ]{1,2}-\d{2,3}(?: [a-z])?\.\s)', text):
        # 'Şin şəbəkəsinin B-41. Proqram…': a code after a space starts a new caption only if a
        # visible gap (>2pt) precedes it
        k = m.start()
        if k > 1 and chars[k].x0 - chars[k - 2].x1 > 2 * (chars[k - 1].x1 - chars[k - 1].x0 + 1):
            cuts.add(k)
    out, start = [], 0
    for k in sorted(cuts) + [len(chars)]:
        part = chars[start:k]
        if part and any(c.c != ' ' for c in part):
            out.append(Line(part, line.y))
        start = k
    return out


def lines_text(lines):
    return '\n'.join(re.sub(r'\s+', ' ', l.text).strip() for l in lines if l.text.strip())


def box_dist(a, b):
    dx = max(0, max(a[0], b[0]) - min(a[2], b[2]))
    dy = max(0, max(a[1], b[1]) - min(a[3], b[3]))
    return (dx * dx + dy * dy) ** 0.5


def crop_figures(pages, outdir, dpi=200):
    """Render each figure (region + its caption excluded) to WebP-free PNG via pdftoppm."""
    os.makedirs(outdir, exist_ok=True)
    pdf = f'{BUILD}/fixed.pdf'
    for pg in pages:
        for k, f in enumerate(pg['figures']):
            b = f['bbox']
            pad = 2
            x, y = max(0, b[0] - pad), max(0, b[1] - pad)
            w, h = b[2] - b[0] + 2 * pad, b[3] - b[1] + 2 * pad
            s = dpi / 72
            name = f"p{pg['pdf_page']:03d}_{k + 1}"
            f['file'] = name + '.png'
            out = os.path.join(outdir, name)
            if not os.path.exists(out + '.png'):
                subprocess.run(['pdftoppm', '-f', str(pg['pdf_page']), '-l', str(pg['pdf_page']),
                                '-r', str(dpi), '-x', str(int(x * s)), '-y', str(int(y * s)),
                                '-W', str(int(w * s)), '-H', str(int(h * s)), '-png', '-singlefile',
                                pdf, out], check=True)
            # Text wrapping around an irregular illustration falls inside its bounding box. That
            # text is in the entry data already: blank it out of the picture (white boxes over
            # running-text lines and over every caption on the page).
            rects = [(l['x0'], l['top'], l['x1'], l['bot']) for l in pg['flow']]
            core = (b[0] + 3, b[1] + 3, b[2] - 3, b[3] - 3)
            rects += [tuple(g['caption_bbox']) for g in pg['figures'] if g.get('caption_bbox')
                      and not (g['caption_bbox'][0] < core[2] and g['caption_bbox'][2] > core[0]
                               and g['caption_bbox'][1] < core[3] and g['caption_bbox'][3] > core[1])]
            rects = [r for r in rects if r[0] < x + w and r[2] > x and r[1] < y + h and r[3] > y]
            if rects:
                im = Image.open(out + '.png').convert('RGB')
                d = ImageDraw.Draw(im)
                for r in rects:
                    d.rectangle([(r[0] - 0.8 - x) * s, (r[1] - 0.8 - y) * s,
                                 (r[2] + 0.8 - x) * s, (r[3] + 0.8 - y) * s], fill='white')
                im.save(out + '.png', optimize=True)


def main():
    from collections import Counter
    stats = Counter()
    pages = []
    for p in range(FIRST, LAST + 1):
        pages.append(process_page(p, stats))
        if p % 100 == 0:
            print('page', p, file=sys.stderr)
    crop_figures(pages, os.path.join(BUILD, 'figures'))
    json.dump(pages, open(f'{BUILD}/pages.json', 'w'), ensure_ascii=False)
    json.dump(dict(stats), open(f'{BUILD}/glyph_accounting.json', 'w'), indent=1)
    print(json.dumps(dict(stats), indent=1))


if __name__ == '__main__':
    main()
