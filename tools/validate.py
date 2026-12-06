#!/usr/bin/env python3
"""DRILL-LINES 1.0 contract check.

Structural only: a file that passes is well-formed, not a correct reading.
Every violation is reported with a stable code (tools/README.md lists them),
and the file is classified as `invalid`, `valid-partial` or `valid-complete`.

Usage:
    validate.py FILE [--expect-pages N] [--manifest M --document ID] [--json]
    validate.py FILE --self-test      (the four original negative controls)

Exit status: 0 valid (partial or complete), 1 invalid, 2 usage error.
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import sys
from pathlib import Path

import jsonschema

VALIDATOR_VERSION = "1.0.0"
ROOT = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((ROOT / "schema" / "lines.schema.json").read_text())
_VALIDATOR = jsonschema.Draft202012Validator(SCHEMA)

TOL_PX = 0.5          # rounding tolerance for geometry, canonical pixels
CONST_CONF_MIN = 10   # this many identical non-null confidences and nothing else: a fixed value, not a probability


class Issue:
    __slots__ = ("severity", "code", "path", "message")

    def __init__(self, severity: str, code: str, path: str, message: str):
        self.severity, self.code, self.path, self.message = severity, code, path, message

    def as_dict(self) -> dict:
        return {"severity": self.severity, "code": self.code, "path": self.path, "message": self.message}

    def __repr__(self) -> str:
        return f"{self.severity.upper()} {self.code} {self.path}: {self.message}"


def _nonfinite(x, path, out):
    if isinstance(x, float) and not math.isfinite(x):
        out.append(Issue("error", "E_NONFINITE", path, "NaN or Infinity is not allowed"))
    elif isinstance(x, dict):
        for k, v in x.items():
            _nonfinite(v, f"{path}.{k}", out)
    elif isinstance(x, list):
        for i, v in enumerate(x):
            _nonfinite(v, f"{path}[{i}]", out)


def _schema_issues(doc) -> list[Issue]:
    out = []
    for e in sorted(_VALIDATOR.iter_errors(doc), key=lambda e: list(e.absolute_path)):
        path = "$" + "".join(f"[{p}]" if isinstance(p, int) else f".{p}" for p in e.absolute_path)
        if e.validator == "required":
            out.append(Issue("error", "E_SCHEMA_REQUIRED", path, e.message))
        else:
            out.append(Issue("error", "E_SCHEMA", path, e.message))
    return out


def _region_ok(r, w, h) -> bool:
    return (r["top_left_x"] + r["width"] <= w + TOL_PX
            and r["top_left_y"] + r["height"] <= h + TOL_PX)


def _delims_balanced(text: str, op: str, cl: str) -> bool:
    depth, i = 0, 0
    while i < len(text):
        if text.startswith("\\\\", i):          # an escaped backslash is no delimiter
            i += 2
            continue
        if text.startswith(op, i):
            if depth:
                return False
            depth, i = 1, i + 2
            continue
        if text.startswith(cl, i):
            if not depth:
                return False
            depth, i = 0, i + 2
            continue
        i += 1
    return depth == 0


def _has_dollar_math(text: str) -> bool:
    i = 0
    while i < len(text):
        if text[i] == "\\":
            i += 2
            continue
        if text[i] == "$":
            return True
        i += 1
    return False


def _semantic_issues(doc, expect_pages=None, expect_dims=None) -> list[Issue]:
    out: list[Issue] = []

    def err(code, path, msg):
        out.append(Issue("error", code, path, msg))

    def warn(code, path, msg):
        out.append(Issue("warning", code, path, msg))

    pages = doc["pages"]
    nums = [p["page"] for p in pages]
    if len(set(nums)) != len(nums):
        dup = sorted({n for n in nums if nums.count(n) > 1})
        err("E_PAGE_DUPLICATE", "$.pages", f"page numbers occur twice: {dup}")
    if nums != sorted(nums):
        err("E_PAGE_ORDER", "$.pages", "pages must be sorted by page number")
    if expect_pages is not None:
        want = set(range(1, expect_pages + 1)) if isinstance(expect_pages, int) else set(expect_pages)
        missing, extra = sorted(want - set(nums)), sorted(set(nums) - want)
        if missing:
            err("E_PAGE_MISSING", "$.pages", f"requested pages absent: {missing}")
        if extra:
            err("E_PAGE_EXTRA", "$.pages", f"pages not requested: {extra}")

    seen_ids: dict[str, str] = {}
    confidences = []
    for pi, p in enumerate(pages):
        pp = f"$.pages[{pi}]"
        w, h = p["page_width"], p["page_height"]
        if expect_dims and p["page"] in expect_dims:
            ew, eh = expect_dims[p["page"]]
            if abs(ew - w) > 1 or abs(eh - h) > 1:
                err("E_PAGE_DIMENSIONS", pp, f"page {p['page']} is {w}x{h}, the manifest says {ew}x{eh}")
        lines, glyphs = p["lines"], p.get("glyphs", [])
        objects = {o["id"]: o for o in lines}
        glyph_ids = {g["id"] for g in glyphs}

        for kind, items in (("lines", lines), ("glyphs", glyphs)):
            for oi, o in enumerate(items):
                op = f"{pp}.{kind}[{oi}]"
                k = o["id"]
                if k in seen_ids:
                    err("E_ID_DUPLICATE", op, f"id {k!r} already used at {seen_ids[k]}")
                else:
                    seen_ids[k] = op
                r = o["region"]
                if (r is None) != (o["geometry_status"] == "unavailable"):
                    err("E_GEOMETRY_STATUS", op, "region is null exactly when geometry_status is 'unavailable'")
                if r is not None and not _region_ok(r, w, h):
                    err("E_REGION_OUTSIDE", op + ".region", f"region exceeds the page {w}x{h}")
                if o.get("confidence") is not None:
                    confidences.append(o["confidence"])

        # an identical rectangle on unrelated objects is a manufactured default, not a measurement
        by_box: dict[tuple, list[str]] = {}
        for o in lines:
            if o["region"] is not None:
                r = o["region"]
                by_box.setdefault((r["top_left_x"], r["top_left_y"], r["width"], r["height"]), []).append(o["id"])
        for box, ids in by_box.items():
            if len(ids) < 2:
                continue
            related = set()
            for a in ids:
                oa = objects[a]
                related |= {(a, c) for c in oa.get("children_ids", [])} | {(a, c) for c in oa.get("related_ids", [])}
                if oa.get("parent_id"):
                    related.add((a, oa["parent_id"]))
            for i, a in enumerate(ids):
                for b in ids[i + 1:]:
                    if (a, b) not in related and (b, a) not in related:
                        err("E_REGION_DUPLICATE", pp, f"objects {a!r} and {b!r} share the identical region {box}")

        order = p["reading_order"]
        if len(set(order)) != len(order):
            err("E_ORDER_DUPLICATE", pp + ".reading_order", "an id occurs twice in reading_order")
        unknown = [i for i in order if i not in objects]
        if unknown:
            err("E_ORDER_UNKNOWN", pp + ".reading_order", f"ids not among the page's lines: {unknown[:5]}")
        in_order = set(order)

        for oi, o in enumerate(lines):
            op = f"{pp}.lines[{oi}]"
            k = o["id"]
            parent = o.get("parent_id")
            children = o.get("children_ids", [])
            if o.get("cnt"):
                if o["region"] is None:
                    err("E_CONTOUR", op, "cnt without region")
                else:
                    r = o["region"]
                    xs, ys = [c[0] for c in o["cnt"]], [c[1] for c in o["cnt"]]
                    if (min(xs) < r["top_left_x"] - TOL_PX or min(ys) < r["top_left_y"] - TOL_PX
                            or max(xs) > r["top_left_x"] + r["width"] + TOL_PX
                            or max(ys) > r["top_left_y"] + r["height"] + TOL_PX):
                        err("E_CONTOUR", op + ".cnt", "contour is not enclosed by region")
            if parent is not None:
                if parent not in objects:
                    err("E_PARENT_MISSING", op, f"parent_id {parent!r} is not on this page")
                elif k not in objects[parent].get("children_ids", []):
                    err("E_PARENT_NOT_RECIPROCAL", op, f"parent {parent!r} does not list {k!r} among its children")
                elif k in in_order and parent in in_order:
                    warn("W_ORDER_CHILD", op, "child and parent both in reading_order: its content is counted twice")
            if len(set(children)) != len(children):
                err("E_CHILD_DUPLICATE", op, "children_ids repeats an id")
            for c in children:
                if c not in objects or objects[c].get("parent_id") != k:
                    err("E_CHILD_INVALID", op, f"child {c!r} is missing or does not name {k!r} as parent")
            trail, q = {k}, parent
            while q is not None and q in objects:
                if q in trail:
                    err("E_CYCLE", op, "parent chain returns to itself")
                    break
                trail.add(q)
                q = objects[q].get("parent_id")
            bad_g = sorted(set(o.get("glyph_ids", [])) - glyph_ids)
            if bad_g:
                err("E_GLYPH_REF", op, f"glyph ids not on this page: {bad_g[:5]}")
            bad_r = sorted(set(o.get("related_ids", [])) - objects.keys())
            if bad_r:
                err("E_RELATED_REF", op, f"related ids not on this page: {bad_r[:5]}")
            text = o.get("text")
            if o["type"] == "math":
                if o["status"] == "recognized" and o["math"]["latex"] is None:
                    err("E_MATH_LATEX", op, "recognized math without latex")
            elif isinstance(text, str):
                if not (_delims_balanced(text, "\\(", "\\)") and _delims_balanced(text, "\\[", "\\]")):
                    err("E_TEXT_DELIMITERS", op + ".text", "unbalanced \\( \\) or \\[ \\]")
                if _has_dollar_math(text):
                    warn("W_DOLLAR_DELIMITER", op + ".text", "inline math in $...$; the canonical form is \\(...\\)")
            if o["type"] == "table":
                t = o["table"]
                nr, nc = t["nrows"], t["ncols"]
                if nr is None or nc is None:
                    if not (nr is None and nc is None and not t["cells"] and o["status"] != "recognized"):
                        err("E_TABLE_DIMS", op, "unknown dimensions need nrows=ncols=null, no cells, and a status other than recognized")
                    continue
                slots = set()
                for ci, c in enumerate(t["cells"]):
                    cp = f"{op}.table.cells[{ci}]"
                    if c["region"] is not None and not _region_ok(c["region"], w, h):
                        err("E_REGION_OUTSIDE", cp + ".region", "cell region exceeds the page")
                    r0, c0, rs, cs = c["row"], c["col"], c["rowspan"], c["colspan"]
                    if r0 + rs > nr or c0 + cs > nc:
                        err("E_CELL_OUTSIDE", cp, f"cell ({r0},{c0}) span {rs}x{cs} leaves the {nr}x{nc} grid")
                    s = {(a, b) for a in range(r0, r0 + rs) for b in range(c0, c0 + cs)}
                    if slots & s:
                        err("E_CELL_OVERLAP", cp, f"cell ({r0},{c0}) overlaps another cell")
                    slots |= s
                    if "id" in c:
                        co = objects.get(c["id"])
                        if co is None or co["type"] != "table_cell" or co.get("parent_id") != k:
                            err("E_CELL_LINK", cp, f"id {c['id']!r} is not a table_cell child of {k!r}")
                    for mid in c.get("math_ids", []):
                        if mid not in objects or objects[mid]["type"] != "math":
                            err("E_CELL_MATH_REF", cp, f"math id {mid!r} is not a math object on this page")
                if o["status"] == "recognized" and len(slots & {(a, b) for a in range(nr) for b in range(nc)}) != nr * nc:
                    err("E_GRID_INCOMPLETE", op, f"recognized table covers {len(slots)} of {nr * nc} grid slots")

    if len(confidences) >= CONST_CONF_MIN and len(set(confidences)) == 1:
        err("E_CONFIDENCE_CONSTANT", "$", f"all {len(confidences)} confidences are {confidences[0]}: "
            "a fixed value is not a calibrated probability; use null")
    return out


def check(doc, expect_pages=None, expect_dims=None) -> list[Issue]:
    """All issues of a parsed document. Semantic checks run only on a schema-valid document."""
    out: list[Issue] = []
    _nonfinite(doc, "$", out)
    out += _schema_issues(doc)
    if any(i.severity == "error" for i in out):
        return out
    return out + _semantic_issues(doc, expect_pages, expect_dims)


def classify(doc, issues) -> str:
    if any(i.severity == "error" for i in issues):
        return "invalid"
    for p in doc["pages"]:
        if p["status"] != "recognized" or any(o["status"] != "recognized" for o in p["lines"]):
            return "valid-partial"
    return "valid-complete"


def load(path: Path):
    """Parse a reading; NaN/Infinity and JSON errors become issues, not exceptions."""
    def bad_constant(name):
        raise ValueError(f"non-finite number {name}")
    try:
        return json.loads(path.read_text(encoding="utf-8"), parse_constant=bad_constant), []
    except (ValueError, UnicodeDecodeError) as e:
        code = "E_NONFINITE" if "non-finite" in str(e) else "E_JSON"
        return None, [Issue("error", code, "$", str(e))]


def manifest_expectations(manifest: Path, document: str):
    m = json.loads(manifest.read_text())
    for d in m.get("documents", []):
        if d.get("id") == document:
            dims = {pg["page"]: (pg["width_px"], pg["height_px"]) for pg in d.get("pages", [])}
            return d.get("page_count"), dims
    raise SystemExit(f"document {document!r} not in {manifest}")


def validate(d):
    """Backward-compatible API: raise on the first error."""
    for i in check(d):
        if i.severity == "error":
            raise ValueError(f"{i.code} {i.path}: {i.message}")


def _self_test(d) -> int:
    mutations = [
        lambda x: x["pages"][0]["lines"][0]["region"].update(width=999999),
        lambda x: x["pages"][0]["lines"][1].update(parent_id="missing"),
        lambda x: x["pages"][0]["lines"][3]["table"]["cells"][1].update(col=0),
        lambda x: x["pages"][0]["lines"][2]["math"].update(latex=None),
    ]
    for m in mutations:
        bad = copy.deepcopy(d)
        m(bad)
        if classify(bad, check(bad)) != "invalid":
            raise AssertionError("mutation accepted")
    print(f"PASS: {len(mutations)} negative controls")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("file", type=Path)
    ap.add_argument("--expect-pages", type=int, help="the reading must hold exactly pages 1..N")
    ap.add_argument("--manifest", type=Path, help="benchmark manifest giving page count and page dimensions")
    ap.add_argument("--document", help="document id in --manifest")
    ap.add_argument("--json", action="store_true", help="print a JSON report")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args(argv)
    if bool(a.manifest) != bool(a.document):
        ap.error("--manifest and --document go together")

    doc, issues = load(a.file)
    expect, dims = a.expect_pages, None
    if a.manifest:
        n, dims = manifest_expectations(a.manifest, a.document)
        expect = expect or n
    if doc is not None:
        issues = check(doc, expect, dims)
    result = "invalid" if doc is None else classify(doc, issues)
    if a.json:
        print(json.dumps({"file": str(a.file), "validator": VALIDATOR_VERSION, "result": result,
                          "errors": sum(i.severity == "error" for i in issues),
                          "warnings": sum(i.severity == "warning" for i in issues),
                          "issues": [i.as_dict() for i in issues]}, indent=1))
    else:
        for i in issues:
            print(i)
        print(f"RESULT: {result}")
        if result != "invalid":
            print("PASS: structural contract")
    if a.self_test and doc is not None and result != "invalid":
        _self_test(doc)
    return 1 if result == "invalid" else 0


if __name__ == "__main__":
    sys.exit(main())
