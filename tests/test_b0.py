"""PB-002: the committed B0 corpus is intact, its references are valid, and the generator reproduces it."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
B0 = ROOT / "corpus" / "b0"
MANIFEST = json.loads((B0 / "manifest.json").read_text())
sys.path.insert(0, str(ROOT / "tools"))
import validate as V  # noqa: E402


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


class Corpus(unittest.TestCase):
    def test_hashes_match_manifest(self):
        for d in MANIFEST["documents"]:
            for entry in d["variants"] + [d["reference"], d["source"]]:
                with self.subTest(entry["file"]):
                    self.assertEqual(sha(B0 / entry["file"]), entry["sha256"])

    def test_schema_frozen_hashes(self):
        self.assertEqual(sha(ROOT / "schema" / "DRILL-LINES-1.0.md"), MANIFEST["schema"]["spec_sha256"])
        self.assertEqual(sha(ROOT / "schema" / "lines.schema.json"), MANIFEST["schema"]["json_schema_sha256"])

    def test_references_valid_complete_against_manifest(self):
        for d in MANIFEST["documents"]:
            with self.subTest(d["id"]):
                ref = json.loads((B0 / d["reference"]["file"]).read_text())
                dims = {p["page"]: (p["width_px"], p["height_px"]) for p in d["pages"]}
                issues = V.check(ref, expect_pages=d["page_count"], expect_dims=dims)
                self.assertEqual(V.classify(ref, issues), "valid-complete", issues)

    def test_coverage_of_required_content(self):
        kinds = set()
        for d in MANIFEST["documents"]:
            kinds |= set(d["reference"]["object_counts"])
        for k in ("text", "section_header", "footnote", "math_inline", "math_display", "equation_number",
                  "table", "plot", "diagram", "caption", "list_item", "page_info"):
            self.assertIn(k, kinds)
        pages = [p for d in MANIFEST["documents"] for p in d["pages"]]
        self.assertTrue(any(p["rotate"] == 90 for p in pages))
        self.assertTrue(any(p["crop_box_bp"] != p["media_box_bp"] for p in pages))
        blank = [(d["id"], pg["page"]) for d in MANIFEST["documents"]
                 for pg in json.loads((B0 / d["reference"]["file"]).read_text())["pages"] if not pg["lines"]]
        self.assertTrue(blank, "a blank page")

    def test_raster_variants_have_no_text_layer(self):
        if not shutil.which("pdftotext"):
            self.skipTest("pdftotext not installed")
        for d in MANIFEST["documents"]:
            for v in d["variants"]:
                if not v["text_layer"]:
                    out = subprocess.run(["pdftotext", str(B0 / v["file"]), "-"], capture_output=True, text=True).stdout
                    self.assertEqual(out.replace("\f", "").strip(), "", v["file"])


@unittest.skipUnless(shutil.which("pdflatex") and shutil.which("pdftoppm") and os.environ.get("PDFBENCH_SLOW"),
                     "set PDFBENCH_SLOW=1 (needs TeX Live and poppler; about 20 s)")
class Reproducible(unittest.TestCase):
    def test_generator_reproduces_corpus(self):
        out = ROOT / "work" / "run-files" / "b0-repro"
        shutil.rmtree(out, ignore_errors=True)
        r = subprocess.run([sys.executable, str(ROOT / "tools" / "make_b0.py"), "--out", str(out)],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for f in sorted(B0.rglob("*")):
            if f.is_file():
                with self.subTest(str(f.relative_to(B0))):
                    self.assertEqual(sha(f), sha(out / f.relative_to(B0)))


if __name__ == "__main__":
    unittest.main()
