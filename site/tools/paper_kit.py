"""Helpers for the scripts that write subjects/<slug>/papers/*.html (see site/papers.py for the file format).

  from paper_kit import *;  K = Kit("os", __file__)
  K.paper("2025-26-cie-1", {header fields}, q(...), ...)

Kit.prog() compiles a C file of the build folder with warnings as errors and memory checks, runs it, and compares its output,
so every program in an answer has really been run."""
import html, json, os, re, subprocess, tempfile
SITE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
BLUE, TEAL, PLUM, AMBER, INK, SOFT = "#1D4E89", "#12796F", "#93316B", "#A66A0D", "#1C1E21", "#5B6169"

def tab(head, rows):
    return ("<table><thead><tr>" + "".join(f"<th>{h}</th>" for h in head) + "</tr></thead><tbody>"
            + "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows) + "</tbody></table>")
def code(t, kind="code"): return f'<div class="formula-block {kind}">' + html.escape(t.strip("\n"), quote=False) + "</div>"
def eq(t): return f'<div class="formula-block">{t.strip(chr(10))}</div>'
def out(t): return "<p><strong>Output</strong></p>" + eq(html.escape(t.strip("\n"), quote=False))
def ul(*items): return "<ul>" + "".join(f"<li>{i}</li>" for i in items) + "</ul>"
def ol(*items): return "<ol>" + "".join(f"<li>{i}</li>" for i in items) + "</ol>"
def p(t): return f"<p>{t}</p>"
def q(key, marks, title, text, *parts):
    """One question. A part that starts with @@ is a reference; anything else is answer text."""
    body = "\n".join(x if x.startswith("@@") else "@@a\n" + x for x in parts)
    return f"@@q {key}|{marks}|{title}\n{text}\n{body}\n@@end\n"

def fig(body, w, h, caption, label=None):
    wide = w >= 540
    return (f'<div class="svg-wrap">' + ('<p class="diagram-hint">Swipe or scroll sideways to read the full diagram.</p>' if wide else "")
            + f'<div class="diagram-scroll{" wide" if wide else ""}" tabindex="0" role="region" aria-label="Scrollable diagram"><svg viewBox="0 0 {w} {h}" width="{w}" role="img" '
            f'aria-label="{html.escape(label or re.sub("<[^>]+>", "", caption))}" font-family="Inter, sans-serif">{body}</svg></div><div class="cap">Fig #. {caption}</div></div>')
def text(x, y, t, size=14, c=INK, w=500, a="middle"): return f'<text x="{x:g}" y="{y:g}" font-size="{size}" font-weight="{w}" fill="{c}" text-anchor="{a}">{t}</text>'
def line(x1, y1, x2, y2, c=INK, sw=1.6, dash=""): return f'<line x1="{x1:g}" y1="{y1:g}" x2="{x2:g}" y2="{y2:g}" stroke="{c}" stroke-width="{sw}"' + (f' stroke-dasharray="{dash}"' if dash else "") + "/>"
def arrow(x1, y1, x2, y2, c=INK, sw=1.6, dash=""):
    import math
    a = math.atan2(y2 - y1, x2 - x1); L, W = 9, 4
    pt = lambda s: (x2 - L * math.cos(a) + s * W * math.sin(a), y2 - L * math.sin(a) - s * W * math.cos(a))
    (ax, ay), (bx, by) = pt(1), pt(-1)
    return line(x1, y1, x2 - 5 * math.cos(a), y2 - 5 * math.sin(a), c, sw, dash) + f'<polygon points="{x2:g},{y2:g} {ax:.1f},{ay:.1f} {bx:.1f},{by:.1f}" fill="{c}"/>'
FILL = {BLUE: "#E8EFF8", TEAL: "#E4F3F0", PLUM: "#F6E9F0", AMBER: "#F7EEDD", INK: "#FFFFFF"}
def box(x, y, w, h, t="", c=BLUE, size=14, weight=600):
    ls = t.split("\n") if t else []
    return (f'<rect x="{x:g}" y="{y:g}" width="{w:g}" height="{h:g}" rx="6" fill="{FILL[c]}" stroke="{c}" stroke-width="1.6"/>'
            + "".join(text(x + w / 2, y + h / 2 + 5 + (i - (len(ls) - 1) / 2) * (size + 4), l, size, w=weight) for i, l in enumerate(ls)))

def tree(t, mark=(), dx=54, dy=66, plain=False):
    """t = (label, child, child, ...); a missing child is None. Returns (body, width, height)."""
    pos, edges, nxt, r = [], [], [0], 18
    wid = lambda s: max(2 * r, 9 * len(re.sub("<[^>]+>|&[a-z]+;", "x", s)) + 16)
    def walk(n, d):
        kids = n[1:]; xs = []
        real = [k for k in kids if k]
        if not real: x = nxt[0]; nxt[0] += max(dx, wid(n[0]) + 16)
        else:
            sub = []
            for k in kids:
                if k: xk, ik = walk(k, d + 1); xs.append(xk); sub.append((xk, ik))
                else: xs.append(nxt[0]); nxt[0] += dx * .7
            x = (xs[0] + xs[-1]) / 2
            for xk, ik in sub: edges.append((x, d, xk))
        pos.append((x, d, n[0])); return x, len(pos) - 1
    walk(t, 0)
    lo = min(x - wid(l) / 2 for x, _, l in pos) - 14; hi = max(x + wid(l) / 2 for x, _, l in pos) + 14; dep = max(d for _, d, _ in pos)
    b = "".join(line(x - lo, 34 + d * dy, xk - lo, 34 + (d + 1) * dy) for x, d, xk in edges)
    for x, d, l in pos:
        c = AMBER if l in mark else TEAL; w = wid(l)
        b += f'<rect x="{x - lo - w / 2:.1f}" y="{34 + d * dy - r}" width="{w}" height="{2 * r}" rx="{r}" fill="{FILL[c]}" stroke="{c}" stroke-width="1.8"/>' + text(round(x - lo, 1), 39 + d * dy, l, w=600)
    return b, round(hi - lo), 68 + dep * dy
def trees(items, caption, gap=30, mark=()):
    """Several trees side by side: items = [(title, tree) or (title, tree, marked labels)]."""
    b, x, H = "", 0, 0
    for it in items:
        s, w, h = tree(it[1], it[2] if len(it) > 2 else mark); tw = 8 * len(it[0]) + 10; W = max(w, tw)
        b += f'<g transform="translate({x + (W - w) / 2:g} {26 if it[0] else 0})">{s}</g>' + (text(x + W / 2, 18, it[0], 13, SOFT, 600) if it[0] else ""); x += W + gap; H = max(H, h + (26 if it[0] else 0))
    return fig(b, round(x - gap), H, caption)

class Kit:
    def __init__(self, slug, file):
        self.dir, self.out = os.path.dirname(os.path.abspath(file)), os.path.join(SITE, "subjects", slug, "papers"); self.slug = slug
    def prog(self, name, expect=None, stdin="", lib=()):
        """(source as HTML, output). The part between /* cut */ marks is left out of the page but still compiled."""
        src = open(os.path.join(self.dir, "c", name)).read()
        with tempfile.TemporaryDirectory() as d:
            exe = os.path.join(d, "a")
            san = [] if "-pthread" in lib else ["-fsanitize=address,undefined"]
            subprocess.run(["gcc", "-std=gnu11", "-Wall", "-Wextra", "-Werror", "-g", *san, os.path.join(self.dir, "c", name), "-o", exe, *lib], check=True)
            o = subprocess.run([exe], input=stdin, capture_output=True, text=True, timeout=20, check=True).stdout
        if expect is not None: assert o.split() == expect.split(), (name, o)
        return code(re.sub(r"/\* cut \*/.*?/\* end cut \*/\n?", "", src, flags=re.S)), o
    def paper(self, pid, meta, *qs):
        meta = {k: v for k, v in meta.items() if v}
        open(os.path.join(self.out, pid + ".html"), "w").write(json.dumps(meta, ensure_ascii=False, indent=1) + "\n" + "\n".join(qs)); print(self.slug, pid, len(qs), "questions")
