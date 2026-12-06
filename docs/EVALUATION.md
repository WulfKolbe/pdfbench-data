# Evaluation rules: scorer 0.1.0

`tools/evaluate.py` implements exactly these rules. Any change to a rule or threshold is a new scorer version,
and all affected submissions are scored again (AGENTS.md rule 5). No rule depends on which reader or model
produced the candidate.

## 1. Inputs and failures

- The candidate is checked with `tools/validate.py` first, against the reference's page count and page sizes.
- An **invalid** candidate (schema or contract error, a page missing or extra, wrong page size) is scored as an
  **empty reading**. Its validation errors are listed in the report.
- A **missing** prediction file (crash, timeout, refusal) is also scored as an empty reading, never excluded.
- When scored directly (`score_document`), a page absent from the candidate is an empty page: every reference
  object on it is missed. Pages absent from the reference make every candidate object on them spurious.

## 2. Classes and matching

| class | candidate types |
|---|---|
| text | title, section_header, text, paragraph, word, list, list_item, footnote, marginal_note, header, footer, page_info, citation, reference, code, caption, figure_label |
| math | math (inline and display; mode is scored separately) |
| table | table |
| figure | figure, plot, diagram, image |
| equation_number | equation_number |

`column`, `table_cell` and `unknown` are not scored as objects. Table cells are scored through `table.cells`.

1. **Unresolved:** a candidate with `status: unresolved` or `type: unknown` never matches and is not counted as
   spurious either. It is reported under `abstention`.
2. **Text split policy:** a candidate text object that has at least 50 % of its area inside one reference text
   object joins that object's group. A group of two or more fragments (lines of one paragraph) is matched as the
   union of its boxes. Coarser candidates (one box for several reference blocks) are **not** split; the blocks
   they cover beyond the best match are missed.
3. **Geometric matching:** per page and class, a maximum-weight one-to-one assignment on IoU (Hungarian
   algorithm). A pair counts only at IoU ≥ 0.5. No object is matched twice. These pairs are the detection TP.
   Unmatched references are FN and unmatched candidates with a region are FP.
4. **Missing geometry:** a candidate with `region: null` is *unlocalized*. It is not a FP, it gets no
   localization credit, and its reference stays FN in detection.
5. **Content matching (math, tables only):** references left unmatched by geometry are matched to unmatched
   candidates of the same class on the page by content similarity ≥ 0.5. For math this is 1 minus the
   normalized token edit distance; for tables it is the Jaccard index of the (row, col, text) cell sets. Such a
   pair earns recognition credit but no detection credit. It is reported as `content_matched_no_geometry` or
   `content_matched_wrong_geometry`, and the error record is `mislocated`.
6. **Type accuracy:** inside a class, the share of geometric matches whose exact type agrees (a caption
   labelled `text`, a plot labelled `diagram`). It does not affect detection.

## 3. Metrics

- **Detection** per class: TP, FP, FN, precision, recall, F1, mean IoU of the TP pairs.
- **Text:** per page, the text objects are taken in reading order (`reading_order`, then text objects absent
  from it that have no parent, in file order), canonicalized (section 4) and joined with single spaces.
  CER is character edit distance divided by reference characters; WER is the same on whitespace tokens. Summed
  over all pages before dividing. Missing text counts in full. The measure does not depend on whether the
  reader cuts lines or paragraphs.
- **Math** per reference mode (inline, display):
  - `exact`: the canonical token lists are equal.
  - `close`: inexact, with a normalized token edit distance of 0.25 or less.
  - `different`: everything else.
  - `end_to_end_exact`: exact divided by reference formulas (unmatched formulas count as wrong).
  - `matched_exact`: exact divided by matched formulas.
  - `mean_token_distance`: an unmatched formula counts as 1.
  - `mode_accuracy`: the share of matched formulas whose mode is right.
  - `spurious`: unmatched candidate formulas.
- **Tables:**
  - detection, as above.
  - `dims_exact`: the share of matched tables with the right `nrows` and `ncols`.
  - `cell_structure`: F1 of the (row, col, rowspan, colspan) sets. A missed table counts all its cells as FN;
    a spurious table counts all its cells as FP.
  - `cell_text_exact`: canonical cell texts equal, divided by all reference cells.
  - `cell_cer`: character error rate over all reference cells.
- **Associations:** each reference relation (caption with figure or table, equation number with display maths)
  counts as recalled when both ends are matched and the candidate links the matched counterparts through
  `related_ids`, `children_ids` or `parent_id`, in either direction.
- **Reading order:** over the reference's primary objects that were matched and whose counterparts appear in the
  candidate's `reading_order`, the share of pairs that are in the same relative order.
- **Abstention:** the number of candidate objects, how many are unresolved, and the share that carry a
  confidence.
- **Not measured in 0.1.0** (reported as such, never as 0):
  - confidence calibration;
  - glyph geometry;
  - expression-tree structure of formulas (only token-level comparison).

Every metric is **micro-averaged**: counts are summed over pages and documents first, then divided.

### Zero denominators

- precision = TP / (TP + FP), and is `null` when there are no candidates of the class.
- recall = TP / (TP + FN), and is `null` when there are no references of the class.
- F1 = 2TP / (2TP + FP + FN), and is `null` only when there are neither references nor candidates.
  - No predictions against references gives F1 = 0.
  - Predictions where there are no references give F1 = 0 and precision = 0.
- Every other ratio is `null` when its denominator is 0, and the block carries a `note: "n/a: ..."`.
  A `null` is "not applicable", never a score of 0 or 1.

## 4. Canonicalization

The rules are semantics-preserving and limited to this list; mathematically distinct expressions stay distinct
(tests in `tests/test_evaluate.py`, class `Canonicalization`).

**LaTeX (maths):**
- tokenize into control words, control symbols and single characters; whitespace is dropped;
- outer `\( \)`, `\[ \]`, `$ $` and `$$ $$` are stripped;
- dropped: spacing (`\, \; \: \! \  \quad \qquad ~`), style switches (`\displaystyle \textstyle
  \scriptstyle`), `\limits \nolimits`, and the sizing commands `\left \right \middle \big…` (the delimiter
  stays; `\left.` disappears);
- aliases: `\dfrac \tfrac → \frac`, `\le → \leq`, `\ge → \geq`, `\ne → \neq`, `\rightarrow → \to`,
  `\lbrace \rbrace → \{ \}`, `\lvert \rvert \vert → |`;
- `'` becomes `^{\prime}`;
- the argument of `^`, `_`, `\frac`, `\sqrt`, accents and the font commands is always braced
  (`x^2 = x^{2}`, `\frac12 = \frac{1}{2}`);
- `x^{a}_{b}` becomes `x_{b}^{a}`.

**Text:**
- Unicode NFC;
- ligatures U+FB00 to U+FB06 become their letters;
- `$…$` becomes `\(…\)` and `$$…$$` becomes `\[…\]`;
- the content of each maths span is canonicalized as above;
- whitespace is collapsed.

## 5. Output

- `--out S.json`: the scorer version, the thresholds, a block per document (prediction present or missing,
  validation result and errors, metrics), and `total`.
- `--errors E.jsonl`: one JSON object per error event, with `document`, `page` and `kind`:
  - `missed`, `spurious`, `unlocalized`, `mislocated`, `type_mismatch`;
  - `math_mismatch` (with both canonical token strings);
  - `table_structure`, `table_cell_text`;
  - `association_missing`, `reading_order`;
  - `page_missing`, `page_extra`.
