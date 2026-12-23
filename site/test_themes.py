import os, re, unittest
HERE = os.path.dirname(os.path.abspath(__file__))


def read(f):
    with open(os.path.join(HERE, f), encoding="utf-8") as fh:
        return fh.read()


class Themes(unittest.TestCase):
    def test_every_theme_sets_every_colour_and_has_a_chip(self):
        css, ids = read("themes.css"), re.findall(r"\['(\w+)','[^']+','(?:Light|Dark)'\]", read("theme-head.js"))
        dark = re.search(r':root\[data-theme="dark"\]\{(.*?)\}', read("guide-base.css"), re.S).group(1)
        need = set(re.findall(r"--([\w-]+):", dark)) - {"shadow"}
        self.assertEqual(10, len(ids))
        for i in ids:
            self.assertIn(f'.theme-chip[data-chip="{i}"]', css)
            if i not in ("light", "dark"):
                block = re.search(r'\[data-(?:dark|light)="%s"\]\{(.*?)\}' % i, css, re.S).group(1)
                need_here = need - ({"formula-bg", "svg-line"} if f'data-light="{i}"' in css else set())
                self.assertEqual(set(), need_here - set(re.findall(r"--([\w-]+):", block)), i)

    def test_shared_dark_diagram_rules_use_tokens(self):
        bad = [l for l in read("guide-base.css").split("\n") if re.match(r':root\[data-theme="dark"\] svg', l) and re.search(r"\{(fill|stroke):#", l) and "#8A9096" not in l]
        self.assertEqual([], bad)


if __name__ == "__main__":
    unittest.main()
