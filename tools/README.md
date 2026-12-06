# Tools

| tool | task | what it does |
|---|---|---|
| `validate.py` | PB-001 | checks a reading against DRILL-LINES 1.0: JSON Schema plus the checks below |
| `evaluate.py` | PB-003 | scores readings against references; rules in `docs/EVALUATION.md` |
| `make_b0.py` | PB-002 | builds the synthetic B0 corpus, its references and manifest, and verifies them (`corpus/README.md`) |

All tests: `python3 -m unittest discover -s tests` (from the repository root, with `requirements.txt` installed).

## validate.py

```sh
python3 tools/validate.py READING.lines.json                     # human-readable
python3 tools/validate.py READING.lines.json --json              # machine-readable report
python3 tools/validate.py READING.lines.json --expect-pages 12   # full-document run of 12 pages
python3 tools/validate.py READING.lines.json --manifest corpus/b0/manifest.json --document b0-math
```

Result classes: `invalid` (exit 1), `valid-partial` (exit 0: a page or object is `partial`/`unresolved`),
`valid-complete` (exit 0). Exit 2 is a usage error. A valid file is not a correct reading; accuracy is measured
by the evaluator against a reference.

Semantic checks run only when the JSON Schema passes. Error codes:

| code | rule |
|---|---|
| `E_JSON` | not parseable as UTF-8 JSON |
| `E_NONFINITE` | NaN or Infinity anywhere |
| `E_SCHEMA_REQUIRED` | a required member is absent (e.g. `status`, `confidence`, `math` on a math object) |
| `E_SCHEMA` | any other JSON Schema violation (type vocabulary, frame, ranges, negative coordinates) |
| `E_PAGE_DUPLICATE` / `E_PAGE_ORDER` | page numbers repeat / are not sorted |
| `E_PAGE_MISSING` / `E_PAGE_EXTRA` | with `--expect-pages` or `--manifest`: a requested page is absent / an unrequested one present |
| `E_PAGE_DIMENSIONS` | with `--manifest`: page size differs from the manifest by more than 1 px |
| `E_ID_DUPLICATE` | an id repeats in the document (lines and glyphs share one id space) |
| `E_GEOMETRY_STATUS` | `region` is null but status is not `unavailable`, or the reverse |
| `E_REGION_OUTSIDE` | a region (object, glyph or cell) exceeds the page by more than 0.5 px |
| `E_REGION_DUPLICATE` | two unrelated objects on a page have the identical rectangle: a manufactured default, not a measurement |
| `E_CONTOUR` | `cnt` without a region, or not enclosed by it |
| `E_ORDER_UNKNOWN` / `E_ORDER_DUPLICATE` | `reading_order` names an id that is not a line of the page / repeats an id |
| `E_PARENT_MISSING` / `E_PARENT_NOT_RECIPROCAL` | `parent_id` not on the page / the parent does not list the child |
| `E_CHILD_INVALID` / `E_CHILD_DUPLICATE` | a child is missing or names another parent / repeats |
| `E_CYCLE` | the parent chain returns to itself |
| `E_GLYPH_REF` / `E_RELATED_REF` | `glyph_ids` / `related_ids` name ids not on the page |
| `E_MATH_LATEX` | a `recognized` math object with `latex: null` |
| `E_TEXT_DELIMITERS` | unbalanced `\( \)` or `\[ \]` in a non-math object's text |
| `E_TABLE_DIMS` | `nrows`/`ncols` unknown on a recognized table, or only one of them null, or cells given |
| `E_CELL_OUTSIDE` / `E_CELL_OVERLAP` | a cell's span leaves the grid / two cells claim one slot |
| `E_GRID_INCOMPLETE` | a `recognized` table whose cells do not cover every slot |
| `E_CELL_LINK` / `E_CELL_MATH_REF` | a cell `id` that is not a `table_cell` child of the table / `math_ids` naming no math object |
| `E_CONFIDENCE_CONSTANT` | 10 or more non-null confidences, all one value: a fixed number, not a probability (use null) |

Warnings (the file stays valid):

| code | meaning |
|---|---|
| `W_DOLLAR_DELIMITER` | inline math written `$...$`; canonical is `\(...\)` (the evaluator converts it) |
| `W_ORDER_CHILD` | a child and its parent are both in `reading_order`; the content would be counted twice |

## evaluate.py

```sh
python3 tools/evaluate.py --manifest corpus/b0/manifest.json --predictions DIR --out score.json --errors errors.jsonl
python3 tools/evaluate.py --reference corpus/b0/b0-math/b0-math.reference.lines.json --candidate my.lines.json
```

`DIR` holds one `<document id>.lines.json` per document; a missing file is scored as an empty reading. The
summary goes to stdout, the full report to `--out`, one error event per line to `--errors`.
