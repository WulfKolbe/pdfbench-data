"""PB-001: positive and negative contract tests for tools/validate.py.

Each mutant breaks exactly one rule of DRILL-LINES 1.0 and must be rejected
for that rule (its error code), not merely rejected.
"""
import copy
import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import validate as V  # noqa: E402

EXAMPLE = json.loads((ROOT / "examples" / "contract.lines.json").read_text())


def two_pages():
    d = copy.deepcopy(EXAMPLE)
    d["pages"].append({"page": 2, "page_width": 1000, "page_height": 1400, "frame": "px250",
                       "status": "recognized", "lines": [], "reading_order": []})
    return d


def lines(d):
    return d["pages"][0]["lines"]


def obj(d, oid):
    return next(o for o in lines(d) if o["id"] == oid)


def table(d):
    return obj(d, "p1.o4")["table"]


def constant_confidence(d):
    pg = d["pages"][0]
    for i in range(10):
        pg["lines"].append({"id": f"p1.c{i}", "type": "text", "text": "x",
                            "region": {"top_left_x": 600, "top_left_y": 40 + 30 * i, "width": 50, "height": 20},
                            "geometry_status": "observed", "status": "recognized", "confidence": 0.9})


# (name, mutation, expected code, extra kwargs for check)
MUTANTS = [
    ("missing page", lambda d: d["pages"].pop(0), "E_PAGE_MISSING", {"expect_pages": 2}, two_pages),
    ("extra page", lambda d: None, "E_PAGE_EXTRA", {"expect_pages": 1}, two_pages),
    ("duplicate page", lambda d: d["pages"].append(copy.deepcopy(d["pages"][0])), "E_PAGE_DUPLICATE", {}, None),
    ("unsorted pages", lambda d: d["pages"].reverse(), "E_PAGE_ORDER", {}, two_pages),
    ("page dimensions differ from manifest", lambda d: None, "E_PAGE_DIMENSIONS", {"expect_dims": {1: (1100, 1400)}}, None),
    ("out-of-page geometry", lambda d: lines(d)[0]["region"].update(width=999999), "E_REGION_OUTSIDE", {}, None),
    ("negative coordinate", lambda d: lines(d)[0]["region"].update(top_left_x=-5), "E_SCHEMA", {}, None),
    ("manufactured default rectangle",
     lambda d: obj(d, "p1.o5").update(region=dict(obj(d, "p1.o3")["region"])), "E_REGION_DUPLICATE", {}, None),
    ("null region claimed observed", lambda d: obj(d, "p1.o5").update(region=None), "E_GEOMETRY_STATUS", {}, None),
    ("contour outside region",
     lambda d: obj(d, "p1.o3").update(cnt=[[250, 110], [900, 110], [900, 230]]), "E_CONTOUR", {}, None),
    ("parent missing", lambda d: obj(d, "p1.o2").update(parent_id="missing"), "E_PARENT_MISSING", {}, None),
    ("parent not reciprocal", lambda d: obj(d, "p1.o1").update(children_ids=[]), "E_PARENT_NOT_RECIPROCAL", {}, None),
    ("invalid child", lambda d: obj(d, "p1.o3").update(children_ids=["p1.o5"]), "E_CHILD_INVALID", {}, None),
    ("parent cycle",
     lambda d: (obj(d, "p1.o1").update(parent_id="p1.o2"), obj(d, "p1.o2").update(children_ids=["p1.o1"])),
     "E_CYCLE", {}, None),
    ("duplicated id", lambda d: obj(d, "p1.o5").update(id="p1.o3"), "E_ID_DUPLICATE", {}, None),
    ("reading order names unknown id", lambda d: d["pages"][0]["reading_order"].append("p1.o99"), "E_ORDER_UNKNOWN", {}, None),
    ("reading order repeats id", lambda d: d["pages"][0]["reading_order"].append("p1.o1"), "E_ORDER_DUPLICATE", {}, None),
    ("cell outside grid", lambda d: table(d)["cells"][3].update(colspan=2), "E_CELL_OUTSIDE", {}, None),
    ("overlapping cells", lambda d: table(d)["cells"][1].update(col=0), "E_CELL_OVERLAP", {}, None),
    ("impossible row span", lambda d: table(d)["cells"][0].update(rowspan=3), "E_CELL_OUTSIDE", {}, None),
    ("incomplete recognized grid", lambda d: table(d)["cells"].pop(), "E_GRID_INCOMPLETE", {}, None),
    ("unknown dims on recognized table",
     lambda d: table(d).update(nrows=None, ncols=None, cells=[]), "E_TABLE_DIMS", {}, None),
    ("dangling math reference", lambda d: table(d)["cells"][3].update(math_ids=["p1.o1"]), "E_CELL_MATH_REF", {}, None),
    ("dangling cell link", lambda d: table(d)["cells"][0].update(id="p1.o9"), "E_CELL_LINK", {}, None),
    ("dangling related id", lambda d: obj(d, "p1.o3").update(related_ids=["p1.o9"]), "E_RELATED_REF", {}, None),
    ("dangling glyph id", lambda d: obj(d, "p1.o1").update(glyph_ids=["p1.g9"]), "E_GLYPH_REF", {}, None),
    ("recognized math without latex", lambda d: obj(d, "p1.o3")["math"].update(latex=None), "E_MATH_LATEX", {}, None),
    ("unbalanced inline delimiter", lambda d: obj(d, "p1.o1").update(text="Let \\(x_i be"), "E_TEXT_DELIMITERS", {}, None),
    ("missing object status", lambda d: obj(d, "p1.o1").pop("status"), "E_SCHEMA_REQUIRED", {}, None),
    ("missing page status", lambda d: d["pages"][0].pop("status"), "E_SCHEMA_REQUIRED", {}, None),
    ("missing confidence field", lambda d: obj(d, "p1.o1").pop("confidence"), "E_SCHEMA_REQUIRED", {}, None),
    ("confidence above 1", lambda d: obj(d, "p1.o1").update(confidence=1.5), "E_SCHEMA", {}, None),
    ("uncalibrated constant confidence", constant_confidence, "E_CONFIDENCE_CONSTANT", {}, None),
    ("non-finite number", lambda d: obj(d, "p1.o1")["region"].update(width=float("nan")), "E_NONFINITE", {}, None),
    ("unknown type", lambda d: obj(d, "p1.o5").update(type="equation"), "E_SCHEMA", {}, None),
    ("wrong frame", lambda d: d["pages"][0].update(frame="pt"), "E_SCHEMA", {}, None),
    ("math without math member", lambda d: obj(d, "p1.o3").pop("math"), "E_SCHEMA_REQUIRED", {}, None),
]


class Positive(unittest.TestCase):
    def test_example_is_valid_partial(self):
        issues = V.check(EXAMPLE)
        self.assertEqual([i for i in issues if i.severity == "error"], [])
        # page status partial and one unresolved object: valid, but not complete
        self.assertEqual(V.classify(EXAMPLE, issues), "valid-partial")

    def test_complete_classification(self):
        d = copy.deepcopy(EXAMPLE)
        d["pages"][0]["status"] = "recognized"
        lines(d).remove(obj(d, "p1.o5"))
        d["pages"][0]["reading_order"].remove("p1.o5")
        self.assertEqual(V.classify(d, V.check(d)), "valid-complete")

    def test_glyphs_optional_for_direct_readers(self):
        d = copy.deepcopy(EXAMPLE)
        del d["pages"][0]["glyphs"]
        obj(d, "p1.o1").pop("glyph_ids")
        self.assertNotEqual(V.classify(d, V.check(d)), "invalid")

    def test_null_geometry_is_valid_when_declared(self):
        d = copy.deepcopy(EXAMPLE)
        obj(d, "p1.o5").update(region=None, geometry_status="unavailable")
        self.assertNotEqual(V.classify(d, V.check(d)), "invalid")

    def test_blank_page_is_valid(self):
        d = two_pages()
        self.assertNotEqual(V.classify(d, V.check(d, expect_pages=2)), "invalid")

    def test_dollar_math_is_a_warning_only(self):
        d = copy.deepcopy(EXAMPLE)
        obj(d, "p1.o1")["text"] = "Let $x_i$ be a variable."
        issues = V.check(d)
        self.assertIn("W_DOLLAR_DELIMITER", [i.code for i in issues])
        self.assertNotEqual(V.classify(d, issues), "invalid")

    def test_escaped_dollar_is_prose(self):
        d = copy.deepcopy(EXAMPLE)
        obj(d, "p1.o1")["text"] = "It costs \\$5, see \\(x_i\\)."
        self.assertNotIn("W_DOLLAR_DELIMITER", [i.code for i in V.check(d)])


class Negative(unittest.TestCase):
    def test_each_mutant_rejected_for_its_reason(self):
        for name, mutate, code, kwargs, base in MUTANTS:
            with self.subTest(name):
                d = base() if base else copy.deepcopy(EXAMPLE)
                mutate(d)
                issues = V.check(d, **kwargs)
                codes = [i.code for i in issues if i.severity == "error"]
                self.assertEqual(V.classify(d, issues), "invalid", f"{name}: accepted")
                self.assertIn(code, codes, f"{name}: rejected for {codes}, expected {code}")

    def test_schema_valid_but_wrong_reading_is_not_rejected(self):
        """The validator judges form, not content: a wrong formula passes it.
        Accuracy is the evaluator's job (PB-003), which must catch this."""
        d = copy.deepcopy(EXAMPLE)
        obj(d, "p1.o3")["math"]["latex"] = "\\frac{b}{a}"
        self.assertNotEqual(V.classify(d, V.check(d)), "invalid")


class CommandLine(unittest.TestCase):
    def run_cli(self, *args):
        return subprocess.run([sys.executable, str(ROOT / "tools" / "validate.py"), *args],
                              capture_output=True, text=True)

    def test_valid_file_exit_0(self):
        r = self.run_cli(str(ROOT / "examples" / "contract.lines.json"), "--self-test")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("RESULT: valid-partial", r.stdout)
        self.assertIn("PASS: 4 negative controls", r.stdout)

    def test_nan_file_exit_1(self):
        bad = ROOT / "work" / "run-files" / "pb001" / "nan.lines.json"
        bad.parent.mkdir(parents=True, exist_ok=True)
        bad.write_text(json.dumps(EXAMPLE).replace('"width": 500', '"width": NaN'))
        r = self.run_cli(str(bad), "--json")
        self.assertEqual(r.returncode, 1)
        rep = json.loads(r.stdout)
        self.assertEqual(rep["result"], "invalid")
        self.assertEqual(rep["issues"][0]["code"], "E_NONFINITE")


if __name__ == "__main__":
    unittest.main()
