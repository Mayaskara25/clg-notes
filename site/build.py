#!/usr/bin/env python3
"""Build the multi-subject exam-notes website into ./public and validate it.

Standard library only (Render's build image just needs python3).
Exit code 1 = validation failed -> Render aborts the deploy and keeps the last good version live.

Layout it reads:
  site/site.json                     global title / subtitle / repo
  subjects/<slug>/subject.json       one per subject: units, changelog
  subjects/<slug>/<guide>.html       the published guides (only files listed in subject.json)
  subjects/<slug>/sources/*.pdf      registered faculty sources (served by GitHub only)
  subjects/<slug>/papers/<id>.html   solved question papers (format: site/papers.py), photos in papers/img/
  site/sources.html                  source-register page template
  site/paper.html                    page template of one solved paper

Layout it writes:
  public/index.html                  all subjects
  public/<slug>/index.html           one subject's units
  public/<slug>/sources/index.html   source register with GitHub Open / Download links
  public/<slug>/unit-<n>/index.html  one guide, with the site toolbar injected
  public/<slug>/papers/[<id>/]       list of solved papers, and one page per paper
  public/search.json                 search index for every section of every guide

Usage (from the repo root):  python3 site/build.py
"""
import html, json, os, re, shutil, subprocess, sys
from datetime import date
from html.parser import HTMLParser
from urllib.parse import quote
from code_highlight import highlight_code_blocks
from packs import all_prompt, build_packs, write_text
from fold_notes import fold_notes
import papers, reader, themes

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SITE = os.path.join(ROOT, "site")
SUBJECTS = os.path.join(ROOT, "subjects")
OUT = os.path.join(ROOT, "public")
errors = []
e = html.escape


def err(msg):
    errors.append(msg)


def read(p):
    with open(p, encoding="utf-8") as f:
        return f.read()


def write(p, s):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(s)


def version():
    v = os.environ.get("RENDER_GIT_COMMIT", "")
    if v:
        return v[:7]
    try:
        return subprocess.check_output(["git", "-C", ROOT, "rev-parse", "--short", "HEAD"],
                                       stderr=subprocess.DEVNULL, text=True).strip()
    except Exception:
        return "local"


def human(d):
    y, m, dd = map(int, d.split("-"))
    return f"{dd} {date(y, m, dd):%b} {y}"


def js_str(s):
    return str(s).replace("\\", "\\\\").replace('"', '\\"').replace("</", "<\\/")


def fill(template, values, name):
    for k, v in values.items():
        template = template.replace("{{" + k + "}}", v)
    left = re.findall(r"\{\{[A-Z_]+\}\}", template)
    if left:
        err(f"{name}: unfilled placeholders {sorted(set(left))}")
    return template


GUIDE_BASE_LINK = re.compile(r'<link\b[^>]*\bdata-guide-base\b[^>]*>')
SIDEBAR_OPEN = re.compile(r'<nav\b[^>]*\bclass="sidebar"[^>]*>')
BASE_TOKENS = {"--body", "--paper", "--surface", "--ink", "--ink-soft", "--ink-faint", "--line", "--line-soft",
               "--blue", "--blue-soft", "--indigo", "--indigo-soft", "--teal", "--teal-soft", "--plum", "--plum-soft",
               "--amber", "--amber-soft", "--radius", "--shadow"}


def css_rules(css):
    """(media, selector, normalised declarations) for every rule; one level of @media nesting."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    out = []
    def norm(x):
        return " ".join(x.split())
    for m in re.finditer(r"(@[^{}]*)\{((?:[^{}]*\{[^{}]*\})*)\s*\}|([^{}@]+)\{([^{}]*)\}", css):
        if m.group(1):
            for r in re.finditer(r"([^{}]+)\{([^{}]*)\}", m.group(2)):
                out.append((norm(m.group(1)), norm(r.group(1)), ";".join(sorted(norm(d) for d in r.group(2).split(";") if d.strip()))))
        else:
            out.append(("", norm(m.group(3)), ";".join(sorted(norm(d) for d in m.group(4).split(";") if d.strip()))))
    return out


def check_svg_colours(name, c, base_rules):
    """Every hex colour an inline SVG uses must have a dark-mode remap, or it can vanish on the dark background."""
    head, body = c[:c.find("</head>")], c[c.find("</head>"):]
    own = [r for b in re.findall(r"<style>(.*?)</style>", head, flags=re.S) for r in css_rules(b)]
    dark = " ".join(sel for _, sel, _ in list(base_rules) + own if "dark" in sel).lower()
    missing = set()
    for svg in re.findall(r"<svg\b.*?</svg>", body, flags=re.S):
        for attr, hexc in re.findall(r'\b(fill|stroke)="(#[0-9a-fA-F]{3,8})"', svg):
            if f'[{attr}="{hexc.lower()}"' not in dark:
                missing.add(f'{attr}="{hexc}"')
    if missing:
        err(f"{name}: SVG colours with no dark-mode remap: {sorted(missing)[:8]}. Use a palette colour from "
            "site/guide-base.css or add a :root[data-theme=\"dark\"] svg [fill=\"#…\" i] rule")


def check_guide_css(name, c, base_rules):
    """Keep guides from drifting: their own <style> may only add to site/guide-base.css."""
    head = c[:c.find("</head>")]
    own = [r for b in re.findall(r"<style>(.*?)</style>", head, flags=re.S) for r in css_rules(b)]
    dup = [r[1] for r in own if r in base_rules]
    if dup:
        err(f"{name}: {len(dup)} CSS rule(s) copied from site/guide-base.css (delete them from the guide): {dup[:4]}")
    # a guide may override a shared rule only on purpose: mark it with /* override: why */ right before it
    base_sel = {(m, sel) for m, sel, _ in base_rules if sel not in (":root", ':root[data-theme="dark"]')}
    marked = set()
    for b in re.findall(r"<style>(.*?)</style>", head, flags=re.S):
        for m in re.finditer(r"/\*\s*override\b[^*]*\*/\s*([^{}]+?)\s*\{", b):
            marked.add(" ".join(m.group(1).split()))
    silent = sorted({sel for media, sel, decls in own if (media, sel) in base_sel and sel not in marked})
    if silent:
        err(f"{name}: changes shared rule(s) {silent[:5]} from site/guide-base.css without a /* override: reason */ "
            "comment; delete the rule, change guide-base.css for every guide, or mark it")
    for media, sel, decls in own:
        if sel in (":root", ':root[data-theme="dark"]'):
            redefined = sorted({d.split(":")[0].strip() for d in decls.split(";")} & BASE_TOKENS)
            if redefined:
                err(f"{name}: redefines shared colour tokens {redefined} (change them in site/guide-base.css instead)")


# ---------- validation (same checks as the notes-maker Tier-1 script) ----------
TAGS = ["section", "div", "svg", "g", "table", "ul", "ol", "tr", "td", "th", "h1", "h2", "h3"]


def validate_unit(name, c):
    for t in TAGS:
        o = len(re.findall(r"<" + t + r"(\s|>)", c))
        cl = len(re.findall(r"</" + t + r">", c))
        if o != cl:
            err(f"{name}: <{t}> opened {o} times but closed {cl} times")
    ids = re.findall(r'id="([\w-]+)"', c)
    dup = sorted({i for i in ids if ids.count(i) > 1})
    if dup:
        err(f"{name}: duplicate ids {dup[:8]}")
    broken = set(re.findall(r'href="#([\w-]+)"', c)) - set(ids)
    if broken:
        err(f"{name}: links to missing sections {sorted(broken)[:8]}")
    figs = re.findall(r'class="cap"[^>]*>\s*(?:<[^>]+>\s*)*Fig (\d+)([a-z]?)\.', c)
    keys = [(int(n), s) for n, s in figs]
    if keys != sorted(keys):
        err(f"{name}: figure captions out of order: {['%d%s' % k for k in keys]}")
    curved = re.findall(r'<path d="M[^"]*[QC][^"]*"[^>]*>', c)
    bad = [p for p in curved if "fill=" not in p]
    if bad:
        err(f"{name}: {len(bad)} curved <path> without fill=\"none\"")
    if re.search(r"</?(antml|thinking)\b|<cite\b", c):
        err(f"{name}: contains chat-formatting artifacts")
    if "</head>" not in c or "</body>" not in c:
        err(f"{name}: missing </head> or </body>")


# ---------- content extraction ----------
def plain(s):
    s = re.sub(r"<(svg|script|style)\b.*?</\1>", " ", s, flags=re.S)
    s = re.sub(r"<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


def sections(c):
    out = []
    for m in re.finditer(r'<section\b([^>]*)>(.*?)</section>', c, flags=re.S):
        attrs, body = m.group(1), m.group(2)
        idm = re.search(r'\bid="([\w-]+)"', attrs)
        if not idm or "section" not in attrs:
            continue
        tag = re.search(r'class="tag"[^>]*>(.*?)</span>', body, flags=re.S)
        h1 = re.search(r"<h1[^>]*>(.*?)</h1>", body, flags=re.S)
        out.append({"id": idm.group(1), "tag": plain(tag.group(1)) if tag else "",
                    "title": plain(h1.group(1)) if h1 else idm.group(1), "text": plain(body)})
    return out


def unit_videos(name, c, entries):
    """Check videos.json entries against the guide and pack them small for the page."""
    bodies = {m.group(1): m.group(2) for m in
              re.finditer(r'<section\b[^>]*\bid="([\w-]+)"[^>]*>(.*?)</section>', c, flags=re.S)}
    out = []
    for x in entries:
        sid, h = x.get("section"), x.get("sub")
        if sid not in bodies:
            err(f"{name} videos.json: section #{sid} not in the guide")
            continue
        if h is not None and h not in [re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", t))).strip()
                                       for t in re.findall(r"<h2[^>]*>(.*?)</h2>", bodies[sid], flags=re.S)]:
            err(f"{name} videos.json: heading not found in #{sid}: {h}")
            continue
        vids = []
        for v in x.get("videos", []):
            if not re.fullmatch(r"[\w-]{11}", v.get("id", "")):
                err(f"{name} videos.json: bad video id {v.get('id')!r}")
                continue
            vids.append([v["id"], v["title"], v["channel"], v.get("duration", ""),
                         v.get("kind", "topic"), v.get("note", ""), int(v.get("start") or 0)])
        if vids:
            out.append({"s": sid, "h": h or "", "v": vids})
            if x.get("label"):   # optional popup title, e.g. for the cover's revision videos
                out[-1]["l"] = x["label"]
    return out


def unit_slug(n):
    return "unit-" + re.sub(r"[^a-z0-9]+", "-", str(n).lower()).strip("-")


# ---------- question/answer boundaries (preserve the original source slices) ----------
class QuestionElement:
    def __init__(self, tag, attrs, start, inner):
        self.tag, self.attrs = tag, dict(attrs)
        self.start, self.inner = start, inner
        self.close = self.end = inner
        self.children = []

    def has_class(self, name):
        return name in (self.attrs.get("class") or "").split()


class QuestionScanner(HTMLParser):
    """Balanced elements and direct children; offsets avoid reserializing guide HTML."""
    VOID = set("area base br col embed hr img input link meta param source track wbr".split())

    def __init__(self, source):
        super().__init__(convert_charrefs=False)
        self.lines = [0] + [m.end() for m in re.finditer("\n", source)]
        self.stack = [QuestionElement("document", {}, 0, 0)]
        self.boxes, self.ids = [], set()
        self.feed(source)
        self.close()
        if len(self.stack) != 1:
            raise ValueError("unclosed element in guide")

    def source_position(self):
        line, column = self.getpos()
        return self.lines[line - 1] + column

    def handle_starttag(self, tag, attrs):
        start = self.source_position()
        node = QuestionElement(tag, attrs, start, start + len(self.get_starttag_text()))
        self.stack[-1].children.append(node)
        if node.attrs.get("id"):
            self.ids.add(node.attrs["id"])
        if node.has_class("qbox"):
            self.boxes.append(node)
        if tag not in self.VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in self.VOID:
            self.stack.pop()

    def handle_endtag(self, tag):
        if tag in self.VOID:
            return
        if self.stack[-1].tag != tag:
            raise ValueError(f"unbalanced </{tag}> at {self.getpos()}")
        node = self.stack.pop()
        node.close = self.source_position()
        node.end = node.close + len(tag) + 3

QPARTS_LABEL = re.compile(r"\s*(?:\((?:[a-z]|[ivx]+|\d+)\)|(?:[a-z]|[ivx]+)[.)]\s|\d+\.\w+\s+—|Case\s+\d+|Part\s+\w+)", re.I)


def mark_labelled_parts(content):
    """A .qparts list whose items all start with their own label ((a), (i), Case 1) needs no bullets."""
    def fix(m):
        items = re.findall(r"<li>(.*?)</li>", m.group(2), re.S)
        text = [re.sub(r"<[^>]+>", "", x) for x in items]
        if items and all(QPARTS_LABEL.match(t) for t in text):
            return '<ul class="qparts labelled">' + m.group(2) + "</ul>"
        return m.group(0)
    return re.sub(r'<ul class="(qparts)">(.*?)</ul>', fix, content, flags=re.S)


def wrap_answers(content, unit):
    """Keep question/givens visible, wrapping the remaining children in one answer."""
    scanner = QuestionScanner(content)
    edits, wrapped, skipped = [], 0, 0
    for number, box in enumerate(scanner.boxes, 1):
        if any(x.has_class("ans") for x in box.children):
            continue  # A downloaded/already transformed guide is safe to process again.
        questions = [i for i, x in enumerate(box.children) if x.has_class("qtext")]
        if not questions:
            raise ValueError("qbox without a direct qtext child")
        last = questions[0]
        while last + 1 < len(box.children) and box.children[last + 1].has_class("q-given"):
            last += 1
        cutoff = box.children[last].end
        answer = content[cutoff:box.close]
        if not re.sub(r"<!--.*?-->|\s+", "", answer, flags=re.S):
            skipped += 1
            continue
        qid = box.attrs.get("id")
        if not qid:
            base = f"q-{unit_slug(unit)[5:]}-{number}"
            qid, suffix = base, 2
            while qid in scanner.ids or qid + "-ans" in scanner.ids:
                qid, suffix = f"{base}-{suffix}", suffix + 1
            scanner.ids.add(qid)
            opening = content[box.start:box.inner]
            edits.append((box.start, box.inner, opening[:-1] + f' id="{qid}">'))
        aid = qid + "-ans"
        if aid in scanner.ids:
            raise ValueError(f"answer id already exists: {aid}")
        scanner.ids.add(aid)
        button = (f'\n<button type="button" class="ans-toggle" aria-expanded="false" '
                  f'aria-controls="{e(aid)}">Show answer ▾</button>\n')
        edits.append((cutoff, box.close, button + f'<div class="ans" id="{e(aid)}" hidden="until-found">'
                      + answer + '</div>\n'))
        wrapped += 1
    for start, end, replacement in sorted(edits, reverse=True):
        content = content[:start] + replacement + content[end:]
    return content, wrapped, skipped


# ---------- loading ----------
REQUIRED_SUBJECT = ["code", "title", "course", "accent", "units", "changelog"]
REQUIRED_UNIT = ["n", "source", "title", "topics", "updated"]
SOURCE_KINDS = {"deck", "notes", "papers", "qbank", "lab", "book"}


def validate_sources(s):
    folder = os.path.join(s["dir"], "sources")
    listed, ids = set(), set()
    sources = s.get("sources", [])
    if not isinstance(sources, list):
        err(f"{s['slug']}: sources must be a list")
        s["sources"] = []
        return
    for x in sources:
        if not isinstance(x, dict):
            err(f"{s['slug']}: each source must be an object")
            continue
        sid = x.get("id", "")
        name = f"{s['slug']} source {sid}"
        if not isinstance(sid, str) or not re.fullmatch(r"[A-Z]\d+", sid):
            err(f"{name}: invalid source ID")
            continue
        if sid in ids:
            err(f"{name}: duplicate source ID")
        ids.add(sid)
        if not isinstance(x.get("kind"), str) or x["kind"] not in SOURCE_KINDS:
            err(f"{name}: invalid source kind")
        if not isinstance(x.get("title"), str) or not x["title"].strip():
            err(f"{name}: missing title")
        if x.get("kind") == "book":
            if "file" in x:
                err(f"{name}: a book must have no file")
            continue
        f = x.get("file", "")
        if not isinstance(f, str) or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*\.pdf", f):
            err(f"{name}: file must be a clean lowercase ASCII PDF name")
            continue
        listed.add(f)
        p = os.path.join(folder, f)
        if not os.path.isfile(p):
            err(f"{name}: missing PDF {f}")
        elif os.path.getsize(p) > 20_000_000:
            err(f"{name}: PDF exceeds 20 MB: {f}")
    actual = {os.path.relpath(os.path.join(d, f), folder) for d, _, fs in os.walk(folder)
              for f in fs if f.lower().endswith(".pdf")}
    for f in sorted(actual - listed):
        err(f"{s['slug']}: unlisted source PDF {f}")


def source_url(cfg, s, x, download=False):
    mode = "raw" if download else "blob"
    return f"https://github.com/{cfg['repo']}/{mode}/main/subjects/{s['slug']}/sources/{quote(x['file'])}"


def render_citations(name, content, s, cfg):
    """Replace only explicit, empty citation elements; preserve the rest byte for byte."""
    sources = {x['id']: x for x in s.get('sources', [])}

    class Citations(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=False)
            self.starts = [0]
            self.starts += [m.end() for m in re.finditer('\n', content)]
            self.opened = None
            self.edits = []

        def citation_position(self):
            line, col = self.getpos()
            return self.starts[line - 1] + col

        def handle_starttag(self, tag, attrs):
            if self.opened is not None:
                err(f'{name}: citation must be empty')
            if tag != 'cite':
                return
            a = dict(attrs)
            if self.opened is not None:
                err(f'{name}: nested citation')
                return
            self.opened = (self.citation_position(), a)
            if 'src' not in (a.get('class') or '').split():
                err(f'{name}: contains chat-formatting artifacts (unrecognized cite)')
            if len(a) != len(attrs) or set(a) - {'class', 'data-src', 'data-p'}:
                err(f'{name}: invalid citation attributes')
            if a.get('data-src') not in sources:
                err(f"{name}: unknown citation source {a.get('data-src')!r}")
            if 'data-p' in a and not re.fullmatch(r'§?[\d.]+(-[\d.]+)?', a['data-p'] or ''):
                err(f"{name}: invalid citation page {a['data-p']!r}")

        def handle_startendtag(self, tag, attrs):
            if tag == 'cite':
                err(f'{name}: citation needs an explicit closing tag')

        def handle_endtag(self, tag):
            if tag != 'cite':
                return
            if self.opened is None:
                err(f'{name}: citation closing tag without opening tag')
                return
            start, a = self.opened
            end = self.citation_position() + len('</cite>')
            inner = content[content.index('>', start) + 1:self.citation_position()]
            if inner:
                err(f'{name}: citation must be empty')
            self.opened = None
            x = sources.get(a.get('data-src'))
            if x is None:
                return
            page = a.get('data-p') or ''
            detail = page if page.startswith('§') else ('p.' + page if page else '')
            label = x['id'] + (' · ' + detail if detail else '')
            title = x['title'] + (', ' + detail if detail else '')
            href = (source_url(cfg, s, x) if x.get('file') else
                    f"{cfg['url']}/{s['slug']}/sources/#src-{x['id']}")
            external = ' target="_blank" rel="noopener"' if x.get('file') else ''
            self.edits.append((start, end, f'<a class="src-chip" href="{e(href)}" title="{e(title)}"{external}>{e(label)}</a>'))

    parser = Citations()
    parser.feed(content)
    parser.close()
    if parser.opened is not None:
        err(f'{name}: unclosed citation')
    for start, end, replacement in reversed(parser.edits):
        content = content[:start] + replacement + content[end:]
    return content


def source_groups(cfg, s):
    groups = [("Lecture decks & notes", {"deck", "notes"}), ("Question papers", {"papers"}),
              ("Question banks", {"qbank"}), ("Lab", {"lab"}), ("Textbooks", {"book"})]
    out = []
    for title, kinds in groups:
        rows = []
        for x in s.get("sources", []):
            if x["kind"] not in kinds:
                continue
            detail = " · ".join(filter(None, [x.get("by"), x.get("edition"),
                               ("Unit " if len(x.get("units", [])) == 1 else "Units ") + ", ".join(str(n) for n in x.get("units", []))]))
            links = ""
            if x.get("file"):
                size = os.path.getsize(os.path.join(s["dir"], "sources", x["file"])) / 1_000_000
                detail += f" · {size:.2f} MB"
                links = (f'<a class="btn" href="{e(source_url(cfg, s, x))}" target="_blank" rel="noopener">Open</a>'
                         f'<a class="btn" href="{e(source_url(cfg, s, x, True))}">Download</a>')
            elif x.get("url"):
                links = f'<a class="btn" href="{e(x["url"])}" target="_blank" rel="noopener">Read online ↗</a>'
            note = f'<p class="source-note">{e(x["note"])}</p>' if x.get("note") else ""
            rows.append(f'<article class="source-row" id="src-{e(x["id"])}">'
                        f'<span class="source-id">{e(x["id"])}</span><div class="source-info">'
                        f'<h3>{e(x["title"])}</h3><p>{e(detail)}</p>{note}</div>'
                        f'<div class="source-actions">{links}</div></article>')
        if rows:
            out.append(f'<section><h2 class="h">{e(title)}</h2>' + "\n".join(rows) + '</section>')
    return "\n".join(out)


def load_subjects():
    subs = []
    for slug in sorted(os.listdir(SUBJECTS)):
        d = os.path.join(SUBJECTS, slug)
        if not os.path.isdir(d):
            continue
        p = os.path.join(d, "subject.json")
        if not os.path.isfile(p):
            err(f"subjects/{slug}: missing subject.json")
            continue
        try:
            s = json.loads(read(p))
        except ValueError as ex:
            err(f"subjects/{slug}/subject.json: invalid JSON ({ex})")
            continue
        if not re.fullmatch(r"[a-z0-9-]+", slug):
            err(f"subjects/{slug}: folder name must be lowercase letters, digits and dashes")
        missing = [k for k in REQUIRED_SUBJECT if k not in s]
        if missing:
            err(f"subjects/{slug}/subject.json: missing fields {missing}")
            continue
        s["slug"], s["dir"] = slug, d
        validate_sources(s)
        s["videos"] = {}
        vp = os.path.join(d, "videos.json")   # optional: YouTube links per section, shown by "Videos" buttons
        if os.path.isfile(vp):
            try:
                s["videos"] = json.loads(read(vp))["units"]
            except (ValueError, KeyError) as ex:
                err(f"subjects/{slug}/videos.json: invalid ({ex})")
        seen = set()
        for u in s["units"]:
            miss = [k for k in REQUIRED_UNIT if k not in u]
            if miss:
                err(f"{s['code']} unit {u.get('n', '?')}: missing fields {miss}")
            u["slug"] = unit_slug(u.get("n", "x"))
            if u["slug"] in seen:
                err(f"{s['code']}: two units map to /{u['slug']}/")
            seen.add(u["slug"])
            u.setdefault("accent", s["accent"])
        listed = {u.get("source") for u in s["units"]}
        stray = [f for f in os.listdir(d) if f.endswith(".html") and f not in listed]
        if stray:
            err(f"subjects/{slug}: HTML files not listed in subject.json (add them or remove them): {stray}")
        subs.append(s)
    subs.sort(key=lambda s: (s.get("order", 99), s["slug"]))
    if not subs:
        err("no subjects found under subjects/")
    return subs


def status(s):
    n, planned = len(s["units"]), s.get("planned")
    if n == 0:
        return "Notes in progress"
    if planned and n < planned:
        return f"{n} of {planned} units ready"
    return f"{n} unit{'s' if n != 1 else ''}"


CHANGE_MAX = 60


def check_changelog(s):
    """Readers see `text`, so it stays a short one-liner. `detail` is only a record and is never shown."""
    for x in s["changelog"]:
        if len(x.get("text", "")) > CHANGE_MAX:
            err(f"{s['slug']}: changelog text of {x['date']} is over {CHANGE_MAX} characters. Write a one-liner such as "
                "\"YouTube videos added\" and move the rest to \"detail\"")
        if not x.get("text") and not x.get("detail"):
            err(f"{s['slug']}: changelog entry of {x['date']} has neither text nor detail")


def changelog_items(entries, code=None, slug=None, limit=5):
    out = []
    for entry in sorted((x for x in entries if x.get("text")), key=lambda x: x["date"], reverse=True)[:limit]:
        tags = ""
        if code:
            tags += f'<a class="s" href="{slug}/">{e(code)}</a>'
        tags += "".join(f'<span class="u">U{e(str(k))}</span>' for k in entry.get("units", []))
        out.append(f'<li><time datetime="{entry["date"]}">{human(entry["date"])}</time>'
                   f'<div>{tags}{e(entry["text"])}</div></li>')
    return out


def app_box(url):
    """The reader app on the home page: one line per system, with its size. Nothing before the first release."""
    rows = {}
    if os.path.isfile(reader.RELEASES):
        for line in read(reader.RELEASES).splitlines():
            f = line.split("\t")
            if len(f) == 6:
                rows[f[0]] = (int(f[2]), f[5])
    fonts = rows.get("fonts", (0, ""))[0]
    out = []
    for key, name, cmd in (("android-arm64", "Android", ""), ("windows-x86_64", "Windows", f"irm {url}/get.ps1 | iex"), ("linux-x86_64", "Linux", f"curl -fsSL {url}/get.sh | sh")):
        if key not in rows:
            continue
        size, link = rows[key]
        mb = f"{max((size + (fonts if cmd else 0)) / 1048576, .1):.1f} MB"
        act = (f'<code>{e(cmd)}</code><button type="button" data-copy="{e(cmd)}">Copy</button>' if cmd
               else f'<a class="get" href="{e(link)}">Download</a>')
        hint = {"Windows": "paste in PowerShell", "Linux": "paste in a terminal"}.get(name, "open the file to install")
        out.append(f'<li><span><b>{name}</b> {mb}<small>{hint}</small></span>{act}</li>')
    if not out:
        return ""
    return ('<section class="getapp" id="app"><h2 class="h">Want a native reader?</h2>'
            '<p>A small, fast app. Works offline and updates itself. The notes (@NOTES@) download on first start.</p>'
            '<ul>' + "".join(out) + '</ul></section>\n<script>document.querySelectorAll("[data-copy]").forEach(function(b){b.onclick=function(){'
            'navigator.clipboard.writeText(b.dataset.copy).then(function(){b.textContent="Copied \\u2713"},function(){getSelection().selectAllChildren(b.previousElementSibling)})}});</script>')


def study_box(units, up, script, everything=False):
    """"Study with AI": pick a unit, copy a short prompt that links its topics. units: entries made in main()."""
    if not units:
        return ""
    opts = [f'<option value="{up}ai/all.txt">All subjects</option>'] if everything else []
    for code in dict.fromkeys(x["code"] for x in units):
        opts.append(f'<optgroup label="{e(code)}">' + "".join(
            f'<option value="{up}{x["path"]}pack/start.txt" data-all="{up}{x["path"]}pack/all.txt" '
            f'data-size="{round(x["size"] / 4000)}">{e(code)} · Unit {e(str(x["n"]))}</option>'
            for x in units if x["code"] == code) + "</optgroup>")
    return ('<section class="study" id="study"><h2 class="h">Study with AI</h2>'
            '<p>Copy, paste into ChatGPT, Claude or Gemini, then say <b>next</b> after each topic. On a free plan, start a new chat for each unit.</p>'
            '<div class="row"><select id="studyPick" aria-label="What to study">' + "".join(opts) + '</select>'
            '<button type="button" id="studyCopy">Copy prompt</button></div>'
            '<p class="small"><a id="studyView" target="_blank">See the text</a>'
            '<span id="studyFile"> · AI can\'t open links? <a id="studyAll" download>Download the unit</a> and attach it '
            '(<span id="studySize"></span>k tokens)</span></p></section>\n<script>\n' + script + "</script>")


def main():
    cfg = json.loads(read(os.path.join(SITE, "site.json")))
    ver = version()
    chrome_t = read(os.path.join(SITE, "unit-chrome.html"))
    home_t = read(os.path.join(SITE, "home.html"))
    subject_t = read(os.path.join(SITE, "subject.html"))
    sources_t = read(os.path.join(SITE, "sources.html"))
    paper_t = read(os.path.join(SITE, "paper.html"))
    theme_js = read(os.path.join(SITE, "theme-menu.js"))
    search_js = read(os.path.join(SITE, "search.js"))
    style = read(os.path.join(SITE, "landing.css"))
    code_style = read(os.path.join(SITE, "code-highlight.css"))
    guide_base = read(os.path.join(SITE, "guide-base.css"))
    sidebar_top_t = read(os.path.join(SITE, "sidebar-top.html"))
    base_rules = set(css_rules(guide_base))
    # goes last in <head>: after each guide's own light/dark script and styles, so the reader's theme wins before first paint
    theme_head = ("<style>\n" + themes.css() + "</style>\n<script>"
                  + themes.head_js() + "</script>\n")

    # visitor counts (GoatCounter: no cookies, no login); skipped for localhost and saved copies
    gc = cfg.get("goatcounter")
    analytics = (f'<script data-goatcounter="https://{gc}.goatcounter.com/count" async '
                 f'src="https://gc.zgo.at/count.js"></script>') if gc else ""

    subjects = load_subjects()
    if errors:
        print("BUILD FAILED — nothing was deployed:\n  - " + "\n  - ".join(errors), file=sys.stderr)
        sys.exit(1)

    if os.path.isdir(OUT):
        shutil.rmtree(OUT)
    os.makedirs(OUT)

    def finish_page(name, c, unit, chrome, side_values, out_path):
        """Answer toggles, folded notes, code colours, shared styles, sidebar top and toolbar; then write the page."""
        wrapped = skipped = 0
        try:
            page, wrapped, skipped = wrap_answers(mark_labelled_parts(c), unit)
        except ValueError as ex:
            err(f"{name}: answer transform: {ex}")
            page = c
        page, folded = fold_notes(page, QuestionScanner)
        validate_unit(name + " with answer controls", page)
        page = highlight_code_blocks(page)
        if "syntax-" in page:
            page = page.replace("</head>", "<style>\n" + code_style + "</style>\n</head>", 1)
        page = page.replace("</head>", '<meta name="robots" content="noindex, nofollow">\n' + theme_head + "</head>", 1)
        # shared guide styles go where the guide links them, so the guide's own <style> still overrides
        page = GUIDE_BASE_LINK.sub(lambda _: "<style>/* shared: site/guide-base.css */\n" + guide_base + "</style>", page, count=1)
        side_top = fill(sidebar_top_t, side_values, name + " sidebar top")
        page = SIDEBAR_OPEN.sub(lambda m: m.group(0) + side_top, page, count=1)
        i = page.rfind("</body>")
        page = page[:i] + chrome + "\n<script>" + theme_js + "</script>\n" + page[i:]
        write(out_path, page)
        return page, wrapped, skipped, folded

    search, subject_cards, all_log, built, unsolved = [], [], [], {}, []
    answer_count, answer_skipped, fold_count, paper_answers = 0, 0, 0, 0
    study, study_js = [], read(os.path.join(SITE, "study.js"))   # units a chatbot can be given
    for s in subjects:
        code, slug = s["code"], s["slug"]
        cards, guides = [], {}
        for u in s["units"]:
            n, src = u["n"], os.path.join(s["dir"], u["source"])
            name = f"{code} Unit {n}"
            if not os.path.isfile(src):
                err(f"{name}: source file missing: subjects/{slug}/{u['source']}")
                continue
            c = read(src)
            guides[u["slug"]] = papers.Guide(u["slug"], c, QuestionScanner)
            if len(GUIDE_BASE_LINK.findall(c)) != 1:
                err(f"{name}: needs exactly one <link rel=\"stylesheet\" href=\"…/guide-base.css\" data-guide-base> in <head>")
            check_guide_css(name, c, base_rules)
            check_svg_colours(name, c, base_rules)
            if not SIDEBAR_OPEN.search(c):
                err(f"{name}: no <nav class=\"sidebar\"> found")
            raw = c
            c = render_citations(name, c, s, cfg)
            validate_unit(name, c)
            secs = sections(c)
            packed = build_packs(cfg, s, u, raw, os.path.join(OUT, slug, u["slug"], "pack"),
                                 f'{cfg["url"]}/{slug}/{u["slug"]}/', secs, err)
            if packed:
                study.append({"slug": slug, "code": code, "course": s["course"], "n": n, "title": u["title"],
                              "path": f"{slug}/{u['slug']}/", "url": f'{cfg["url"]}/{slug}/{u["slug"]}/',
                              "size": os.path.getsize(os.path.join(OUT, slug, u["slug"], "pack", "all.txt"))})
            if not secs:
                err(f"{name}: no sections found (expected <section class=\"section\" id=...>)")
            ids = set(re.findall(r'id="([\w-]+)"', c))

            topics = [x for x in secs if re.match(r"\d", x["tag"])]
            nfig = len(set(re.findall(r'class="cap"[^>]*>\s*(?:<[^>]+>\s*)*Fig (\d+[a-z]?)\.', c)))
            nq = len(re.findall(r'class="qbox"', c))
            path = f"{slug}/{u['slug']}/"

            for x in secs:
                search.append({"s": slug, "c": code, "n": str(n), "g": x["tag"], "t": x["title"],
                               "u": f"{path}#{x['id']}", "x": x["text"][:3000]})

            vids = unit_videos(name, c, s["videos"].get(str(n), []))
            chrome = fill(chrome_t, {
                "VIDEOS_JSON": json.dumps(vids, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/") if vids else "null",
                "UPDATED_HUMAN": human(u["updated"]), "UPDATED": u["updated"], "VERSION": ver,
                "ANALYTICS": analytics, "REPO": cfg["repo"], "CODE": e(code), "CODE_JS": js_str(code), "CODE_Q": code.replace(" ", "+"),
                "UNIT_N": e(str(n)), "UNIT_N_JS": js_str(n), "UNIT_N_Q": str(n).replace(" ", "+"),
                "UNIT_TITLE_JS": js_str(u["title"]), "DOWNLOAD_NAME": e(u["source"], quote=True),
                "COURSE_JS": js_str(s["course"]), "COURSE_CODE_JS": js_str(s.get("course_code", "")),
                "SITE_URL": cfg["url"], "PAGE_URL_JS": js_str(f'{cfg["url"]}/{slug}/{u["slug"]}/'),
                "SUBJECT_SLUG": slug, "PACKS_JSON": json.dumps(packed), "UP": "../", "WHAT": "unit", "ASKAI_ON": "true",
                "LABEL_JS": js_str(f"Unit {n}"), "LABEL_Q": f"Unit+{n}".replace(" ", "+"),
            }, name + " toolbar")
            side_values = {
                "CODE": e(code), "COURSE": e(s["course"]), "SUBJECT_SLUG": slug, "SITE_URL": cfg["url"], "UP": "../",
                "LABEL": f"Unit {e(str(n))}", "WHAT": "unit", "WHAT_CAP": "Unit",
                "ACCENT": e(u.get("accent") or s.get("accent") or "var(--blue)", quote=True)}
            page, wrapped, skipped, folded = finish_page(name, c, n, chrome, side_values, os.path.join(OUT, slug, u["slug"], "index.html"))
            answer_count += wrapped
            answer_skipped += skipped
            fold_count += folded
            built[path] = set(re.findall(r'id="([\w-]+)"', page))

            tag = f"Unit {n}" if re.fullmatch(r"\d+\w?", str(n)) else str(n)
            cards.append(
                f'<div class="unit" style="--accent:{u["accent"]}"><span class="no">{e(tag)}</span>'
                f'<h3><a href="{u["slug"]}/">{e(u["title"])}</a></h3><div class="acts">'
                f'<a class="btn" href="{u["slug"]}/index.html" download="{e(u["source"], quote=True)}">Download</a></div></div>')

        if not s["units"]:
            cards.append('<div class="empty">The notes for this subject are still being written. '
                         'Units appear here as soon as they are finished.</div>')
        # solved question papers
        paper_dir = os.path.join(s["dir"], "papers")
        plist, solved = papers.load(paper_dir, err, code), {}
        for pid, meta, qs in plist:
            name, label, path = f"{code} paper {pid}", f'{meta["title"]} {meta["year"]}', f"{slug}/papers/{pid}/"
            (title, css, nav, body), missing = papers.render(pid, meta, qs, guides, paper_dir, code, s["course"], plist, err)
            solved[pid] = len(qs) - len(missing)
            if missing:
                unsolved.append(f"{name}: {', '.join(missing)}")
            c = fill(paper_t, {"PAPER_TITLE": title, "PAPER_CSS": css, "PAPER_NAV": nav, "PAPER_BODY": body}, name)
            check_svg_colours(name, c, base_rules)
            c = render_citations(name, c, s, cfg)
            validate_unit(name, c)
            for t in re.findall(r'href="\.\./\.\./(unit-[\w-]+)/#([\w-]+)"', c):
                if t[1] not in built.get(f"{slug}/{t[0]}/", set()):
                    err(f"{name}: link to a missing place ../../{t[0]}/#{t[1]}")
            for x in sections(c):
                search.append({"s": slug, "c": code, "n": "", "g": f'{label} Q{x["tag"]}', "t": x["title"], "u": f"{path}#{x['id']}", "x": x["text"][:1200]})
            chrome = fill(chrome_t, {
                "VIDEOS_JSON": "null", "UPDATED_HUMAN": human(meta["updated"]), "UPDATED": meta["updated"], "VERSION": ver, "ANALYTICS": analytics,
                "REPO": cfg["repo"], "CODE": e(code), "CODE_JS": js_str(code), "CODE_Q": code.replace(" ", "+"), "UNIT_N_JS": js_str(label),
                "UNIT_TITLE_JS": "solved paper", "DOWNLOAD_NAME": e(f"{code} {label} solved.html", quote=True), "COURSE_JS": js_str(s["course"]),
                "COURSE_CODE_JS": js_str(s.get("course_code", "")), "SITE_URL": cfg["url"], "PAGE_URL_JS": js_str(f'{cfg["url"]}/{path}'),
                "SUBJECT_SLUG": slug, "PACKS_JSON": "[]", "UP": "../../", "WHAT": "paper", "ASKAI_ON": "false",
                "LABEL_JS": js_str(label), "LABEL_Q": quote(label).replace("%20", "+")}, name + " toolbar")
            page, wrapped, skipped, folded = finish_page(name, c, pid, chrome, {
                "CODE": e(code), "COURSE": e(s["course"]), "SUBJECT_SLUG": slug, "SITE_URL": cfg["url"], "UP": "../../", "LABEL": e(meta["title"]),
                "WHAT": "paper", "WHAT_CAP": "Paper", "ACCENT": e(s.get("accent") or "var(--blue)", quote=True)}, os.path.join(OUT, slug, "papers", pid, "index.html"))
            fold_count += folded
            paper_answers += wrapped
            built[path] = set(re.findall(r'id="([\w-]+)"', page))
            for im in meta["images"]:
                os.makedirs(os.path.join(OUT, slug, "papers", "img"), exist_ok=True)
                if os.path.isfile(os.path.join(paper_dir, "img", im["file"])):
                    shutil.copy(os.path.join(paper_dir, "img", im["file"]), os.path.join(OUT, slug, "papers", "img", im["file"]))
        papers_box = ""
        if plist:
            papers_box = '<h2 class="h">Solved papers</h2>\n<div class="papers">\n' + papers.cards(plist, "papers/", solved) + "\n</div>\n"
            by_year = {}
            for x in plist:
                by_year.setdefault(x[1]["year"], []).append(x)
            groups = "\n".join(f'<h2 class="h">{e(y)}</h2><div class="papers">{papers.cards(v, "", solved)}</div>' for y, v in by_year.items())
            write(os.path.join(OUT, slug, "papers", "index.html"), fill(sources_t, {
                "STYLE": style, "TITLE": e(s["title"]), "CODE": e(code), "SITE_TITLE": e(cfg["title"]), "PAGE_KIND": "Question papers", "PAGE_NAME": "Solved papers",
                "PAGE_SUB": "Each page starts with the question paper. Below it, every question is solved in the same way as in the notes.",
                "PAGE_FOOT": "Answers are taken from the unit notes where the same question is solved there.",
                "SOURCES": groups, "THEME_HEAD": theme_head, "THEME_LINKS": theme_js, "ANALYTICS": analytics}, f"{code} papers"))

        check_changelog(s)
        log = changelog_items(s["changelog"], limit=3)
        if not log:
            log = ['<li class="none">Nothing yet.</li>']
        all_log += [dict(x, code=code, slug=slug) for x in s["changelog"]]
        dates = [u["updated"] for u in s["units"]] + [x["date"] for x in s["changelog"]]
        latest = max(dates) if dates else None

        page = fill(subject_t, {
            "STYLE": style, "TITLE": e(s["title"]), "COURSE": e(s["course"]), "CODE": e(code),
            "SITE_TITLE": e(cfg["title"]),
            "UPDATED": f"Updated {human(latest)}" if latest else "In progress",
            "ANALYTICS": analytics, "VERSION": ver, "REPO": cfg["repo"], "ISSUE_Q": code.replace(" ", "+"),
            "UNITS": "\n".join(cards), "CHANGELOG": "\n".join(log), "PAPERS_BOX": papers_box,
            "STUDY": study_box([x for x in study if x["slug"] == slug], "../", study_js),
            "THEME_HEAD": theme_head, "THEME_LINKS": theme_js, "SEARCH_JS": search_js, "SEARCH_BASE": "../", "SEARCH_SCOPE": js_str(slug),
            "SEARCH_HINT": e(s.get("search_hint", "e.g. a topic, algorithm or definition")),
            "HIDE_IF_EMPTY": "" if s["units"] else " hidden",
        }, f"{code} landing")
        write(os.path.join(OUT, slug, "index.html"), page)

        source_page = fill(sources_t, {
            "STYLE": style, "TITLE": e(s["title"]), "CODE": e(code), "SITE_TITLE": e(cfg["title"]),
            "PAGE_KIND": "Source register", "PAGE_NAME": "Sources", "PAGE_SUB": "These are the materials the notes were built from.",
            "PAGE_FOOT": "Faculty PDFs open and download from GitHub. Textbooks are cited only; use your own copy.",
            "SOURCES": source_groups(cfg, s), "THEME_HEAD": theme_head, "THEME_LINKS": theme_js, "ANALYTICS": analytics,
        }, f"{code} sources")
        write(os.path.join(OUT, slug, "sources", "index.html"), source_page)
        source_path = f"{slug}/sources/"
        built[source_path] = set(re.findall(r'id="([\w-]+)"', source_page))
        kind_labels = {"deck": "Lecture deck", "notes": "Faculty notes", "papers": "Question papers",
                       "qbank": "Question bank", "lab": "Lab manual", "book": "Textbook"}
        for x in s.get("sources", []):
            search.append({"s": slug, "c": code, "n": "", "g": "Source " + x["id"],
                           "t": x["title"], "u": source_path + "#src-" + x["id"],
                           "x": " ".join([kind_labels[x["kind"]], x["title"], x.get("by", ""), x.get("note", "")])})

        e_course = e(s["course"]) + (f' <span class="cc">{e(s["course_code"])}</span>' if s.get("course_code") else "")
        ready = "ready" if s["units"] else "wip"
        subject_cards.append(
            f'<a class="subject {ready}" href="{slug}/" style="--accent:{s["accent"]}">'
            f'<div class="code">{e(code)}</div><h3>{e_course}</h3>'
            f'<div class="status">{e(status(s))}' + '</div></a>')

    dates = [x["date"] for x in all_log] + [u["updated"] for s in subjects for u in s["units"]]
    latest = max(dates) if dates else date.today().isoformat()
    # the same news for several subjects on one day is one line with several subject tags
    news = {}
    for x in sorted((x for x in all_log if x.get("text")), key=lambda x: x["date"], reverse=True):
        key = (x["date"], x["text"]) if not x.get("units") else (x["date"], x["text"], x["slug"])
        news.setdefault(key, []).append(x)
    home_log = []
    for group in list(news.values())[:5]:
        first, *rest = group
        item = changelog_items([first], code=first["code"], slug=first["slug"])[0]
        more = "".join(f'<a class="s" href="{x["slug"]}/">{e(x["code"])}</a>' for x in rest)
        home_log.append(item.replace("</a>", "</a>" + more, 1))
    home = fill(home_t, {
        "STYLE": style, "TITLE": e(cfg["title"]),
        "UPDATED_HUMAN": human(latest), "VERSION": ver, "REPO": cfg["repo"], "ANALYTICS": analytics,
        "SUBJECTS": "\n".join(subject_cards),
        "STUDY": study_box(study, "", study_js, everything=True), "APP": app_box(cfg["url"]),
        "CHANGELOG": "\n".join(home_log) or '<li class="none">Nothing yet.</li>',
        "THEME_HEAD": theme_head, "THEME_LINKS": theme_js, "SEARCH_JS": search_js, "SEARCH_BASE": "", "SEARCH_SCOPE": "",
    }, "home")
    write(os.path.join(OUT, "index.html"), home)
    os.makedirs(os.path.join(OUT, "ai"), exist_ok=True)
    write_text(os.path.join(OUT, "ai", "all.txt"), all_prompt(cfg, study))
    write(os.path.join(OUT, "search.json"), json.dumps(search, ensure_ascii=False, separators=(",", ":")))
    write(os.path.join(OUT, "ask-ai.js"), read(os.path.join(SITE, "ask-ai.js")))
    # search engines and AI training crawlers stay out; the fetchers an AI chat uses when a
    # student pastes a link are let in, so the "Ask AI" link to the notes can be read
    write(os.path.join(OUT, "robots.txt"),
          "User-agent: ChatGPT-User\nUser-agent: Claude-User\nUser-agent: Perplexity-User\nAllow: /\n\n"
          "User-agent: *\nDisallow: /\n")
    write(os.path.join(OUT, "404.html"),
          '<!DOCTYPE html><meta charset="utf-8"><meta name="robots" content="noindex">'
          '<meta name="viewport" content="width=device-width,initial-scale=1"><title>Not found</title>'
          '<body style="font:16px system-ui;padding:48px 20px;max-width:640px;margin:auto">'
          '<h1>Page not found</h1><p><a href="/">Go to all subjects</a></p></body>')

    # every search link must point at a real section of a built page
    for x in search:
        p, _, anchor = x["u"].partition("#")
        if anchor not in built.get(p, set()):
            err(f"search link broken: {x['u']}")

    for d, _, fs in os.walk(OUT):
        for f in fs:
            if f.lower().endswith(".pdf"):
                err(f"public must contain no PDFs: {os.path.relpath(os.path.join(d, f), OUT)}")

    # the same pages for the native reader app. On Render a problem here is only printed and the
    # reader files are left out (the app keeps the notes it has), so it can never hold up the website
    bad = []
    try:
        n, kb = reader.build(OUT, cfg["url"], ver, reader.app_version(), bad.append)
        print(f"Reader app: {n} files, {kb // 1024} KB")
        home_file = os.path.join(OUT, "index.html")
        write(home_file, read(home_file).replace("@NOTES@", f"{round(kb / 1048576)} MB"))
        for f in ("get.sh", "get.ps1"):      # the one-line installers shown on the home page
            write(os.path.join(OUT, f), read(os.path.join(SITE, f)).replace("@SITE@", cfg["url"]))
    except Exception as x:
        bad.append(f"reader: {type(x).__name__}: {x}")
        home_file = os.path.join(OUT, "index.html")
        write(home_file, read(home_file).replace(" (@NOTES@)", ""))
    if bad and os.environ.get("RENDER"):
        shutil.rmtree(os.path.join(OUT, "reader"), ignore_errors=True)
        print("warning: no reader files:\n  - " + "\n  - ".join(bad))
    else:
        for m in bad:
            err(m)

    size = sum(os.path.getsize(os.path.join(d, f)) for d, _, fs in os.walk(OUT) for f in fs)
    if errors:
        print("BUILD FAILED — nothing was deployed:\n  - " + "\n  - ".join(errors), file=sys.stderr)
        sys.exit(1)
    if unsolved:
        print("Questions without an answer yet:\n  - " + "\n  - ".join(unsolved))
    summary = ", ".join(f"{s['code']} {len(s['units'])}" for s in subjects)
    print(f"OK: {len(subjects)} subjects ({summary} units), {len(search)} searchable sections, "
          f"{answer_count} answer toggles, {answer_skipped} empty qboxes skipped, {fold_count} source notes folded, {paper_answers} paper answers, "
          f"{size/1024:.0f} KB total, version {ver}, latest update {latest}")


if __name__ == "__main__":
    main()
