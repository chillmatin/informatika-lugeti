"""Page layout: split a dictionary page's glyphs into zones and rebuild lines per zone.

Geometry (points, page 581x737), measured from the PDF:
  odd PDF pages : sidebar alphabet x<70,  margin 70-170,  column A 170-370, column B 370-565
  even PDF pages: column A 20-215, column B 215-410, margin 410-505, sidebar alphabet x>505
  running head y<45, page number y>686.
"""
from stext import load_chars, build_lines

HEAD_Y, FOOT_Y = 45.0, 686.0


def zones_for(pno):
    if pno % 2 == 1:
        return [('sidebar', -1, 70), ('margin', 70, 170), ('A', 170, 370), ('B', 370, 565), ('margin', 565, 9999)]
    return [('margin', -1, 20), ('A', 20, 215), ('B', 215, 410), ('margin', 410, 505), ('sidebar', 505, 9999)]


def zone_of(pno, c):
    if c.y < HEAD_Y:
        return 'head'
    if c.top > FOOT_Y:
        return 'foot'
    cx = c.x0
    for name, a, b in zones_for(pno):
        if a <= cx < b:
            return name
    return 'margin'


def page_zones(pno, path):
    W, H, chars = load_chars(path)
    by = {}
    for c in chars:
        by.setdefault(zone_of(pno, c), []).append(c)
    return {z: build_lines(cs) for z, cs in by.items()}
