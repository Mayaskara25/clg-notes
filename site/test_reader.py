import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import reader


def page(body, css="", head=""):
    bad = []
    p = reader.Page(f"<!DOCTYPE html><html><head><title>T</title><style>{css}</style>{head}</head><body><main class='main'>{body}</main><div class='wrap'></div></body></html>",
                    "os/unit-1/", "https://x.test", {"os/", "os/unit-1/"}, {}, bad.append)
    return p, bad


def main(body, css=""):
    p, bad = page(f"<div class='shell'><main class='main'>{body}</main></div>", css)
    return p, bad, p.output()


class Css(unittest.TestCase):
    def style(self, body, css, mark):
        p, bad, out = main(body, css)
        self.assertEqual(bad, [])
        L = out.split("\n")
        S = [l[2:] for l in L if l.startswith("S\t")]
        Q = [l.split("\t")[1:] for l in L if l.startswith("Q\t")]
        line = L[next(i for i, l in enumerate(L) if l == "T\t" + mark) - 1]
        return [dict(x.split("=") for x in S[int(q)].split(";")) for q in Q[int(line.split("\t")[1])]]

    def test_order_specificity_important(self):
        s = self.style("<p class='a' id='i'>x</p>", "p{color:#111111}.a{color:#222222}p{color:#333333}", "x")
        self.assertEqual(s[0]["fg"], "#222222")
        s = self.style("<p class='a' id='i'>x</p>", "p{color:#111111!important}#i{color:#222222}", "x")
        self.assertEqual(s[0]["fg"], "#111111")

    def test_four_cases(self):
        s = self.style("<p>x</p>", 'p{padding:4px;color:#111111}:root[data-theme="dark"] p{color:#EEEEEE}@media(max-width:760px){p{padding:2px}}', "x")
        self.assertEqual([(c["fg"], c["pt"]) for c in s], [("#111111", "4"), ("#EEEEEE", "4"), ("#111111", "2"), ("#EEEEEE", "2")])

    def test_theme_names_and_variables(self):
        s = self.style("<p>x</p>", ":root{--blue:#123456;--own:5px}p{color:var(--blue);margin-top:var(--own);width:calc(100% - 20px)}", "x")
        self.assertEqual((s[0]["fg"], s[0]["mt"], s[0]["w"]), ("@blue", "5", "p100-20"))

    def test_labels_can_change_font_with_the_theme(self):
        s = self.style("<p class='navlink'><b>x</b></p>", "p{font-family:Inter,sans-serif}", "x")
        self.assertEqual(s[0]["ff"], "l")
        s = self.style("<p class='label'>x</p>", "p{font-family:'JetBrains Mono',monospace}", "x")
        self.assertEqual(s[0]["ff"], "m")

    def test_unknown_css_is_reported(self):
        _, bad, _ = main("<p>x</p>", "p{columns:3}")
        self.assertTrue(any("columns" in b for b in bad))


class Content(unittest.TestCase):
    def test_lost_text_is_reported(self):
        p, bad, _ = main("<p>kept</p>")
        p.check()
        self.assertEqual(bad, [])
        p.bodyel.find(lambda n: n.tag == "p").kids.append("added later")
        p.check()
        self.assertTrue(any("text was lost" in b for b in bad))

    def test_links(self):
        _, _, out = main("<p><a href='../'>up</a><a href='#q'>here</a><a href='../../other.pdf'>pdf</a><a href='https://y.test/'>web</a></p>")
        for h in ("href=/os/\n", "href=/os/unit-1/#q\n", "href=https://x.test/other.pdf\n", "href=https://y.test/\n"):
            self.assertIn(h, out)

    def test_diagram(self):
        _, bad, out = main("<svg viewBox='0 0 100 50'><defs><marker id='m' viewBox='0 0 10 10' refX='10' refY='5' markerWidth='5' markerHeight='5' orient='auto'>"
                           "<path d='M0 0L10 5L0 10z' fill='#1D4E89'/></marker></defs><g transform='translate(10,0)'><rect width='20' height='10' fill='#FFFFFF' stroke='#1C1E21'/></g>"
                           "<line x1='0' y1='20' x2='50' y2='20' stroke='#1D4E89' marker-end='url(#m)'/><text x='5' y='40' text-anchor='middle'>A<tspan dy='3'>1</tspan></text></svg>")
        self.assertEqual(bad, [])
        self.assertIn("P\t@surface\tz10,0,30,0,30,10,10,10", out)
        self.assertIn("L\t@blue\t1\tb\t0,20,50,20", out)
        self.assertIn("P\t@blue\tz45,17.5,50,20,45,22.5", out)
        self.assertIn("t\t5\t40\tm\t0", out)

    def test_unknown_diagram_part(self):
        _, bad, _ = main("<svg viewBox='0 0 9 9'><foreignObject/></svg>")
        self.assertTrue(any("foreignobject" in b for b in bad))


class Releases(unittest.TestCase):
    def test_newest_version(self):
        import tempfile
        old, f = reader.RELEASES, tempfile.NamedTemporaryFile("w", suffix=".txt")
        f.write("linux-x86_64\t2\t1\ta\tb\t/u\nandroid-arm64\t3\t1\ta\tb\t/u\n")
        f.flush()
        try:
            reader.RELEASES = f.name
            self.assertEqual(reader.app_version(), 3)
            reader.RELEASES = f.name + ".none"
            self.assertEqual(reader.app_version(), 0)
        finally:
            reader.RELEASES = old


class Installers(unittest.TestCase):
    def test_home_page_box(self):
        import build, tempfile
        old = reader.RELEASES
        with tempfile.NamedTemporaryFile("w", suffix=".txt") as f:
            f.write("linux-x86_64\t2\t1048576\ta\tb\t/u\nfonts\t2\t1048576\ta\tb\t/f\n")
            f.flush()
            try:
                reader.RELEASES = f.name
                box = build.app_box("https://x.test")
                reader.RELEASES = f.name + ".none"
                self.assertEqual(build.app_box("https://x.test"), "")
            finally:
                reader.RELEASES = old
        self.assertIn("2.0 MB", box)
        self.assertIn("curl -fsSL https://x.test/get.sh | sh", box)
        self.assertNotIn("Windows", box)


class Curves(unittest.TestCase):
    def test_arc_ends_where_it_should(self):
        pts = reader.path("M0 0A5 5 0 0 1 10 0")[0][0]
        self.assertAlmostEqual(pts[-1][0], 10)
        self.assertAlmostEqual(min(p[1] for p in pts), -5, places=1)

    def test_flags_without_spaces(self):
        self.assertAlmostEqual(reader.path("M0 0a5 5 0 0110 0")[0][0][-1][0], 10)


if __name__ == "__main__":
    unittest.main()
