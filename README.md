# İnformatika terminlərinin izahlı lüğəti

Searchable web edition of the EN–RU–TR–AZ computer-science dictionary: 6,112 terms, 1,282 figures.

**Live:** https://chillmatin.github.io/informatika-lugeti/

## Run

```
python3 -m http.server
```

Open http://localhost:8000. To deploy, serve the repo root as static files (e.g. GitHub Pages, `main` / root). Any static host works.

## Use

- Type in any of the four languages. Accents, typos and partial words are fine (`elektron sua` finds *elektron-şüa*).
- `/` focuses the search box, `↑ ↓` select a result, `Enter` opens it, `Esc` clears.
- Small-caps references link to their entries. Links are `#/<id>`.

## How it works

`tools/` extracts the PDF deterministically: no text is typed or generated.

```
mutool run tools/fix_tounicode.js   # repair the PDF's character maps
python3 tools/extract.py            # glyphs → lines, columns, figures
python3 tools/parse.py              # lines → entries
python3 tools/build_data.py         # entries → data/*.json, references, figure links
python3 tools/verify.py             # check data/ against the PDF
```

`verify.py` checks that:
- every glyph is accounted for
- each entry matches its source lines character-for-character
- an independent engine (poppler) reads the same characters
- all links resolve

Data lives in `data/sections/<letter>.json` (one entry per object) and `data/figures.json`, so it can be edited directly.

Requires MuPDF, Poppler and Python 3 with numpy, opencv-python and Pillow.

## Acknowledgements

Content: İsmayıl Calallı, *İnformatika terminlərinin izahlı lüğəti*. İnformasiya Texnologiyaları İnstitutu, Bakı, 2017. © the author and the institute.
