"""Writes every theme from site/themes.json: the CSS colour blocks, the menu list, and the native reader's theme file."""
import json, os

HERE = os.path.dirname(os.path.abspath(__file__))
PLAIN = {"light", "dark"}          # their colours are the plain :root blocks of guide-base.css and landing.css
MONO = "'JetBrains Mono',ui-monospace,monospace"
DARK_ONLY = {"formula-bg", "svg-line", "box-dark", "code-bg"}


def _read(f):
    with open(os.path.join(HERE, f), encoding="utf-8") as fh:
        return fh.read()


def load():
    return json.loads(_read("themes.json"))["themes"]


def root(t):
    return f':root[data-theme="dark"][data-dark="{t["id"]}"]' if t["group"] == "Dark" else f':root[data-light="{t["id"]}"]'


def _look(t):
    """Fonts, corners and shadows: a theme's look beyond its colours."""
    look, r, out = t.get("look", {}), root(t), []
    if look.get("headings") == "mono":
        out.append(f"{r} :is(h1,h2,h3,h4,.brand .title,.navlink,.part-label,.part-divider,.kicker,th,.label,.ans-label,.btn,.paper b){{font-family:{MONO}}}")
        out.append(f"{r} :is(h1,h2,h3,h4,.brand .title,.paper b){{font-weight:500;letter-spacing:0}}")
        out.append(f"{r} .navlink{{font-size:12.6px}}")
    if look.get("corners") == "square":
        out.append(f"{r} body *:not(.dot){{border-radius:0!important}}")
    if look.get("shadows") is False:
        out.append(f"{r}{{--shadow:none}}")
    return out


def css():
    blocks, chips = [], []
    for t in load():
        c = t["colors"]
        if t["id"] not in PLAIN:
            blocks.append(f'/* {t["name"]} */\n{root(t)}{{\n  ' + " ".join(f"--{k}:{v};" for k, v in c.items()) + "\n}")
            blocks += _look(t)
        chips.append(f'.theme-chip[data-chip="{t["id"]}"]{{background:{c["paper"]};color:{c["ink"]}}}')
    return _read("themes.css").replace("/* @themes */", "\n".join(blocks)).replace("/* @chips */", "\n".join(chips))


def head_js():
    return _read("theme-head.js").replace("/*@list*/[]", json.dumps([[t["id"], t["name"], t["group"]] for t in load()], ensure_ascii=False))


def reader(names):
    """Theme file of the native reader: one line per theme, colours in the order of names."""
    out = []
    for t in load():
        c, look = t["colors"], t.get("look", {})
        get = lambda k: c.get(k) or {"formula-bg": "#20232A", "svg-line": c["line"], "box-dark": "#45413A", "code-bg": "#20232A", "mark": c.get("amber-soft")}[k]
        out.append("\t".join(["T", t["id"], t["name"], "1" if t["group"] == "Dark" else "0",
                              "1" if look.get("headings") == "mono" else "0", "1" if look.get("corners") == "square" else "0",
                              ",".join(get(k)[1:] for k in names)]))
    return "\n".join(out) + "\n"
