#!/usr/bin/env python3
"""PB-002: build the synthetic B0 corpus and its independent references.

Every object is typeset inside a LaTeX macro that records its box at shipout
(\\pdfsavepos: position, width, height, depth). The reference geometry is that
record, transformed to the DRILL-LINES frame (250 dpi, upright crop box,
top-left origin) using the page boxes pdfinfo reads from the finished PDF. The
reference text and LaTeX are the strings the page was typeset from. No
recognition output is used anywhere.

Usage:  make_b0.py [--out corpus/b0] [--check-only]

Writes, per document: <doc>.tex (source), <doc>.pdf (native),
<doc>.r250.pdf / .r300.pdf / .r150.pdf (image-only, no text layer),
<doc>.reference.lines.json; and corpus/b0/manifest.json with hashes.
Verification (ink inside every region, all ink inside some region, no text in
the raster variants, schema validity) runs on every build; overlays for a
visual check go to work/run-files/b0/overlays/.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import validate  # noqa: E402

GENERATOR_VERSION = "0.1.0"
SOURCE_DATE_EPOCH = "1765000000"     # fixed, so the PDFs are byte-reproducible
DPI = 250
SP_PER_BP = 65536 * 72.27 / 72
RASTER_DPIS = (250, 300, 150)
A4_BP = (210 / 25.4 * 72, 297 / 25.4 * 72)
WORK = ROOT / "work" / "run-files" / "b0"
# TikZ leaves arrow tips partly outside its bounding box; the ink check found them. Pad every picture by 3 pt.
TIKZ_PAD = r"\path ([shift={(-3pt,-3pt)}]current bounding box.south west) ([shift={(3pt,3pt)}]current bounding box.north east);"

PREAMBLE = r"""\documentclass[11pt]{article}
\usepackage[a4paper,margin=25mm]{geometry}
\usepackage{amsmath,amssymb}
\usepackage{multirow}
\usepackage{makecell}
\usepackage{tikz}
\pagestyle{empty}
\pdftrailerid{}
\pdfinfoomitdate=1
\setlength{\parindent}{0pt}
\hyphenpenalty=10000 \exhyphenpenalty=10000 \sloppy
\newwrite\posout
\immediate\openout\posout=\jobname.pos
\newsavebox\bobjbox
% \bobj{id}{material}: typeset the material and record its box at shipout
\newcommand\bobj[2]{\leavevmode\sbox\bobjbox{#2}%
  \edef\bobjtmp{\noexpand\write\posout{#1 \number\wd\bobjbox\space\number\ht\bobjbox\space\number\dp\bobjbox
    \space\noexpand\thepage\space\noexpand\the\noexpand\pdflastxpos\space\noexpand\the\noexpand\pdflastypos}}%
  \pdfsavepos\bobjtmp\usebox\bobjbox}
\begin{document}
"""

TEX_SPECIAL = {"\\": r"\textbackslash{}", "{": r"\{", "}": r"\}", "$": r"\$", "&": r"\&",
               "#": r"\#", "^": r"\^{}", "_": r"\_", "%": r"\%", "~": r"\~{}"}


def esc(s: str) -> str:
    return "".join(TEX_SPECIAL.get(c, c) for c in s)


class Page:
    """One page: its LaTeX and the reference objects typeset on it."""

    def __init__(self, doc: "Doc", number: int, rotate: int = 0, crop_inset_bp: float = 0):
        self.doc, self.number, self.rotate, self.crop_inset_bp = doc, number, rotate, crop_inset_bp
        self.tex: list[str] = []
        self.objects: list[dict] = []
        self.order: list[str] = []
        self.n = 0

    def new_id(self) -> str:
        self.n += 1
        return f"p{self.number}.o{self.n}"

    def add(self, typ, text, primary=True, **extra) -> dict:
        o = {"id": self.new_id(), "type": typ, "text": text, **extra}
        self.objects.append(o)
        if primary:
            self.order.append(o["id"])
        return o

    # ---- content builders: each writes LaTeX and records the truth ----
    def inline(self, parts, parent: dict) -> str:
        """Prose with inline math. parts: str (prose) or ("m", latex)."""
        tex, text = [], []
        for part in parts:
            if isinstance(part, str):
                tex.append(esc(part))
                text.append(part)
            else:
                latex = part[1]
                m = self.add("math", latex, primary=False, math={"mode": "inline", "latex": latex},
                             parent_id=parent["id"])
                parent.setdefault("children_ids", []).append(m["id"])
                tex.append(rf"\bobj{{{m['id']}}}{{${latex}$}}")
                text.append(rf"\({latex}\)")
        return "".join(tex), "".join(text)

    def para(self, parts, typ="text", style="", width=r"\linewidth", skip=r"\medskip"):
        if isinstance(parts, str):
            parts = [parts]
        o = self.add(typ, "")
        tex, text = self.inline(parts, o)
        o["text"] = text
        self.tex.append(rf"\noindent\bobj{{{o['id']}}}{{\begin{{minipage}}[t]{{{width}}}{style}{tex}\end{{minipage}}}}\par{skip}")
        return o

    def heading(self, text, typ="section_header", style=r"\large\bfseries"):
        o = self.add(typ, text)
        shown = esc(text).replace(" ", r"\quad ", 1) if typ == "section_header" and text[0].isdigit() else esc(text)
        self.tex.append(rf"\noindent\bobj{{{o['id']}}}{{{style} {shown}}}\par\medskip")
        return o

    def display(self, latex, number=None):
        o = self.add("math", latex, math={"mode": "display", "latex": latex})
        right = ""
        if number:
            n = self.add("equation_number", number, related_ids=[o["id"]])
            o["related_ids"] = [n["id"]]
            right = rf"\llap{{\bobj{{{n['id']}}}{{{esc(number)}}}}}"
        self.tex.append(rf"\medskip\noindent\hbox to \linewidth{{\hfil\bobj{{{o['id']}}}{{$\displaystyle {latex}$}}\hfil{right}}}\par\medskip")
        return o

    def table(self, rows, ruled=True, caption=None):
        """rows: full grid, one entry per slot. A slot covered by a span is None.
        A cell is "" (empty), a str / list of parts, or dict(parts=..., lines=[...], rowspan=, colspan=)."""
        cap = self.heading_caption(caption) if caption else None
        t = self.add("table", "")
        nrows, ncols = len(rows), len(rows[0])
        owner = {}
        for r, row in enumerate(rows):
            if len(row) != ncols:
                raise ValueError(f"row {r} has {len(row)} slots, not {ncols}")
            for c, cell in enumerate(row):
                if cell is None:
                    if (r, c) not in owner:
                        raise ValueError(f"slot ({r},{c}) is None but no span covers it")
                    continue
                rs, cs = _span(cell)
                for a in range(r, r + rs):
                    for b in range(c, c + cs):
                        if (a, b) != (r, c) and rows[a][b] is not None:
                            raise ValueError(f"slot ({a},{b}) is covered by ({r},{c}) and must be None")
                        owner[(a, b)] = (r, c)
        cells, tex_rows = [], []
        for r, row in enumerate(rows):
            out, c = [], 0
            while c < ncols:
                orow, ocol = owner[(r, c)]
                rs, cs = _span(rows[orow][ocol])
                if (orow, ocol) != (r, c):          # covered by a row span from above: an empty LaTeX cell
                    out.append(_mc(cs, ruled, c, "") if cs > 1 else "")
                    c += cs
                    continue
                parts, lines = _parts(row[c])
                cell = {"row": r, "col": c, "rowspan": rs, "colspan": cs}
                body = ""
                if not parts and not lines:
                    cell.update(text="", region=None)
                else:
                    cid = f"{t['id']}.c{r}.{c}"
                    holder = {"id": t["id"]}
                    if lines:
                        inner, text = r"\makecell[l]{" + r"\\".join(esc(x) for x in lines) + "}", " ".join(lines)
                    else:
                        inner, text = self.inline(parts, holder)
                    cell.update(text=text, region="@" + cid)
                    if holder.get("children_ids"):
                        cell["math_ids"] = holder["children_ids"]
                        t.setdefault("children_ids", []).extend(holder["children_ids"])
                    body = rf"\bobj{{{cid}}}{{{inner}}}"
                if rs > 1:
                    body = rf"\multirow{{{rs}}}{{*}}{{{body}}}"
                if cs > 1:
                    body = _mc(cs, ruled, c, body)
                out.append(body)
                cells.append(cell)
                c += cs
            if ruled:
                segs = [b for b in range(ncols) if r == nrows - 1 or owner[(r, b)] != owner[(r + 1, b)]]
                rule = r"\hline" if len(segs) == ncols else "".join(rf"\cline{{{b + 1}-{b + 1}}}" for b in segs)
            else:
                rule = r"\hline" if r in (0, nrows - 1) else ""
            tex_rows.append(" & ".join(out) + r" \\" + rule)
        spec = "|" + "|".join("l" * ncols) + "|" if ruled else "l" * ncols
        self.tex.append(rf"\noindent\bobj{{{t['id']}}}{{\begin{{tabular}}{{{spec}}}\hline" + "\n".join(tex_rows)
                        + r"\end{tabular}}\par\medskip")
        t["table"] = {"nrows": nrows, "ncols": ncols, "cells": cells}
        if cap:
            cap["related_ids"], t["related_ids"] = [t["id"]], [cap["id"]]
        return t

    def heading_caption(self, text):
        o = self.add("caption", text)
        self.tex.append(rf"\noindent\bobj{{{o['id']}}}{{\begin{{minipage}}[t]{{\linewidth}}{esc(text)}\end{{minipage}}}}\par\smallskip")
        return o

    def figure(self, tikz, caption, typ="figure"):
        f = self.add(typ, "")
        self.tex.append(rf"\begin{{center}}\bobj{{{f['id']}}}{{\begin{{tikzpicture}}{tikz}{TIKZ_PAD}\end{{tikzpicture}}}}\end{{center}}")
        c = self.heading_caption(caption)
        f["related_ids"], c["related_ids"] = [c["id"]], [f["id"]]
        return f

    def raw(self, tex):
        self.tex.append(tex)


def _span(c):
    return (c.get("rowspan", 1), c.get("colspan", 1)) if isinstance(c, dict) else (1, 1)


def _parts(c):
    if isinstance(c, dict):
        return (_as_parts(c.get("parts", [])), c.get("lines"))
    return (_as_parts(c), None)


def _as_parts(p):
    if p == "" or p == []:
        return []
    return [p] if isinstance(p, (str, tuple)) else list(p)


def _mc(cs, ruled, col, body):
    left = "|" if ruled and col == 0 else ""
    return rf"\multicolumn{{{cs}}}{{{left}l{'|' if ruled else ''}}}{{{body}}}"


class Doc:
    def __init__(self, doc_id, description, has):
        self.id, self.description, self.has = doc_id, description, has
        self.pages: list[Page] = []

    def page(self, **kw) -> Page:
        p = Page(self, len(self.pages) + 1, **kw)
        self.pages.append(p)
        return p

    def tex(self) -> str:
        out = [PREAMBLE]
        for i, p in enumerate(self.pages):
            attrs = []
            if p.rotate:
                attrs.append(f"/Rotate {p.rotate}")
            if p.crop_inset_bp:
                d = p.crop_inset_bp
                attrs.append(f"/CropBox [{d} {d} {A4_BP[0] - d:.4f} {A4_BP[1] - d:.4f}]")
            out.append(rf"\global\pdfpageattr{{{' '.join(attrs)}}}" if attrs or i else "")
            out.append("\n".join(p.tex) if p.tex else r"\null")
            out.append(r"\newpage" if i < len(self.pages) - 1 else "")
        out.append(r"\end{document}")
        return "\n".join(out) + "\n"


# --------------------------------------------------------------------------- the corpus content
LOREM = ("Benchmark pages are generated so that every object has a known source and a known place. "
         "A reader is scored on what it finds, and every object it misses counts against it.")


def build_docs() -> list[Doc]:
    docs = []

    d = Doc("b0-text", "prose: title, headings, list, footnote, folio; a two-column page", ["text"])
    p = d.page()
    p.heading("A Synthetic Page of Prose", typ="title", style=r"\LARGE\bfseries")
    p.heading("1 Introduction")
    p.para("This page contains only text. It has a title, two section headings, a short list and a note at the "
           "bottom of the page (see note 1). " + LOREM)
    p.para("The second paragraph continues the argument. Paragraph breaks, line breaks and the order of the "
           "objects are part of the reference, so a reader that merges or splits them is measured as such.")
    p.heading("2 Method")
    p.para("1. Typeset every object inside a recorded box.", typ="list_item")
    p.para("2. Read the boxes back from the finished document.", typ="list_item")
    p.para("3. Compare each candidate object with the reference.", typ="list_item")
    p.raw(r"\vfill")
    p.para("1 The note is placed by hand at the foot of the page.", typ="footnote", style=r"\footnotesize")
    p.raw(r"\begin{center}")
    p.para("1", typ="page_info", width="1em", skip="")
    p.raw(r"\end{center}")

    p = d.page()
    p.heading("PDFBENCH B0 development page", typ="header", style=r"\small\itshape")
    p.heading("3 Two Columns")
    p.raw(r"\noindent\begin{minipage}[t]{0.47\linewidth}")
    p.para("The left column is read first. It holds two paragraphs, and the reading order runs down this column "
           "before it moves to the right one.", width=r"\linewidth")
    p.para("This is the second paragraph of the left column. " + LOREM, width=r"\linewidth")
    p.raw(r"\end{minipage}\hfill\begin{minipage}[t]{0.47\linewidth}")
    p.para("The right column is read second. A reader that interleaves the two columns line by line produces "
           "the wrong reading order and a high text error rate.", width=r"\linewidth")
    p.para("The last paragraph of the page closes the right column.", width=r"\linewidth")
    p.raw(r"\end{minipage}\vfill\begin{center}")
    p.para("2", typ="page_info", width="1em", skip="")
    p.raw(r"\end{center}")
    docs.append(d)

    d = Doc("b0-math", "inline and display mathematics, numbered equations", ["text", "math"])
    p = d.page()
    p.heading("1 Inline and Display Formulas")
    p.para(["Let ", ("m", "x_{i}"), " be a sequence with ", ("m", "x_{i}^{2} \\leq 1"), " for all ",
            ("m", "i \\in \\mathbb{N}"), ". The mean of the first ", ("m", "n"), " terms is defined by"])
    p.display(r"\bar{x}_{n}=\frac{1}{n}\sum_{i=1}^{n} x_{i}", "(1)")
    p.para(["and the continued fraction below has two levels of nesting, while ", ("m", "\\sqrt[3]{a+b}"),
            " is a cube root."])
    p.display(r"y=\frac{1}{1+\frac{1}{1+\frac{1}{x}}}", "(2)")
    p.display(r"\int_{0}^{\infty} e^{-t^{2}}\,dt=\frac{\sqrt{\pi}}{2}", "(3)")
    p.para(["A formula without a number follows, with a limit:"])
    p.display(r"\lim_{h \to 0} \frac{f(x+h)-f(x)}{h}=f^{\prime}(x)")
    p = d.page()
    p.heading("2 Matrices, Cases and Alignment")
    p.para(["The matrix ", ("m", "A"), " and the vector ", ("m", "v"), " are"])
    p.display(r"A=\begin{pmatrix} a_{11} & a_{12} \\ a_{21} & a_{22} \end{pmatrix}, \quad v=\begin{pmatrix} 1 \\ 0 \end{pmatrix}", "(4)")
    p.para(["The sign function is defined by cases:"])
    p.display(r"\operatorname{sgn}(x)=\begin{cases} 1 & x>0 \\ 0 & x=0 \\ -1 & x<0 \end{cases}", "(5)")
    p.para(["Two aligned lines share one number:"])
    p.display(r"\begin{aligned} (a+b)^{2} &= a^{2}+2ab+b^{2} \\ (a-b)^{2} &= a^{2}-2ab+b^{2} \end{aligned}", "(6)")
    p.para(["Accents and scripts in prose: ", ("m", "\\hat{u}"), ", ", ("m", "\\vec{F}=m\\vec{a}"), " and ",
            ("m", "e^{i\\pi}+1=0"), "."])
    docs.append(d)

    d = Doc("b0-tables", "ruled and unruled tables, spans, empty and multiline cells, math in cells", ["text", "table", "math"])
    p = d.page()
    p.heading("1 A Ruled Table")
    p.para("The table below has a header row, a cell spanning two columns, an empty cell and formulas in cells.")
    p.table([
        ["Method", {"parts": "Error", "colspan": 2}, None, "Time"],
        ["", "train", "test", "s"],
        ["Baseline", "0.31", "0.35", ("m", "1.2")],
        ["Ours", "0.12", "0.19", ("m", "3.4 \\times 10^{2}")],
        ["Squared", [("m", "x^{2}")], [("m", "\\frac{1}{2}")], ""],
    ], ruled=True, caption="Table 1: Errors and running times.")
    p.para("A table is scored by its grid: rows, columns, spans and the text of each cell.")
    p = d.page()
    p.heading("2 An Unruled Table")
    p.table([
        ["Group", "Item", "Note"],
        [{"parts": "Alpha", "rowspan": 2}, "first", {"lines": ["a note that runs", "over two lines"]}],
        [None, "second", "short"],
        ["Beta", "third", ""],
    ], ruled=False, caption="Table 2: A table without vertical rules and with a row span.")
    p.para("The first column of the second and third rows is one cell that spans two rows.")
    docs.append(d)

    d = Doc("b0-figures", "a plot, a diagram, plot versus table, and a blank page", ["text", "figure", "table"])
    p = d.page()
    p.heading("1 Figures")
    p.figure(r"[x=1cm,y=1cm]\draw[->] (0,0)--(6,0) node[right]{$x$};\draw[->] (0,0)--(0,4) node[above]{$y$};"
             r"\foreach \i in {1,...,5} \draw (\i,0.1)--(\i,-0.1) node[below]{\i};"
             r"\draw[thick,domain=0:5.5,smooth] plot (\x,{0.1*\x*\x+0.4});",
             "Figure 1: A quadratic curve on two axes.", typ="plot")
    p.figure(r"[x=1cm,y=1cm]\draw (0,0) rectangle (2.4,1) node[midway]{Input};"
             r"\draw (3.6,0) rectangle (6,1) node[midway]{Parser};\draw (7.2,0) rectangle (9.6,1) node[midway]{Output};"
             r"\draw[->] (2.4,0.5)--(3.6,0.5);\draw[->] (6,0.5)--(7.2,0.5);",
             "Figure 2: A diagram of three boxes joined by arrows.", typ="diagram")
    p = d.page()
    p.heading("2 A Plot Next to a Table")
    p.figure(r"[x=0.8cm,y=0.8cm]\draw[gray!60] (0,0) grid (5,4);\draw[->] (0,0)--(5.4,0);\draw[->] (0,0)--(0,4.4);"
             r"\foreach \i/\v in {0/1,1/3,2/2,3/4,4/3} \fill (\i+0.5,\v) circle (2pt);",
             "Figure 3: Five points over a grid. The grid is not a table.", typ="plot")
    p.table([
        ["x", "1", "2", "3", "4", "5"],
        ["y", "1", "3", "2", "4", "3"],
    ], ruled=True, caption="Table 3: The same five points as a table.")
    d.page()  # page 3 is blank
    docs.append(d)

    d = Doc("b0-transform", "a page with /Rotate 90 and a page with a crop box inside the media box", ["text", "math", "table"])
    p = d.page(rotate=90)
    p.heading("1 A Rotated Page")
    p.para("This page carries a rotation of ninety degrees in its page dictionary. The reference is given in the "
           "upright frame, as a viewer shows the page.")
    p.display(r"E=mc^{2}", "(1)")
    p = d.page(crop_inset_bp=36)
    p.heading("2 A Cropped Page")
    p.para("This page has a crop box half an inch inside its media box on every side. Coordinates are measured from "
           "the top left corner of the crop box.")
    p.table([["a", "b"], ["c", "d"]], ruled=True)
    docs.append(d)
    return docs


# --------------------------------------------------------------------------- geometry
def run(cmd, cwd=None, env=None):
    r = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True)
    if r.returncode:
        raise SystemExit(f"command failed ({r.returncode}): {' '.join(map(str, cmd))}\n{r.stdout[-3000:]}\n{r.stderr[-3000:]}")
    return r.stdout


def page_boxes(pdf: Path) -> dict[int, dict]:
    """MediaBox, CropBox and rotation of every page, as pdfinfo reads them."""
    out = run(["pdfinfo", "-box", "-f", "1", "-l", "9999", str(pdf)])
    pages: dict[int, dict] = {}
    for line in out.splitlines():
        m = re.match(r"Page\s+(\d+)\s+(MediaBox|CropBox|rot):\s+(.*)", line)
        if m:
            n, key, val = int(m.group(1)), m.group(2), m.group(3).split()
            pages.setdefault(n, {})[key] = [float(v) for v in val]
    return pages


def transform(box_bp, crop, rot):
    """(x0, y0, x1, y1) in PDF user space (y up) -> region in the upright crop-box frame, px at DPI."""
    cx0, cy0, cx1, cy1 = crop
    cw, ch = cx1 - cx0, cy1 - cy0
    pts = []
    for x, y in ((box_bp[0], box_bp[1]), (box_bp[2], box_bp[3])):
        X, Y = x - cx0, cy1 - y                       # unrotated, top-left origin
        if rot == 0:
            pts.append((X, Y))
        elif rot == 90:                                # page shown turned clockwise
            pts.append((ch - Y, X))
        elif rot == 180:
            pts.append((cw - X, ch - Y))
        elif rot == 270:
            pts.append((Y, cw - X))
        else:
            raise ValueError(rot)
    xs, ys = sorted(p[0] for p in pts), sorted(p[1] for p in pts)
    s = DPI / 72
    return {"top_left_x": round(xs[0] * s, 2), "top_left_y": round(ys[0] * s, 2),
            "width": round((xs[1] - xs[0]) * s, 2), "height": round((ys[1] - ys[0]) * s, 2)}


def page_size(crop, rot):
    w, h = (crop[2] - crop[0]) * DPI / 72, (crop[3] - crop[1]) * DPI / 72
    return (round(h, 2), round(w, 2)) if rot in (90, 270) else (round(w, 2), round(h, 2))


def read_pos(path: Path) -> dict[str, tuple]:
    out = {}
    for line in path.read_text().splitlines():
        oid, wd, ht, dp, page, x, y = line.split()
        if oid in out:
            raise SystemExit(f"{oid} recorded twice: its box was used twice")
        wd, ht, dp, x, y = (int(v) / SP_PER_BP for v in (wd, ht, dp, x, y))
        out[oid] = (int(page), (x, y - dp, x + wd, y + ht))
    return out


def reference(doc: Doc, pos: dict, boxes: dict) -> dict:
    pages = []
    for p in doc.pages:
        b = boxes[p.number]
        crop, rot = b["CropBox"], int(b.get("rot", [0])[0])
        w, h = page_size(crop, rot)

        def region_of(oid):
            pg, box = pos[oid]
            if pg != p.number:
                raise SystemExit(f"{oid} typeset on page {pg}, planned for page {p.number}: content overflowed")
            return transform(box, crop, rot)

        lines = []
        for o in p.objects:
            o = json.loads(json.dumps(o))
            o.update(region=region_of(o["id"]), geometry_status="observed", status="recognized", confidence=None,
                     provenance={"method": "tex_savepos", "box": "tex_metric"})
            if o["type"] == "table":
                for c in o["table"]["cells"]:
                    if isinstance(c["region"], str):
                        c["region"] = region_of(c["region"][1:])
            lines.append(o)
        # key order for readability
        lines = [{k: o[k] for k in ("id", "type", "text", "region", "geometry_status", "status", "confidence")}
                 | {k: v for k, v in o.items() if k not in ("id", "type", "text", "region", "geometry_status", "status", "confidence")}
                 for o in lines]
        pages.append({"page": p.number, "page_width": w, "page_height": h, "frame": "px250", "status": "recognized",
                      "lines": lines, "reading_order": list(p.order)})
    return {"schema_version": "1.0", "source": f"pdfbench-b0-generator {GENERATOR_VERSION}",
            "document_id": doc.id, "pages": pages,
            "extensions": {"reference": {"method": "instrumented typesetting (pdfTeX \\pdfsavepos at shipout)",
                                         "geometry": "TeX metric boxes, not ink boxes",
                                         "text": "the strings the page was typeset from"}}}


# --------------------------------------------------------------------------- verification
INK_TOL = 4.0   # px: ink may overhang a TeX metric box a little (italic overhang, rules)


def ink_checks(ref: dict, pngs: list[Path], overlay_dir: Path) -> list[str]:
    """Independent check of the reference geometry against the rendered page."""
    problems = []
    colors = {"math": (220, 0, 0), "table": (0, 140, 0), "equation_number": (200, 0, 200)}
    for pg, png in zip(ref["pages"], pngs):
        img = Image.open(png).convert("L")
        a = np.asarray(img) < 128
        H, W = a.shape
        if abs(W - pg["page_width"]) > 1 or abs(H - pg["page_height"]) > 1:
            problems.append(f"page {pg['page']}: raster {W}x{H} != reference {pg['page_width']}x{pg['page_height']}")
        covered = np.zeros_like(a)
        ov = Image.open(png).convert("RGB")
        draw = ImageDraw.Draw(ov)

        def box(r, tol=0.0):
            x0 = max(0, int(r["top_left_x"] - tol)); y0 = max(0, int(r["top_left_y"] - tol))
            x1 = min(W, int(np.ceil(r["top_left_x"] + r["width"] + tol))); y1 = min(H, int(np.ceil(r["top_left_y"] + r["height"] + tol)))
            return x0, y0, x1, y1

        for o in pg["lines"]:
            regions = [o["region"]] + [c["region"] for c in o.get("table", {}).get("cells", []) if c["region"]]
            for r in regions:
                x0, y0, x1, y1 = box(r)
                ink = a[y0:y1, x0:x1]
                if not ink.any():
                    problems.append(f"page {pg['page']} {o['id']}: no ink inside its region")
                    continue
                ys, xs = np.nonzero(ink)
                bbox_area = (xs.max() - xs.min() + 1) * (ys.max() - ys.min() + 1)
                if o["type"] not in ("figure", "plot", "diagram") and bbox_area < 0.15 * r["width"] * r["height"]:
                    problems.append(f"page {pg['page']} {o['id']}: ink fills {bbox_area / (r['width'] * r['height']):.2f} of its region")
            if not o.get("parent_id"):
                x0, y0, x1, y1 = box(o["region"], INK_TOL)
                covered[y0:y1, x0:x1] = True
            x0, y0, x1, y1 = box(o["region"])
            draw.rectangle([x0, y0, x1, y1], outline=colors.get(o["type"], (0, 90, 255)), width=2)
        stray = a & ~covered
        if stray.sum():
            ys, xs = np.nonzero(stray)
            problems.append(f"page {pg['page']}: {int(stray.sum())} ink pixels outside every region, "
                            f"bbox x {xs.min()}-{xs.max()} y {ys.min()}-{ys.max()}")
        overlay_dir.mkdir(parents=True, exist_ok=True)
        ov.save(overlay_dir / f"{ref['document_id']}-p{pg['page']}.png")
    return problems


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build(out_dir: Path) -> dict:
    env = dict(os.environ, SOURCE_DATE_EPOCH=SOURCE_DATE_EPOCH, FORCE_SOURCE_DATE="1",
               TMPDIR=str(ROOT / "work" / "run-files"))
    if WORK.exists():
        shutil.rmtree(WORK)
    WORK.mkdir(parents=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest_docs, problems = [], []
    for doc in build_docs():
        bdir = WORK / doc.id
        bdir.mkdir()
        (bdir / f"{doc.id}.tex").write_text(doc.tex())
        run(["pdflatex", "-interaction=nonstopmode", "-halt-on-error", f"{doc.id}.tex"], cwd=bdir, env=env)
        pdf = bdir / f"{doc.id}.pdf"
        boxes = page_boxes(pdf)
        if len(boxes) != len(doc.pages):
            raise SystemExit(f"{doc.id}: {len(boxes)} pages typeset, {len(doc.pages)} planned")
        ref = reference(doc, read_pos(bdir / f"{doc.id}.pos"), boxes)

        ddir = out_dir / doc.id
        if ddir.exists():
            shutil.rmtree(ddir)
        ddir.mkdir()
        shutil.copy(bdir / f"{doc.id}.tex", ddir / f"{doc.id}.tex")
        shutil.copy(pdf, ddir / f"{doc.id}.pdf")
        variants = [{"variant": "native", "file": f"{doc.id}/{doc.id}.pdf", "text_layer": True}]
        pngs250 = None
        for dpi in RASTER_DPIS:
            rdir = bdir / f"r{dpi}"
            rdir.mkdir()
            run(["pdftoppm", "-cropbox", "-r", str(dpi), "-gray", "-png", str(pdf), str(rdir / "p")], env=env)
            pngs = sorted(rdir.glob("p-*.png"))
            if dpi == DPI:
                pngs250 = pngs
            rpdf = ddir / f"{doc.id}.r{dpi}.pdf"
            run(["img2pdf", "--nodate", "--engine", "internal", "--imgsize", f"{dpi}dpix{dpi}dpi", "-o", str(rpdf), *map(str, pngs)], env=env)
            text = run(["pdftotext", str(rpdf), "-"]).replace("\f", "").strip()
            if text:
                problems.append(f"{rpdf.name}: has a text layer ({len(text)} characters)")
            variants.append({"variant": f"raster{dpi}", "file": f"{doc.id}/{rpdf.name}", "text_layer": False, "dpi": dpi})

        problems += [f"{doc.id}: {m}" for m in ink_checks(ref, pngs250, WORK / "overlays")]
        issues = validate.check(ref, expect_pages=len(doc.pages))
        problems += [f"{doc.id}: reference {i}" for i in issues if i.severity == "error"]
        if validate.classify(ref, issues) != "valid-complete":
            problems.append(f"{doc.id}: reference is not valid-complete")

        ref_path = ddir / f"{doc.id}.reference.lines.json"
        ref_path.write_text(json.dumps(ref, indent=1, ensure_ascii=False) + "\n")
        for v in variants:
            f = out_dir / v["file"]
            v["sha256"] = sha256(f)
            info = run(["pdfinfo", str(f)])
            v["pages"] = int(re.search(r"Pages:\s+(\d+)", info).group(1))
            # raster pages are whole pixels, so their size differs slightly from the native page;
            # the reference frame stays the manifest's width_px x height_px (scale by it)
            v["page_size_bp"] = [float(x) for x in re.search(r"Page size:\s+([\d.]+) x ([\d.]+)", info).groups()]
        counts: dict[str, int] = {}
        for pg in ref["pages"]:
            for o in pg["lines"]:
                key = o["type"] + ("_" + o["math"]["mode"] if o["type"] == "math" else "")
                counts[key] = counts.get(key, 0) + 1
        manifest_docs.append({
            "id": doc.id, "description": doc.description, "split": "development",
            "page_count": len(doc.pages),
            "pages": [{"page": pg["page"], "width_px": pg["page_width"], "height_px": pg["page_height"],
                       "rotate": int(boxes[pg["page"]].get("rot", [0])[0]),
                       "crop_box_bp": boxes[pg["page"]]["CropBox"], "media_box_bp": boxes[pg["page"]]["MediaBox"]}
                      for pg in ref["pages"]],
            "source": {"file": f"{doc.id}/{doc.id}.tex", "sha256": sha256(ddir / f"{doc.id}.tex"),
                       "compile": "pdflatex -interaction=nonstopmode -halt-on-error, SOURCE_DATE_EPOCH=" + SOURCE_DATE_EPOCH},
            "variants": variants,
            "reference": {"file": f"{doc.id}/{ref_path.name}", "sha256": sha256(ref_path), "object_counts": counts,
                          "review": "generated; geometry checked against the 250 dpi render (ink inside every region, all ink inside some region)"},
        })
    if problems:
        raise SystemExit("B0 verification failed:\n  " + "\n  ".join(problems))
    manifest = {
        "version": "0.1.0", "benchmark": "B0", "split": "development",
        "generator": {"file": "tools/make_b0.py", "version": GENERATOR_VERSION, "sha256": sha256(Path(__file__)),
                      "pdftex": run(["pdflatex", "--version"]).splitlines()[0],
                      "pdftoppm": subprocess.run(["pdftoppm", "-v"], capture_output=True, text=True).stderr.splitlines()[0]},
        "schema": {"version": "1.0",
                   "spec_sha256": sha256(ROOT / "schema" / "DRILL-LINES-1.0.md"),
                   "json_schema_sha256": sha256(ROOT / "schema" / "lines.schema.json")},
        "frame": "px250: 250 dpi, upright crop box, origin top-left, y down",
        "license": {"content": "CC0-1.0: original text, formulas, tables and drawings written for this benchmark",
                    "fonts": "Computer Modern and AMS fonts (Type 1, SIL Open Font License / Knuth license) as embedded by pdfTeX"},
        "documents": manifest_docs,
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=1) + "\n")
    return manifest


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="build the B0 corpus")
    ap.add_argument("--out", type=Path, default=ROOT / "corpus" / "b0")
    a = ap.parse_args(argv)
    m = build(a.out)
    pages = sum(d["page_count"] for d in m["documents"])
    objs = sum(sum(d["reference"]["object_counts"].values()) for d in m["documents"])
    print(f"B0: {len(m['documents'])} documents, {pages} pages, {objs} reference objects, "
          f"{sum(len(d['variants']) for d in m['documents'])} PDF variants")
    for d in m["documents"]:
        print(f"  {d['id']:<13} pages={d['page_count']} objects={d['reference']['object_counts']}")
    print(f"wrote {a.out / 'manifest.json'}; overlays in {WORK / 'overlays'}")
    print("PASS: verification (ink inside every region, all ink inside some region, raster variants without text, references valid-complete)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
