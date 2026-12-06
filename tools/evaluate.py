#!/usr/bin/env python3
"""PB-003: score a DRILL-LINES reading against an independent reference.

    evaluate.py --reference REF.lines.json --candidate CAND.lines.json [--out S.json] [--errors E.jsonl]
    evaluate.py --manifest corpus/b0/manifest.json --predictions DIR [--out S.json] [--errors E.jsonl]

In manifest mode the candidate of document ID is DIR/ID.lines.json; a missing
file scores as an empty reading (a timeout or crash is missing content, not an
excluded case). The rules are in docs/EVALUATION.md; SCORER_VERSION names them.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import validate  # noqa: E402

SCORER_VERSION = "0.1.0"
IOU_MIN = 0.5            # geometric match threshold
SPLIT_MIN = 0.5          # a candidate text fragment belongs to a reference block holding this share of its area
CONTENT_MIN = 0.5        # content match threshold (math, tables) when geometry did not match
CLOSE_MAX = 0.25         # normalized token edit distance up to which an inexact formula is "close"

TEXT_TYPES = {"title", "section_header", "text", "paragraph", "word", "list", "list_item", "footnote",
              "marginal_note", "header", "footer", "page_info", "citation", "reference", "code", "caption",
              "figure_label"}
FIGURE_TYPES = {"figure", "plot", "diagram", "image"}


def cls(o) -> str | None:
    t = o["type"]
    if t in TEXT_TYPES:
        return "text"
    if t in FIGURE_TYPES:
        return "figure"
    if t in ("math", "table", "equation_number"):
        return t
    return None                    # column, table_cell, unknown: not scored as objects


# --------------------------------------------------------------------------- edit distance
try:
    from rapidfuzz.distance import Levenshtein as _RF

    def edit_distance(a, b) -> int:
        return _RF.distance(a, b)
except ImportError:                # pure Python fallback, same result
    def edit_distance(a, b) -> int:
        return _edit_distance_py(a, b)


def _edit_distance_py(a, b) -> int:
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i]
        for j, y in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (x != y)))
        prev = cur
    return prev[-1]


# --------------------------------------------------------------------------- LaTeX canonicalization
_TOKEN = re.compile(r"\\[a-zA-Z]+|\\.|\S", re.S)
_DROP = {r"\,", r"\;", r"\:", r"\!", r"\ ", r"\quad", r"\qquad", "~", r"\displaystyle", r"\textstyle",
         r"\scriptstyle", r"\limits", r"\nolimits", r"\left", r"\right", r"\big", r"\Big", r"\bigg", r"\Bigg",
         r"\bigl", r"\bigr", r"\Bigl", r"\Bigr", r"\biggl", r"\biggr", r"\Biggl", r"\Biggr", r"\middle"}
_ALIAS = {r"\dfrac": r"\frac", r"\tfrac": r"\frac", r"\le": r"\leq", r"\ge": r"\geq", r"\ne": r"\neq",
          r"\rightarrow": r"\to", r"\gets": r"\leftarrow", r"\lbrace": r"\{", r"\rbrace": r"\}",
          r"\lvert": "|", r"\rvert": "|", r"\vert": "|", r"\land": r"\wedge", r"\lor": r"\vee"}
_ARGS = {r"\frac": 2, r"\sqrt": 1, r"\hat": 1, r"\bar": 1, r"\vec": 1, r"\tilde": 1, r"\dot": 1,
         r"\overline": 1, r"\underline": 1, r"\mathbb": 1, r"\mathrm": 1, r"\mathbf": 1, r"\mathcal": 1}


def strip_delims(s: str) -> str:
    s = s.strip()
    for op, cl in ((r"\(", r"\)"), (r"\[", r"\]"), ("$$", "$$"), ("$", "$")):
        if s.startswith(op) and s.endswith(cl) and len(s) >= len(op) + len(cl):
            return s[len(op):len(s) - len(cl)].strip()
    return s


def _group(tokens, i):
    """the argument starting at i: a braced group or one token -> (tokens of group incl. braces, next index)"""
    if i >= len(tokens):
        return ["{", "}"], i
    if tokens[i] == "{":
        depth, j = 0, i
        while j < len(tokens):
            depth += tokens[j] == "{"
            depth -= tokens[j] == "}"
            if depth == 0:
                return tokens[i:j + 1], j + 1
            j += 1
        return tokens[i:] + ["}"], len(tokens)
    return ["{", tokens[i], "}"], i + 1


def canon_tokens(latex: str) -> list[str]:
    """Semantics-preserving canonical token list (docs/EVALUATION.md, section 4)."""
    raw = [_ALIAS.get(t, t) for t in _TOKEN.findall(strip_delims(latex))]
    toks, skip_dot = [], False
    for t in raw:
        if t in (r"\left", r"\right", r"\middle") or t in _DROP and t.startswith((r"\big", r"\Big")):
            skip_dot = True
        if t in _DROP:
            continue
        if skip_dot and t == ".":          # \left. is an invisible delimiter
            skip_dot = False
            continue
        skip_dot = False
        if t == "'":
            toks += ["^", "{", r"\prime", "}"]
            continue
        toks.append(t)
    return _normalize(toks)


def _normalize(toks: list[str]) -> list[str]:
    out, i = [], 0
    while i < len(toks):
        t = toks[i]
        if t in ("^", "_"):
            g, i = _group(toks, i + 1)
            g = ["{"] + _normalize(g[1:-1]) + ["}"]
            # x^{a}_{b} -> x_{b}^{a}
            if t == "^" and i < len(toks) and toks[i] == "_":
                g2, i = _group(toks, i + 1)
                out += ["_", "{"] + _normalize(g2[1:-1]) + ["}"] + ["^"] + g
            else:
                out += [t] + g
            continue
        if t in _ARGS:
            out.append(t)
            i += 1
            if t == r"\sqrt" and i < len(toks) and toks[i] == "[":
                j = toks.index("]", i) if "]" in toks[i:] else len(toks) - 1
                out += ["["] + _normalize(toks[i + 1:j]) + ["]"]
                i = j + 1
            for _ in range(_ARGS[t]):
                g, i = _group(toks, i)
                out += ["{"] + _normalize(g[1:-1]) + ["}"]
            continue
        out.append(t)
        i += 1
    return out


def canon_math(latex) -> str:
    return " ".join(canon_tokens(latex or ""))


_LIG = {"ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi", "ﬄ": "ffl", "ﬅ": "st", "ﬆ": "st"}
_INLINE = re.compile(r"\\\((.*?)\\\)|\\\[(.*?)\\\]", re.S)


def _dollars_to_parens(s: str) -> str:
    out, i, open_ = [], 0, None
    while i < len(s):
        if s[i] == "\\" and i + 1 < len(s):
            out.append(s[i:i + 2])
            i += 2
            continue
        if s.startswith("$$", i):
            out.append(r"\[" if open_ is None else r"\]")
            open_ = None if open_ else "$$"
            i += 2
            continue
        if s[i] == "$":
            out.append(r"\(" if open_ is None else r"\)")
            open_ = None if open_ else "$"
            i += 1
            continue
        out.append(s[i])
        i += 1
    return "".join(out)


def canon_text(s) -> str:
    """NFC, ligatures as letters, $..$ as \\(..\\), maths spans canonical, whitespace collapsed."""
    s = unicodedata.normalize("NFC", s or "")
    s = "".join(_LIG.get(c, c) for c in s)
    s = _dollars_to_parens(s)
    s = _INLINE.sub(lambda m: r"\(" + canon_math(m.group(1) if m.group(1) is not None else m.group(2)) + r"\)", s)
    return " ".join(s.split())


# --------------------------------------------------------------------------- geometry and matching
def area(r):
    return r["width"] * r["height"]


def inter(a, b):
    w = min(a["top_left_x"] + a["width"], b["top_left_x"] + b["width"]) - max(a["top_left_x"], b["top_left_x"])
    h = min(a["top_left_y"] + a["height"], b["top_left_y"] + b["height"]) - max(a["top_left_y"], b["top_left_y"])
    return max(0.0, w) * max(0.0, h)


def iou(a, b):
    i = inter(a, b)
    u = area(a) + area(b) - i
    return i / u if u > 0 else 0.0


def union(rs):
    x0 = min(r["top_left_x"] for r in rs); y0 = min(r["top_left_y"] for r in rs)
    x1 = max(r["top_left_x"] + r["width"] for r in rs); y1 = max(r["top_left_y"] + r["height"] for r in rs)
    return {"top_left_x": x0, "top_left_y": y0, "width": x1 - x0, "height": y1 - y0}


def max_weight_matching(w: list[list[float]], minimum: float) -> list[tuple[int, int, float]]:
    """One-to-one assignment maximizing total weight (Hungarian, potentials); pairs below `minimum` dropped."""
    n, m = len(w), len(w[0]) if w else 0
    if not n or not m:
        return []
    transpose = n > m
    if transpose:
        w = [list(col) for col in zip(*w)]
        n, m = m, n
    INF = float("inf")
    cost = [[-(x if x >= minimum else 0.0) for x in row] for row in w]
    u, v, p, way = [0.0] * (n + 1), [0.0] * (m + 1), [0] * (m + 1), [0] * (m + 1)
    for i in range(1, n + 1):
        p[0], j0 = i, 0
        minv, used = [INF] * (m + 1), [False] * (m + 1)
        while True:
            used[j0] = True
            i0, delta, j1 = p[j0], INF, 0
            for j in range(1, m + 1):
                if not used[j]:
                    cur = cost[i0 - 1][j - 1] - u[i0] - v[j]
                    if cur < minv[j]:
                        minv[j], way[j] = cur, j0
                    if minv[j] < delta:
                        delta, j1 = minv[j], j
            for j in range(m + 1):
                if used[j]:
                    u[p[j]] += delta
                    v[j] -= delta
                else:
                    minv[j] -= delta
            j0 = j1
            if p[j0] == 0:
                break
        while j0:
            j1 = way[j0]
            p[j0] = p[j1]
            j0 = j1
    pairs = []
    for j in range(1, m + 1):
        if p[j]:
            i = p[j] - 1
            a, b = (j - 1, i) if transpose else (i, j - 1)
            x = w[i][j - 1]
            if x >= minimum:
                pairs.append((a, b, x))
    return pairs


def prf(tp, fp, fn) -> dict:
    return {"tp": tp, "fp": fp, "fn": fn,
            "precision": tp / (tp + fp) if tp + fp else None,
            "recall": tp / (tp + fn) if tp + fn else None,
            "f1": 2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else None}


def ratio(a, b):
    return a / b if b else None


# --------------------------------------------------------------------------- scoring one page
class Counter:
    """sums of counts over pages and documents; metrics are computed from the sums (micro)"""

    def __init__(self):
        self.c: dict[str, float] = {}

    def add(self, key, n=1):
        self.c[key] = self.c.get(key, 0) + n

    def get(self, key):
        return self.c.get(key, 0)

    def merge(self, other: "Counter"):
        for k, n in other.c.items():
            self.add(k, n)


def score_page(doc_id, ref_page, cand_page, C: Counter, errors: list):
    pn = ref_page["page"] if ref_page else cand_page["page"]
    refs = ref_page["lines"] if ref_page else []
    cands = cand_page["lines"] if cand_page else []

    def err(kind, **kw):
        errors.append({"document": doc_id, "page": pn, "kind": kind, **kw})

    # unresolved candidates never score, and are not spurious either
    usable = []
    for o in cands:
        if o.get("status") == "unresolved" or o["type"] == "unknown":
            C.add("cand_unresolved")
        else:
            usable.append(o)
        if o.get("confidence") is not None:
            C.add("cand_with_confidence")
        C.add("cand_objects")

    match: dict[str, tuple[str, str]] = {}     # ref id -> (cand id, how: geometry|content)
    cand_matched: set[str] = set()
    ref_by_id = {o["id"]: o for o in refs}
    cand_by_id = {o["id"]: o for o in cands}
    merged_of: dict[str, list[str]] = {}       # cand group id -> member ids (text split policy)

    for k in ("text", "math", "table", "figure", "equation_number"):
        R = [o for o in refs if cls(o) == k]
        K = [o for o in usable if cls(o) == k]
        unloc = [o for o in K if o["region"] is None]
        K = [o for o in K if o["region"] is not None]
        C.add(f"{k}.unlocalized", len(unloc))
        for o in unloc:
            err("unlocalized", cls=k, cand_id=o["id"])
        units = [(o["id"], o["region"], [o["id"]]) for o in K]
        if k == "text" and R:
            # split policy: fragments mostly inside one reference block are joined before matching
            groups: dict[str, list[dict]] = {}
            rest = []
            for o in K:
                best, share = None, 0.0
                for r in R:
                    s = inter(o["region"], r["region"]) / area(o["region"]) if area(o["region"]) else 0
                    if s > share:
                        best, share = r["id"], s
                if best and share >= SPLIT_MIN:
                    groups.setdefault(best, []).append(o)
                else:
                    rest.append(o)
            units = [(o["id"], o["region"], [o["id"]]) for o in rest]
            for rid, members in groups.items():
                if len(members) == 1:
                    units.append((members[0]["id"], members[0]["region"], [members[0]["id"]]))
                else:
                    gid = "+".join(m["id"] for m in members)
                    merged_of[gid] = [m["id"] for m in members]
                    units.append((gid, union([m["region"] for m in members]), merged_of[gid]))
                    C.add("text.split_joined", len(members))
        w = [[iou(r["region"], u[1]) for u in units] for r in R]
        pairs = max_weight_matching(w, IOU_MIN)
        tp = len(pairs)
        for a, b, x in pairs:
            match[R[a]["id"]] = (units[b][0], "geometry")
            cand_matched.update(units[b][2])
            C.add(f"{k}.iou_sum", x)
        fp_units = [u for j, u in enumerate(units) if j not in {b for _, b, _ in pairs}]
        fn_refs = [r for i, r in enumerate(R) if i not in {a for a, _, _ in pairs}]
        C.add(f"{k}.tp", tp)
        C.add(f"{k}.fp", len(fp_units))
        C.add(f"{k}.fn", len(fn_refs))
        C.add(f"{k}.ref", len(R))
        # content matching: math and tables whose geometry is missing or wrong still get content credit
        if k in ("math", "table") and fn_refs:
            pool = [cand_by_id[u[0]] for u in fp_units] + unloc
            sim = [[content_similarity(k, r, c) for c in pool] for r in fn_refs]
            for a, b, x in max_weight_matching(sim, CONTENT_MIN):
                c = pool[b]
                how = "content_no_geometry" if c["region"] is None else "content_wrong_geometry"
                match[fn_refs[a]["id"]] = (c["id"], how)
                cand_matched.add(c["id"])
                C.add(f"{k}.{how}")
        for u in fp_units:
            if u[0] not in cand_matched:
                err("spurious", cls=k, cand_id=u[0])
        for r in fn_refs:
            how = match.get(r["id"], (None, "missed"))[1]
            err("missed" if how == "missed" else "mislocated", cls=k, ref_id=r["id"], match=how,
                cand_id=match.get(r["id"], (None,))[0])
        # type accuracy inside a class (caption labelled text, plot labelled diagram, ...)
        for r in R:
            m = match.get(r["id"])
            if m and m[1] == "geometry" and m[0] in cand_by_id:
                C.add(f"{k}.typed")
                if cand_by_id[m[0]]["type"] == r["type"]:
                    C.add(f"{k}.type_ok")
                else:
                    err("type_mismatch", cls=k, ref_id=r["id"], cand_id=m[0], ref_type=r["type"],
                        cand_type=cand_by_id[m[0]]["type"])

    # ---- maths recognition
    for r in refs:
        if cls(r) != "math":
            continue
        mode = r["math"]["mode"]
        C.add(f"math.{mode}.ref")
        m = match.get(r["id"])
        c = cand_by_id.get(m[0]) if m else None
        if m and m[1] == "geometry":
            C.add(f"math.{mode}.detected")
        if c is None:
            C.add(f"math.{mode}.dist_sum", 1.0)
            continue
        C.add(f"math.{mode}.matched")
        if c["math"]["mode"] == mode:
            C.add(f"math.{mode}.mode_ok")
        rt, ct = canon_tokens(r["math"]["latex"]), canon_tokens(c["math"]["latex"] or "")
        d = edit_distance(rt, ct) / max(len(rt), len(ct), 1)
        C.add(f"math.{mode}.dist_sum", d)
        if rt == ct:
            C.add(f"math.{mode}.exact")
        else:
            C.add(f"math.{mode}.close" if d <= CLOSE_MAX else f"math.{mode}.different")
            err("math_mismatch", ref_id=r["id"], cand_id=c["id"], mode=mode, distance=round(d, 4),
                reference=" ".join(rt), candidate=" ".join(ct))
    for o in usable:
        if cls(o) == "math" and o["id"] not in cand_matched:
            C.add(f"math.{o['math']['mode']}.spurious")

    # ---- tables
    for r in refs:
        if cls(r) != "table":
            continue
        rc = r["table"]["cells"]
        C.add("table.cells_ref", len(rc))
        m = match.get(r["id"])
        c = cand_by_id.get(m[0]) if m else None
        if c is None:
            C.add("table.struct_fn", len(rc))
            C.add("table.cell_chars", sum(len(canon_text(x["text"])) for x in rc))
            C.add("table.cell_edits", sum(len(canon_text(x["text"])) for x in rc))
            continue
        ct = c["table"]
        C.add("table.matched")
        if (ct["nrows"], ct["ncols"]) == (r["table"]["nrows"], r["table"]["ncols"]):
            C.add("table.dims_ok")
        rs = {(x["row"], x["col"], x["rowspan"], x["colspan"]) for x in rc}
        cs = {(x["row"], x["col"], x["rowspan"], x["colspan"]) for x in ct["cells"]}
        C.add("table.struct_tp", len(rs & cs))
        C.add("table.struct_fp", len(cs - rs))
        C.add("table.struct_fn", len(rs - cs))
        for s in sorted(rs ^ cs):
            err("table_structure", ref_id=r["id"], cand_id=c["id"], cell=list(s),
                side="reference only" if s in rs else "candidate only")
        by_anchor = {(x["row"], x["col"]): x for x in ct["cells"]}
        for x in rc:
            want = canon_text(x["text"])
            got_cell = by_anchor.get((x["row"], x["col"]))
            got = canon_text(got_cell["text"]) if got_cell else ""
            C.add("table.cell_chars", len(want))
            C.add("table.cell_edits", edit_distance(want, got))
            if got_cell is not None and want == got:
                C.add("table.cell_exact")
            else:
                err("table_cell_text", ref_id=r["id"], cand_id=c["id"], cell=[x["row"], x["col"]],
                    reference=want, candidate=got if got_cell else None)
    for o in usable:
        if cls(o) == "table" and o["id"] not in cand_matched:
            C.add("table.struct_fp", len(o["table"]["cells"]))

    # ---- associations: caption <-> figure/table, equation number <-> display maths
    def rel(o):
        return set(o.get("related_ids", [])) | set(o.get("children_ids", [])) | {o.get("parent_id")}

    def linked(a, b):
        oa, ob = cand_by_id.get(a), cand_by_id.get(b)
        return bool(oa and ob) and (b in rel(oa) or a in rel(ob))

    seen_pairs = set()
    for r in refs:
        for q in r.get("related_ids", []):
            pair = tuple(sorted((r["id"], q)))
            if pair in seen_pairs or q not in ref_by_id:
                continue
            seen_pairs.add(pair)
            types = {r["type"], ref_by_id[q]["type"]}
            kind = "caption" if "caption" in types else "equation_number" if "equation_number" in types else "other"
            C.add(f"assoc.{kind}.ref")
            ma, mb = match.get(r["id"]), match.get(q)
            if ma and mb and any(linked(x, y) for x in _ids(ma[0], merged_of) for y in _ids(mb[0], merged_of)):
                C.add(f"assoc.{kind}.ok")
            else:
                err("association_missing", association=kind, ref_ids=list(pair))

    # ---- reading order over matched primary reference objects
    rord = [i for i in ref_page["reading_order"] if i in match] if ref_page else []
    cpos = {}
    for k, cid in enumerate(cand_page["reading_order"] if cand_page else []):
        cpos.setdefault(cid, k)
    pos = []
    for rid in rord:
        ids = _ids(match[rid][0], merged_of)
        ks = [cpos[i] for i in ids if i in cpos]
        if ks:
            pos.append(min(ks))
    pairs_ok = pairs_all = 0
    for i in range(len(pos)):
        for j in range(i + 1, len(pos)):
            pairs_all += 1
            pairs_ok += pos[i] < pos[j]
    C.add("order.pairs", pairs_all)
    C.add("order.ok", pairs_ok)
    if pairs_all and pairs_ok < pairs_all:
        err("reading_order", pairs=pairs_all, agreeing=pairs_ok)

    # ---- text CER/WER on the page's text objects in reading order (granularity-free)
    rtxt = page_text(ref_page)
    ctxt = page_text(cand_page)
    C.add("text.chars", len(rtxt))
    C.add("text.char_edits", edit_distance(rtxt, ctxt))
    rw, cw = rtxt.split(), ctxt.split()
    C.add("text.words", len(rw))
    C.add("text.word_edits", edit_distance(rw, cw))


def _ids(gid, merged_of):
    return merged_of.get(gid, [gid])


def content_similarity(k, r, c) -> float:
    if k == "math":
        a, b = canon_tokens(r["math"]["latex"]), canon_tokens(c["math"]["latex"] or "")
        return 1 - edit_distance(a, b) / max(len(a), len(b), 1)
    a = {(x["row"], x["col"], canon_text(x["text"])) for x in r["table"]["cells"]}
    b = {(x["row"], x["col"], canon_text(x["text"])) for x in c["table"]["cells"]}
    return len(a & b) / len(a | b) if a | b else 0.0


def page_text(page) -> str:
    if not page:
        return ""
    objs = {o["id"]: o for o in page["lines"]}
    seq = [objs[i] for i in page["reading_order"] if i in objs]
    seen = {o["id"] for o in seq}
    seq += [o for o in page["lines"] if o["id"] not in seen and not o.get("parent_id")]
    return " ".join(t for t in (canon_text(o.get("text")) for o in seq
                                if cls(o) == "text" and o.get("status") != "unresolved") if t)


# --------------------------------------------------------------------------- documents
def load_candidate(path: Path | None, ref: dict):
    """-> (candidate or None, validation summary)"""
    if path is None or not path.exists():
        return None, {"prediction": "missing", "result": None, "errors": []}
    doc, issues = validate.load(path)
    if doc is not None:
        dims = {p["page"]: (p["page_width"], p["page_height"]) for p in ref["pages"]}
        issues = validate.check(doc, expect_pages=len(ref["pages"]), expect_dims=dims)
    result = "invalid" if doc is None else validate.classify(doc, issues)
    summary = {"prediction": "present", "result": result,
               "errors": [i.as_dict() for i in issues if i.severity == "error"][:50]}
    return (None if result == "invalid" else doc), summary


def score_document(ref: dict, cand: dict | None, errors: list) -> Counter:
    C = Counter()
    doc_id = ref["document_id"]
    cpages = {p["page"]: p for p in (cand["pages"] if cand else [])}
    rpages = {p["page"]: p for p in ref["pages"]}
    for n in sorted(set(rpages) | set(cpages)):
        if n not in cpages:
            C.add("pages_missing")
            errors.append({"document": doc_id, "page": n, "kind": "page_missing"})
        if n not in rpages:
            C.add("pages_extra")
            errors.append({"document": doc_id, "page": n, "kind": "page_extra"})
        score_page(doc_id, rpages.get(n), cpages.get(n), C, errors)
    C.add("pages", len(rpages))
    return C


def metrics(C: Counter) -> dict:
    g = C.get
    na = "n/a: no reference objects of this class"
    out = {"pages": {"reference": g("pages"), "missing": g("pages_missing"), "extra": g("pages_extra")}}
    det = {}
    for k in ("text", "math", "table", "figure", "equation_number"):
        d = prf(g(f"{k}.tp"), g(f"{k}.fp"), g(f"{k}.fn"))
        d["mean_iou"] = ratio(g(f"{k}.iou_sum"), g(f"{k}.tp"))
        d["unlocalized"] = g(f"{k}.unlocalized")
        d["type_accuracy"] = ratio(g(f"{k}.type_ok"), g(f"{k}.typed"))
        if k in ("math", "table"):
            d["content_matched_no_geometry"] = g(f"{k}.content_no_geometry")
            d["content_matched_wrong_geometry"] = g(f"{k}.content_wrong_geometry")
        if k == "text":
            d["fragments_joined"] = g("text.split_joined")
        if not g(f"{k}.ref"):
            d["note"] = na
        det[k] = d
    out["detection"] = det
    out["text"] = {"cer": ratio(g("text.char_edits"), g("text.chars")), "wer": ratio(g("text.word_edits"), g("text.words")),
                   "reference_chars": g("text.chars"), "reference_words": g("text.words")}
    if not g("text.chars"):
        out["text"]["note"] = "n/a: no reference text"
    m = {}
    for mode in ("inline", "display"):
        n = g(f"math.{mode}.ref")
        m[mode] = {"reference": n, "detected": g(f"math.{mode}.detected"), "matched": g(f"math.{mode}.matched"),
                   "exact": g(f"math.{mode}.exact"), "close": g(f"math.{mode}.close"),
                   "different": g(f"math.{mode}.different"), "spurious": g(f"math.{mode}.spurious"),
                   "end_to_end_exact": ratio(g(f"math.{mode}.exact"), n),
                   "matched_exact": ratio(g(f"math.{mode}.exact"), g(f"math.{mode}.matched")),
                   "mean_token_distance": ratio(g(f"math.{mode}.dist_sum"), n),
                   "mode_accuracy": ratio(g(f"math.{mode}.mode_ok"), g(f"math.{mode}.matched"))}
        if not n:
            m[mode]["note"] = "n/a: no reference formulas of this mode"
    out["math"] = m
    t = {"reference_tables": g("table.ref"), "matched": g("table.matched"),
         "dims_exact": ratio(g("table.dims_ok"), g("table.matched")),
         "cell_structure": prf(g("table.struct_tp"), g("table.struct_fp"), g("table.struct_fn")),
         "cell_text_exact": ratio(g("table.cell_exact"), g("table.cells_ref")),
         "cell_cer": ratio(g("table.cell_edits"), g("table.cell_chars")),
         "reference_cells": g("table.cells_ref")}
    if not g("table.ref"):
        t["note"] = "n/a: no reference tables"
    out["tables"] = t
    out["associations"] = {k: {"reference": g(f"assoc.{k}.ref"), "recall": ratio(g(f"assoc.{k}.ok"), g(f"assoc.{k}.ref"))}
                           for k in ("caption", "equation_number")}
    out["reading_order"] = {"pairs": g("order.pairs"), "pair_accuracy": ratio(g("order.ok"), g("order.pairs"))}
    out["abstention"] = {"candidate_objects": g("cand_objects"), "unresolved": g("cand_unresolved"),
                         "confidence_coverage": ratio(g("cand_with_confidence"), g("cand_objects"))}
    out["not_measured"] = {"calibration": "unsupported in scorer 0.1.0",
                           "glyphs": "unsupported in scorer 0.1.0 (optional layer)",
                           "math_structure": "token-level only; no expression-tree metric in scorer 0.1.0"}
    return out


def evaluate_pair(ref: dict, cand_path: Path | None, errors: list):
    cand, summary = load_candidate(cand_path, ref)
    C = score_document(ref, cand, errors)
    return C, summary


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="score DRILL-LINES readings against references")
    ap.add_argument("--reference", type=Path)
    ap.add_argument("--candidate", type=Path)
    ap.add_argument("--manifest", type=Path)
    ap.add_argument("--predictions", type=Path)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--errors", type=Path)
    a = ap.parse_args(argv)
    if bool(a.reference) == bool(a.manifest):
        ap.error("give --reference/--candidate or --manifest/--predictions")
    errors: list = []
    total, docs = Counter(), []
    if a.reference:
        if not a.candidate:
            ap.error("--candidate is required with --reference")
        pairs = [(json.loads(a.reference.read_text()), a.candidate)]
    else:
        if not a.predictions:
            ap.error("--predictions is required with --manifest")
        m = json.loads(a.manifest.read_text())
        base = a.manifest.parent
        pairs = [(json.loads((base / d["reference"]["file"]).read_text()), a.predictions / f"{d['id']}.lines.json")
                 for d in m["documents"]]
    for ref, cpath in pairs:
        C, summary = evaluate_pair(ref, cpath, errors)
        total.merge(C)
        docs.append({"document": ref["document_id"], "candidate": str(cpath), **summary, "metrics": metrics(C)})
    report = {"scorer": SCORER_VERSION,
              "thresholds": {"iou": IOU_MIN, "split": SPLIT_MIN, "content": CONTENT_MIN, "close": CLOSE_MAX},
              "documents": docs, "total": metrics(total)}
    if a.out:
        a.out.write_text(json.dumps(report, indent=1) + "\n")
    if a.errors:
        a.errors.write_text("".join(json.dumps(e) + "\n" for e in errors))
    print(summary_text(report))
    return 0


def _f(x):
    return "  n/a" if x is None else f"{x:5.3f}"


def summary_text(rep: dict) -> str:
    t = rep["total"]
    lines = [f"PDFBENCH scorer {rep['scorer']}: {len(rep['documents'])} document(s), {t['pages']['reference']} pages "
             f"({t['pages']['missing']} missing)"]
    for d in rep["documents"]:
        lines.append(f"  {d['document']:<14} prediction={d['prediction']:<8} validation={d['result']}")
    lines.append("  detection        P     R     F1   meanIoU")
    for k, v in t["detection"].items():
        lines.append(f"  {k:<15} {_f(v['precision'])} {_f(v['recall'])} {_f(v['f1'])} {_f(v['mean_iou'])}")
    lines.append(f"  text             CER {_f(t['text']['cer'])}  WER {_f(t['text']['wer'])}")
    for mode, v in t["math"].items():
        lines.append(f"  math {mode:<8}    exact {v['exact']}/{v['reference']} = {_f(v['end_to_end_exact'])}  "
                     f"close {v['close']}  different {v['different']}  spurious {v['spurious']}")
    tb = t["tables"]
    lines.append(f"  tables           matched {tb['matched']}/{tb['reference_tables']}  cell structure F1 "
                 f"{_f(tb['cell_structure']['f1'])}  cell text exact {_f(tb['cell_text_exact'])}")
    lines.append(f"  reading order    pair accuracy {_f(t['reading_order']['pair_accuracy'])}  "
                 f"associations caption {_f(t['associations']['caption']['recall'])} "
                 f"eq.number {_f(t['associations']['equation_number']['recall'])}")
    return "\n".join(lines)


if __name__ == "__main__":
    sys.exit(main())
