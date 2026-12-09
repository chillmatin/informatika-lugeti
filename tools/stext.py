"""Load mutool stext XML into glyph records and rebuild text lines from geometry.

mutool's own line grouping is unreliable for this PDF: the letter 'ə' is often drawn as a separate
overlay text object, which splits words ("İstifad çinin" + "ə"). We therefore keep only real glyphs
(dropping mutool's synthetic spaces, flag bit 512) and regroup them by baseline ourselves.
"""
import unicodedata
import xml.etree.ElementTree as ET
from dataclasses import dataclass

SYNTHETIC = 512

# Symbol/dingbat fonts do NOT follow CID == Unicode: their codes are the font's 8-bit byte decoded as
# cp1251 (e.g. Symbol 0xB4 '×' arrives as 'ґ'). We re-encode to the byte and apply the font's own
# encoding. Every entry below was checked against a 200-300 dpi rendering of the page.
_SYMBOL = {  # Adobe Symbol encoding, bytes seen in this book
    0x2D: '−', 0x80: '⎕', 0xA3: '≤', 0xA5: '∞', 0xAC: '←', 0xAE: '→', 0xB1: '±', 0xB4: '×',
    0xB7: '•', 0xB8: '÷', 0xBA: '≡', 0xBB: '≈', 0xBE: '⎯', 0xD0: '∠', 0xD1: '∇', 0xD6: '√',
    0xDC: '⇐', 0xDD: '⇑', 0xE1: '〈', 0xE6: '⎛', 0xE7: '⎜', 0xE8: '⎝', 0xF1: '〉', 0xF6: '⎞',
    0xF7: '⎟', 0xF8: '⎠',
}
_SYMBOL.update({ord(a): b for a, b in zip('ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'ΑΒΧΔΕΦΓΗΙϑΚΛΜΝΟΠΘΡΣΤΥςΩΞΨΖ')})
_SYMBOL.update({ord(a): b for a, b in zip('abcdefghijklmnopqrstuvwxyz', 'αβχδεφγηιϕκλμνοπθρστυϖωξψζ')})
_DINGBATS = {
    'Wingdings-Regular': {0x45: '☜', 0x46: '☞', 0x47: '☝', 0x48: '☟', 0x5A: '☪', 0x60: '♊',
                          0x76: '❖', 0x7A: '⌘', 0x7B: '❀', 0x9A: '❧', 0x9F: '•', 0xAD: '✸',
                          0xF0: '⇨', 0xFC: '✓'},
    'Wingdings2': {0xA2: '■'},
    'Wingdings3': {0x80: '▼'},
}


def _byte(c):
    try:
        return c.encode('cp1251')[0] if len(c) == 1 else None
    except UnicodeEncodeError:
        return None


def map_glyph(font, c):
    """Return the Unicode text a glyph actually shows (see module notes)."""
    fam = font.split('+')[-1]
    if c == ' ':
        return c
    if fam == 'SymbolMT':
        b = _byte(c)
        return _SYMBOL.get(b, c) if b is not None else c
    if fam in _DINGBATS:
        b = _byte(c)
        return _DINGBATS[fam].get(b, '�')
    return unicodedata.normalize('NFC', c)


@dataclass
class Ch:
    c: str
    font: str
    size: float
    color: str
    x: float      # origin x
    y: float      # baseline y
    x0: float
    x1: float
    top: float
    bot: float

    @property
    def bold(self):
        return 'Bold' in self.font or self.font.endswith('-Black')

    @property
    def italic(self):
        return 'Italic' in self.font or 'Oblique' in self.font


def load_chars(path):
    page = ET.parse(path).getroot().find('page')
    W, H = float(page.get('width')), float(page.get('height'))
    out = []
    for f in page.iter('font'):
        name, size = f.get('name'), float(f.get('size'))
        for ch in f.iter('char'):
            if int(ch.get('flags', '0')) & SYNTHETIC:
                continue
            q = list(map(float, ch.get('quad').split()))
            out.append(Ch(map_glyph(name, ch.get('c')), name, size, ch.get('color'),
                          float(ch.get('x')), float(ch.get('y')),
                          min(q[0::2]), max(q[0::2]), min(q[1::2]), max(q[1::2])))
    return W, H, out


@dataclass
class Line:
    chars: list
    y: float     # baseline

    @property
    def x0(self): return min(c.x0 for c in self.chars)
    @property
    def x1(self): return max(c.x1 for c in self.chars)
    @property
    def top(self): return min(c.top for c in self.chars)
    @property
    def bot(self): return max(c.bot for c in self.chars)
    @property
    def text(self): return ''.join(c.c for c in self.chars)


def build_lines(chars, tol=2.6, attach=6.0):
    """Group glyphs into lines by baseline. Main glyphs (size >= 8.5) define baselines; smaller
    glyphs (super/subscripts) attach to the nearest baseline within `attach` points."""
    main = sorted([c for c in chars if c.size >= 8.5], key=lambda c: c.y)
    small = [c for c in chars if c.size < 8.5]
    groups = []
    for c in main:
        if groups and c.y - groups[-1][-1].y <= tol:
            groups[-1].append(c)
        else:
            groups.append([c])
    lines = [Line(g, sorted(x.y for x in g)[len(g) // 2]) for g in groups]
    orphans = []
    for c in small:
        best = min(lines, key=lambda l: abs(l.y - c.y), default=None)
        if best is not None and abs(best.y - c.y) <= attach and best.x0 - 3 <= c.x0 <= best.x1 + 12:
            best.chars.append(c)
        else:
            orphans.append(c)
    groups = []
    for c in sorted(orphans, key=lambda c: c.y):
        if groups and c.y - groups[-1][-1].y <= tol:
            groups[-1].append(c)
        else:
            groups.append([c])
    lines += [Line(g, sorted(x.y for x in g)[len(g) // 2]) for g in groups]
    for l in lines:
        l.chars = dedupe(sorted(l.chars, key=lambda c: (c.x0, c.x)))
    return sorted(lines, key=lambda l: l.y)


def dedupe(chars):
    """Drop exact duplicate glyphs drawn twice at the same spot (fake-bold / overprint)."""
    out = []
    for c in chars:
        if out and out[-1].c == c.c and abs(out[-1].x0 - c.x0) < 0.3 and abs(out[-1].y - c.y) < 0.3:
            continue
        out.append(c)
    return out
