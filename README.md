# İnformatika terminlərinin izahlı lüğəti: searchable web edition

A searchable web version of *Informasiya_terminlerinin_izahli_lugeti.pdf*. The text is
**extracted** from the PDF with a deterministic pipeline, never retyped or generated, and a
verification step checks the result against the PDF.

```
python3 -m http.server      # then open http://localhost:8000
```

The web page is plain HTML, CSS and JS with no dependencies: `index.html` and `assets/`.

- Search is accent- and case-insensitive (`ə→e`, `ş→s`, `ı→i`…).
- It matches prefixes, single words and substrings, and tolerates typos.
- It searches English head-words, aliases, abbreviation expansions and the AZ/TR/RU equivalents.
- When there are few hits, it falls back to searching inside the definitions.
- Keys: `/` focuses search, `↑ ↓` move through results, `Enter` opens one, `Esc` clears.

## Data (`data/`)

| file | content |
|---|---|
| `manifest.json` | section list (`0` = symbols/digits, then `a`…`z`) with file names and counts |
| `sections/<k>.json` | entries of one letter, in book order |
| `figures.json` | every illustration: id, caption, code, the entries it belongs to |
| `figures/*.png` | figure crops rendered from the PDF at 200 dpi |

Entry fields (only the ones that apply are present):

```jsonc
{
  "id": "crt",                         // stable slug, used in URLs (#/crt) and refs
  "term": "CRT",
  "aliases": ["…"],                    // from "(= …)"
  "pron": "si-ar-ti",                  // from "<…>"
  "expansion": "cathode-ray tube",     // abbreviation expansion
  "ru": "…", "tr": "…", "az": "…",     // equivalents from the head
  "head_sense": "…",                   // when the head's equivalents belong to sense 1 only
  "body": "… <i>Bax</i>: <sc>PIXEL, RASTER</sc>.",   // definition, markup subset below
  "refs": [{"type": "see", "text": "PIXEL", "id": "pixel"}],
  "figures": ["C-62"],                 // ids in figures.json
  "page": 182, "pdf_page": 183,        // printed page / PDF page
  "head": "CRT (cathode-ray tube) ~ …",// the raw head line, as printed
  "issues": ["…"]                      // anything the parser could not interpret cleanly
}
```

- **Body markup** uses `<b> <i> <sc> <code> <sup> <sub>`, with `\n` between paragraphs:
  - `<sc>` is the book's small caps, used for reference targets.
  - Consecutive `<code>` lines form a code listing.
- **Ref types** are `see` (printed *Bax*), `compare` (*Tut*) and `synonym` (*Sin*).
  - A ref without `id` points to a term the book does not define.
  - `"match": "fuzzy"` marks a ref whose printed target has a one-letter misprint (e.g.
    `SERIAL TRANSMISSON`). It was linked to the only head-word within that distance; the printed
    text is unchanged.

### Editing / extending

The JSON files are the source of truth for the site. You can edit an entry in place or add one
to the section array (`id` must be unique). Re-running the pipeline regenerates `data/` from the
PDF, so keep manual changes in a separate file, or apply them after `build_data.py`.

## Pipeline (`tools/`)

Requires `mutool` (MuPDF), `pdftoppm`/`pdftotext` (poppler), and Python 3 with `numpy`,
`opencv-python` and `Pillow`.

```
mutool run tools/fix_tounicode.js        # build/fixed.pdf: repair broken ToUnicode maps
python3 tools/extract.py                 # build/pages.json + figure crops      (~4 min)
python3 tools/parse.py                   # build/raw_entries.json: entry segmentation
python3 tools/build_data.py              # data/
python3 tools/verify.py                  # build/verify_report.json
```

1. **fix_tounicode.** Every font in the PDF maps character codes to themselves (CID = Unicode),
   but the embedded ToUnicode tables are incomplete. `check_tounicode.js` proves the identity
   holds for every existing mapping; `fix_tounicode.js` then installs a full identity map.
   Symbol/Wingdings glyphs are mapped through explicit tables in `stext.py`.
2. **extract.** Per-glyph text (`mutool draw -F stext`).
   - Lines are rebuilt from glyph baselines.
   - Page zones (running head, columns, margins, letter sidebar) are assigned.
   - Illustrations are found as ink regions in a render with all glyphs and the page-frame
     template masked out.
   - Captions are attached to the nearest region.
   - Every glyph is accounted to exactly one bucket.
3. **parse.** Entries are split on blank lines, column and page breaks, and bold head-words in
   the book's head format:

   ```
   term (= alias) <pron> (expansion) ~ ru ~ tr ~ az – definition
   ```

   Line-break hyphens are resolved using the book's own vocabulary.
4. **build_data.** Heads are parsed into fields. Cross references are resolved against
   head-words, aliases and abbreviation expansions. Each figure records in `link` how it was
   matched to its entry, trying these rules in order:
   1. `caption`: the entry's name or translation appears in the caption. Azerbaijani case
      endings are allowed.
   2. `caption_in_body`: the longest caption phrase quoted in a nearby definition, which is how
      portraits find their entry.
   3. `caption_weak`: a single short word match.
   4. `text_reference`: the definition cites the figure code.
   5. Position: the entry beside or above the figure (`position_above`, `position_below`,
      `position_page`).
5. **verify.** Deterministic checks, all reported in `build/verify_report.json`:
   1. glyph accounting
   2. per-page character multiset against poppler's `pdftotext`, an independent PDF engine,
      compared after NFKC normalisation
   3. every entry's text equals its source lines character-for-character
   4. head translations against the book's RU/TR/AZ→EN glossaries (pages 832–993)
   5. alphabetical order
   6. integrity of refs, figures and files, and gaps in the figure codes

### Current verification results

| check | result |
|---|---|
| glyph accounting | 2,005,587 glyphs, each assigned exactly once |
| poppler cross-check | 818 / 820 pages identical (after NFKC normalisation). p. 389: 3 glyphs set beyond the page edge, clipped and not printed. p. 569: a figure label overprinted twice at the same position; poppler's raw mode keeps both copies |
| entry fidelity | 0 mismatches in 6,112 entries |
| references | 8,152 total: 7,420 resolved (91 of them `fuzzy`), 732 targets the book does not define; 0 dangling |
| figures | 1,282 crops, all linked to an entry; figure-code sequences complete except F-20 / M-01 (absent from the book) |
| glossary cross-check | 80–91% exact. Most misses come from parsing the glossary's two-column layout, not from the entries; see `build/verify_report.json` |

### Known source quirks (kept as printed)

- Some reference targets are not defined in the book (e.g. `ISO/OSI MODEL`, `NOISE`, `MFLOPS`).
  They are shown as plain text.
- A few head-words are misprinted in the PDF, e.g. `ation` (for *registration*, p. 630) and
  `Сalibre`/`сompressor` (Cyrillic `С`).
- Figure codes F-20 and M-01 do not exist in the book.
- Some entries are out of alphabetical order in the book itself.

## Acknowledgements

**The dictionary.** All entries, definitions, translations and illustrations come from:

> İsmayıl Calallı, *İnformatika terminlərinin izahlı lüğəti (ingiliscə-rusca-türkcə-azərbaycanca)*.
> Bakı: “İnformasiya Texnologiyaları” nəşriyyatı, 2017. ISBN 978-9952-434-82-8.

The book's front matter credits these people and institutions:

- **Author:** İsmayıl Calallı
- **Scientific editor (elmi redaktor):** Academician Rasim Əliquliyev
- **Reviewers (rəyçilər):** Academician Telman Əliyev, Prof. Ələkbər Əliyev, Ramin Mahmudzadə, Əsgər Quliyev
- **Institution:** Institute of Information Technology (İnformasiya Texnologiyaları İnstitutu), Azerbaijan National Academy of Sciences
- **Publishers:** “İnformasiya Texnologiyaları” nəşriyyatı, with the support of “Bakı” nəşriyyatı
- **Approval:** published by decision of the Terminology Commission under the Cabinet of
  Ministers of the Republic of Azerbaijan

The content is © İnformasiya Texnologiyaları İnstitutu and © İsmayıl Calallı, 2017. This
project only converts the published book into a searchable format. All rights to the
content remain with them.

**Software.** The pipeline relies on [MuPDF](https://mupdf.com/) (`mutool`),
[Poppler](https://poppler.freedesktop.org/) (`pdftotext`, `pdftoppm`), [OpenCV](https://opencv.org/),
[NumPy](https://numpy.org/) and [Pillow](https://python-pillow.org/).
