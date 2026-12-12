#!/usr/bin/env python3
"""LaTeX <-> Word round trip for the journal manuscript.

Why not pandoc: pandoc drops \\cite keys and resolves \\ref to bare numbers, so an edited
.docx could not be turned back into the Springer-class .tex. This tool instead keeps the
.tex as the source of truth. `to-docx` renders every editable block (headings, paragraphs,
captions, table cells, abstract parts, keywords, title) into Word with an invisible bookmark
`blk_<n>`. `to-tex` reads the edited .docx and rewrites ONLY the blocks whose text/format
changed, directly inside the original .tex, so macros, citations, equations and untouched
paragraphs stay byte-identical.

Conventions shown in Word (do not edit the blue tokens; edit the text around them):
  [cite: key1,key2]  -> \\cite{key1,key2}      [ref: label] -> \\ref{label}
  [eq: label]        -> \\eqref{label}          $...$ (blue) -> inline math, kept verbatim
  italic -> \\emph, bold -> \\textbf, small caps -> \\textsc, Courier New -> \\texttt

Usage:
  word_roundtrip.py to-docx  main.tex out.docx [--flagged flagged.txt]
  word_roundtrip.py to-tex   main.tex edited.docx out.tex
  word_roundtrip.py selftest main.tex
"""
import argparse, json, re, sys, hashlib, os
from docx import Document
from docx.shared import Pt, Inches, RGBColor
from docx.enum.text import WD_COLOR_INDEX
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

NBSP, THIN = "\u00a0", "\u2009"
ATOM_BLUE = RGBColor(0x1F, 0x4E, 0xB4)
ATOM_RE = re.compile(
    r"\$[^$]*\$"                       # inline math
    r"|\[(?:cite|ref|eq): [^\]]*\]"    # our tokens
    r"|\\[A-Za-z]+\*?(?:\[[^\]]*\])?(?:\{[^{}]*\})*"  # any leftover raw command
)

# --------------------------------------------------------------------------- tex -> runs
def match_brace(s, i):
    """s[i] == '{' -> index of matching '}'."""
    d = 0
    j = i
    while j < len(s):
        c = s[j]
        if c == "\\":
            j += 2
            continue
        if c == "{":
            d += 1
        elif c == "}":
            d -= 1
            if d == 0:
                return j
        j += 1
    raise ValueError("unbalanced brace near: " + s[i:i + 60])


def typo(s):
    s = s.replace(r"\ ", " ").replace(r"\,", THIN).replace("~", NBSP)
    s = s.replace("---", "\u2014").replace("--", "\u2013")
    s = s.replace("``", "\u201c").replace("''", "\u201d").replace("`", "\u2018").replace("'", "\u2019")
    s = re.sub(r"\\textminus(?![A-Za-z])\s?", "\u2212", s)
    for a, b in ((r"\%", "%"), (r"\&", "&"), (r"\_", "_"), (r"\{", "{"), (r"\}", "}"), (r"\#", "#")):
        s = s.replace(a, b)
    return s


def render(tex, fmt=frozenset()):
    """tex -> list of (text, fmt-frozenset, is_atom)."""
    out, i, buf = [], 0, []

    def flush():
        if buf:
            out.append((typo("".join(buf)).replace("\n", " "), fmt, False))
            buf.clear()

    while i < len(tex):
        c = tex[i]
        if c == "$" and (i == 0 or tex[i - 1] != "\\"):
            j = i + 1
            while j < len(tex) and not (tex[j] == "$" and tex[j - 1] != "\\"):
                j += 1
            flush(); out.append((tex[i:j + 1], fmt, True)); i = j + 1
            continue
        if c == "\\":
            m = re.match(r"\\([A-Za-z]+)\*?", tex[i:])
            if m:
                name = m.group(1)
                k = i + m.end()
                if name in ("emph", "textbf", "textsc", "texttt") and k < len(tex) and tex[k] == "{":
                    e = match_brace(tex, k)
                    tag = {"emph": "i", "textbf": "b", "textsc": "sc", "texttt": "tt"}[name]
                    flush(); out.extend(render(tex[k + 1:e], fmt | {tag})); i = e + 1
                    continue
                if name in ("cite", "ref", "eqref") and k < len(tex) and tex[k] == "{":
                    e = match_brace(tex, k)
                    label = {"cite": "cite", "ref": "ref", "eqref": "eq"}[name]
                    flush(); out.append((f"[{label}: {tex[k + 1:e]}]", fmt, True)); i = e + 1
                    continue
                if name == "textminus":
                    buf.append(tex[i:k]); i = k
                    if i < len(tex) and tex[i] == " ":
                        buf.append(" "); i += 1
                    continue
                # any other command: keep verbatim as an atom (with its brace groups)
                e = k
                while e < len(tex) and tex[e] in "[{":
                    if tex[e] == "{":
                        e = match_brace(tex, e) + 1
                    else:
                        e = tex.index("]", e) + 1
                flush(); out.append((tex[i:e].replace("\n", " "), fmt, True)); i = e
                continue
            buf.append(tex[i:i + 2]); i += 2   # escaped char such as \% \&
            continue
        buf.append(c); i += 1
    flush()
    return out


def merge_runs(runs):
    merged = []
    for t, f, a in runs:
        if merged and merged[-1][1] == f and merged[-1][2] == a:
            merged[-1] = (merged[-1][0] + t, f, a)
        elif t != "":
            merged.append((t, f, a))
    return merged

# --------------------------------------------------------------------------- runs -> tex
def untypo(s):
    s = s.replace(NBSP, "~").replace(THIN, r"\,")
    s = s.replace("\u201c", "``").replace("\u201d", "''").replace("\u2018", "`").replace("\u2019", "'")
    s = s.replace("\u2014", "---").replace("\u2013", "--")
    s = re.sub("\u2212(?=[A-Za-z])", r"\\textminus{}", s)
    s = re.sub("\u2212(?=[0-9])", r"\\textminus", s).replace("\u2212", r"\textminus ")
    for a, b in (("%", r"\%"), ("&", r"\&"), ("#", r"\#"), ("_", r"\_"), ("{", r"\{"), ("}", r"\}")):
        s = s.replace(a, b)
    return s


def atom_to_tex(a):
    m = re.fullmatch(r"\[(cite|ref|eq): ([^\]]*)\]", a)
    if m:
        return "\\" + {"cite": "cite", "ref": "ref", "eq": "eqref"}[m.group(1)] + "{" + m.group(2) + "}"
    return a


def plain_to_tex(text):
    out, pos = [], 0
    for m in ATOM_RE.finditer(text):
        out.append(untypo(text[pos:m.start()]))
        out.append(atom_to_tex(m.group(0)))
        pos = m.end()
    out.append(untypo(text[pos:]))
    return re.sub(r"(\bal\.) (?=\S)", lambda m: m.group(1) + "\\ ", "".join(out))


def runs_to_tex(runs):
    out = []
    for t, f, _ in merge_runs([(t, frozenset(f), False) for t, f in runs]):
        s = plain_to_tex(t)
        lead, core, trail = re.match(r"^(\s*)(.*?)(\s*)$", s, re.S).groups()
        if core:
            for tag, cmd in (("tt", "texttt"), ("sc", "textsc"), ("b", "textbf"), ("i", "emph")):
                if tag in f:
                    core = f"\\{cmd}{{{core}}}"
        out.append(lead + core + trail)
    return "".join(out)

# --------------------------------------------------------------------------- block parsing
class Block:
    def __init__(self, bid, kind, start, end, **kw):
        self.id, self.kind, self.start, self.end = bid, kind, start, end
        self.extra = kw

HEAD = re.compile(r"\\(section\*?|subsection\*?|subsubsection\*?)\{")


def parse_blocks(tex):
    """Return (blocks, layout) where layout is the ordered list used to build the docx."""
    blocks, layout = [], []

    def add(kind, start, end, **kw):
        b = Block(len(blocks), kind, start, end, **kw)
        blocks.append(b)
        return b

    # ---- front matter
    m = re.search(r"\\title\[[^\]]*\]\{", tex)
    if m:
        e = match_brace(tex, m.end() - 1)
        layout.append(("title", add("title", m.end(), e)))
    for m in re.finditer(r"^(%?)\\abstract\{", tex, re.M):
        s0 = m.end() - 1
        e = match_brace(tex, s0)
        active = m.group(1) == ""   # a leading % means the alternative abstract that is commented out
        body_start, body_end = s0 + 1, e
        while tex[body_start] in "%\n ":
            body_start += 1            # skip the "%" line-continuation guard after the brace
        parts = []
        pm = list(re.finditer(r"\\paragraph\*?\{([^}]*)\}", tex[body_start:body_end]))
        if pm:
            for k, p in enumerate(pm):
                hs = body_start + p.start(1); he = body_start + p.end(1)
                ts = body_start + p.end()
                te = body_start + (pm[k + 1].start() if k + 1 < len(pm) else body_end - body_start)
                seg = tex[ts:te]
                te = ts + len(seg.rstrip())
                parts.append(add("abs_part", ts, te, h_start=hs, h_end=he, active=active))
        else:
            segs, last = [], body_start
            for sm in re.finditer(r"\\par(?:\\medskip)?\s*", tex[body_start:body_end]):
                segs.append((last, body_start + sm.start())); last = body_start + sm.end()
            segs.append((last, body_end))
            for a0, a1 in segs:
                seg = tex[a0:a1]
                a0 += len(seg) - len(seg.lstrip()); a1 = a0 + len(tex[a0:a1].rstrip())
                if a1 > a0:
                    parts.append(add("abs", a0, a1, active=active))
        layout.append(("abstract", parts, active))
    m = re.search(r"\\keywords\{", tex)
    if m:
        e = match_brace(tex, m.end() - 1)
        layout.append(("keywords", add("keywords", m.end(), e)))

    # ---- body
    i0 = tex.index(r"\section{Introduction}")
    i1 = tex.index(r"\bibliography{")
    pos = i0
    n = len(tex)
    ws = re.compile(r"\s*")
    while pos < i1:
        pos = ws.match(tex, pos).end()
        if pos >= i1:
            break
        line_end = tex.find("\n", pos); line_end = n if line_end < 0 else line_end
        line = tex[pos:line_end]
        if line.startswith("%") or line.startswith(r"\backmatter") or line.startswith(r"\raggedbottom"):
            pos = line_end + 1; continue
        hm = HEAD.match(tex, pos)
        if hm:
            e = match_brace(tex, hm.end() - 1)
            lvl = {"section": 1, "section*": 1, "subsection": 2, "subsection*": 2}.get(hm.group(1), 3)
            layout.append(("heading", add("heading", hm.end(), e), lvl))
            pos = e + 1
            lm = re.compile(r"\\label\{[^}]*\}").match(tex, pos)
            if lm:
                pos = lm.end()          # a \label right after a heading is structure, not text
            continue
        bm = re.match(r"\\bmhead\{", line)
        if bm:
            e = match_brace(tex, pos + bm.end() - 1)
            layout.append(("heading", add("heading", pos + bm.end(), e), 2))
            rest = tex[e + 1:line_end]
            if rest.strip():
                s = e + 1 + (len(rest) - len(rest.lstrip()))
                layout.append(("para", add("para", s, line_end)))
            pos = line_end + 1; continue
        if line.startswith(r"\begin{table}") or line.startswith(r"\begin{figure}"):
            kind = "table" if "table" in line else "figure"
            end_tag = r"\end{%s}" % kind
            e = tex.index(end_tag, pos)
            env = tex[pos:e]
            cm = re.search(r"\\caption\{", env)
            cap = None
            if cm:
                ce = match_brace(env, cm.end() - 1)
                cap = add("caption", pos + cm.end(), pos + ce)
            item = {"kind": kind, "caption": cap}
            if kind == "figure":
                im = re.search(r"\\includegraphics(?:\[[^\]]*\])?\{([^}]*)\}", env)
                item["image"] = im.group(1) if im else None
            else:
                rows = []
                tm = re.search(r"\\begin\{tabular\*?\}[^\n]*\n", env)
                tend = env.index(r"\end{tabular", tm.end())
                p = tm.end()
                while p < tend:
                    le = env.find("\n", p); le = tend if le < 0 or le > tend else le
                    ln = env[p:le]
                    if ln.strip() and not re.match(r"\s*\\(toprule|midrule|botrule|bottomrule|cmidrule)", ln):
                        body = ln.rstrip()
                        if body.endswith(r"\\"):
                            body = body[:-2]
                        base = pos + p
                        starts, d, k = [0], 0, 0
                        while k < len(body):
                            ch = body[k]
                            if ch == "\\":
                                k += 2; continue
                            if ch == "{": d += 1
                            elif ch == "}": d -= 1
                            elif ch == "$":
                                k2 = k + 1
                                while k2 < len(body) and body[k2] != "$": k2 += 1
                                k = k2
                            elif ch == "&" and d == 0:
                                starts.append(k + 1)
                            k += 1
                        ends = [s - 1 for s in starts[1:]] + [len(body)]
                        row = []
                        for s, e2 in zip(starts, ends):
                            seg = body[s:e2]
                            lead = len(seg) - len(seg.lstrip()); seg2 = seg.strip()
                            cs = base + s + lead; ce2 = cs + len(seg2)
                            span = 1
                            mc = re.match(r"\\multicolumn\{(\d+)\}\{[^}]*\}\{", seg2)
                            if mc:
                                span = int(mc.group(1))
                                inner_end = match_brace(seg2, mc.end() - 1)
                                cs, ce2 = cs + mc.end(), cs + inner_end
                            row.append((add("cell", cs, ce2), span))
                        rows.append(row)
                    p = le + 1
                item["rows"] = rows
            layout.append(("env", item))
            pos = e + len(end_tag); continue
        if line.startswith(r"\begin{itemize}") or line.startswith(r"\begin{enumerate}"):
            envn = "itemize" if "itemize" in line else "enumerate"
            e = tex.index(r"\end{%s}" % envn, pos)
            env_start = line_end + 1
            items = list(re.finditer(r"^\s*\\item ", tex[env_start:e], re.M))
            for k, im in enumerate(items):
                s = env_start + im.end()
                t_end = env_start + (items[k + 1].start() if k + 1 < len(items) else e - env_start)
                seg = tex[s:t_end].rstrip()
                layout.append(("item", add("item", s, s + len(seg))))
            pos = e + len(r"\end{%s}" % envn); continue
        if line.startswith(r"\begin{definition}"):
            e = tex.index(r"\end{definition}", pos)
            dm = re.match(r"\\begin\{definition\}(\[[^\]]*\])?\s*(\\label\{[^}]*\})?\s*", tex[pos:e])
            s = pos + dm.end()
            seg = tex[s:e].rstrip()
            layout.append(("definition", add("para", s, s + len(seg)), dm.group(1) or ""))
            pos = e + len(r"\end{definition}"); continue
        if line.startswith(r"\begin{equation}"):
            e = tex.index(r"\end{equation}", pos) + len(r"\end{equation}")
            layout.append(("locked", tex[pos:e].strip()))
            pos = e; continue
        if line.startswith(r"\begin") or line.startswith(r"\end"):
            pos = line_end + 1; continue
        # paragraph: consecutive non-structural lines
        s = pos; e = line_end
        while True:
            nxt = tex.find("\n", e + 1)
            if nxt < 0 or e + 1 >= i1:
                break
            nl = tex[e + 1:nxt]
            if not nl.strip() or nl.lstrip().startswith(("\\begin", "\\end", "\\section", "\\subsection", "\\bmhead", "%", "\\label")):
                break
            e = nxt
        layout.append(("para", add("para", s, e)))
        pos = e + 1
    return blocks, layout

# --------------------------------------------------------------------------- docx helpers
_bm_id = [100]

def add_bookmark(par, name):
    _bm_id[0] += 1
    s = OxmlElement("w:bookmarkStart"); s.set(qn("w:id"), str(_bm_id[0])); s.set(qn("w:name"), name)
    e = OxmlElement("w:bookmarkEnd"); e.set(qn("w:id"), str(_bm_id[0]))
    idx = 0 if par._p.pPr is None else 1
    par._p.insert(idx, s)
    par._p.append(e)


def norm_words(s):
    return re.findall(r"[a-z0-9]+", s.lower())


def load_flagged(path):
    """path may list several report files separated by commas; returns {5-gram: number of reports that flagged it}."""
    counts = {}
    for one in (path or "").split(","):
        if not one or not os.path.exists(one):
            continue
        frags = [l[2:] for l in open(one, encoding="utf-8").read().split("\n") if l.startswith("> ")]
        w = norm_words(" ".join(frags))
        for g in set(tuple(w[i:i + 5]) for i in range(len(w) - 4)):
            counts[g] = counts.get(g, 0) + 1
    return counts


def emit_runs(par, runs, flagged):
    """runs: merged (text, fmt, atom). Highlights words that sit in a Turnitin-flagged 5-gram."""
    seq = []
    for ri, (t, f, a) in enumerate(runs):
        if a:
            continue
        for m in re.finditer(r"[A-Za-z0-9]+", t):
            seq.append((ri, m.start(), m.end(), m.group(0).lower()))
    hl = {}
    if flagged and len(seq) >= 5:
        words = [x[3] for x in seq]
        for i in range(len(words) - 4):
            c = flagged.get(tuple(words[i:i + 5]))
            if c:
                for k in range(i, i + 5):
                    hl[k] = max(hl.get(k, 0), c)
    spans_by_run = {}
    for idx in sorted(hl):
        ri, s, e, _ = seq[idx]
        spans_by_run.setdefault(ri, []).append([s, e, hl[idx]])
    for ri, (t, f, a) in enumerate(runs):
        pieces = [(t, 0)]
        if ri in spans_by_run:
            merged = []
            for s, e, c in spans_by_run[ri]:
                if merged and s - merged[-1][1] <= 1 and merged[-1][2] == c:
                    merged[-1][1] = e
                else:
                    merged.append([s, e, c])
            pieces, p = [], 0
            for s, e, c in merged:
                if s > p: pieces.append((t[p:s], 0))
                pieces.append((t[s:e], c)); p = e
            if p < len(t): pieces.append((t[p:], 0))
        for text, h in pieces:
            r = par.add_run(text)
            if "i" in f: r.italic = True
            if "b" in f: r.bold = True
            if "sc" in f: r.font.small_caps = True
            if "tt" in f: r.font.name = "Courier New"
            if a: r.font.color.rgb = ATOM_BLUE
            if h:
                r.font.highlight_color = (WD_COLOR_INDEX.YELLOW if h == 1 else
                                          WD_COLOR_INDEX.BRIGHT_GREEN if h == 2 else
                                          WD_COLOR_INDEX.TURQUOISE if h == 3 else WD_COLOR_INDEX.PINK)


def signature(runs):
    """canonical (text, fmt) list used to detect edits."""
    return [(t, sorted(f)) for t, f, _ in merge_runs([(t, frozenset(f), False) for t, f, a in runs])]

# --------------------------------------------------------------------------- to-docx
def to_docx(tex_path, out_path, flagged_path=None):
    tex = open(tex_path, encoding="utf-8").read()
    blocks, layout = parse_blocks(tex)
    flagged = load_flagged(flagged_path)
    doc = Document()
    st = doc.styles["Normal"]; st.font.name = "Times New Roman"; st.font.size = Pt(11.5)
    for sec in doc.sections:
        sec.left_margin = sec.right_margin = Inches(1)
    note = doc.add_paragraph()
    note.add_run("EDITING NOTES (this box is ignored when converting back). ").bold = True
    note.add_run("Edit the black text freely. Blue tokens such as [cite: key], [ref: label] and $...$ are citations, "
                 "cross-references and formulas: edit around them, do not change their content. Italics, bold, small caps and "
                 "Courier New map to \\emph, \\textbf, \\textsc and \\texttt. Highlights mark wording that Turnitin flagged: yellow = in 1 of the reports, bright green = 2, turquoise = 3, "
                 "pink = in all 4 or more (the strongest candidates to rewrite). Do not merge or delete paragraphs you want to keep; a new paragraph is inserted after the paragraph above it. "
                 "Equations in grey brackets are locked.")
    for r in note.runs: r.font.size = Pt(9)
    sidecar = {"tex_sha1": hashlib.sha1(tex.encode()).hexdigest(), "blocks": {}}

    def put(par, b, prefix=None):
        orig = tex[b.start:b.end]
        runs = merge_runs(render(orig))
        emit_runs(par, runs, flagged)
        add_bookmark(par, f"blk_{b.id}")
        info = {"kind": b.kind, "start": b.start, "end": b.end, "orig": orig, "sig": signature(runs)}
        if prefix:
            info["prefix"] = prefix
        if "h_start" in b.extra:
            info["h_start"], info["h_end"] = b.extra["h_start"], b.extra["h_end"]
            info["h_orig"] = tex[b.extra["h_start"]:b.extra["h_end"]]
        sidecar["blocks"][str(b.id)] = info

    for item in layout:
        kind = item[0]
        if kind == "title":
            p = doc.add_paragraph(style="Title"); put(p, item[1])
        elif kind == "abstract":
            doc.add_heading("Abstract" + ("" if item[2] else " (alternative; commented out in the LaTeX file)"), level=2)
            for b in item[1]:
                p = doc.add_paragraph()
                if b.kind == "abs_part":
                    hr = p.add_run(typo(tex[b.extra["h_start"]:b.extra["h_end"]]) + ". "); hr.bold = True
                put(p, b)
        elif kind == "keywords":
            p = doc.add_paragraph(); p.add_run("Keywords: ").bold = True; put(p, item[1], "Keywords: ")
        elif kind == "heading":
            p = doc.add_heading(level=item[2]); put(p, item[1])
        elif kind == "para":
            p = doc.add_paragraph(); put(p, item[1])
        elif kind == "item":
            p = doc.add_paragraph(style="List Bullet"); put(p, item[1])
        elif kind == "definition":
            p = doc.add_paragraph()
            lab = "Definition" + (" (" + typo(item[2].strip("[]")) + ")" if item[2] else "")
            p.add_run(lab + ". ").bold = True; put(p, item[1], lab + ". ")
        elif kind == "locked":
            p = doc.add_paragraph(); r = p.add_run("[Equation, locked: " + item[1] + "]")
            r.font.color.rgb = RGBColor(0x80, 0x80, 0x80); r.font.size = Pt(9)
        elif kind == "env":
            it = item[1]
            if it["kind"] == "figure" and it.get("image"):
                img = os.path.join(os.path.dirname(os.path.abspath(tex_path)), re.sub(r"\.pdf$", ".png", it["image"]))
                if os.path.exists(img):
                    doc.add_picture(img, width=Inches(6.0))
                else:
                    doc.add_paragraph("[figure file not found: " + it["image"] + "]")
            if it["kind"] == "table":
                rows = it["rows"]
                ncol = max(sum(sp for _, sp in r) for r in rows)
                t = doc.add_table(rows=len(rows), cols=ncol); t.style = "Table Grid"
                for ri, row in enumerate(rows):
                    ci = 0
                    for b, sp in row:
                        cell = t.cell(ri, ci)
                        if sp > 1:
                            cell = cell.merge(t.cell(ri, ci + sp - 1))
                        par = cell.paragraphs[0]
                        put(par, b)
                        for r in par.runs: r.font.size = Pt(9)
                        ci += sp
            if it.get("caption") is not None:
                p = doc.add_paragraph(style="Caption")
                cl = ("Table" if it["kind"] == "table" else "Figure") + ". "
                p.add_run(cl).bold = True
                put(p, it["caption"], cl)
    doc.save(out_path)
    json.dump(sidecar, open(out_path + ".map.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"wrote {out_path}  ({len(blocks)} editable blocks)")

# --------------------------------------------------------------------------- to-tex
def par_runs(par):
    runs = []
    for r in par.runs:
        if r.text == "":
            continue
        f = set()
        if r.italic: f.add("i")
        if r.bold: f.add("b")
        if r.font.small_caps: f.add("sc")
        if r.font.name == "Courier New": f.add("tt")
        runs.append((r.text, f))
    return runs


def para_bookmark(par):
    for el in par._p.iter(qn("w:bookmarkStart")):
        nm = el.get(qn("w:name"))
        if nm and nm.startswith("blk_"):
            return int(nm[4:])
    return None


def iter_paragraphs(doc):
    from docx.text.paragraph import Paragraph
    from docx.table import Table
    for ch in doc.element.body.iterchildren():
        if ch.tag == qn("w:p"):
            yield Paragraph(ch, doc)
        elif ch.tag == qn("w:tbl"):
            t = Table(ch, doc)
            seen = []          # keep the lxml elements themselves; id() of temporaries gets reused
            for row in t.rows:
                for c in row.cells:
                    if any(c._tc is s for s in seen):
                        continue
                    seen.append(c._tc)
                    for p in c.paragraphs:
                        yield p


def to_tex(tex_path, docx_path, out_path):
    tex = open(tex_path, encoding="utf-8").read()
    side = json.load(open(docx_path + ".map.json", encoding="utf-8"))
    if hashlib.sha1(tex.encode()).hexdigest() != side["tex_sha1"]:
        print("WARNING: the .tex changed since the Word file was made; blocks are located by their original text.")
    doc = Document(docx_path)
    edits, inserts, seen = [], [], set()
    last_bid = None
    for par in iter_paragraphs(doc):
        bid = para_bookmark(par)
        runs = par_runs(par)
        if bid is None:
            txt = "".join(t for t, _ in runs).strip()
            if txt and not txt.startswith(("EDITING NOTES", "[Equation, locked")) and par.style.name not in ("Caption", "Title") \
                    and not par.style.name.startswith("Heading") and last_bid is not None:
                inserts.append((last_bid, runs_to_tex(runs)))
            continue
        seen.add(str(bid)); last_bid = bid
        info = side["blocks"][str(bid)]
        head_new = None
        pf = info.get("prefix")
        if pf and runs and runs[0][0].startswith(pf):
            rest = runs[0][0][len(pf):]
            runs = ([(rest, runs[0][1])] if rest else []) + runs[1:]
        if info["kind"] == "abs_part" and runs and "b" in runs[0][1] and runs[0][0].rstrip().endswith("."):
            head_new = runs[0][0].rstrip()[:-1]
            runs = runs[1:]
        cur = signature([(t, frozenset(f), False) for t, f in runs])
        sig_changed = (json.loads(json.dumps(cur)) != info["sig"])
        head_changed = head_new is not None and typo(info["h_orig"]) != head_new
        if sig_changed or head_changed:
            edits.append((bid, runs_to_tex(runs), head_new if head_changed else None))
    deleted = [b for b in side["blocks"] if b not in seen]

    def locate(start, end, orig):
        if tex[start:end] == orig:
            return start, end
        if tex.count(orig) == 1:
            i = tex.find(orig); return i, i + len(orig)
        return None

    ops = []
    for bid, new, head in edits:
        info = side["blocks"][str(bid)]
        loc = locate(info["start"], info["end"], info["orig"])
        if loc is None:
            print(f"SKIPPED block {bid}: original text not found uniquely in the .tex"); continue
        ops.append((loc[0], loc[1], new))
        if head is not None:
            hl = locate(info["h_start"], info["h_end"], info["h_orig"])
            if hl: ops.append((hl[0], hl[1], plain_to_tex(head)))
    ndel = 0
    for b in deleted:
        info = side["blocks"][b]
        if info["kind"] in ("para", "item"):
            loc = locate(info["start"], info["end"], info["orig"])
            if loc: ops.append((loc[0], loc[1], None)); ndel += 1
        else:
            print(f"note: block {b} ({info['kind']}) missing in the Word file; left unchanged in the .tex")
    for bid, new in inserts:
        info = side["blocks"][str(bid)]
        loc = locate(info["start"], info["end"], info["orig"])
        if loc:
            at = loc[1]
            if info["kind"] == "heading":      # land after the closing brace and any \label, never inside the braces
                at = tex.index("}", at) + 1
                lm = re.compile(r"\\label\{[^}]*\}").match(tex, at)
                if lm: at = lm.end()
            ops.append((at, at, "\n\n" + new))
    out = tex
    for s, e, new in [o[:3] for o in sorted(((a, b, c, i) for i, (a, b, c) in enumerate(ops)), key=lambda x: (x[0], x[1], x[3]), reverse=True)]:
        if new is None:
            e2 = e
            while e2 < len(out) and out[e2] == "\n":
                e2 += 1
            out = out[:s] + out[e2:]
        else:
            out = out[:s] + new + out[e:]
    open(out_path, "w", encoding="utf-8").write(out)
    print(f"wrote {out_path}: {len(edits)} edited blocks, {len(inserts)} inserted paragraphs, {ndel} deleted paragraphs")

# --------------------------------------------------------------------------- selftest
def selftest(tex_path):
    import tempfile
    d = tempfile.mkdtemp()
    dx = os.path.join(d, "t.docx"); out = os.path.join(d, "t.tex")
    to_docx(tex_path, dx)
    to_tex(tex_path, dx, out)
    same = open(tex_path, encoding="utf-8").read() == open(out, encoding="utf-8").read()
    print("NO-EDIT ROUND TRIP IDENTICAL:", same)
    tex = open(tex_path, encoding="utf-8").read()
    blocks, _ = parse_blocks(tex)
    bad = 0
    for b in blocks:
        o = tex[b.start:b.end]
        rt = runs_to_tex([(t, f) for t, f, _ in merge_runs(render(o))])
        a = re.sub(r"\s+", " ", o).strip(); c = re.sub(r"\s+", " ", rt).strip()
        if a != c:
            bad += 1
            if bad <= 8:
                k = next((k for k in range(min(len(a), len(c))) if a[k] != c[k]), min(len(a), len(c)))
                print(f"-- block {b.id} {b.kind} differs at {k}:\n   orig: ...{a[max(0,k-50):k+60]}\n   back: ...{c[max(0,k-50):k+60]}")
    print(f"blocks {len(blocks)}; text reversal mismatches {bad}")
    return same and bad == 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="cmd", required=True)
    a = sp.add_parser("to-docx"); a.add_argument("tex"); a.add_argument("docx"); a.add_argument("--flagged")
    b = sp.add_parser("to-tex"); b.add_argument("tex"); b.add_argument("docx"); b.add_argument("out")
    c = sp.add_parser("selftest"); c.add_argument("tex")
    ns = ap.parse_args()
    if ns.cmd == "to-docx": to_docx(ns.tex, ns.docx, ns.flagged)
    elif ns.cmd == "to-tex": to_tex(ns.tex, ns.docx, ns.out)
    else: sys.exit(0 if selftest(ns.tex) else 1)
