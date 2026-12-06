"""PB-003: the evaluator detects each deliberate corruption of a reference, and only scores what it should."""
import copy
import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
B0 = ROOT / "corpus" / "b0"
sys.path.insert(0, str(ROOT / "tools"))
import evaluate as E  # noqa: E402
import validate as V  # noqa: E402


def ref(doc):
    return json.loads((B0 / doc / f"{doc}.reference.lines.json").read_text())


def score(reference, cand, must_be_valid=True):
    """metrics + error records; the candidate goes through the same validation as in the CLI"""
    if cand is not None:
        dims = {p["page"]: (p["page_width"], p["page_height"]) for p in reference["pages"]}
        issues = V.check(cand, expect_pages=len(reference["pages"]), expect_dims=dims)
        valid = V.classify(cand, issues) != "invalid"
        if must_be_valid:
            assert valid, [i for i in issues if i.severity == "error"]
        if not valid:
            cand = None
    errors = []
    return E.metrics(E.score_document(reference, cand, errors)), errors


def objs(doc, page=None):
    pages = doc["pages"] if page is None else [doc["pages"][page - 1]]
    return [o for p in pages for o in p["lines"]]


def first(doc, pred, page=None):
    return next(o for o in objs(doc, page) if pred(o))


def kinds(errors):
    return {e["kind"] for e in errors}


MATH, TABLES, TEXT, FIGS = ref("b0-math"), ref("b0-tables"), ref("b0-text"), ref("b0-figures")


class Perfect(unittest.TestCase):
    def test_reference_as_candidate_scores_perfectly(self):
        for d in ("b0-text", "b0-math", "b0-tables", "b0-figures", "b0-transform"):
            with self.subTest(d):
                r = ref(d)
                m, errors = score(r, copy.deepcopy(r))
                self.assertEqual(errors, [])
                for k, v in m["detection"].items():
                    if v["tp"] + v["fn"]:
                        self.assertEqual(v["f1"], 1.0, k)
                self.assertEqual(m["text"]["cer"], 0.0)
                for mode in ("inline", "display"):
                    if m["math"][mode]["reference"]:
                        self.assertEqual(m["math"][mode]["end_to_end_exact"], 1.0)
                if m["tables"]["reference_tables"]:
                    self.assertEqual(m["tables"]["cell_structure"]["f1"], 1.0)
                    self.assertEqual(m["tables"]["cell_text_exact"], 1.0)


class Corruptions(unittest.TestCase):
    def test_empty_candidate_fails_recall(self):
        c = copy.deepcopy(MATH)
        for p in c["pages"]:
            p["lines"], p["reading_order"] = [], []
        m, _ = score(MATH, c)
        self.assertEqual(m["detection"]["math"]["recall"], 0.0)
        self.assertIsNone(m["detection"]["math"]["precision"])   # no predictions: precision undefined
        self.assertEqual(m["detection"]["math"]["f1"], 0.0)
        self.assertEqual(m["text"]["cer"], 1.0)
        self.assertEqual(m["math"]["display"]["end_to_end_exact"], 0.0)

    def test_duplicate_predictions_lower_precision(self):
        c = copy.deepcopy(MATH)
        o = copy.deepcopy(first(c, lambda o: o["type"] == "math" and o["math"]["mode"] == "display"))
        o["id"] = "p1.dup"
        o["region"] = dict(o["region"], top_left_x=o["region"]["top_left_x"] + 3)   # not the identical box
        o.pop("related_ids", None)
        c["pages"][0]["lines"].append(o)
        c["pages"][0]["reading_order"].append("p1.dup")
        m, errors = score(MATH, c)
        self.assertEqual(m["detection"]["math"]["recall"], 1.0)
        self.assertLess(m["detection"]["math"]["precision"], 1.0)
        self.assertEqual(m["math"]["display"]["spurious"], 1)
        self.assertIn("spurious", kinds(errors))

    def test_substituted_formula(self):
        c = copy.deepcopy(MATH)
        o = first(c, lambda o: o["type"] == "math" and o["text"].startswith(r"\int"))
        o["math"]["latex"] = o["text"] = r"\int_{0}^{1} e^{-t^{2}}\,dt=\frac{\sqrt{\pi}}{2}"
        m, errors = score(MATH, c)
        d = m["math"]["display"]
        self.assertEqual(d["exact"], d["reference"] - 1)
        self.assertEqual(m["detection"]["math"]["f1"], 1.0)        # found, but read wrong
        self.assertIn("math_mismatch", kinds(errors))

    def test_missing_superscript(self):
        c = copy.deepcopy(MATH)
        o = first(c, lambda o: o["type"] == "math" and o["text"] == r"x_{i}^{2} \leq 1")
        o["math"]["latex"] = o["text"] = r"x_{i} \leq 1"
        m, errors = score(MATH, c)
        self.assertEqual(m["math"]["inline"]["exact"], m["math"]["inline"]["reference"] - 1)
        e = next(e for e in errors if e["kind"] == "math_mismatch")
        self.assertIn("^", e["reference"])
        self.assertNotIn("^", e["candidate"])

    def test_swapped_table_cells(self):
        c = copy.deepcopy(TABLES)
        t = first(c, lambda o: o["type"] == "table", page=1)["table"]["cells"]
        a, b = next(x for x in t if x["text"] == "0.31"), next(x for x in t if x["text"] == "0.35")
        a["text"], b["text"] = b["text"], a["text"]
        m, errors = score(TABLES, c)
        self.assertEqual(m["tables"]["cell_structure"]["f1"], 1.0)  # grid intact
        self.assertLess(m["tables"]["cell_text_exact"], 1.0)
        self.assertEqual(sum(e["kind"] == "table_cell_text" for e in errors), 2)

    def test_lost_row_span(self):
        c = copy.deepcopy(TABLES)
        t = first(c, lambda o: o["type"] == "table", page=2)["table"]
        alpha = next(x for x in t["cells"] if x["text"] == "Alpha")
        alpha["rowspan"] = 1
        t["cells"].append({"row": 2, "col": 0, "rowspan": 1, "colspan": 1, "text": "", "region": None})
        m, errors = score(TABLES, c)
        self.assertLess(m["tables"]["cell_structure"]["f1"], 1.0)
        self.assertIn("table_structure", kinds(errors))

    def test_shuffled_reading_order(self):
        c = copy.deepcopy(TEXT)
        c["pages"][1]["reading_order"].reverse()
        m, errors = score(TEXT, c)
        self.assertLess(m["reading_order"]["pair_accuracy"], 1.0)
        self.assertGreater(m["text"]["cer"], 0.0)
        self.assertEqual(m["detection"]["text"]["f1"], 1.0)        # the objects are all there
        self.assertIn("reading_order", kinds(errors))

    def test_bogus_bounding_box(self):
        c = copy.deepcopy(MATH)
        o = first(c, lambda o: o["type"] == "math" and o["math"]["mode"] == "display")
        o["region"] = dict(o["region"], top_left_y=o["region"]["top_left_y"] + 600)
        m, errors = score(MATH, c)
        det = m["detection"]["math"]
        self.assertEqual((det["fp"], det["fn"]), (1, 1))
        self.assertEqual(det["content_matched_wrong_geometry"], 1)
        self.assertEqual(m["math"]["display"]["end_to_end_exact"], 1.0)   # content still right, localization not
        self.assertIn("mislocated", kinds(errors))

    def test_missing_geometry_differs_from_wrong_geometry(self):
        c = copy.deepcopy(MATH)
        o = first(c, lambda o: o["type"] == "math" and o["math"]["mode"] == "display")
        o["region"], o["geometry_status"] = None, "unavailable"
        m, errors = score(MATH, c)
        det = m["detection"]["math"]
        self.assertEqual((det["fp"], det["fn"], det["unlocalized"]), (0, 1, 1))
        self.assertEqual(det["content_matched_no_geometry"], 1)
        self.assertIn("unlocalized", kinds(errors))

    def test_omitted_page(self):
        c = copy.deepcopy(MATH)
        c["pages"].pop(1)
        m, errors = score(MATH, c, must_be_valid=False)          # E_PAGE_MISSING: invalid, scored as empty
        self.assertIsNone(m["detection"]["math"]["precision"])
        self.assertEqual(m["detection"]["math"]["recall"], 0.0)
        # scored without validation, the page's own loss is visible
        errors = []
        m2 = E.metrics(E.score_document(MATH, c, errors))
        self.assertEqual(m2["pages"]["missing"], 1)
        self.assertLess(m2["detection"]["math"]["recall"], 1.0)
        self.assertGreater(m2["text"]["cer"], 0.0)
        self.assertIn("page_missing", kinds(errors))

    def test_invalid_candidate_scores_as_empty(self):
        c = copy.deepcopy(MATH)
        c["pages"][0]["lines"][0]["region"]["width"] = 1e9
        m, _ = score(MATH, c, must_be_valid=False)
        self.assertEqual(m["detection"]["text"]["recall"], 0.0)

    def test_missing_association(self):
        c = copy.deepcopy(FIGS)
        for o in objs(c):
            o.pop("related_ids", None)
        m, errors = score(FIGS, c)
        self.assertEqual(m["associations"]["caption"]["recall"], 0.0)
        self.assertIn("association_missing", kinds(errors))

    def test_caption_labelled_text_lowers_type_accuracy_only(self):
        c = copy.deepcopy(FIGS)
        first(c, lambda o: o["type"] == "caption")["type"] = "text"
        m, errors = score(FIGS, c)
        self.assertEqual(m["detection"]["text"]["f1"], 1.0)
        self.assertLess(m["detection"]["text"]["type_accuracy"], 1.0)
        self.assertIn("type_mismatch", kinds(errors))

    def test_display_labelled_inline_lowers_mode_accuracy(self):
        c = copy.deepcopy(MATH)
        first(c, lambda o: o["type"] == "math" and o["math"]["mode"] == "display")["math"]["mode"] = "inline"
        m, _ = score(MATH, c)
        self.assertLess(m["math"]["display"]["mode_accuracy"], 1.0)


class Granularity(unittest.TestCase):
    def test_lines_inside_a_paragraph_are_joined(self):
        c = copy.deepcopy(TEXT)
        p = c["pages"][0]
        o = first(c, lambda o: o["type"] == "text", page=1)
        r = o["region"]
        half = r["height"] / 2
        words = o["text"].split()
        a = dict(o, id="p1.s1", text=" ".join(words[:len(words) // 2]), region=dict(r, height=half))
        b = dict(o, id="p1.s2", text=" ".join(words[len(words) // 2:]),
                 region=dict(r, top_left_y=r["top_left_y"] + half, height=half))
        i = p["lines"].index(o)
        p["lines"][i:i + 1] = [a, b]
        j = p["reading_order"].index(o["id"])
        p["reading_order"][j:j + 1] = ["p1.s1", "p1.s2"]
        m, _ = score(TEXT, c)
        self.assertEqual(m["detection"]["text"]["f1"], 1.0)
        self.assertEqual(m["detection"]["text"]["fragments_joined"], 2)
        self.assertEqual(m["text"]["cer"], 0.0)


class ZeroDenominators(unittest.TestCase):
    def test_no_math_document(self):
        m, _ = score(TEXT, copy.deepcopy(TEXT))
        self.assertIsNone(m["detection"]["math"]["f1"])
        self.assertIsNone(m["math"]["display"]["end_to_end_exact"])
        self.assertIn("n/a", m["math"]["display"]["note"])

    def test_no_table_document(self):
        m, _ = score(MATH, copy.deepcopy(MATH))
        self.assertIsNone(m["tables"]["cell_structure"]["f1"])
        self.assertIn("n/a", m["tables"]["note"])

    def test_spurious_table_where_none_exists(self):
        c = copy.deepcopy(MATH)
        t = copy.deepcopy(first(TABLES, lambda o: o["type"] == "table", page=2))
        t["id"] = "p1.t"
        t.pop("related_ids", None)
        c["pages"][0]["lines"].append(t)
        m, _ = score(MATH, c)
        self.assertEqual(m["detection"]["table"]["precision"], 0.0)
        self.assertIsNone(m["detection"]["table"]["recall"])


class Canonicalization(unittest.TestCase):
    EQUAL = [("x^2", "x^{2}"), (r"\dfrac{a}{b}", r"\frac{a}{b}"), (r"\left( x \right)", "(x)"),
             ("x^{2}_{i}", "x_{i}^{2}"), (r"\frac12", r"\frac{1}{2}"), (r"a\,b", "ab"), (r"\(x\)", "x"),
             ("f'(x)", r"f^{\prime}(x)"), (r"\le", r"\leq"), (r"\sqrt x", r"\sqrt{x}")]
    DIFFERENT = [("x^{2}", "x^{3}"), (r"\frac{a}{b}", r"\frac{b}{a}"), ("x_{i}^{2}", "x_{i^{2}}"),
                 (r"\sqrt[3]{x}", r"\sqrt{x}"), ("a-b", "a+b"), (r"\mathbb{N}", "N")]

    def test_semantics_preserving_rules(self):
        for a, b in self.EQUAL:
            with self.subTest(a=a, b=b):
                self.assertEqual(E.canon_tokens(a), E.canon_tokens(b))

    def test_distinct_expressions_stay_distinct(self):
        for a, b in self.DIFFERENT:
            with self.subTest(a=a, b=b):
                self.assertNotEqual(E.canon_tokens(a), E.canon_tokens(b))

    def test_dollar_inline_math_equals_parens(self):
        self.assertEqual(E.canon_text("Let $x_i$ be"), E.canon_text(r"Let \(x_{i}\) be"))
        self.assertEqual(E.canon_text("eﬃcient"), "efficient")

    def test_edit_distance_fallback_agrees(self):
        for a, b in [("kitten", "sitting"), ("", "abc"), (["a", "b"], ["b"])]:
            self.assertEqual(E.edit_distance(a, b), E._edit_distance_py(a, b))


class CommandLine(unittest.TestCase):
    def test_manifest_mode_with_missing_prediction(self):
        out = ROOT / "work" / "run-files" / "pb003-cli"
        out.mkdir(parents=True, exist_ok=True)
        for f in out.glob("*.lines.json"):
            f.unlink()
        (out / "b0-math.lines.json").write_text((B0 / "b0-math" / "b0-math.reference.lines.json").read_text())
        r = subprocess.run([sys.executable, str(ROOT / "tools" / "evaluate.py"), "--manifest", str(B0 / "manifest.json"),
                            "--predictions", str(out), "--out", str(out / "score.json"), "--errors", str(out / "errors.jsonl")],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        rep = json.loads((out / "score.json").read_text())
        by = {d["document"]: d for d in rep["documents"]}
        self.assertEqual(by["b0-math"]["metrics"]["math"]["display"]["end_to_end_exact"], 1.0)
        self.assertEqual(by["b0-text"]["prediction"], "missing")
        self.assertEqual(by["b0-text"]["metrics"]["text"]["cer"], 1.0)
        lines = (out / "errors.jsonl").read_text().splitlines()
        self.assertTrue(all(json.loads(x)["kind"] for x in lines))


if __name__ == "__main__":
    unittest.main()
