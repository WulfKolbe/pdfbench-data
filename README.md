# PDFBENCH data and contracts

Version 0.1.0 — proposed, 2026-12-06. Independent of Mathpix and of any reader implementation.

This repository is intended to hold the common specification, prompts, permitted development data and benchmark manifests. It is not a recognition implementation. The current distribution contains a proposed v1 schema, a hand-authored contract example (not a measured PDF reading), and a structural validator. It contains no third-party PDF, proprietary OCR output, or copyrighted LaTeX source.

## Start here

- `schema/DRILL-LINES-1.0.md`: normative semantic and coordinate contract.
- `schema/lines.schema.json`: JSON Schema Draft 2020-12.
- `examples/contract.lines.json`: synthetic example of text, inline/display math, a table, glyph observations and an unresolved object.
- `prompts/01-engineering.md`: autonomous Rust engineering challenge, including the OCR research architecture.
- `prompts/02-engineering-minimal.md`: short alternative for a controlled prompt experiment.
- `prompts/03-direct-reader.md`: multimodal recognition without model-invoked tools.
- `prompts/04-continue.md`: corrective prompt for existing submissions.
- `BENCHMARK.md`: common evaluation protocol, speed targets and isolation rules.
- `tools/validate.py`: schema and semantic contract checks; not an accuracy evaluator.
- `manifests/development.json`: empty starter manifest.

## Validate

```sh
python3 -m pip install -r requirements.txt
python3 tools/validate.py examples/contract.lines.json
python3 -m unittest discover -s tests        # all contract tests (PB-001)
```

Error codes and result classes: `tools/README.md`.

## Score a reader on B0

```sh
python3 tools/evaluate.py --manifest corpus/b0/manifest.json --predictions MY_OUTPUT_DIR --out score.json --errors errors.jsonl
```

`MY_OUTPUT_DIR/<id>.lines.json` per document (`b0-text`, `b0-math`, `b0-tables`, `b0-figures`, `b0-transform`);
the inputs are `corpus/b0/<id>/<id>.pdf` (native) or `<id>.r250.pdf` / `.r300.pdf` / `.r150.pdf` (image-only).
Scoring rules: `docs/EVALUATION.md`. Corpus: `corpus/README.md`.

A valid file is not necessarily a correct reading. Accuracy must be measured independently against reference objects. The example is illustrative, not a held-out test.

## Tracks

A: autonomous program development; B: direct PDF/page recognition by a multimodal LLM; C: hybrid deterministic plus model-assisted recognition (optional later). All use the same schema and metrics; report inference modes separately.

## Corpus publication policy

Use arXiv papers only after checking the version-specific license and rights for all redistributed files (including source archives and embedded assets). Public availability is not permission to redistribute. Prefer CC BY/CC0 or other explicitly suitable licenses; preserve attribution, license notices and source provenance. Otherwise store only identifiers, permitted metadata, hashes and retrieval instructions. An independently generated reference can itself contain protected material; review its rights as well. Do not copy Mathpix output into the repository unless its applicable terms expressly permit that use. Do not expose private repositories or private corpus artifacts.

For permitted development documents use `corpus/arxiv/<arxiv-id>v<version>/`, with a manifest, optionally the PDF and author source, and independent `reference.lines.json`. Keep the actual hidden evaluation documents, references and source outside the development repository. The test runner supplies only allowed input bytes during recognition. Never retrieve a document's author source, reference or existing conversion at inference time.

## Provenance of this draft

The existing PDFDRILL `pages[].page`, `pages[].lines[]`, `region.top_left_x`, `region.top_left_y`, `width`, `height`, `source`, `id`, `parent_id`, `children_ids`, `text`, `text_display`, and `type` conventions were retained. PDF2MMD3 documents its white/region output at 250 DPI from the upright crop-box top-left. Its separate glyph trace instead uses PDF points and y-up; an adapter is required. This specification fixes the canonical coordinate system and adds explicitly proposed math, table, glyph and confidence/status fields. It is not claimed to be an exact schema of any existing reader.

Relevant source contracts (some repositories are private):
- https://github.com/WulfKolbe/pdfdrill/blob/main/src/pdfdrill/linesjson.py
- https://github.com/WulfKolbe/pdfdrill/blob/main/tests/test_pdf2mmd2_lines_json_is_accepted.py
- https://github.com/WulfKolbe/pdf2mmd3/blob/main/docs/CONTRACT.md
- https://github.com/WulfKolbe/pdf2mmd3/blob/main/docs/FORMAT-EXTENSIONS.md
