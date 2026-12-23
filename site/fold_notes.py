"""Fold what most readers don't need the night before an exam: the syllabus map, and the callouts about the
sources rather than the subject (ambiguities, corrections, what was added, scope).

Runs at build time on every guide, so the guides keep plain callouts and nothing has to be marked by hand.
A callout is folded when its label looks like a source note. To decide by hand, put data-fold="yes" or
data-fold="no" on the callout. Links, find-in-page and in-unit search open a folded note by themselves.
"""
import html, re

MAP_IDS = {"syllabus-map", "vm-map", "u5-map"}

# about the material, not the topic
SOURCE_NOTE = re.compile(
    r"source|not in your|materials|\bscope|syllabus|\bcorrect(?:ion|ing)\b|\bclarif|transcri|ambiguous|\bdeck'?s?\b|\bslide|"
    r"differs from|\bmerged|textbook|faculty (?:notes|material)|\bbank was|low priority|gaps? in|reference string on|notes drop|"
    r"notes that can confuse|printed template", re.I)
# plain (non-purple) callouts: only the clear cases
SOURCE_NOTE_ANY = re.compile(r"^(?:verified\b|checked in code|2026 update|scope\b|problems not reproduced|how the sources|sequential half)", re.I)
# changes what the reader must write in the answer: stays open
KEEP = re.compile(r"reading of (?:the|this) question|gaps in the question|common (?:slip|mistake)|exam tip", re.I)


def text(fragment):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", fragment))).strip()


def is_source_note(node, label):
    mark = node.attrs.get("data-fold")
    if mark:
        return mark == "yes"
    if not label or KEEP.search(label):
        return False
    return bool(SOURCE_NOTE_ANY.search(label) or (node.has_class("clarify") and SOURCE_NOTE.search(label)))


def fold_notes(content, scanner_class):
    """Wrap source notes and the syllabus map in <details class="src-note">. Returns (content, count)."""
    inserts = []   # (position, order, text)
    count = 0

    def wrap(start, end, summary, cls="src-note"):
        nonlocal count
        inserts.append((start, f'<details class="{cls}"><summary>{html.escape(summary, quote=False)}</summary>'))
        inserts.append((end, "</details>"))
        count += 1

    def label_of(node):
        for x in node.children:
            if x.has_class("label"):
                return text(content[x.inner:x.close])
        return ""

    def walk(node):
        for x in node.children:
            if x.tag == "details" or x.tag == "svg":
                continue
            if x.tag == "section" and x.attrs.get("id") in MAP_IDS:
                fold_map(x)
                continue
            if x.has_class("callout"):
                label = label_of(x)
                if is_source_note(x, label):
                    wrap(x.start, x.end, label)
                    continue
            walk(x)

    def fold_map(section):
        """Everything but the heading, the teaching callouts and the back-to-top link goes in one fold."""
        run = None
        parts = []
        for x in section.children:
            keep = (x.has_class("section-head") or x.has_class("backtotop") or x.tag == "h1" or
                    (x.has_class("callout") and not is_source_note(x, label_of(x))))
            if keep:
                run = None
            elif run:
                run[1] = x.end
            else:
                run = [x.start, x.end]
                parts.append(run)
        for i, (a, b) in enumerate(parts):
            wrap(a, b, "Show the syllabus map and source notes" if i == 0 else "More source notes", "src-note map-note")

    walk(scanner_class(content).stack[0])
    for pos, new in sorted(inserts, key=lambda x: x[0], reverse=True):
        content = content[:pos] + new + content[pos:]
    return content, count
