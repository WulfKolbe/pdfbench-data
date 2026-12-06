# PDFBENCH coordinator instructions

## Mission

This repository is the neutral benchmark laboratory for scientific PDF recognition, not another PDF reader. Its consumers are autonomous engineering agents and direct multimodal readers. The coordinator owns the input contract, independently established ground truth, immutable evaluation rules and reproducible measurements. Recognition implementations live in separate repositories. Do not optimize the evaluator to favor one participant.

Start with README.md, BENCHMARK.md, schema/DRILL-LINES-1.0.md and the prompts. Keep DRILL-LINES independent of commercial output formats. Maintain additive compatibility or explicitly version breaking changes.

## Rules

1. Every task must have a board ID (PB-001 etc.) and an executable end test. Record commit, command, actual output and remaining deficiencies. Compilation and JSON validation are not recognition quality.
2. Never substitute invented geometry, confidence, metrics or a demonstration answer for computation. Missing data must be explicitly unavailable, unresolved or unsupported. Unknown/missing detections count against accuracy.
3. No proprietary OCR results or third-party PDF/source files without documented permission. An arXiv identifier alone does not grant redistribution rights. Maintain per-version attribution, license and provenance, and check bundled source assets. Generate independent synthetic truth first.
4. Development references may be public. Hidden inputs, author sources, truth and generation seeds must be kept outside this public repository and unavailable to contestants at inference. Keep every derivative of one document in the same split.
5. Freeze dataset hashes, schema, scorer version, matching thresholds and protocol before comparing submissions. If these change, publish a new benchmark version and rerun all affected submissions.
6. Compare native PDF, scanned PDF, direct PDF attachment, whole-page raster and cropped regions as distinct modes. Do not let a direct reader fetch the source or invoke tools. Provider-internal PDF preprocessing is recorded as known/unknown; it must not be presented as proven pure visual reading.
7. Measure quality and speed together. Mathpix and Makora are external baselines only when legally and technically available. No commercial API key or private artifact belongs in this repository. Compare at matched quality and report the Pareto frontier.
8. No score for functionality that is only a stub. A direct reader need not output optional per-glyph observations, but it must attempt all required object classes. No invented glyph boxes.
9. Keep scripts simple, dependency-light and machine-readable (JSON/JSONL). Python is acceptable for the benchmark harness, independently of the Rust target for contestant implementations.
10. Work autonomously, run tests and benchmarks before reporting completion. Prefer the smallest genuinely working experiment to a large collection of interfaces.

## Work order

Execute the tasks in tasks/ROADMAP.md, in dependency order. Start with PB-001 and PB-002, then complete PB-003 before inviting another round of engineering competitors. Keep the public benchmark seed usable at each commit.
