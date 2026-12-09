"""Detect graphic regions (photos, diagrams, boxed code/tables) on a page.

Method (deterministic): render the page without anti-aliasing, erase every glyph box and the
page-frame template (pixels dark on >=90% of same-parity pages), then take connected components of
the remaining ink. Display-size glyphs (>12.6pt) are kept as ink so text-only illustrations
are found too. Components thinner than 4pt or
shorter than 12pt on their long side (radical bars, underlines,
stray marks) are ignored and reported as 'inline' graphics.
"""
import numpy as np
import cv2

SCALE = 2.0          # renders are 144 dpi = 2 px per pt
INK = 235
CONTENT_Y = (53.0, 684.0)


def content_x(pno):
    return (68.0, 560.0) if pno % 2 == 1 else (24.0, 506.0)


_frames = {}


def frame_mask(build, parity):
    if parity not in _frames:
        acc, n = None, 0
        for p in range(13 + (parity != 13 % 2), 833, 2):
            b = (cv2.imread(f'{build}/r144/{p}.png', 0) < 200).astype(np.uint16)
            acc = b if acc is None else acc + b
            n += 1
        t = (acc >= 0.9 * n).astype(np.uint8)
        _frames[parity] = cv2.dilate(t, np.ones((5, 5), np.uint8)) > 0
    return _frames[parity]


def detect(build, pno, chars):
    img = cv2.imread(f'{build}/r144/{pno}.png', 0)
    H, W = img.shape
    ink = img < INK
    ink &= ~frame_mask(build, pno % 2)
    tm = np.zeros_like(img, dtype=np.uint8)
    for c in chars:
        if c.size > 12.6 or c.c.isspace():
            continue        # display-size glyphs are illustration ink; spaces have no ink
        x0, x1 = int(c.x0 * SCALE) - 1, int(np.ceil(c.x1 * SCALE)) + 1
        y0, y1 = int(c.top * SCALE) - 1, int(np.ceil(c.bot * SCALE)) + 1
        tm[max(0, y0):y1, max(0, x0):x1] = 1
    ink &= tm == 0
    cx0, cx1 = content_x(pno)
    clip = np.zeros_like(ink)
    clip[int(CONTENT_Y[0] * SCALE):int(CONTENT_Y[1] * SCALE), int(cx0 * SCALE):int(cx1 * SCALE)] = True
    ink &= clip
    ink8 = ink.astype(np.uint8)
    joined = cv2.dilate(ink8, np.ones((11, 11), np.uint8))
    n, lab = cv2.connectedComponents(joined)
    body = [((c.x0 + c.x1) / 2, (c.top + c.bot) / 2) for c in chars if is_body(c)]
    boxes, inline = [], []
    for i in range(1, n):
        comp = (lab == i) & ink
        ys, xs = np.nonzero(comp)
        if len(xs) == 0:
            continue
        b = [xs.min() / SCALE, ys.min() / SCALE, (xs.max() + 1) / SCALE, (ys.max() + 1) / SCALE]
        w, h = b[2] - b[0], b[3] - b[1]
        if min(w, h) < 4.0 or max(w, h) < 12.0:
            inline.append(b)
        elif count_in(body, b) > 40:
            # Two illustrations touching through a leader line: the union box would swallow a
            # column of running text. Split into finer parts and re-merge only where no body
            # text gets covered.
            sub = split_component(comp)
            boxes.extend(merge(sub, gap=10.0, body=body))
        else:
            boxes.append(b)
    return merge(boxes, body=body), inline


def is_body(c):
    fam = c.font.split('+')[-1]
    return (8.5 <= c.size <= 12.5 and not c.c.isspace()
            and not fam.startswith(('Arial', 'Tahoma', 'Candara', 'Courier')))


def count_in(pts, b):
    return sum(1 for x, y in pts if b[0] <= x <= b[2] and b[1] <= y <= b[3])


def split_component(comp):
    m = cv2.morphologyEx(comp.astype(np.uint8), cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))  # drop hairlines
    m = cv2.dilate(m, np.ones((5, 5), np.uint8))
    n, lab = cv2.connectedComponents(m)
    out = []
    for i in range(1, n):
        ys, xs = np.nonzero((lab == i) & comp)
        if len(xs) == 0:
            continue
        b = [xs.min() / SCALE, ys.min() / SCALE, (xs.max() + 1) / SCALE, (ys.max() + 1) / SCALE]
        if max(b[2] - b[0], b[3] - b[1]) >= 12.0:
            out.append(b)
    return out


def merge(boxes, gap=10.0, body=()):
    """Merge boxes closer than `gap`, unless the union would cover running text that neither
    box covered (counts of body-text glyph centres)."""
    boxes = [list(b) for b in boxes]
    changed = True
    while changed:
        changed = False
        for i in range(len(boxes)):
            for j in range(i + 1, len(boxes)):
                a, b = boxes[i], boxes[j]
                if a[0] - gap <= b[2] and b[0] - gap <= a[2] and a[1] - gap <= b[3] and b[1] - gap <= a[3]:
                    u = [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]
                    if body and count_in(body, u) - count_in(body, a) - count_in(body, b) > 20:
                        continue
                    boxes[i] = u
                    del boxes[j]
                    changed = True
                    break
            if changed:
                break
    return sorted(boxes, key=lambda b: (b[1], b[0]))
