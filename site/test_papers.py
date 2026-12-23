"""Solved-paper tests: file format, references into the guides, figure numbers and image checks. Run with unittest discovery in site/."""
import json
from pathlib import Path
import tempfile
import unittest
import build
import papers

GUIDE = '''<html><head><style>.tt td{color:red}</style></head><body><section class="section" id="top"><h2 id="s1">1.1 Adders</h2>
<div class="svg-wrap" id="fig-a"><svg viewBox="0 0 9 9"><defs><marker id="arr"></marker></defs><path marker-end="url(#arr)" d="M0 0"/></svg><div class="cap">Fig 4. An adder.</div></div>
<div class="qbox" id="q-add"><div class="qmeta"><span class="qsrc">X</span></div><div class="qtext">Design an adder now.</div><div class="ans-label">Answer</div><p>See Fig 4 and <a href="#s1">this</a>.</p></div>
<div class="qbox"><div class="qmeta"></div><div class="qtext">Design a counter.</div><div class="ans-label">Answer</div><p>One.</p></div>
<div class="qbox"><div class="qmeta"></div><div class="qtext">Design a register.</div><div class="ans-label">Answer</div><p>Two.</p></div>
</section></body></html>'''
HEAD = {"title": "CIE-I", "year": "2026-27", "date": "2026-10-12", "date_text": "12 October 2026", "updated": "2026-12-23", "images": []}


def paper(*blocks, **head):
    return json.dumps({**HEAD, **head}) + "\n" + "\n".join(blocks)


class PaperTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.folder = Path(self.dir.name)
        self.errors = []
        self.guide = papers.Guide("unit-1", GUIDE, build.QuestionScanner)

    def tearDown(self):
        self.dir.cleanup()

    def load(self, text):
        (self.folder / "p.html").write_text(text)
        return papers.load(str(self.folder), self.errors.append, "ADLD")

    def test_question_blocks_are_read_in_order(self):
        _, qs = papers.parse(paper("@@q 1a|5|Adder\nText\n@@a\n<p>x</p>\n@@end\n", "@@q 1b|2|Other\nMore\n@@use unit-1#q-add\n@@end\n"))
        self.assertEqual([(q["key"], q["marks"], q["title"]) for q in qs], [("1a", "5", "Adder"), ("1b", "2", "Other")])
        self.assertEqual([p[0] for q in qs for p in q["parts"]], ["a", "use"])

    def test_question_without_end_is_rejected(self):
        with self.assertRaises(ValueError):
            papers.parse(paper("@@q 1a|5|Adder\nText\n@@a\nx\n", "@@q 1b|5|B\nT\n@@end\n"))

    def test_labels(self):
        self.assertEqual([papers.qlabel(k) for k in ("1.2", "3a", "4", "Quiz-2")], ["1.2", "3(a)", "4", "Quiz 2"])

    def test_box_is_found_by_id_or_unique_start(self):
        self.guide.box("#q-add")
        self.guide.box("~Design a counter")
        for bad in ("#none", "~Design a", "~Nothing like this"):
            with self.assertRaises(ValueError):
                self.guide.box(bad)

    def test_figure_must_exist(self):
        self.guide.figure("~An adder")
        with self.assertRaises(ValueError):
            self.guide.figure("~A subtractor")

    def test_guide_css_only_acts_on_its_own_answers(self):
        css = papers.scope_css(".tt td{color:red}@media(max-width:640px){.section .x{top:0}}", '[data-from="unit-1"]')
        self.assertIn('[data-from="unit-1"] .tt td', css)
        self.assertIn('[data-from="unit-1"] .x', css)
        self.assertNotIn(".section", css)

    def test_repeated_question_numbers_fail(self):
        self.assertEqual(self.load(paper("@@q 1a|5|A\nT\n@@a\nx\n@@end\n", "@@q 1a|5|B\nT\n@@a\nx\n@@end\n")), [])
        self.assertIn("repeated question numbers", self.errors[0])

    def test_images_must_exist_be_screened_and_be_used(self):
        (self.folder / "img").mkdir()
        (self.folder / "img" / "a.webp").write_bytes(b"x")
        (self.folder / "img" / "extra.webp").write_bytes(b"x")
        self.load(paper("@@q 1|5|A\nT\n@@a\nx\n@@end\n", images=[{"file": "a.webp", "w": 1, "h": 1}, {"file": "gone.webp", "w": 1, "h": 1, "screened": "2026-12-23"}]))
        found = " | ".join(self.errors)
        for part in ("a.webp is not marked as screened", "missing image gone.webp", "not used by any paper: extra.webp"):
            self.assertIn(part, found)

    def test_every_published_paper_is_complete(self):
        """Every question in the repository has an answer."""
        root = Path(build.__file__).parent.parent / "subjects"
        n = 0
        for f in root.glob("*/papers/*.html"):
            _, qs = papers.parse(f.read_text())
            for q in qs:
                n += 1
                self.assertTrue(any(kind in ("use", "a") for kind, _, _ in q["parts"]), f"{f.name} {q['key']}")
        self.assertGreater(n, 100)


if __name__ == "__main__":
    unittest.main()
