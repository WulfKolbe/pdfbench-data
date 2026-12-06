# Corpus

No third-party documents are bundled. See the publication policy in README.md.

## b0/ (PB-002): synthetic development corpus

5 documents, 11 pages, 79 reference objects, built by `python3 tools/make_b0.py` (needs `requirements-corpus.txt`,
TeX Live and poppler). Content, formulas, tables and drawings are original (CC0-1.0); fonts are the Computer Modern
and AMS Type 1 fonts embedded by pdfTeX.

| document | pages | what it tests |
|---|---|---|
| b0-text | 2 | title, headings, list items, footnote, folio, running header; two-column reading order |
| b0-math | 2 | inline maths in prose, display maths with and without numbers, nested fractions, roots, limits, integrals, matrices, cases, aligned lines, accents |
| b0-tables | 2 | ruled and unruled tables, column span, row span, empty cells, a two-line cell, maths in cells, captions |
| b0-figures | 3 | a plot, a diagram, a gridded plot next to a table with the same data, a blank page |
| b0-transform | 2 | a page with `/Rotate 90`, a page whose crop box lies inside the media box |

Per document: `<id>.tex` (the source), `<id>.pdf` (native), `<id>.r250.pdf`, `<id>.r300.pdf`, `<id>.r150.pdf`
(image-only, grey, no text layer), `<id>.reference.lines.json` (the truth). `manifest.json` holds sha256 of every
file, page boxes and rotation, the frozen schema's hashes and per-reference object counts.

How the truth is made: each object is typeset inside a macro that records its TeX box with `\pdfsavepos` at
shipout; the box is transformed to the DRILL-LINES frame with the page boxes pdfinfo reads from the finished PDF.
Text and LaTeX are the strings the page was typeset from. Regions are TeX metric boxes, not ink boxes. Every build
checks them against the 250 dpi render (ink inside every region; all ink inside some top-level region, 4 px
tolerance) and writes overlays to `work/run-files/b0/overlays/`. The build is byte-reproducible
(`PDFBENCH_SLOW=1 python3 -m unittest tests.test_b0`).

B0 is public development data, a smoke test. It has no hidden split.
