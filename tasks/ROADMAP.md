# PDFBENCH task board — first executable benchmark

Status: proposed work orders, not completed tasks. The coordinator should update each task with a commit, test command, measurements and limitations.

## PB-001 — Contract and negative tests (P0)

Verify the published JSON Schema and semantic validator against the existing example. Add mutation tests for missing pages, invented/out-of-page geometry, invalid parent/child links, duplicated IDs, bad reading order, impossible table spans, dangling math references, missing status and uncalibrated confidence. A schema-valid but wrong result must not be accepted as an accurate reading. Distinguish invalid output, valid partial output and valid complete output. Test that optional glyphs can be absent, especially for direct readers. Add CI and a pinned requirements file.

End test: one documented command runs all positive and negative contract tests; each intended mutant is rejected for the correct reason. Freeze the schema version for B0.

**Status 2026-12-06: done.**
- Command: `python3 -m unittest discover -s tests` (CI: `.github/workflows/ci.yml`, pins in `requirements.txt`).
- Result: 11 tests OK; 37 mutants, each rejected as `invalid` with its own error code (`tests/test_contract.py`, codes in `tools/README.md`); positives: the example is `valid-partial`, glyphs may be absent, null geometry is valid when declared `unavailable`, a blank page is valid.
- A schema-valid but wrong formula is accepted by the validator on purpose (test `test_schema_valid_but_wrong_reading_is_not_rejected`); catching it is PB-003's job.
- Spec change before freezing: inline math in host text is `\(...\)` (the drill reading contract), `$...$` gives warning `W_DOLLAR_DELIMITER` and is converted by the evaluator.
- Schema frozen for B0; its sha256 is recorded in the B0 manifest (PB-002).
- Limits: "invented geometry" is caught only as out-of-page, duplicated default rectangles, contour/region mismatch and status mismatch; evenly spaced fake glyph boxes are not detected. A constant confidence is caught only when 10 or more confidences are all equal.

## PB-002 — Synthetic B0 corpus with independent truth (P0)

Generate about 10 small, original pages with known text, formulas, tables and geometry. Start with simple LaTeX or programmatic PDF generation, with instrumented typesetting or explicitly placed primitives to independently capture locations. Do not generate reference rectangles by using the contestant's recognition output. Record actual crop/rotation transformations, font information, source, compile flags and hashes. Use 250-DPI upright crop-box coordinates per DRILL-LINES. Preserve full source and reference JSON. Include:
- plain text, multicolumn reading order, section headings and footnotes;
- inline math, display math, subscripts, superscripts, nested fractions, roots, limits, matrices, equation numbers;
- ruled and unruled tables, merged cells, empty cells, multiline cells and formulas in cells;
- figure/caption, plot/axes versus table, non-text objects and a blank page.

Create paired native and image-only PDFs at 250/300 and 150 DPI, with matching semantics. Ensure rasterized variants contain no hidden text layer. Add at least one rotation/deskew fixture. Verify independently with a visual overlay and exact page dimensions. Do not expose hidden variants or seeds to contestants; public B0 is a development smoke test. Use freely redistributable fonts and original/generated content.

End test: one reproducible generator command builds the corpus and references; validator passes every reference, visual checks confirm positions, and input manifests include hashes, licenses and page counts. Publish a development manifest, not hidden truth.

**Status 2026-12-06: done for the public development set (B0).** PB-001 at commit 1e2ceb5.
- Command: `python3 tools/make_b0.py` (prints `B0: 5 documents, 11 pages, 79 reference objects, 20 PDF variants` and the verification line). Details: `corpus/README.md`.
- Truth: object boxes recorded by pdfTeX `\pdfsavepos` at shipout, transformed with the page boxes pdfinfo reads; text/LaTeX are the typesetting strings. No recognition output used.
- Verification on every build: ink inside every region, all ink inside some top-level region (4 px), raster variants without text layer, references `valid-complete` against the manifest's page count and size. It found one real defect while being built: TikZ arrow tips 5 px outside TikZ's own bounding box; pictures are now padded by 3 pt. Overlays were inspected by eye for the rotated page, the cropped page, the ruled table and the matrix page.
- Reproducible: a second build into another folder gives identical bytes for all 26 files (`PDFBENCH_SLOW=1 python3 -m unittest tests.test_b0`). img2pdf needed `--engine internal`, its default engine writes a random `/ID`.
- Variants: native, 250, 300 and 150 dpi grey image-only. Raster page sizes differ from the native page by pixel rounding (e.g. 595.68 vs 595.28 pt at 150 dpi); recorded per variant as `page_size_bp`, the reference frame stays the manifest's.
- Not done: no hidden split or hidden variants (B0 is public); no deskew fixture (rotation only, `/Rotate 90`); regions are TeX metric boxes, not ink boxes; no glyph-level truth; no footnote produced by LaTeX's own `\footnote` (placed by hand).

## PB-003 — Independent accuracy evaluator (P0)

Implement an evaluator that reads reference and candidate DRILL-LINES JSON, matches objects one-to-one on the same page and compatible type, and accounts for split/merged text through a documented reading-order policy. Start with maximum-weight bipartite IoU matching (initial threshold 0.5); never match the same object twice. Keep per-class TP/FP/FN and localization errors. Missing pages or timeouts count as missing content, not excluded cases. Check schema first.

Report text CER/WER with missed text included; math detection F1 and end-to-end canonical exact/reference count (inline and display separately); table detection F1, span/grid structure, cell text and embedded math; other object types and parent/caption associations; reading order; unresolved/abstention and confidence coverage. Distinguish candidate with missing geometry from one with incorrect geometry; neither gets localization credit. Limit initial TeX normalization to documented semantics-preserving rules; do not make mathematically distinct expressions equal. Render/compare is later supporting evidence, not truth. Output machine-readable JSON and object-level error JSONL. Explicitly mark unsupported metrics, do not report zeros for not measured.

End test: perfect reference-as-candidate scores correctly; empty candidate fails recall; duplicate predictions lower precision; substituted formula, missing superscript, swapped table cells, lost row span, shuffled reading order, bogus bounding box and omitted page are all detected. Include tests with no math or no tables and document the zero-denominator convention. No model-specific scoring rules.

**Status 2026-12-06: done (scorer 0.1.0).** PB-002 at commit d914b7d.
- Command: `python3 tools/evaluate.py --manifest corpus/b0/manifest.json --predictions DIR --out score.json --errors errors.jsonl`. Rules, thresholds and the zero-denominator convention: `docs/EVALUATION.md`.
- End test: `python3 -m unittest tests.test_evaluate`, 24 tests OK. Reference as candidate: F1 1.000 in every class, CER 0, math 14/14 inline and 8/8 display exact, cell structure F1 1.000, no error records. Each corruption moves its own metric: empty (recall 0, CER 1), duplicate (precision < 1), substituted formula and missing superscript (exact −1, `math_mismatch` with token strings), swapped cells (cell text < 1, structure F1 stays 1), lost row span (structure F1 < 1), shuffled order (pair accuracy < 1, CER > 0, detection stays 1), bogus box (FP 1 + FN 1, content still exact), null box (unlocalized, not FP), omitted page (invalid, so scored empty; unvalidated: page_missing), missing caption links, caption typed as text, display typed as inline, lines of a paragraph joined by the split policy. No-math and no-table documents give `null` with an `n/a` note.
- Canonicalization: 10 equal pairs and 6 distinct pairs tested (e.g. `x_{i}^{2}` ≠ `x_{i^{2}}`, `\sqrt[3]{x}` ≠ `\sqrt{x}`).
- Not measured in 0.1.0, reported as such: confidence calibration, glyph geometry, expression-tree structure. Coarse candidate blocks are not split (documented). No real reader has been scored yet; that needs PB-004.

## PB-004 — Common runner and direct recognition (P1)

Build a provider-neutral harness supporting:
- Track A: external executable takes only input PDF, writes lines.json.
- Track B1: model receives original PDF attachment plus dimensions and schema.
- Track B2: model receives complete page images, same content and coordinates.
- Track B3: cropped formula images (diagnostic only).
- Track C: hybrid later; log every fallback.

Use prompts/03-direct-reader.md for B1/B2, supplying the exact contract. No model tools, internet lookup, code execution or access to truth. Host-side PDF rendering and dimensions are allowed in B2; measure their time. Run one page per request and optionally multi-page requests as distinct modes. Do not assume any provider implements raw PDF input; record internal OCR/rendering as known or unknown. Preserve raw responses, parsing/validation errors and retry history. Never silently repair mathematical content; any mechanical JSON repair must be reported and scored as a separately configured mode.

End test: a local fake provider and a dummy executable demonstrate the entire runner-to-evaluator pipeline, including malformed JSON, partial output, timeout and missing page. Run an actual model only where credentials and explicit cost budgets are available; never commit secrets. Report total wall time, input/output tokens, pages/s, p50/p95 latency, concurrency, retries and cost; cold/warm runs separately.

## PB-005 — Real-world development corpus (P1)

Choose a small diverse set of arXiv papers, pinned to exact versions, with independently verified redistribution rights for PDFs, LaTeX sources and included assets. Favor mathematics-heavy, table-heavy and multi-column documents. For uncertain rights, publish links/hashes and locally fetch only where permitted. Do not treat raw author TeX as perfect page-level truth: resolve macro expansion, layout, generated figures and version mismatches. Construct references with independently aligned source and manual checks; record uncertain labels rather than claiming accuracy. Rasterize paired inputs and isolate document families.

End test: per-document manifests contain source/PDF hashes, license evidence, provenance, splits, object counts and reference review status. At least one paper passes full evaluation end to end.

## PB-006 — Competitive measurement (P1)

Freeze schema, evaluator, benchmark manifest and hidden split. Compare original long prompt, short prompt, and direct-reader prompt with matched resources. Keep Track A implementation time and inference time separate; report human interventions, total token/tool budgets and hardware. Report recognition quality, coverage and Pareto curves for latency/cost. Include Mathpix/Makora only if permitted and obtainable, with matched-quality comparisons and actual timings. Previous residual-crop data is a separate baseline, not a full-document result. Use paired results and uncertainty intervals for small samples. No composite ranking until metric weights and normalization are frozen.

End test: a single command reproduces a scoreboard from frozen prediction artifacts, and the evaluator can be run without access to contestant source or provider credentials. Identify the largest error categories for next-round engineering prompts.

## PB-007 — Optional error localization and render verification (P2)

Only after the evaluator works, add visual side-by-side region overlays, table-grid differences and math token/structure error reports. Investigate reuse of INKDRILL-like blob matching and LaTeX render comparison, but do not require them in the first baseline. Compare structural correctness separately from visual similarity. Keep evidence and possible mathematical equivalence distinct.

End test: known missing/substituted/displaced symbols and wrong table spans are localized on real images, and the tool does not silently equate unequal expressions.

## First instruction to the coordinator

Do PB-001 through PB-003 now. Do not start a PDF recognition implementation. Do not stop at architecture, documentation or stubs. The first useful deliverable is a reproducible synthetic corpus and a scorer that distinguishes a correct reading from deliberately corrupted readings. Then enable contestants to iterate against it. Maintain the board with measured results.
