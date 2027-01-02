import json, os, re, unittest

import themes

HERE = os.path.dirname(os.path.abspath(__file__))


def read(f):
    with open(os.path.join(HERE, f), encoding="utf-8") as fh:
        return fh.read()


class Themes(unittest.TestCase):
    def test_every_theme_sets_every_colour_and_has_a_chip(self):
        css, ids = themes.css(), [t["id"] for t in themes.load()]
        dark = re.search(r':root\[data-theme="dark"\]\{(.*?)\}', read("guide-base.css"), re.S).group(1)
        need = set(re.findall(r"--([\w-]+):", dark)) - {"shadow"}
        self.assertEqual(len(ids), len(set(ids)))
        self.assertIn(json.dumps(ids[0]), themes.head_js())
        for i in ids:
            self.assertIn(f'.theme-chip[data-chip="{i}"]', css)
            if i not in ("light", "dark"):
                block = re.search(r'\[data-(?:dark|light)="%s"\]\{(.*?)\}' % i, css, re.S).group(1)
                need_here = need - ({"formula-bg", "svg-line"} if f'data-light="{i}"' in css else set())
                self.assertEqual(set(), need_here - set(re.findall(r"--([\w-]+):", block)), i)

    def test_plain_themes_match_the_stylesheets(self):
        got = {t["id"]: t["colors"] for t in themes.load()}
        for f in ("guide-base.css", "landing.css"):
            for i, sel in (("light", r":root"), ("dark", r':root\[data-theme="dark"\]')):
                block = re.search(sel + r"\{(.*?)\}", read(f), re.S).group(1)
                for k, v in re.findall(r"--([\w-]+):\s*(#[0-9A-Fa-f]{6})", block):
                    self.assertEqual(v.upper(), got[i][k].upper(), f"{f} {i} --{k}")

    def test_text_is_readable_in_every_theme(self):
        def lum(h):
            v = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
            v = [x / 12.92 if x <= .04045 else ((x + .055) / 1.055) ** 2.4 for x in v]
            return .2126 * v[0] + .7152 * v[1] + .0722 * v[2]
        for t in themes.load():
            c = t["colors"]
            for k in ("body", "ink", "ink-soft", "blue"):
                for bg in ("paper", "surface"):
                    a, b = sorted((lum(c[k]), lum(c[bg])))
                    self.assertGreaterEqual((b + .05) / (a + .05), 4.5, f'{t["id"]}: {k} on {bg}')

    def test_shared_dark_diagram_rules_use_tokens(self):
        bad = [l for l in read("guide-base.css").split("\n") if re.match(r':root\[data-theme="dark"\] svg', l) and re.search(r"\{(fill|stroke):#", l) and "#8A9096" not in l]
        self.assertEqual([], bad)


if __name__ == "__main__":
    unittest.main()
