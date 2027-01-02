"""Compiles every finished page into a small file for the native reader app (the web pages are not changed).

public/reader/index.txt            what exists: format, app version, and a fingerprint and size for every file
public/reader/themes.txt           the themes, from site/themes.json
public/reader/pages/<path>.nrd     one page: its boxes with final styles, text, and diagrams as plain shapes
public/reader/img/<hash>.webp      photos of question papers
public/reader/pack/...             not copied: Ask AI links to the packs on the site

The CSS is worked out here (selectors, inheritance, variables), so the app needs no CSS at all. Every style is made for
four cases: light/dark x desktop/phone. Colours stay theme names (@blue), so a theme change needs no new file.
Anything the app cannot draw, and any text, table or diagram lost on the way, fails the build.

A page file is lines of tab-separated fields:
  NRD1                            format number; an app that is too old says so instead of guessing
  H key value | O label path | V n title url            page facts, study choices, videos
  S k=v;k=v     Q a b c d         styles, then the four styles of each distinct element
  R name                          a pane: main, side, bar, theme
  < q k=v ...   T text   Y closed open   >              open element, text, text that follows a toggle, close
  G q w h / P / L / I / t / r / /G                      a diagram: fills, strokes, text chunks and their runs
Standard library only.
"""
import base64, hashlib, html, json, math, os, re
from concurrent.futures import ProcessPoolExecutor
from html.parser import HTMLParser
from urllib.parse import quote, urljoin

import themes

FORMAT = 1
RELEASES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "reader-app.txt")   # written by release.sh of the app


def app_version():
    """The newest released version of the app; 0 before the first release."""
    rows = open(RELEASES, encoding="utf-8").read().splitlines() if os.path.isfile(RELEASES) else []
    return max((int(r.split("\t")[1]) for r in rows if r.count("\t") == 5), default=0)
TOKENS = ["body", "paper", "surface", "ink", "ink-soft", "ink-faint", "line", "line-soft", "blue", "blue-soft", "indigo", "indigo-soft",
          "teal", "teal-soft", "plum", "plum-soft", "amber", "amber-soft", "formula-bg", "svg-line", "box-dark", "code-bg", "mark"]
VOID = set("area base br col embed hr img input link meta param source track wbr".split())
DROP = set("script style noscript template head title meta link".split())
SVG_MAP = {"#12796F": "teal", "#1C1E21": "ink", "#1D4E89": "blue", "#2A2C2F": "body", "#4C3F91": "indigo", "#5B6169": "ink-soft", "#8A9096": "ink-faint",
           "#8A8F96": "ink-faint", "#93316B": "plum", "#A66A0D": "amber", "#E4F3F0": "teal-soft", "#E8EFF8": "blue-soft", "#EEECF7": "indigo-soft",
           "#F6E9F0": "plum-soft", "#F7E3EC": "plum-soft", "#F7EEDD": "amber-soft", "#FFFFFF": "surface", "#FFF": "surface", "#F6F4EE": "paper",
           "#E4E0D3": "svg-line", "#EDEAE0": "line-soft"}
NAMED = {"white": "#FFFFFF", "black": "#000000", "red": "#FF0000", "gray": "#808080", "grey": "#808080"}


# ---------------------------------------------------------------- page tree
class Node:
    __slots__ = ("tag", "a", "kids", "up", "cls", "ix", "last", "x", "memo")

    def __init__(self, tag, attrs=None, up=None):
        self.tag, self.a, self.kids, self.up, self.x = tag, attrs or {}, [], up, {}
        self.cls = set((self.a.get("class") or "").split())
        self.ix, self.last, self.memo = 0, False, {}

    def els(self):
        return [k for k in self.kids if isinstance(k, Node)]

    def walk(self):
        yield self
        for k in self.kids:
            if isinstance(k, Node):
                yield from k.walk()

    def text(self):
        return "".join(k if isinstance(k, str) else k.text() for k in self.kids)

    def find(self, pred):
        return next((n for n in self.walk() if n is not self and pred(n)), None)

    def add(self, n, at=None):
        n.up = self
        self.kids.insert(len(self.kids) if at is None else at, n)
        return n


class Tree(HTMLParser):
    def __init__(self, src):
        super().__init__(convert_charrefs=True)
        self.root = self.cur = Node("#doc")
        self.feed(src)
        self.close()

    def handle_starttag(self, tag, attrs):
        n = Node(tag, {k: (v or "") for k, v in attrs}, self.cur)
        self.cur.kids.append(n)
        if tag not in VOID:
            self.cur = n

    def handle_startendtag(self, tag, attrs):
        self.cur.kids.append(Node(tag, {k: (v or "") for k, v in attrs}, self.cur))

    def handle_endtag(self, tag):
        n = self.cur
        while n.up and n.tag != tag:
            n = n.up
        if n.up:
            self.cur = n.up

    def handle_data(self, d):
        self.cur.kids.append(d)


def number(root):
    for n in root.walk():
        e = n.els()
        for i, k in enumerate(e):
            k.ix, k.last = i, i == len(e) - 1


# ---------------------------------------------------------------- CSS
def split_top(s, sep):
    out, depth, cur, q = [], 0, "", ""
    for c in s:
        if q:
            q = "" if c == q else q
        elif c in "\"'":
            q = c
        elif c in "([":
            depth += 1
        elif c in ")]":
            depth -= 1
        elif c == sep and not depth:
            out.append(cur)
            cur = ""
            continue
        cur += c
    return out + [cur]


SIMPLE = re.compile(r"""(?P<tag>^[\w-]+|^\*)|\.(?P<cls>[\w-]+)|\#(?P<id>[\w-]+)|\[(?P<at>[\w-]+)(?:(?P<op>[~^$*|]?=)["']?(?P<val>[^"'\]]*)["']?)?\s*i?\s*\]|::?(?P<ps>[\w-]+)(?P<arg>\((?:[^()]|\([^()]*\))*\))?""")
STATES = {"hover", "focus", "focus-visible", "active", "target", "visited", "disabled", "-webkit-details-marker", "-webkit-scrollbar", "-webkit-scrollbar-thumb",
          "backdrop", "placeholder", "selection", "marker", "-webkit-search-cancel-button", "focus-within", "checked"}


class Skip(Exception):
    pass


def compound(s):
    """One compound selector -> (tests, specificity, pseudo-element)."""
    tests, sp, pe, pos = [], [0, 0, 0], "", 0
    while pos < len(s):
        m = SIMPLE.match(s, pos) if pos == 0 else SIMPLE.match(s[pos:])
        if not m or not m[0]:
            raise ValueError("selector " + s)
        pos += len(m[0])
        if m["tag"]:
            if m["tag"] != "*":
                tests.append(("tag", m["tag"].lower()))
                sp[2] += 1
        elif m["cls"]:
            tests.append(("cls", m["cls"]))
            sp[1] += 1
        elif m["id"]:
            tests.append(("id", m["id"]))
            sp[0] += 1
        elif m["at"]:
            if m["at"] == "hidden":
                raise Skip            # hidden parts are a flag the app toggles, not a style
            if m["at"] in ("fill", "stroke"):
                raise Skip            # diagram colours are mapped by SVG_MAP
            tests.append(("at", m["at"].lower(), m["op"], m["val"]))
            sp[1] += 1
        else:
            p, arg = m["ps"], (m["arg"] or "")[1:-1]
            if p in ("before", "after"):
                pe = p
                sp[2] += 1
            elif p in STATES:
                raise Skip
            elif p in ("is", "where", "not"):
                subs = []
                for x in split_top(arg, ","):
                    try:
                        subs.append(compound(x.strip()))
                    except Skip:
                        if p != "not":
                            continue
                if not subs and p != "not":
                    raise Skip
                tests.append((p, [x[0] for x in subs]))
                if p != "where" and subs:
                    sp = [a + b for a, b in zip(sp, max(x[1] for x in subs))]
            elif p in ("first-child", "last-child", "root"):
                tests.append((p,))
                sp[1] += 1
            elif p == "nth-child":
                tests.append(("nth", arg.strip()))
                sp[1] += 1
            elif p == "only-child":
                tests += [("first-child",), ("last-child",)]
                sp[1] += 1
            else:
                raise ValueError("selector :" + p)
    return tests, sp, pe


def fits(n, tests):
    for t in tests:
        k = t[0]
        if k == "tag":
            ok = n.tag == t[1]
        elif k == "cls":
            ok = t[1] in n.cls
        elif k == "id":
            ok = n.a.get("id") == t[1]
        elif k == "at":
            v = n.a.get(t[1])
            if t[1] == "open" and n.tag == "details":
                v = ""                    # details are styled as open; the app hides what is closed
            ok = v is not None and (not t[2] or (t[2] == "=" and v == t[3]) or (t[2] == "^=" and v.startswith(t[3])) or (t[2] == "*=" and t[3] in v)
                                    or (t[2] == "$=" and v.endswith(t[3])) or (t[2] == "~=" and t[3] in v.split()))
        elif k == "first-child":
            ok = n.ix == 0
        elif k == "last-child":
            ok = n.last
        elif k == "root":
            ok = n.tag == "html"
        elif k == "nth":
            i = n.ix + 1
            ok = {"odd": i % 2 == 1, "even": i % 2 == 0, "2n": i % 2 == 0, "2n+1": i % 2 == 1}.get(t[1], t[1] == str(i))
        elif k == "not":
            ok = not any(fits(n, s) for s in t[1])
        else:
            ok = any(fits(n, s) for s in t[1])
        if not ok:
            return False
    return True


def selector(s):
    """-> ([(combinator, tests), ...] right to left, specificity, pseudo-element, theme: None/'dark'/'light')"""
    s = re.sub(r"\s*([>+~])\s*", r" \1", s.strip())
    parts, sp, pe, comb, theme = [], [0, 0, 0], "", " ", None
    for tok in split_top(s, " "):
        if not tok:
            continue
        if tok[0] in ">+~":
            comb, tok = tok[0], tok[1:]
        if re.search(r"data-(theme|dark|light)", tok):
            if re.search(r"data-light=|data-dark=[\"']?(?!dark)\w", re.sub(r":not\([^)]*\)", "", tok)):
                raise Skip                # one theme's own look; the app gets that from themes.txt
            theme = "dark" if 'data-theme="dark"' in tok else "light"
            tok = re.sub(r":not\(\[data-(?:dark|light)[^)]*\)|\[data-(?:theme|dark|light)[^\]]*\]", "", tok)
            sp[1] += 1
            if not tok:
                continue
        t, p, e = compound(tok)
        sp = [a + b for a, b in zip(sp, p)]
        pe = e or pe
        parts.append((comb, t))
        comb = " "
    return parts[::-1], tuple(sp), pe, theme


def matches(n, parts, i=0):
    if not fits(n, parts[i][1]):
        return False
    if i + 1 == len(parts):
        return True
    c = parts[i][0]
    if c == " ":
        u = n.up
        while u and u.tag != "#doc":
            if matches(u, parts, i + 1):
                return True
            u = u.up
        return False
    if c == ">":
        return bool(n.up) and n.up.tag != "#doc" and matches(n.up, parts, i + 1)
    sib = n.up.els()[:n.ix] if n.up else []
    if c == "+":
        return bool(sib) and matches(sib[-1], parts, i + 1)
    return any(matches(x, parts, i + 1) for x in sib)


def media(q):
    """-> which widths it holds for: (desktop, phone)"""
    def one(q, w):
        q = q.strip()
        if "print" in q or "hover:none" in q.replace(" ", ""):
            return False
        for k, v in re.findall(r"\(\s*([\w-]+)\s*:\s*([\w.-]+)\s*\)", q):
            if k == "max-width" and w > float(v.replace("px", "")):
                return False
            if k == "min-width" and w < float(v.replace("px", "")):
                return False
            if k in ("prefers-reduced-motion", "prefers-color-scheme", "orientation"):
                return False
            if k == "pointer" and (v == "fine") != (w > 900):
                return False
        return True
    return tuple(any(one(x, w) for x in q.split(",")) for w in (1200, 400))


class Css:
    def __init__(self, sheets):
        self.by, self.n = {}, 0
        for s in sheets:
            self.parse(re.sub(r"/\*.*?\*/", "", s, flags=re.S), (True, True))

    def parse(self, s, when):
        pos = 0
        while True:
            i = s.find("{", pos)
            if i < 0:
                return
            head, depth, j = s[pos:i].strip(), 1, i + 1
            while depth and j < len(s):
                depth += {"{": 1, "}": -1}.get(s[j], 0)
                j += 1
            body, pos = s[i + 1:j - 1], j
            if head.startswith("@media"):
                w = media(head[6:])
                self.parse(body, (when[0] and w[0], when[1] and w[1]))
            elif head.startswith("@supports"):
                self.parse(body, when)
            elif not head.startswith("@") and any(when):
                self.rule(head, body, when)

    def rule(self, head, body, when):
        decls = []
        for d in split_top(body, ";"):
            k, c, v = d.partition(":")
            if c:
                v = v.strip()
                imp = v.lower().endswith("!important")
                decls += [(a, b, imp) for a, b in expand(k.strip() if k.strip().startswith("--") else k.strip().lower(), re.sub(r"\s*!important$", "", v, flags=re.I))]
        for s in split_top(head, ","):
            try:
                parts, sp, pe, theme = selector(s)
            except Skip:
                continue
            if not parts:
                parts = [(" ", [("root",)])]
            self.n += 1
            key = next((t[1] for k in ("id", "cls", "tag") for t in parts[0][1] if t[0] == k), "*")
            self.by.setdefault(key, []).append((sp, self.n, parts, pe, theme, when, decls))

    def rules(self, n):
        if id(self) not in n.memo:
            n.memo[id(self)] = self.find_rules(n)
        return n.memo[id(self)]

    def find_rules(self, n):
        out = []
        for key in {"*", n.tag, n.a.get("id", "*"), *n.cls}:
            out += [r for r in self.by.get(key, ()) if matches(n, r[2])]
        return sorted(out, key=lambda r: (r[0], r[1]))


SIDES = ("top", "right", "bottom", "left")


def four(v):
    p = split_top(v, " ")
    p = [x for x in p if x]
    return [p[0], p[1 % len(p)] if len(p) > 1 else p[0], p[2] if len(p) > 2 else p[0], p[3] if len(p) > 3 else (p[1] if len(p) > 1 else p[0])]


def expand(k, v):
    """Shorthand -> longhands."""
    if k in ("margin", "padding"):
        return [(f"{k}-{s}", x) for s, x in zip(SIDES, four(v))]
    if k == "inset":
        return list(zip(SIDES, four(v)))
    if k in ("border-width", "border-style", "border-color"):
        return [(f"border-{s}-{k[7:]}", x) for s, x in zip(SIDES, four(v))]
    m = re.fullmatch(r"border(?:-(top|right|bottom|left))?", k)
    if m:
        w, st, c = "0px" if v in ("0", "none") else "3px", "none", "currentcolor"
        for x in split_top(v, " "):
            if re.fullmatch(r"[\d.]+(px|em|rem)?", x):
                w = x
            elif x in ("solid", "dashed", "dotted", "double", "none"):
                st = x
            elif x:
                c = x
        return [(f"border-{s}-{a}", b) for s in ([m[1]] if m[1] else SIDES) for a, b in (("width", w), ("style", st), ("color", c))]
    if k == "background":
        return [("background-color", "transparent" if v in ("none", "0", "") else v)]
    if k == "font":
        if v == "inherit":
            return [(x, "inherit") for x in ("font-size", "font-weight", "font-family", "line-height", "font-style")]
        m = re.match(r"(?:(italic)\s+)?(?:(\d00|bold|normal)\s+)?([\d.]+(?:px|em|rem))(?:/([\d.]+))?\s+(.+)", v)
        if not m:
            raise ValueError("font: " + v)
        return [("font-style", m[1] or "normal"), ("font-weight", m[2] or "400"), ("font-size", m[3]), ("line-height", m[4] or "normal"), ("font-family", m[5])]
    if k == "flex":
        p = v.split(" ", 2)
        if v == "none":
            return [("flex-grow", "0"), ("flex-shrink", "0"), ("flex-basis", "auto")]
        return [("flex-grow", p[0]), ("flex-shrink", p[1] if len(p) > 1 else "1"), ("flex-basis", p[2] if len(p) > 2 else "0px")]
    if k == "gap":
        p = v.split()
        return [("row-gap", p[0]), ("column-gap", p[-1])]
    if k == "overflow":
        return [("overflow-x", v)]
    if k == "list-style":
        return [("list-style-type", v)]
    return [(k, v)]


UA = Css(["""
html,body,div,p,h1,h2,h3,h4,ul,ol,section,article,main,nav,header,footer,details,summary,figure,figcaption,form,hr,dl,dd,dt,pre,blockquote{display:block}
li{display:list-item}table{display:table;border-collapse:separate;border-spacing:2px;line-height:inherit}thead,tbody{display:table-row-group}tr{display:table-row}td,th{display:table-cell;padding:1px;vertical-align:middle}
p,ul,ol,dl{margin:1em 0}ul,ol{padding-left:40px;list-style-type:disc}ol{list-style-type:decimal}ul ul{list-style-type:circle;margin:0}figure{margin:1em 40px}
h1{font-size:2em;margin:.67em 0}h2{font-size:1.5em;margin:.83em 0}h3{font-size:1.17em;margin:1em 0}h4{margin:1.33em 0}h1,h2,h3,h4,b,strong,th{font-weight:700}th{text-align:center}
em,i{font-style:italic}code,kbd,pre{font-family:monospace;font-size:13px}pre{white-space:pre}small{font-size:.8333em}sub{vertical-align:sub;font-size:.8333em}sup{vertical-align:super;font-size:.8333em}
button,input,select{display:inline-block;text-align:center;font-size:13.33px;line-height:normal;font-weight:400;color:var(--ink);letter-spacing:0;text-transform:none}input{text-align:left}
mark{background-color:#FFFF00;color:#000000}u{text-decoration:underline}s,del{text-decoration:line-through}img,svg{display:inline-block}hr{border-top:1px solid #8A8A8A}dd{margin-left:40px}
"""])
LABELS = {"navlink", "part-label", "part-divider", "kicker", "label", "ans-label", "btn"}
INHERIT = {"color", "font-family", "font-size", "font-weight", "font-style", "line-height", "letter-spacing", "text-transform", "text-align", "white-space",
           "list-style-type", "overflow-wrap", "border-collapse", "visibility", "fill", "stroke", "stroke-width", "text-anchor", "stroke-linecap", "stroke-linejoin",
           "stroke-dasharray", "marker-end", "marker-start", "fill-opacity", "stroke-opacity", "paint-order", "border-spacing"}
# known, and safe to leave out of the app
IGNORED = re.compile(r"^(-webkit-.*|-moz-.*|transition.*|animation.*|cursor|box-sizing|z-index|scroll-.*|overscroll.*|content|counter-.*|font-variant.*|font-feature-.*|color-scheme|"
                     r"outline.*|user-select|pointer-events|tab-size|resize|appearance|page-break.*|break-.*|hyphens|text-wrap|transform|filter|clip-path|content-visibility|"
                     r"overflow-y|text-underline-offset|text-decoration-.*|text-size-adjust|touch-action|will-change|backdrop-filter|word-break|contain.*|text-rendering|print-color-adjust|caption-side|table-layout|"
                     r"object-fit|aspect-ratio|height|max-height|order|opacity|text-overflow|align-content|place-items|justify-items|accent-color|stroke-.*|paint-order|marker-.*|text-anchor|dominant-baseline|fill.*|stroke|quotes|orphans|widows|inset.*|isolation|mix-blend-mode|background-.*)$")
USED = set("""display position top right bottom left margin-top margin-right margin-bottom margin-left padding-top padding-right padding-bottom padding-left width min-width max-width height
min-height border-radius background-color color font-family font-size font-weight font-style line-height letter-spacing text-transform text-align white-space vertical-align text-decoration
flex-direction flex-wrap flex-grow flex-shrink flex-basis justify-content align-items align-self row-gap column-gap grid-template-columns grid-column overflow-x overflow-wrap box-shadow float clear
list-style-type border-collapse border-spacing visibility opacity""".split()) | {f"border-{s}-{x}" for s in SIDES for x in ("width", "style", "color")}


class Styler:
    """Final styles for one of the four cases."""

    def __init__(self, css, dark, phone, err):
        self.css, self.dark, self.phone, self.err, self.vw = css, dark, phone, err, 400 if phone else 1200

    def sub(self, v, var):
        for _ in range(12):
            i = v.find("var(")
            if i < 0:
                return v
            d, j = 1, i + 4
            while d:
                d += {"(": 1, ")": -1}.get(v[j], 0)
                j += 1
            name, _, fb = v[i + 4:j - 1].partition(",")
            name = name.strip()
            r = var.get(name)
            if r is None:
                r = "@" + name[2:] if name[2:] in TOKENS else fb.strip()
            v = v[:i] + r + v[j:]
        return v

    def px(self, v, fs, what=""):
        """Length -> number, or 'p<percent>[+-px]', 'h<vh>', 'a' (auto)."""
        v = v.strip()
        if v in ("auto", "none", "normal", "max-content", "min-content", "fit-content"):
            return "a"
        m = re.fullmatch(r"(-?[\d.]+)(px|em|rem|%|vh|vw|ch|pt|)", v)
        if m:
            n, u = float(m[1]), m[2]
            if u == "%":
                return f"p{n:g}"
            if u == "vh":
                return f"h{n:g}"
            return n * {"px": 1, "": 1, "em": fs, "rem": 16, "vw": self.vw / 100, "ch": fs * .56, "pt": 4 / 3}[u]
        m = re.fullmatch(r"(min|max)\((.+)\)", v)
        if m:
            xs = [self.px(x, fs) for x in split_top(m[2], ",")]
            if all(isinstance(x, (int, float)) for x in xs):
                return {"min": min, "max": max}[m[1]](xs)
            return next(x for x in xs if isinstance(x, (int, float)))
        m = re.fullmatch(r"clamp\((.+)\)", v)
        if m:
            a, b, c = [self.px(x, fs) for x in split_top(m[1], ",")]
            return max(a, min(b, c))
        m = re.fullmatch(r"(?:calc)?\((.+)\)", v)
        if m:
            t = re.fullmatch(r"(.+?)\s+([+-])\s+(.+)", m[1])
            if t:
                a, b = self.px(t[1], fs), self.px(t[3], fs)
                if isinstance(b, (int, float)):
                    b = b if t[2] == "+" else -b
                    return a + b if isinstance(a, (int, float)) else f"{a}{b:+g}"
        self.err(f"length the reader does not know: {what} {v}")
        return 0

    def colour(self, v, cur):
        v = v.strip()
        if v.lower() == "currentcolor":
            return cur
        if v in ("transparent", "none", "inherit", ""):
            return ""
        v = NAMED.get(v.lower(), v)
        if v[0] == "@":
            return v
        m = re.fullmatch(r"#([0-9a-fA-F]{3,8})", v)
        if m:
            h = m[1]
            return "#" + ("".join(c * 2 for c in h) if len(h) < 5 else h).upper()
        m = re.fullmatch(r"rgba?\(([^)]+)\)", v)
        if m:
            p = [float(x) for x in re.split(r"[,\s/]+", m[1].strip())]
            return "#%02X%02X%02X" % tuple(int(x) for x in p[:3]) + ("%02X" % round(p[3] * 255) if len(p) > 3 else "")
        m = re.match(r"color-mix\(in srgb,\s*([^ ,]+)", v)
        if m:
            return self.colour(m[1], cur)
        self.err("colour the reader does not know: " + v)
        return ""

    def declared(self, n, rules, pe=""):
        """Winning raw declarations, as {property: value}."""
        win = {}
        for r in rules:
            if r[3] != pe or not r[5][1 if self.phone else 0] or (r[4] and r[4] != ("dark" if self.dark else "light")):
                continue
            for k, v, imp in r[6]:
                if imp or not win.get(k, (0, 0))[1]:
                    win[k] = (v, imp)
        if n is not None and not pe and n.a.get("style"):
            for d in split_top(n.a["style"], ";"):
                k, c, v = d.partition(":")
                if c:
                    k = k.strip()
                    for a, b in expand(k if k.startswith("--") else k.lower(), v.strip()):
                        if not win.get(a, (0, 0))[1]:
                            win[a] = (b, False)
        return {k: v[0] for k, v in win.items()}

    def compute(self, n, parent, rules, ua, pe=""):
        d = self.declared(None, ua, pe)
        d.update(self.declared(n, rules, pe))
        var = dict(parent["var"])
        for k, v in d.items():
            if k.startswith("--") and not (k[2:] in TOKENS and n is not None and n.tag == "html"):
                var[k] = self.sub(v, var)
        s = {k: v for k, v in parent.items() if k in INHERIT}
        for k, v in d.items():
            if k.startswith("--"):
                continue
            if k not in USED and not IGNORED.match(k):
                self.err(f"CSS the reader cannot draw: {k}: {v}")
                continue
            v = self.sub(v, var).strip()
            if v == "inherit":
                v = parent.get(k)
                if v is None:
                    continue
            elif v in ("initial", "unset"):
                s.pop(k, None)
                continue
            s[k] = v
        # small labels: a theme may set them in the code font (themes.py, _look)
        if n is not None and (n.tag == "th" or LABELS & set(n.cls)) and not re.search("mono|newsreader|georgia", s.get("font-family", "").lower()):
            s["font-family"] = "label"
        pf = parent["fs"]
        fs = s.get("font-size", "16px") if "font-size" in d else None
        s["fs"] = pf if fs is None or fs == parent.get("font-size") and d["font-size"] == "inherit" else self.px(fs, pf, "font-size") if "%" not in fs else pf * float(fs[:-1]) / 100
        if isinstance(s["fs"], str):
            s["fs"] = pf
        s["var"] = var
        if "color" in d:
            s["color"] = self.colour(s["color"], parent["color"]) or parent["color"]
        # a line height given in em or % is passed on as a length, a plain number is not
        lh = s.get("line-height", "normal")
        if "line-height" in d and re.search(r"[a-z%]", lh) and lh != "normal":
            s["line-height"] = f"{s['fs'] * float(lh[:-1]) / 100 if lh.endswith('%') else self.px(lh, s['fs']):g}px"
        if "letter-spacing" in d:
            ls = self.px(s["letter-spacing"], s["fs"])
            s["letter-spacing"] = f"{0 if ls == 'a' else ls:g}px"
        return s

    def tracks(self, v, fs):
        out = []
        for t in split_top(v, " "):
            t = t.strip()
            if not t:
                continue
            m = re.fullmatch(r"repeat\((.+)\)", t)
            if m:
                n, _, r = m[1].partition(",")
                inner = self.tracks(r, fs)
                if n.strip() in ("auto-fit", "auto-fill"):
                    out.append(("e" if n.strip() == "auto-fit" else "m") + (inner[0].split("_")[-1] if "_" in inner[0] else "200"))
                else:
                    out += inner * int(n)
                continue
            m = re.fullmatch(r"minmax\((.+?),(.+)\)", t)
            if m:
                lo = self.px(m[1], fs)
                out.append(f"{m[2].strip()[:-2] if m[2].strip().endswith('fr') else 1}f_{lo:g}")
            elif t.endswith("fr"):
                out.append(f"{float(t[:-2]):g}f")
            elif t in ("auto", "max-content", "min-content"):
                out.append("a")
            else:
                x = self.px(t, fs)
                out.append(x if isinstance(x, str) else f"{x:g}")
        return out

    def pack(self, s, tag):
        """Computed style -> the short text the app reads. Only what differs from its defaults."""
        o, fs = [], s["fs"]
        f = lambda x: x if isinstance(x, str) else f"{round(x, 2):g}"
        put = lambda k, v: o.append(f"{k}={f(v)}")
        disp = s.get("display", "inline")
        names = {"block": "b", "inline": "i", "inline-block": "k", "flex": "f", "inline-flex": "F", "grid": "g", "inline-grid": "G", "table": "t", "table-row-group": "y", "table-row": "r",
                 "table-cell": "c", "list-item": "l", "none": "n", "table-header-group": "y", "contents": "b", "-webkit-box": "b"}
        if disp not in names:
            self.err("display the reader cannot draw: " + disp)
        put("d", names.get(disp, "b"))
        pos = s.get("position", "static")
        if pos in ("absolute", "fixed"):
            put("ps", "a")
            for k, c in zip(SIDES, "trbl"):
                if s.get(k, "auto") != "auto":
                    put("o" + c, self.px(s[k], fs))
        elif pos == "relative":
            put("ps", "r")
        for p, c in (("margin", "m"), ("padding", "p")):
            for k, e in zip(SIDES, "trbl"):
                v = self.px(s.get(f"{p}-{k}", "0"), fs)
                if v != 0:
                    put(c + e, v)
        for k, c in (("width", "w"), ("min-width", "wn"), ("max-width", "wx"), ("height", "h"), ("min-height", "hn")):
            v = self.px(s.get(k, "auto"), fs, k)
            if v != "a" and not (k == "min-height" and v == 0):    # min-width: 0 matters to flex items
                put(c, v)
        for k, e in zip(SIDES, "trbl"):
            if s.get(f"border-{k}-style", "none") != "none":
                w, c = self.px(s.get(f"border-{k}-width", "3px"), fs), self.colour(s.get(f"border-{k}-color", "currentcolor"), s["color"])
                if w and c:
                    put("b" + e, w)
                    put("c" + e, c)
                    if s[f"border-{k}-style"] in ("dashed", "dotted"):
                        put("bd", 1)
        bg = self.colour(s.get("background-color", ""), s["color"])
        if bg:
            put("bg", bg)
        r = split_top(s.get("border-radius", "0"), " ")[0]
        r = self.px(r, fs)
        if r != 0:
            put("rd", 999 if isinstance(r, str) else r)
        put("fg", s["color"])
        fam = s.get("font-family", "serif").lower()
        ff = "m" if "mono" in fam else "h" if "newsreader" in fam or "georgia" in fam else "l" if fam == "label" else "s"
        put("ff", ff)
        put("fs", fs)
        w = {"bold": "700", "normal": "400", "bolder": "700"}.get(s.get("font-weight", "400"), s.get("font-weight", "400"))
        put("fw", w)
        if s.get("font-style", "normal") != "normal":
            put("fi", 1)
        lh = s.get("line-height", "normal")
        put("lh", fs * 1.21 if lh == "normal" else self.px(lh, fs) if lh.endswith("px") else float(lh) * fs)
        ls = float(s.get("letter-spacing", "0px")[:-2] or 0)
        if ls:
            put("ls", ls)
        tt = s.get("text-transform", "none")
        if tt != "none":
            put("tt", tt[0])
        ta = s.get("text-align", "left")
        if ta not in ("left", "start"):
            put("ta", ta[0])
        ws = s.get("white-space", "normal")
        if ws != "normal":
            put("ws", {"pre": "p", "pre-wrap": "w", "nowrap": "n", "pre-line": "w", "break-spaces": "w"}[ws])
        va = s.get("vertical-align", "baseline")
        if va != "baseline":
            put("va", {"middle": "m", "top": "t", "bottom": "b", "sub": "s", "super": "p", "text-bottom": "b", "text-top": "t"}.get(va) or self.px(va, fs))
        td = s.get("text-decoration", "none").split(" ")[0]
        if td != "none":
            put("td", {"underline": "u", "overline": "o", "line-through": "l"}[td])
        if disp in ("flex", "inline-flex"):
            if s.get("flex-direction", "row").startswith("column"):
                put("fd", "c")
            if s.get("flex-wrap", "nowrap") == "wrap":
                put("fr", 1)
        for k, c, df in (("flex-grow", "gg", "0"), ("flex-shrink", "gs", "1")):
            if s.get(k, df) != df:
                put(c, float(s[k]))
        fb = self.px(s.get("flex-basis", "auto"), fs)
        if fb != "a":
            put("gb", fb)
        for k, c in (("justify-content", "jc"), ("align-items", "ai"), ("align-self", "as")):
            v = s.get(k, "normal")
            if v not in ("normal", "auto", "stretch"):
                put(c, {"flex-start": "s", "start": "s", "flex-end": "e", "end": "e", "center": "c", "space-between": "b", "baseline": "l", "space-around": "c", "left": "s", "space-evenly": "c"}[v])
        for k, c in (("row-gap", "gr"), ("column-gap", "gc")):
            v = self.px(s.get(k, "0"), fs)
            if v not in (0, "a"):
                put(c, v)
        if disp in ("grid", "inline-grid") and s.get("grid-template-columns", "none") != "none":
            put("gt", ",".join(self.tracks(s["grid-template-columns"], fs)))
        if s.get("grid-column"):
            g = s["grid-column"]
            put("gp", "all" if "-1" in g else re.match(r"\d+", g)[0] if re.match(r"\d+", g) else "s" + re.search(r"\d+", g)[0])
        ox = s.get("overflow-x", "visible")
        if ox != "visible":
            put("ox", "h" if ox.startswith(("hidden", "clip")) else "s")
        if s.get("overflow-wrap", "normal") != "normal":
            put("ow", 1)
        if s.get("box-shadow", "none") not in ("none", ""):
            put("sh", 1)
        if s.get("float", "none") != "none":
            put("fl", s["float"][0])
        if tag == "table" and s.get("border-collapse") != "collapse":
            put("sp", self.px(split_top(s.get("border-spacing", "0"), " ")[0], fs))
        if s.get("visibility") == "hidden" or (pos == "absolute" and s.get("width") == s.get("height") == "1px"):   # for screen readers only
            put("d", "n")
        return ";".join(o)


# ---------------------------------------------------------------- diagrams: everything becomes polygons, lines and text
def mat(t):
    m = (1, 0, 0, 1, 0, 0)
    for name, args in re.findall(r"(\w+)\(([^)]*)\)", t or ""):
        v = [float(x) for x in re.split(r"[,\s]+", args.strip())]
        if name == "translate":
            b = (1, 0, 0, 1, v[0], v[1] if len(v) > 1 else 0)
        elif name == "scale":
            b = (v[0], 0, 0, v[-1], 0, 0)
        elif name == "rotate":
            c, s = math.cos(math.radians(v[0])), math.sin(math.radians(v[0]))
            x, y = (v[1], v[2]) if len(v) > 2 else (0, 0)
            b = (c, s, -s, c, x - c * x + s * y, y - s * x - c * y)
        elif name == "matrix":
            b = tuple(v)
        else:
            raise ValueError("transform " + name)
        m = mul(m, b)
    return m


def mul(m, b):
    return (m[0] * b[0] + m[2] * b[1], m[1] * b[0] + m[3] * b[1], m[0] * b[2] + m[2] * b[3], m[1] * b[2] + m[3] * b[3],
            m[0] * b[4] + m[2] * b[5] + m[4], m[1] * b[4] + m[3] * b[5] + m[5])


def app(m, p):
    return (m[0] * p[0] + m[2] * p[1] + m[4], m[1] * p[0] + m[3] * p[1] + m[5])


def bez(p0, p1, p2, p3):
    d = math.dist(p0, p1) + math.dist(p1, p2) + math.dist(p2, p3)
    n = max(3, min(40, int(math.sqrt(d) * 1.6)))
    return [tuple((1 - t) ** 3 * a + 3 * (1 - t) ** 2 * t * b + 3 * (1 - t) * t * t * c + t ** 3 * e for a, b, c, e in zip(p0, p1, p2, p3)) for t in (i / n for i in range(1, n + 1))]


def arc(p, rx, ry, phi, large, sweep, q):
    if rx == 0 or ry == 0 or p == q:
        return [q]
    rx, ry, ph = abs(rx), abs(ry), math.radians(phi)
    c, s = math.cos(ph), math.sin(ph)
    dx, dy = (p[0] - q[0]) / 2, (p[1] - q[1]) / 2
    x, y = c * dx + s * dy, -s * dx + c * dy
    k = x * x / rx / rx + y * y / ry / ry
    if k > 1:
        rx, ry = rx * math.sqrt(k), ry * math.sqrt(k)
    den = rx * rx * y * y + ry * ry * x * x
    f = math.sqrt(max(0, (rx * rx * ry * ry - den) / den)) * (-1 if large == sweep else 1)
    cx, cy = f * rx * y / ry, -f * ry * x / rx
    a0 = math.atan2((y - cy) / ry, (x - cx) / rx)
    a1 = math.atan2((-y - cy) / ry, (-x - cx) / rx) - a0
    if sweep and a1 < 0:
        a1 += 2 * math.pi
    if not sweep and a1 > 0:
        a1 -= 2 * math.pi
    ox, oy = c * cx - s * cy + (p[0] + q[0]) / 2, s * cx + c * cy + (p[1] + q[1]) / 2
    n = max(3, int(abs(a1) * math.sqrt(max(rx, ry)) * 1.4) + 1)
    out = []
    for i in range(1, n + 1):
        t = a0 + a1 * i / n
        u, v = rx * math.cos(t), ry * math.sin(t)
        out.append((c * u - s * v + ox, s * u + c * v + oy))
    return out


def path(d):
    """-> [(points, closed)]"""
    tk = re.findall(r"[a-zA-Z]|-?(?:\d+\.?\d*|\.\d+)(?:e-?\d+)?", d)
    i, cur, start, subs, pts, cmd, last = 0, (0, 0), (0, 0), [], [], "", None
    need = dict(M=2, L=2, H=1, V=1, C=6, S=4, Q=4, T=2, A=7, Z=0)
    while i < len(tk):
        if tk[i].isalpha():
            cmd = tk[i]
            i += 1
        C = cmd.upper()
        if C == "Z":
            if pts:
                subs.append((pts, True))
            pts, cur = [], start
            continue
        if C == "A":     # flags may be written without spaces
            j, raw = i, []
            while len(raw) < 7:
                t = tk[j]
                if len(raw) in (3, 4) and len(t) > 1 and t[0] in "01":
                    tk[j:j + 1] = [t[0], t[1:]]
                    t = t[0]
                raw.append(t)
                j += 1
        v = [float(x) for x in tk[i:i + need[C]]]
        i += need[C]
        rel = cur if cmd.islower() else (0, 0)
        P = lambda k: (v[k] + rel[0], v[k + 1] + rel[1])
        if C != "M" and not pts:
            pts = [cur]
        if C == "M":
            if pts:
                subs.append((pts, False))
            cur = start = P(0)
            pts, cmd = [cur], "l" if cmd == "m" else "L"
        elif C == "L":
            cur = P(0)
            pts.append(cur)
        elif C == "H":
            cur = (v[0] + rel[0], cur[1])
            pts.append(cur)
        elif C == "V":
            cur = (cur[0], v[0] + rel[1])
            pts.append(cur)
        elif C in "CS":
            c1 = P(0) if C == "C" else (2 * cur[0] - last[0], 2 * cur[1] - last[1]) if last else cur
            c2, e = (P(2), P(4)) if C == "C" else (P(0), P(2))
            pts += bez(cur, c1, c2, e)
            cur, last = e, c2
            continue
        elif C in "QT":
            q = P(0) if C == "Q" else (2 * cur[0] - last[0], 2 * cur[1] - last[1]) if last else cur
            e = P(2) if C == "Q" else P(0)
            pts += bez(cur, tuple(a + 2 / 3 * (b - a) for a, b in zip(cur, q)), tuple(a + 2 / 3 * (b - a) for a, b in zip(e, q)), e)
            cur, last = e, q
            continue
        elif C == "A":
            e = P(5)
            pts += arc(cur, v[0], v[1], v[2], v[3] != 0, v[4] != 0, e)
            cur = e
        last = None
    if pts:
        subs.append((pts, False))
    return subs


def dashes(pts, closed, pat):
    if closed:
        pts = pts + [pts[0]]
    if len(pat) % 2:
        pat = pat * 2
    out, cur, k, left, on = [], [pts[0]], 0, pat[0], True
    for a, b in zip(pts, pts[1:]):
        L, at = math.dist(a, b), 0
        while L - at > left:
            at += left
            p = (a[0] + (b[0] - a[0]) * at / L, a[1] + (b[1] - a[1]) * at / L)
            if on:
                out.append(cur + [p])
            on, k = not on, (k + 1) % len(pat)
            cur, left = [p], pat[k]
        left -= L - at
        cur.append(b)
    if on and len(cur) > 1:
        out.append(cur)
    return [(p, False) for p in out]


SVG_PROPS = ("fill", "stroke", "stroke-width", "font-size", "font-family", "font-weight", "font-style", "text-anchor", "stroke-dasharray", "stroke-linecap",
             "stroke-linejoin", "marker-end", "marker-start", "fill-opacity", "stroke-opacity", "opacity", "paint-order", "letter-spacing")


class Svg:
    def __init__(self, node, css, base, err):
        self.css, self.err, self.out, self.marks = css, err, [], {}
        self.texts = 0
        for n in node.walk():
            if n.tag == "marker":
                self.marks[n.a.get("id", "")] = n
        vb = [float(x) for x in re.split(r"[,\s]+", node.a["viewbox"].strip())] if node.a.get("viewbox") else [0, 0, float(node.a["width"].replace("px", "")), float(node.a["height"].replace("px", ""))]
        self.w, self.h = vb[2], vb[3]
        s = {"fill": "#000000", "stroke": "none", "stroke-width": "1", "font-size": str(base["fs"]), "font-family": base.get("font-family", ""), "font-weight": base.get("font-weight", "400"), "cur": base["color"],
             "fs": base["fs"]}
        self.kids(node, self.props(node, s), (1, 0, 0, 1, -vb[0], -vb[1]))

    def props(self, n, up):
        s = {k: v for k, v in up.items() if k not in ("opacity",)}
        for k in SVG_PROPS:
            if k in n.a:
                s[k] = n.a[k].strip()
        for r in self.css.rules(n):
            if not r[3] and not r[4] and r[5][0]:
                for k, v, _ in r[6]:
                    if k in SVG_PROPS:
                        s[k] = v
        for d in split_top(n.a.get("style", ""), ";"):
            k, c, v = d.partition(":")
            if c and k.strip() in SVG_PROPS:
                s[k.strip()] = v.strip()
        m = re.fullmatch(r"([\d.]+)(px|em|%)?", str(s["font-size"]))
        if "font-size" in s and m and s["font-size"] != up.get("font-size"):
            s["fs"] = float(m[1]) * (up["fs"] if m[2] == "em" else up["fs"] / 100 if m[2] == "%" else 1)
        s["op"] = up.get("op", 1) * float(s.get("opacity", 1))
        return s

    def col(self, v, s, which):
        v = v.strip()
        if v in ("none", "transparent", ""):
            return ""
        if v.lower() in ("currentcolor", "context-stroke", "context-fill"):
            c = s["cur"]
        elif v.startswith("var("):
            c = "@" + v[6:].split(",")[0].rstrip(") ")
            if c[1:] not in TOKENS:
                self.err("diagram colour " + v)
        elif v.startswith("url("):
            self.err("diagram uses a gradient or pattern: " + v)
            return ""
        else:
            v = NAMED.get(v.lower(), v).upper()
            c = "@" + SVG_MAP[v] if v in SVG_MAP else v if len(v) == 7 else "#" + "".join(x * 2 for x in v[1:4])
        op = s["op"] * float(s.get(which + "-opacity", 1))
        return c if op > .995 else f"{c}~{round(op * 255)}"

    def kids(self, n, s, m):
        for k in n.kids:
            if isinstance(k, Node):
                self.draw(k, s, m)

    def draw(self, n, up, m):
        t = n.tag
        if t in ("defs", "marker", "title", "desc", "style"):
            return
        s = self.props(n, up)
        if n.a.get("transform"):
            m = mul(m, mat(n.a["transform"]))
        g = lambda k, d=0.0: float((n.a.get(k) or str(d)).replace("px", ""))
        if t in ("g", "a", "svg"):
            return self.kids(n, s, m)
        if t == "text":
            return self.text(n, s, m)
        if t == "rect":
            x, y, w, h = g("x"), g("y"), g("width"), g("height")
            r = min(g("rx", g("ry")), w / 2, h / 2)
            if r > 0:
                subs = path(f"M{x + r} {y}H{x + w - r}A{r} {r} 0 0 1 {x + w} {y + r}V{y + h - r}A{r} {r} 0 0 1 {x + w - r} {y + h}H{x + r}A{r} {r} 0 0 1 {x} {y + h - r}V{y + r}A{r} {r} 0 0 1 {x + r} {y}Z")
            else:
                subs = [([(x, y), (x + w, y), (x + w, y + h), (x, y + h)], True)]
        elif t in ("circle", "ellipse"):
            rx, ry = (g("r"), g("r")) if t == "circle" else (g("rx"), g("ry"))
            k = max(12, int(math.sqrt(max(rx, ry)) * 9))
            subs = [([(g("cx") + rx * math.cos(2 * math.pi * i / k), g("cy") + ry * math.sin(2 * math.pi * i / k)) for i in range(k)], True)]
        elif t == "line":
            subs = [([(g("x1"), g("y1")), (g("x2"), g("y2"))], False)]
        elif t in ("polyline", "polygon"):
            v = [float(x) for x in re.findall(r"-?[\d.]+(?:e-?\d+)?", n.a.get("points", ""))]
            subs = [(list(zip(v[::2], v[1::2])), t == "polygon")] if v else []
        elif t == "path":
            subs = path(n.a.get("d", ""))
        else:
            return self.err(f"diagram element the reader cannot draw: <{t}>")
        self.shape(subs, s, m, t != "line")
        for which in ("marker-start", "marker-end"):
            r = re.match(r"url\(['\"]?#([^)'\"]+)", s.get(which, ""))
            if r and subs and t != "rect":
                self.marker(self.marks.get(r[1]), subs, which, s, m)

    def fmt(self, subs, m):
        return "|".join(("z" if c else "") + ",".join(f"{round(v, 2):g}" for p in pts for v in app(m, p)) for pts, c in subs if pts)

    def shape(self, subs, s, m, fillable):
        k = math.sqrt(abs(m[0] * m[3] - m[1] * m[2]))
        f = self.col(s.get("fill", ""), s, "fill") if fillable else ""
        if f:
            p = self.fmt([x for x in subs if len(x[0]) > 2], m)
            if p:
                self.out.append(f"P\t{f}\t{p}")
        st, w = self.col(s.get("stroke", "none"), s, "stroke"), float(str(s.get("stroke-width", 1)).replace("px", "")) * k
        if st and w > 0:
            da = s.get("stroke-dasharray", "none")
            if da not in ("none", "", "0"):
                pat = [float(x) for x in re.split(r"[,\s]+", da.strip())]
                if sum(pat) > 0:
                    subs = [y for x in subs if len(x[0]) > 1 for y in dashes(x[0], x[1], pat)]
            p = self.fmt(subs, m)
            if p:
                self.out.append(f"L\t{st}\t{round(w, 2):g}\t{'r' if s.get('stroke-linecap') == 'round' else 'b'}\t{p}")

    def marker(self, mk, subs, which, s, m):
        if mk is None:
            return self.err("diagram arrow without its marker")
        pts = subs[-1][0] + ([subs[-1][0][0]] if subs[-1][1] else []) if which == "marker-end" else subs[0][0]
        pts = [p for i, p in enumerate(pts) if not i or math.dist(p, pts[i - 1]) > 1e-6]
        if len(pts) < 2:
            return
        if which == "marker-end":
            at, d = pts[-1], (pts[-1][0] - pts[-2][0], pts[-1][1] - pts[-2][1])
        else:
            at, d = pts[0], (pts[1][0] - pts[0][0], pts[1][1] - pts[0][1])
        o = mk.a.get("orient", "0")
        ang = math.degrees(math.atan2(d[1], d[0])) + (180 if o == "auto-start-reverse" and which == "marker-start" else 0) if o.startswith("auto") else float(o)
        mw, mh = float(mk.a.get("markerwidth", 3)), float(mk.a.get("markerheight", 3))
        u = 1 if mk.a.get("markerunits") == "userSpaceOnUse" else float(str(s.get("stroke-width", 1)).replace("px", ""))
        k = u
        if mk.a.get("viewbox"):
            vb = [float(x) for x in re.split(r"[,\s]+", mk.a["viewbox"].strip())]
            k = u * min(mw / vb[2], mh / vb[3])
        mm = mul(mul(mul(m, mat(f"translate({at[0]},{at[1]}) rotate({ang})")), mat(f"scale({k})")), mat(f"translate({-float(mk.a.get('refx', 0))},{-float(mk.a.get('refy', 0))})"))
        base = {"fill": "#000000", "stroke": "none", "stroke-width": "1", "font-size": "16", "fs": 16, "font-family": "", "cur": self.col(s.get("stroke", ""), s, "stroke").split("~")[0] or "@ink", "op": 1}
        self.kids(mk, self.props(mk, base), mm)

    def text(self, n, s, m):
        k, rot = math.sqrt(abs(m[0] * m[3] - m[1] * m[2])), round(math.degrees(math.atan2(m[1], m[0])))
        if rot not in (0, -90, 90):
            self.err(f"diagram text turned by {rot} degrees")
        chunks, cur = [], None

        def run(text, st, dx, dy):
            fam = str(st.get("font-family", "")).lower()
            w = {"bold": "700", "normal": "400"}.get(str(st.get("font-weight", "400")), str(st.get("font-weight", "400")))
            halo = self.col(st.get("stroke", "none"), st, "stroke")
            cur[3].append("\t".join(["r", f"{round(dx * k, 2):g}", f"{round(dy * k, 2):g}", f"{round(st['fs'] * k, 2):g}", w, "m" if "mono" in fam else "h" if "newsreader" in fam else "s",
                                     "1" if st.get("font-style") == "italic" else "0", self.col(st.get("fill", ""), st, "fill") or "@ink",
                                     f"{halo}:{float(st.get('stroke-width', 1)) * k:g}" if halo else "-", esc(text)]))

        def go(e, st, dx, dy, top):
            nonlocal cur
            num = lambda key: float(re.match(r"\s*(-?[\d.]+)", e.a[key])[1]) * (st["fs"] if e.a[key].strip().endswith("em") else 1) if e.a.get(key) else None
            x, y = num("x"), num("y")
            if top or x is not None or (y is not None and cur is None):
                px, py = app(m, (x or 0, y if y is not None else cur[5] if cur else 0))
                cur = [px, py, st.get("text-anchor", "start"), [], x or 0, y if y is not None else cur[5] if cur else 0]
                chunks.append(cur)
                dx = 0
            dx, dy = dx + (num("dx") or 0), dy + (num("dy") or 0)
            if x is not None and not top:
                cur[1] += 0
            for c in e.kids:
                if isinstance(c, str):
                    t = re.sub(r"\s+", " ", c)
                    if t.strip() or (t and cur[3]):
                        run(t, st, dx, dy)
                        dx = dy = 0
                elif c.tag == "tspan":
                    dx, dy = go(c, self.props(c, st), dx, dy, False)
                elif c.tag not in ("title", "desc"):
                    self.err(f"diagram text contains <{c.tag}>")
            return dx, dy
        go(n, s, 0, 0, True)
        for c in chunks:
            if c[3]:
                self.texts += 1
                self.out.append(f"t\t{round(c[0], 2):g}\t{round(c[1], 2):g}\t{ {'start': 's', 'middle': 'm', 'end': 'e'}[c[2]]}\t{rot}")
                self.out += c[3]


def esc(s):
    return s.replace("\\", "\\\\").replace("\n", "\\n").replace("\t", "\\t").replace("\r", "")


# ---------------------------------------------------------------- one page
class Page:
    def __init__(self, src, path_, site_url, pages, css_cache, err):
        self.path, self.url, self.pages, self.images = path_, site_url, pages, {}
        self.err = lambda m: err(f"reader {path_ or 'home'}: {m}")
        self.head, self.styles, self.quads, self.body = [], {}, {}, []
        doc = Tree(src).root
        self.html = doc.find(lambda n: n.tag == "html")
        self.bodyel = self.html.find(lambda n: n.tag == "body")
        sheets = [n.text() for n in doc.walk() if n.tag == "style" and not self.inside(n, "noscript")]
        key = hashlib.sha256("\0".join(sheets).encode()).hexdigest()
        if key not in css_cache:
            css_cache[key] = Css(sheets)
        self.css = css_cache[key]
        self.cases = [Styler(self.css, d, p, self.err) for p in (False, True) for d in (False, True)]
        self.script = "\n".join(n.text() for n in doc.walk() if n.tag == "script")
        t = doc.find(lambda n: n.tag == "title")
        self.fact("title", re.sub(r"\s+", " ", t.text()).strip() if t else "")
        self.fact("path", path_)
        self.tables = self.figs = 0
        self.shown = []
        self.prepare()
        number(self.html)
        for n in self.html.walk():
            n.memo = {}
        self.emit_all()

    @staticmethod
    def inside(n, tag):
        while n:
            if n.tag == tag:
                return True
            n = n.up
        return False

    def fact(self, k, v):
        self.head.append(f"H\t{k}\t{esc(v)}")

    def by_id(self, i):
        return self.html.find(lambda n: n.a.get("id") == i)

    # what the page's own JavaScript adds or changes
    def prepare(self):
        B = self.bodyel
        m = re.search(r"window\.ASKAI_CTX=\{(.*?)\};", self.script)
        ask = {}
        if m:
            ask = dict(re.findall(r'(\w+):"((?:[^"\\]|\\.)*)"', m[1]))
            for k, v in ask.items():
                self.fact("ask." + k, json.loads(f'"{v}"'))
            self.fact("ask.packs", ",".join(json.loads(re.search(r"packs:(\[.*?\])", m[1])[1])))
        v = re.search(r"window\.VIDEOS=(.*?);\n", self.script)
        vids = json.loads(v[1].replace("<\\/", "</")) if v and v[1] != "null" else []
        mk = lambda cls, act, text, **a: self._btn(cls, act, text, a)
        for i, x in enumerate(vids):
            s = self.by_id(x["s"])
            if not s:
                continue
            at = s.find(lambda n: "section-head" in n.cls) or s.find(lambda n: "meta" in n.cls) if not x.get("h") else s.find(lambda n: n.tag == "h2" and re.sub(r"\s+", " ", n.text()).strip() == x["h"])
            if at:
                at.add(mk("askai-btn vid-btn", "vid", "▶ " + ("Revision videos " if x["s"] == "index" else "Videos ") + str(len(x["v"])), n=str(i)))
                for y in x["v"]:          # [video id, title, channel, length, kind, note, start second]
                    self.head.append("\t".join(["V", str(i), esc(y[1]), f"https://www.youtube.com/watch?v={y[0]}" + (f"&t={y[6]}s" if len(y) > 6 and y[6] else ""),
                                                esc(y[2]), y[3], esc(y[5] if len(y) > 5 else "")]))
        if "true)[].forEach.call(document.querySelectorAll('section.section[id]')" in self.script:
            for s in [n for n in B.walk() if n.tag == "section" and "section" in n.cls and n.a.get("id")]:
                tag = s.find(lambda n: "tag" in n.cls and n.up and "section-head" in n.up.cls)
                if re.search("MAP", tag.text() if tag else "", re.I) or s.a["id"] == "index":
                    continue
                h = s.find(lambda n: "section-head" in n.cls)
                if h:
                    h.add(mk("askai-btn", "ask", "✦ Ask AI"))
                for n in list(s.walk()):
                    if n.tag == "h2" and not self.anc(n, "qbox"):
                        n.add(mk("askai-btn", "ask", "✦ Ask AI"))
                    elif "qmeta" in n.cls and self.anc(n, "qbox"):
                        i = next((i for i, k in enumerate(n.kids) if isinstance(k, Node) and "marks" in k.cls), None)
                        n.add(mk("askai-btn", "ask", "✦ Ask AI"), i)
        su = self.by_id("sideUnit")        # the progress bar shows only when a page has numbered topics
        if su and any(re.match(r"\s*\d", n.text()) for n in B.walk() if "tag" in n.cls and n.up and "section-head" in n.up.cls):
            su.cls.add("has-topics")
        for n in list(B.walk()):
            t = n.tag
            if t in DROP or t == "dialog" or "getapp" in n.cls or n.a.get("id") in ("results", "sdOpen_") or n.a.get("role") == "progressbar" and False:
                self.cut(n)
            elif t == "a" and "download" in n.a:
                self.cut(n)
            elif t == "input":
                n.x["act"] = "find"
                n.kids = [n.a.get("placeholder", "")]
            elif t == "select" and n.a.get("id") == "studyPick":
                for o in n.walk():
                    if o.tag == "option":
                        self.head.append(f"O\t{esc(o.text())}\t{self.link(o.a['value'])}")
                n.tag, n.cls, n.a = "button", {"pick-btn"}, {"class": "pick-btn"}
                n.kids, n.x["act"] = ["Choose what to study, then copy the prompt"], "study"
            elif n.a.get("id") == "studyCopy" or t == "p" and "small" in n.cls and self.anc(n, "study"):
                self.cut(n)
            elif "ans-toggle" in n.cls:
                n.x["act"], n.x["ctl"] = "toggle", n.a.get("aria-controls", "")
                n.kids = [("Show answer ▾", "Hide answer ▴")]
            elif "extra-toggle" in n.cls:
                n.x["act"], n.x["ctl"] = "toggle", n.a.get("aria-controls", "")
                n.kids = [("Show", "Hide")]
            elif n.a.get("id") == "themeToggle":
                n.x["act"] = "theme"
                n.kids = ["◐ Theme"]
            elif n.a.get("id") == "sideHide":
                n.x["act"] = "side"
            elif "data-unit-search" in n.a:
                n.x["act"] = "search"
            elif n.a.get("id") == "answersToggle":
                n.x["act"] = "answers"
            elif n.a.get("id") == "sdOpen":
                n.x["act"] = "suggest"
            elif t == "summary":
                n.x["act"] = "fold"
        self.ask = ask

    @staticmethod
    def _btn(cls, act, text, a):
        n = Node("button", {"class": cls})
        n.kids, n.x = [text], {"act": act, **a}
        return n

    @staticmethod
    def cut(n):
        if n.up and n in n.up.kids:
            n.up.kids.remove(n)

    @staticmethod
    def anc(n, cls):
        n = n.up
        while n:
            if cls in n.cls:
                return n
            n = n.up
        return None

    def link(self, h):
        """Pages the app has -> '/path/#id'; everything else -> a web address."""
        if re.match(r"[a-z]+:", h) and not h.startswith(self.url):
            return h
        full = urljoin(f"{self.url}/{self.path}", h)
        p, _, frag = full[len(self.url) + 1:].partition("#")
        p = re.sub(r"index\.html$", "", p)
        return f"/{p}" + (f"#{frag}" if frag else "") if p in self.pages and full.startswith(self.url) else full

    def style(self, comp, tag):
        ids = []
        for st, c in zip(self.cases, comp):
            s = st.pack(c, tag)
            ids.append(self.styles.setdefault(s, len(self.styles)))
        return self.quads.setdefault(tuple(ids), len(self.quads))

    def emit_all(self):
        base = {"fs": 16, "color": "@ink", "var": {}, "font-family": "Inter"}
        comp = [base] * 4
        for n in (self.html, self.bodyel):
            r, u = self.css.rules(n), UA.rules(n)
            comp = [st.compute(n, c, r, u) for st, c in zip(self.cases, comp)]
        self.rootcomp = comp
        shell = self.bodyel.find(lambda n: "shell" in n.cls)
        panes = [("theme", self.by_id("themeToggle")), ("bar", self.bodyel.find(lambda n: "sitebar" in n.cls))]
        if shell:
            sr, su = self.css.rules(shell), UA.rules(shell)
            inner = [st.compute(shell, c, sr, su) for st, c in zip(self.cases, comp)]
            side = shell.find(lambda n: n.tag == "nav" and "sidebar" in n.cls)
            main = shell.find(lambda n: n.tag == "main" or "main" in n.cls)
            panes += [("side", side), ("main", main)]
        else:
            inner = comp
            panes.append(("main", self.bodyel.find(lambda n: "wrap" in n.cls)))
        for name, n in panes:
            if n is None:
                if name == "main":
                    self.err("no main part found")
                continue
            self.body.append("R\t" + name)
            self.element(n, inner if n.up is shell else comp)

    def element(self, n, up):
        r, u = self.css.rules(n), UA.rules(n)
        comp = [st.compute(n, c, r, u) for st, c in zip(self.cases, up)]
        if all(c.get("display") == "none" for c in comp):
            return
        if n.tag == "svg" and "viewbox" not in n.a and "width" not in n.a:
            return
        at = []
        x = dict(n.x)
        if n.a.get("id"):
            at.append("id=" + n.a["id"])
        if n.tag == "a" and n.a.get("href"):
            x["href"] = self.link(n.a["href"])
        x.update(n.x)
        if "hidden" in n.a:
            at.append("hid=1")
        if n.tag in ("details", "summary", "td", "th", "h1", "h2", "h3", "section", "table", "li", "p", "tr", "br", "sup", "sub"):
            at.append("t=" + n.tag)
        for c in ("qbox", "ans", "svg-wrap", "cap", "qmeta", "qsrc", "ov", "navlink", "side-fill", "side-unit-row", "section-head", "tag", "backtotop", "formula-block", "section-sub", "callout", "card", "label", "qtext"):
            if c in n.cls:
                at.append("c=" + c)
                break
        if n.tag in ("td", "th"):
            for k in ("colspan", "rowspan"):
                if n.a.get(k, "1") != "1":
                    at.append(f"{k[0]}s={n.a[k]}")
        for k, v in x.items():
            at.append(f"{k}={esc(str(v))}")
        q = self.style(comp, n.tag)
        if n.tag == "li" and any(c.get("display") == "list-item" and c.get("list-style-type", "none") != "none" for c in comp):
            ty = comp[0].get("list-style-type", "disc")
            lis = [k for k in n.up.els() if k.tag == "li"]
            i = lis.index(n) + int(n.up.a.get("start") or 1)
            if n.a.get("value"):
                i = int(n.a["value"])
            mk = {"disc": "•", "circle": "◦", "square": "▪"}.get(ty) or {"decimal": f"{i}.", "lower-alpha": f"{chr(96 + i)}.", "upper-alpha": f"{chr(64 + i)}.", "lower-roman": "i ii iii iv v vi vii viii ix x".split()[min(i, 10) - 1] + "."}.get(ty)
            if mk is None:
                self.err("list style " + ty)
            at.append("mk=" + (mk or "•"))
        if n.tag == "table":
            self.tables += 1
        if n.tag == "svg":
            g = Svg(n, self.css, comp[0], self.err)
            self.figs += 1
            w = re.match(r"[\d.]+", n.a.get("width", "")) if "%" not in n.a.get("width", "") else None
            self.body.append("\t".join(["G", str(q), f"{g.w:g}", f"{g.h:g}", w[0] if w else "0", esc(n.a.get("aria-label", ""))]))
            self.body += g.out
            self.body.append("/G")
            self.shown.append(re.sub(r"\s+", "", "".join(l.rsplit("\t", 1)[1] for l in g.out if l.startswith("r\t")).replace("\\\\", "\\")))
            return
        if n.tag == "img":
            m = re.match(r"data:image/webp;base64,(.+)", n.a.get("src", ""), re.S)
            data, name = None, ""
            if m:
                data = base64.b64decode(m[1])
            else:
                f = os.path.normpath(os.path.join(self.root, self.path, n.a.get("src", "")))
                if os.path.isfile(f):
                    data = open(f, "rb").read()
            if data is None:
                return self.err("image not found: " + n.a.get("src", "")[:60])
            name = hashlib.sha256(data).hexdigest()[:16] + ".webp"
            self.images[name] = data
            iw, ih = webp_size(data)
            at += [f"img={name}", f"iw={iw}", f"ih={ih}"]
        self.body.append("\t".join(["<", str(q)] + at))
        if n.tag != "br":
            self.pseudo(n, comp, r, "before")
            self.children(n, comp)
            self.pseudo(n, comp, r, "after")
        self.body.append(">")

    def pseudo(self, n, comp, rules, pe):
        if n.tag == "summary" and pe == "before" and comp[0].get("list-style-type", "disc") != "none" and comp[0].get("display") == "block":
            self.body.append("Y\t▸ \t▾ ")
        rs = [r for r in rules if r[3] == pe]
        if not rs:
            return
        d = self.cases[0].declared(None, rs, pe)
        c = d.get("content", "none").strip()
        if c in ("none", "normal"):
            return
        if c.startswith("counter("):
            lis = [k for k in n.up.els() if k.tag == n.tag]
            text = str(lis.index(n) + 1)
        else:
            text = re.sub(r"\\([0-9a-fA-F]{1,6})\s?", lambda m: chr(int(m[1], 16)), c.strip("\"'"))
        if not text:
            if d.get("position") == "absolute":       # a link stretched over its card
                u = n.up
                while u and not any(k == "position" and v == "relative" for r in self.css.rules(u) for k, v, _ in r[6]):
                    u = u.up
                for i in range(len(self.body) - 1, -1, -1):
                    if u is not None and self.body[i].startswith("<") and u.x.get("line") == i:
                        self.body[i] += f"\thref={self.link(n.a['href'])}"
                        break
            return
        kid = Node("::" + pe)
        co = [st.compute(None, p, rs, [], pe) for st, p in zip(self.cases, comp)]
        self.body.append(f"<\t{self.style(co, '')}\tc=pseudo")
        if n.tag == "summary" and text == "−":
            self.body.append("Y\t+\t−")
        else:
            self.body.append("T\t" + esc(text))
        self.body.append(">")

    def children(self, n, comp):
        pre = comp[0].get("white-space", "normal").startswith("pre")
        disp = comp[0].get("display", "inline")
        boxy = disp in ("flex", "inline-flex", "grid", "inline-grid", "table", "table-row", "table-row-group")
        n.x["line"] = len(self.body) - 1
        kids = [k for k in n.kids if not (isinstance(k, str) and not k)]
        block = {}
        for i, k in enumerate(kids):
            if isinstance(k, Node):
                c = self.cases[0].declared(k, UA.rules(k) + self.css.rules(k))
                block[i] = c.get("display", "inline") in ("block", "flex", "grid", "table", "list-item", "table-row", "table-row-group", "table-cell", "none") or k.tag == "br"
        for i, k in enumerate(kids):
            if isinstance(k, tuple):
                self.body.append("Y\t" + "\t".join(esc(x) for x in k))
            elif isinstance(k, str):
                t = k if pre else re.sub(r"[ \t\r\n\f]+", " ", k)
                if not pre and not t.strip(" ") and (boxy or i in (0, len(kids) - 1) or block.get(i - 1) or block.get(i + 1)):
                    continue
                if pre and i == 0 and n.tag == "pre":
                    t = t.lstrip("\n")
                self.body.append("T\t" + esc(t))
                self.shown.append(re.sub(r"\s+", "", t))
            else:
                self.element(k, comp)

    def check(self):
        """Nothing may get lost: compare with the text, tables and diagrams of the page itself."""
        want = []

        def go(n):
            for k in n.kids:
                if isinstance(k, str):
                    want.append(re.sub(r"\s+", "", k))
                elif isinstance(k, Node) and not (k.tag in ("title", "desc", "defs") and self.inside(n, "svg")) and not (k.tag == "svg" and "viewbox" not in k.a and "width" not in k.a):
                    go(k)
        main = self.bodyel.find(lambda n: n.tag == "main" or "main" in n.cls) or self.bodyel.find(lambda n: "wrap" in n.cls)
        if main is None:
            return
        go(main)
        got = "".join(self.shown)
        w = "".join(want)
        if w not in got:
            i = next((i for i in range(0, len(w), 40) if w[i:i + 40] not in got), 0)
            self.err(f"text was lost near: {w[max(0, i - 20):i + 60]}")
        t = sum(n.tag == "table" for n in main.walk())
        g = sum(n.tag == "svg" and ("viewbox" in n.a or "width" in n.a) for n in main.walk())
        if t > self.tables or g > self.figs:
            self.err(f"tables {self.tables}/{t} or diagrams {self.figs}/{g} were lost")

    def output(self):
        out = [f"NRD{FORMAT}"] + self.head + ["S\t" + s for s in self.styles] + ["Q\t" + "\t".join(map(str, q)) for q in self.quads] + self.body
        return "\n".join(out) + "\n"


def webp_size(b):
    k = b[12:16]
    if k == b"VP8X":
        return 1 + int.from_bytes(b[24:27], "little"), 1 + int.from_bytes(b[27:30], "little")
    if k == b"VP8L":
        v = int.from_bytes(b[21:25], "little")
        return (v & 0x3FFF) + 1, (v >> 14 & 0x3FFF) + 1
    return int.from_bytes(b[26:28], "little") & 0x3FFF, int.from_bytes(b[28:30], "little") & 0x3FFF


_css = {}


def one(job):
    """Compile one page: (path, bytes, images, problems)."""
    p, f, out, site_url, paths = job
    bad = []
    Page.root = out
    with open(f, encoding="utf-8") as fh:
        src = fh.read()
    try:
        pg = Page(src, p, site_url, paths, _css, lambda m: bad.append(m) if m not in bad and len(bad) < 12 else None)
        pg.check()
        return p, pg.output().encode(), pg.images, bad
    except (ValueError, KeyError, AttributeError, TypeError, IndexError) as ex:
        tb = ex.__traceback__
        while tb.tb_next:
            tb = tb.tb_next
        return p, b"", {}, bad + [f"reader {p or 'home'}: {type(ex).__name__}: {ex} (reader.py line {tb.tb_lineno})"]


def build(out, site_url, version, app_version, err, only=""):
    """out: the finished public/ folder. only: a word in the path, to try some pages."""
    dest, files, paths = os.path.join(out, "reader"), {}, {}
    for d, _, fs in os.walk(out):
        if "index.html" in fs and os.sep + "reader" not in d[len(out):]:
            rel = os.path.relpath(d, out).replace(os.sep, "/")
            paths["" if rel == "." else rel + "/"] = os.path.join(d, "index.html")
    jobs = [(p, f, out, site_url, set(paths)) for p, f in sorted(paths.items()) if only in p]
    with ProcessPoolExecutor(max_workers=min(4, os.cpu_count() or 1)) as pool:
        for p, data, images, bad in pool.map(one, jobs):
            for m in bad:
                err(m)
            # the site's version is printed on every page: left in, every push would look like a change to all notes
            data = re.sub(rb"(\nT\t[^\n]*?) \xc2\xb7 " + re.escape(version.encode()) + rb"(?=\n)", rb"\1", data)
            data = re.sub(rb"(?<=\nT\t)" + re.escape(version.encode()) + rb"(?=\n)", b"latest", data)
            files["pages/" + (p.strip("/").replace("/", "_") or "home") + ".nrd"] = data
            for k, v in images.items():
                files["img/" + k] = v
    files["themes.txt"] = ("\t".join(["N"] + TOKENS) + "\n" + themes.reader(TOKENS)).encode()
    sf = os.path.join(out, "search.json")
    if os.path.isfile(sf):
        rows = json.load(open(sf, encoding="utf-8"))
        files["search.txt"] = "".join("\t".join(esc(str(x[k])) for k in ("c", "n", "g", "t", "u", "x")) + "\n" for x in rows).encode()
    for k, v in files.items():
        f = os.path.join(dest, k)
        os.makedirs(os.path.dirname(f), exist_ok=True)
        with open(f, "wb") as fh:
            fh.write(v)
    have = set()                       # characters the app's fonts can draw
    for r in open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "reader-glyphs.txt")).read().split():
        a, _, b = r.partition("-")
        have.update(range(int(a, 16), int(b or a, 16) + 1))
    odd = {c: k for k, v in files.items() if not k.startswith("img/") for c in set(v.decode()) if ord(c) > 126 and ord(c) not in have}
    for c, k in sorted(odd.items()):
        print(f"  note: the reader app has no glyph for {c!r} (U+{ord(c):X}), used in {k}")
    idx = [f"NRI{FORMAT}\t{version}\t{app_version}"] + [f"{hashlib.sha256(v).hexdigest()}\t{len(v)}\t{k}" for k, v in sorted(files.items())]
    with open(os.path.join(dest, "index.txt"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(idx) + "\n")
    if os.path.isfile(RELEASES):       # not in the list above: it is not notes
        with open(RELEASES, "rb") as a, open(os.path.join(dest, "app.txt"), "wb") as b:
            b.write(a.read())
    return len(files), sum(map(len, files.values()))


if __name__ == "__main__":       # try it on an already built public/ folder
    import sys
    bad = []
    print(build(sys.argv[1], "https://clg-notes.onrender.com", "dev", app_version(), bad.append, sys.argv[2] if len(sys.argv) > 2 else ""))
    print("\n".join(bad) or "no problems")
    sys.exit(bool(bad))
