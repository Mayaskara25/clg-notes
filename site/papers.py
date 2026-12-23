"""Solved question papers: subjects/<slug>/papers/<id>.html -> public/<slug>/papers/<id>/ plus a list page.

A paper file is a JSON header, then one block per question, in paper order:

  {"title": "CIE-I", "year": "2026-27", "date": "2026-10-12", "date_text": "12 October 2026", "marks": 50, "time": "90 minutes",
   "updated": "2026-12-23", "images": [{"file": "2026-27-cie-1-p1.webp", "w": 1200, "h": 1600, "screened": "2026-12-23"}]}
  @@q 1a|5|Short title for the sidebar
  the question, as printed (HTML)
  @@use unit-1#q-r4-m13x10            the answer of that box in the guide (by its id), or
  @@use unit-3~Design a mod - 5       the answer of the one box whose question starts with this text
  @@fig unit-2#fig-usr|New caption    one figure of a guide
  @@a
  answer text written for this paper (HTML)
  @@end

Answers are copied from the guides at build time, so a correction in a guide also reaches the paper. A reference that
matches no box, or more than one, fails the build. A question with no answer is shown as "not solved yet" and reported.
Images must be cropped to the paper and checked for names, USNs and handwriting first ("screened")."""
import base64, html, json, os, re

LABEL = re.compile(r"(?:Quiz-)?(\d+)([a-z]?)(?:\.(\d+))?")


def plain(t):
    t = re.sub(r"<(svg|script|style)\b.*?</\1>", " ", t, flags=re.S)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", t))).strip()


def scope_css(css, scope):
    """Prefix a guide's own rules, in their original order, so that they act only on answers from that guide."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)

    def sel(s):
        out = []
        for x in re.split(r",(?![^()\[\]]*[)\]])", s):
            x = x.strip()
            if not x or re.match(r"(:root|html|body)(\s|$|\{)|.*\.(sidebar|cover|navlink|index-card|main|shell)\b|#", x):
                continue
            x = re.sub(r"^\.(?:section|page|main)\s+(?=\S)", "", x)   # here the scope sits inside the section
            m = re.match(r'((?::root|html)?\[data-theme[^\]]*\])\s+(.*)', x, re.S)
            out.append(f"{m[1]} {scope} {m[2]}" if m else f"{scope} {x}")
        return ",".join(out)

    def rules(t):
        out = []
        for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", t):
            s = sel(m[1])
            if s:
                out.append(s + "{" + m[2] + "}")
        return "".join(out)
    out = []
    for m in re.finditer(r"(@[^{}]*)\{((?:[^{}]*\{[^{}]*\})*)\s*\}|([^{}@]+\{[^{}]*\})", css):
        inner = rules(m[2] if m[1] else m[3])
        if inner:
            out.append(m[1].strip() + "{" + inner + "}" if m[1] else inner)
    return "".join(out)


class Guide:
    def __init__(self, unit, source, Scanner):
        self.unit, self.src = unit, source
        sc = Scanner(source)
        self.boxes, self.figs, self.by_id = sc.boxes, {}, {}

        def walk(n):
            for c in n.children:
                if c.attrs.get("id"):
                    self.by_id[c.attrs["id"]] = c
                if c.has_class("cap"):
                    m = re.match(r"\s*(?:<[^>]+>\s*)*Fig (\d+[a-z]?)\.", source[c.inner:c.close])
                    if m:
                        self.figs[m[1]] = n
                walk(c)
        walk(sc.stack[0])
        self.tags = {m[2]: m[1] for m in re.finditer(r'<section[^>]*\bid="([^"]+)"[^>]*>\s*(?:<[^/][^>]*>\s*)*?<span class="tag">([\d.]+)</span>', source)}
        self.style = "".join(re.findall(r"<style>(.*?)</style>", source[:source.find("</head>")], flags=re.S))

    def box(self, ref):
        kind, key = ref[0], ref[1:].strip()
        if kind == "#":
            b = self.by_id.get(key)
            if b is None or not b.has_class("qbox"):
                raise ValueError(f"no question box #{key} in {self.unit}")
            return b
        key = plain(key)
        hit = [b for b in self.boxes if any(c.has_class("qtext") and plain(self.src[c.inner:c.close]).startswith(key) for c in b.children)]
        if len(hit) != 1:
            raise ValueError(f"{len(hit)} boxes in {self.unit} start with {key!r}")
        return hit[0]

    def figure(self, ref):
        f = self.by_id.get(ref[1:]) if ref[0] == "#" else None
        if ref[0] == "~":
            hit = [n for n in self.figs.values() if any(c.has_class("cap") and re.sub(r"^Fig \w+\. ", "", plain(self.src[c.inner:c.close])).startswith(plain(ref[1:])) for c in n.children)]
            f = hit[0] if len(hit) == 1 else None
        if f is None:
            raise ValueError(f"no single figure {ref} in {self.unit}")
        return f

    def section_link(self, m):
        """'§1.3' in an answer means that section of the guide it came from."""
        n = m[1]
        i = self.tags.get(n) or self.tags.get(n.split(".")[0])
        label = f"{self.unit.replace('unit-', 'Unit ')} §{n}"
        return f'<a href="../../{self.unit}/#{i}">{label}</a>' if i else label

    def answer(self, b):
        i = max(k for k, c in enumerate(b.children) if c.has_class("qtext") or c.has_class("q-given") or c.has_class("ans-label"))
        return self.src[b.children[i].end:b.close].strip()


class Page:
    """Collects the questions of one paper; figures get new numbers in reading order."""

    def __init__(self, guides):
        self.guides, self.used, self.nfig, self.placed = guides, [], 0, {}

    def guide(self, unit):
        if unit not in self.guides:
            raise ValueError(f"unknown unit {unit!r}")
        if unit not in self.used:
            self.used.append(unit)
        return self.guides[unit]

    def number(self, key):
        if key not in self.placed:
            self.nfig += 1
            self.placed[key] = self.nfig
        return self.placed[key]

    def adapt(self, g, t, q, caption=None):
        """Make a slice of a guide work on this page: figures, ids, links and SVG references."""
        own = [n for n in re.findall(r'class="cap"[^>]*>\s*(?:<[^>]+>\s*)*Fig (\d+[a-z]?)\.', t)]
        text = re.sub(r'<div class="cap".*?</div>|<svg.*?</svg>', " ", t, flags=re.S)
        for n in dict.fromkeys(re.findall(r"\bFig (\d+[a-z]?)", text)):
            k = n if n in g.figs else re.sub(r"[a-z]$", "", n)
            if k in g.figs and k not in own and (g.unit, k) not in self.placed:
                f = g.figs[k]
                t += "\n" + g.src[f.start:f.end]
                own.append(k)
        for n in own:
            self.number((g.unit, n))

        def renum(m):
            n = m[1]
            k = n if n in g.figs else re.sub(r"[a-z]$", "", n)
            return f"Fig {self.placed[(g.unit, k)]}{n[len(k):]}" if (g.unit, k) in self.placed else m[0]
        parts = re.split(r"(<svg.*?</svg>|<[^>]+>)", t, flags=re.S)
        inside, out = 0, []   # inside a link: the section number is left as it is
        for p in parts:
            if p.startswith("<"):
                inside += 1 if re.match(r"<a\b", p) else -1 if p == "</a>" else 0
            else:
                p = re.sub(r"\bFig (\d+[a-z]?)", renum, p)
                p = p if inside else re.sub(r"(?<!Unit \d )(?:§|&sect;)\s?(\d+(?:\.\d+)?)", g.section_link, p)
            out.append(p)
        t = "".join(out)
        ids = set(re.findall(r'\bid="([^"]+)"', t))
        need = set(re.findall(r"url\(#([^)]+)\)", t)) - ids
        extra = ""
        for i in sorted(need):
            d = g.by_id.get(i)
            if d is None:
                raise ValueError(f"{g.unit}: url(#{i}) is not defined in the guide")
            extra += g.src[d.start:d.end]
            ids.add(i)
        pre = q + "-" + g.unit + "-"
        figid = {}
        for n, f in g.figs.items():
            if f.attrs.get("id"):
                figid[f.attrs["id"]] = (g.unit, n)
        if extra:
            t = f'<svg width="0" height="0" style="position:absolute" aria-hidden="true"><defs>{extra}</defs></svg>' + t

        def newid(i):
            return f"fig-{self.placed[figid[i]]}" if i in figid and figid[i] in self.placed else pre + i
        t = re.sub(r'\bid="([^"]+)"', lambda m: f'id="{newid(m[1])}"', t)
        t = re.sub(r"url\(#([^)]+)\)", lambda m: f"url(#{pre}{m[1]})", t)

        def link(m):
            i = m[1]
            if i in ids or (i in figid and figid[i] in self.placed):
                return f'href="#{newid(i)}"'
            return f'href="../../{g.unit}/#{i}"'
        t = re.sub(r'href="#([^"]+)"', link, t)
        t = re.sub(r'href="(?!\.\./\.\./|https?:|#|/)\.\./', 'href="../../', t)
        if caption is not None:
            t = re.sub(r'(<div class="cap"[^>]*>\s*(?:<[^>]+>\s*)*Fig \d+[a-z]?\.).*?</div>', lambda m: m[1] + " " + caption + "</div>", t, count=1, flags=re.S)
        return t

    def local(self, t, q):
        """Answer text written in the paper file: its figures say 'Fig #.' and get the next numbers."""
        return re.sub(r"Fig #", lambda m: f"Fig {self.number((q, self.nfig + 1))}", t)


def qlabel(k):
    m = LABEL.fullmatch(k)
    return ("Quiz " if k.startswith("Quiz-") else "") + m[1] + (f"({m[2]})" if m[2] else "") + (f".{m[3]}" if m[3] else "")


def parse(text):
    head, _, body = text.partition("\n@@q ")
    meta, out = json.loads(head), []
    for m in re.finditer(r"^@@q (.*?)\n(.*?)^@@end$", "@@q " + body, flags=re.S | re.M):
        key, marks, title = m[1].split("|", 2)
        parts = re.split(r"^@@(use|fig|a)\b[ ]?(.*)$", m[2], flags=re.M)
        out.append({"key": key, "marks": marks, "title": title.strip(), "text": parts[0].strip(),
                    "parts": [(parts[i], parts[i + 1].strip(), parts[i + 2].strip()) for i in range(1, len(parts), 3)]})
    if text.count("\n@@q ") != len(out):
        raise ValueError("a question has no @@end")
    return meta, out


def load(folder, err, code):
    """[(id, meta, questions)] newest first"""
    out = []
    if not os.path.isdir(folder):
        return out
    listed = set()
    for f in sorted(os.listdir(folder)):
        if not f.endswith(".html"):
            continue
        name = f"{code} paper {f}"
        try:
            with open(os.path.join(folder, f), encoding="utf-8") as h:
                meta, qs = parse(h.read())
            for k in ("title", "year", "date", "date_text", "updated", "images"):
                if k not in meta:
                    raise ValueError(f"missing {k!r} in the header")
            if not re.fullmatch(r"\d{4}-\d\d-\d\d", meta["date"]):
                raise ValueError("date must be YYYY-MM-DD (it sets the order)")
            keys = [q["key"] for q in qs]
            if not qs or len(set(keys)) != len(keys) or not all(LABEL.fullmatch(k) for k in keys):
                raise ValueError(f"bad or repeated question numbers {keys}")
        except ValueError as ex:
            err(f"{name}: {ex}")
            continue
        for im in meta["images"]:
            p = os.path.join(folder, "img", im["file"])
            listed.add(im["file"])
            if not os.path.isfile(p):
                err(f"{name}: missing image {im['file']}")
            elif os.path.getsize(p) > 500_000:
                err(f"{name}: image over 500 KB: {im['file']}")
            if not im.get("screened"):
                err(f"{name}: {im['file']} is not marked as screened for names and handwriting")
        out.append((f[:-5], meta, qs))
    img = os.path.join(folder, "img")
    for f in sorted(set(os.listdir(img)) - listed) if os.path.isdir(img) else []:
        err(f"{code} papers: image not used by any paper: {f}")
    return sorted(out, key=lambda x: x[1]["date"], reverse=True)


def render(pid, meta, qs, guides, folder, code, course, others, err):
    """One guide-shaped page (before citations, toolbar and answer toggles). Returns (html, unsolved question labels)."""
    e, page, body, missing = html.escape, Page(guides), [], []
    name = f"{code} paper {pid}"
    for q in qs:
        qid, ans = "q" + q["key"].replace(".", "-"), []
        for kind, ref, text in q["parts"]:
            try:
                if kind == "a":
                    ans.append(page.local(text, qid))
                    continue
                target, _, cap = ref.partition("|")
                unit, key = re.match(r"([\w-]+)([#~].*)", target).groups()
                g = page.guide(unit)
                if kind == "use":
                    b = g.box(key)
                    t = page.adapt(g, g.answer(b), qid)
                else:
                    f = g.figure(key)
                    t = page.adapt(g, g.src[f.start:f.end], qid, cap or None)
                ans.append(f'<div data-from="{unit}">{t}</div>' + ("\n" + text if text else ""))
            except (ValueError, AttributeError) as ex:
                err(f"{name} Q{q['key']}: {ex}")
        if not "".join(ans).strip():
            missing.append(qlabel(q["key"]))
        lab, marks = qlabel(q["key"]), q["marks"]
        box = (f'<div class="qbox" id="{qid}-box"><div class="qmeta"><span class="qsrc">{"" if lab.startswith("Quiz") else "Question "}{lab}</span>'
               + (f'<span class="marks">{e(marks)} mark{"" if marks == "1" else "s"}</span>' if marks else "") + "</div>"
               f'<div class="qtext">{page.local(q["text"], qid)}</div>'
               + ('<div class="ans-label">Answer</div>\n' + "\n".join(ans) if ans else "") + "</div>"
               + ("" if ans else '<p class="unsolved">Not solved yet.</p>'))
        body.append(f'<section class="page section" id="{qid}"><div class="section-head"><span class="tag">{lab}</span><h1>{q["title"]}</h1></div>\n{box}\n</section>')
    pics = ""
    for i, im in enumerate(meta["images"], 1):
        with open(os.path.join(folder, "img", im["file"]), "rb") as h:   # inside the page, so a downloaded copy keeps them
            data = base64.b64encode(h.read()).decode()
        pics += (f'<figure><a href="../img/{e(im["file"])}" target="_blank" rel="noopener" title="Open full size"><img src="data:image/webp;base64,{data}" width="{im["w"]}" height="{im["h"]}" '
                 f'alt="{e(meta["title"])} {e(meta["year"])} question paper, page {i}. Every question is typed below."></a></figure>')
    facts = " · ".join(e(x) for x in [meta["date_text"], meta.get("time", ""), f'{meta["marks"]} marks' if meta.get("marks") else ""] if x)
    note = f'<div class="callout key"><span class="label">About this paper</span>{meta["note"]}</div>' if meta.get("note") else ""
    cover = (f'<section class="page paper-top" id="index"><span class="kicker">{e(course)}</span><h1>{e(meta["title"])}, {e(meta["year"])}: solved paper</h1>'
             f'<p class="facts">{facts}</p>{note}<h2>Question paper</h2><div class="paper-pics">{pics}</div></section>')
    nav = '<nav class="sidebar">\n  <div class="brand"><span class="eyebrow">Solved paper</span>' + f'<span class="title">{e(meta["title"])}, {e(meta["year"])}</span><span class="sub">{e(meta["date_text"])}</span></div>\n'
    nav += '  <a href="#index" class="navlink top-of-part"><span class="dot"></span>Question paper</a>\n  <div class="navgroup"><div class="part-label">Questions</div>\n'
    nav += "".join(f'    <a href="#q{q["key"].replace(".", "-")}" class="navlink"><span class="dot"></span>{qlabel(q["key"])} · {q["title"]}</a>\n' for q in qs) + "  </div>\n"
    rest = [(i, m) for i, m, _ in others if i != pid]
    if rest:
        nav += '  <div class="navgroup"><div class="part-label">Other papers</div>\n' + "".join(f'    <a href="../{i}/" class="navlink"><span class="dot"></span>{e(m["title"])}, {e(m["year"])}</a>\n' for i, m in rest) + "  </div>\n"
    nav += "</nav>"
    css = "".join(scope_css(guides[u].style, f'[data-from="{u}"]') for u in page.used)
    out = (f'<title>{e(code)} {e(meta["title"])} {e(meta["year"])}: solved</title>', css, nav, cover + "\n" + "\n".join(body))
    return out, missing


def cards(papers, base, solved):
    """Links used on the subject page and on the list page."""
    e, out = html.escape, []
    for pid, m, qs in papers:
        n, k = len(qs), solved[pid]
        out.append(f'<a class="paper" href="{base}{pid}/"><b>{e(m["title"])}</b><span>{e(m["date_text"])}</span>'
                   f'<small>{"all " + str(n) if k == n else f"{k} of {n}"} questions solved</small></a>')
    return "\n".join(out)
