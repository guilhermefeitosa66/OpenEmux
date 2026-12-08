"""The HTML lookbook builder, tools/lookbook_html.py (issue 1246).

Loaded by file path -- tools/ is not a package. The Markdown subset is checked
construct by construct, then the build over the real ``docs/design/``: every
page, heading and image of the Markdown is in the site, nothing is fetched
from the network, and two builds write the same bytes.
"""

import importlib.util
import io
import re
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
_TOOL = REPO / "tools" / "lookbook_html.py"
_spec = importlib.util.spec_from_file_location("lookbook_html", _TOOL)
lookbook_html = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(lookbook_html)

DESIGN = REPO / "docs" / "design"


def links():
    return lookbook_html.Links(["LOOKBOOK.md", "desktop.md"])


def page_from(text, name="desktop.md"):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / name
        path.write_text(text, encoding="utf-8")
        return lookbook_html.Page(path, links())


class InlineTests(unittest.TestCase):
    def render(self, text):
        return lookbook_html.inline(text, links())

    def test_code_is_escaped_and_hex_colors_get_a_swatch(self):
        self.assertEqual(self.render("`a<b>`"), "<code>a&lt;b&gt;</code>")
        out = self.render("purple `#7C3AED`")
        self.assertIn('<span class="swatch" style="background:#7C3AED"></span><code>#7C3AED</code>', out)
        self.assertNotIn("swatch", self.render("`#zzz`"))

    def test_links_to_pages_become_html_and_others_go_to_github(self):
        self.assertIn('href="desktop.html#toasts"', self.render("[t](desktop.md#toasts)"))
        self.assertIn('href="LOOKBOOK.html"', self.render("[t](LOOKBOOK.md)"))
        self.assertIn('href="#local"', self.render("[t](#local)"))
        self.assertIn('href="https://x.org"', self.render("[t](https://x.org)"))
        self.assertIn(lookbook_html.GITHUB + "docs/PRODUCT.md#non-goals",
                      self.render("[p](../PRODUCT.md#non-goals)"))
        self.assertIn(lookbook_html.GITHUB + "src/openemux/ui/window.py",
                      self.render("[w](../../src/openemux/ui/window.py)"))

    def test_a_link_out_of_the_repository_keeps_its_text_only(self):
        self.assertEqual(self.render("[android](../../../openemux-android/x.kt)"), "android")

    def test_bold_italic_and_nesting(self):
        self.assertEqual(self.render("**For:** x"), "<strong>For:</strong> x")
        self.assertEqual(self.render("an *aside* here"), "an <em>aside</em> here")
        self.assertEqual(self.render("an _aside_ here"), "an <em>aside</em> here")
        self.assertEqual(self.render("snake_case_name"), "snake_case_name")
        self.assertIn("<a href=\"desktop.html\"><code>x</code></a>", self.render("[`x`](desktop.md)"))

    def test_an_image_without_a_gallery_is_a_plain_img(self):
        self.assertEqual(self.render("![alt](img/desktop/x.webp)"),
                         '<img src="img/desktop/x.webp" alt="alt" loading="lazy">')


class BlockTests(unittest.TestCase):
    def test_headings_get_github_anchors_and_duplicates_a_suffix(self):
        page = page_from("# Title\n\n## Gaps\n\n### Rail (`x`)\n\n## Gaps\n")
        self.assertEqual(page.title, "Title")
        self.assertEqual([a for _, _, a in page.headings], ["title", "gaps", "rail-x", "gaps-1"])
        self.assertIn('<h3 id="rail-x">', page.body)

    def test_slug_matches_the_lookbook_doc_test(self):
        self.assertEqual(lookbook_html.slug("Main tabs (bottom bar)"), "main-tabs-bottom-bar")
        self.assertEqual(lookbook_html.slug("Tablet list | detail"), "tablet-list--detail")

    def test_paragraph_lines_are_joined(self):
        page = page_from("one\ntwo\n\nthree\n")
        self.assertIn("<p>one two</p>", page.body)
        self.assertIn("<p>three</p>", page.body)

    def test_nested_and_ordered_lists(self):
        page = page_from("- a\n  - b\n  continued\n- c\n\n1. first\n2. second\n")
        self.assertIn("<ul><li>a<ul><li>b continued</li></ul></li><li>c</li></ul>", page.body)
        self.assertIn("<ol><li>first</li><li>second</li></ol>", page.body)

    def test_a_list_right_after_a_paragraph_line(self):
        page = page_from("**States:**\n- Wide\n- Narrow\n")
        self.assertIn("<p><strong>States:</strong></p>", page.body)
        self.assertIn("<ul><li>Wide</li><li>Narrow</li></ul>", page.body)

    def test_tables_keep_pipes_inside_code(self):
        page = page_from("| a | b |\n|---|---|\n| `x|y` | 2 |\n")
        self.assertIn("<th>a</th><th>b</th>", page.body)
        self.assertIn("<td><code>x|y</code></td><td>2</td>", page.body)

    def test_gaps_are_marked(self):
        page = page_from("> **Gap D-19.** Too wide.\n> **Recommended:** fix.\n\n> a note\n")
        self.assertIn('<blockquote class="gap" id="gap-d-19">', page.body)
        self.assertIn("<blockquote><p>a note</p></blockquote>", page.body)

    def test_fences_rules_and_comments(self):
        page = page_from("```markdown\n# not a heading\n<b>\n```\n\n---\n\n<!-- hidden\nlines -->\nafter\n")
        self.assertIn('<pre><code class="lang-markdown"># not a heading\n&lt;b&gt;</code></pre>', page.body)
        self.assertIn("<hr>", page.body)
        self.assertNotIn("hidden", page.body)
        self.assertIn("<p>after</p>", page.body)
        self.assertEqual(page.headings, [])
        self.assertIn("<pre><code>plain</code></pre>", page_from("```\nplain\n```\n").body)

    def test_scales_are_drawn(self):
        page = page_from('<!-- lookbook:scale spacing "Big Picture" 4 8 -->\n'
                         "<!-- lookbook:scale radius Android 12 -->\n"
                         "<!-- lookbook:scale type Desktop 22 -->\n")
        self.assertIn('<span class="bar" style="width:8px"></span>', page.body)
        self.assertIn("Big Picture spacing", page.body)
        self.assertIn('<span class="corner" style="border-radius:12px"></span>', page.body)
        self.assertIn('<span class="type" style="font-size:22px">Aa</span>', page.body)

    def test_an_image_line_is_a_figure_of_its_own(self):
        page = page_from("Text above\n![shot](img/x.webp)\n")
        self.assertIn("<p>Text above</p>", page.body)
        self.assertNotIn("<p><img", page.body)

    def test_sections_collect_their_words_and_images(self):
        page = page_from("## Toasts\n\nSay it **once**.\n\n![t](img/desktop/toast.webp)\n\n### Sub\n\n| a |\n|---|\n| cell |\n\n- item\n\n> quote\n")
        self.assertIn("Say it once", page.words["toasts"])
        self.assertIn("cell", page.words["toasts"])
        self.assertIn("item", page.words["sub"])
        self.assertIn("quote", page.words["sub"])
        self.assertEqual(page.images["toasts"], ["img/desktop/toast.webp"])


class ImageOutsideTheGalleryTests(unittest.TestCase):
    def test_an_image_outside_img_is_a_plain_link_and_never_copied(self):
        lookbook_html.Gallery.current = gallery = lookbook_html.Gallery(lookbook_html.DESIGN)
        try:
            out = lookbook_html.image("A", "../../README.md", links())
            outside = lookbook_html.image("B", "../../../elsewhere.png", links())
        finally:
            lookbook_html.Gallery.current = None
        self.assertIn('<img src="' + lookbook_html.GITHUB, out)
        self.assertEqual(outside, '<span class="missing-image">B</span>')
        self.assertEqual(gallery.used, set())


class GalleryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.design = Path(self.tmp.name)
        img = self.design / "img" / "desktop"
        img.mkdir(parents=True)
        for name in ("toast.webp", "toast.light.webp", "toast.hover.light.webp", "other.webp", "notes.txt"):
            (img / name).write_bytes(b"x")
        (self.design / "img" / "gallery.json").write_text(
            '{"images": {"desktop/toast.webp": {"generator": "gallery"}}}', encoding="utf-8")

    def test_variants_are_grouped_under_their_base_image(self):
        gallery = lookbook_html.Gallery(self.design)
        self.assertEqual(gallery.variants["img/desktop/toast.webp"],
                         [("hover.light", "img/desktop/toast.hover.light.webp"),
                          ("light", "img/desktop/toast.light.webp")])
        self.assertEqual(gallery.label("hover.light"), "hover · light")

    def test_a_figure_carries_its_light_variant_and_generator(self):
        gallery = lookbook_html.Gallery(self.design)
        figure = gallery.figure("img/desktop/toast.webp", "A toast")
        self.assertIn('data-light="img/desktop/toast.light.webp"', figure)
        self.assertIn('<span class="generator">gallery</span>', figure)
        self.assertIn('data-src="img/desktop/toast.hover.light.webp"', figure)
        self.assertIn("img/desktop/toast.light.webp", gallery.used)
        plain = gallery.figure("img/desktop/other.webp", "Other")
        self.assertNotIn("data-light", plain)
        self.assertNotIn("variants", plain)

    def test_no_manifest_is_no_generator(self):
        (self.design / "img" / "gallery.json").unlink()
        self.assertEqual(lookbook_html.Gallery(self.design).source("img/desktop/toast.webp"), "")


class AcrossSurfacesTests(unittest.TestCase):
    def test_rows_link_each_surface(self):
        rows = lookbook_html.across_surfaces(
            "## Across surfaces\n\nintro\n\n| Component | Desktop | Big Picture | Android |\n|---|---|---|---|\n"
            "| Toast | [Toasts](desktop.md#toasts) | [Toast](big-picture.md#toast) | not shown there |\n\n## Next\n")
        self.assertEqual(rows, [{"name": "Toast", "Desktop": ("desktop.md#toasts", "Toasts"),
                                 "Big Picture": ("big-picture.md#toast", "Toast"),
                                 "Android": (None, "not shown there")}])

    def test_no_section_or_no_table_is_no_rows(self):
        self.assertEqual(lookbook_html.across_surfaces("# Lookbook\n"), [])
        self.assertEqual(lookbook_html.across_surfaces("## Across surfaces\n\n| x |\n"), [])


class BuildTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.out = Path(cls.tmp.name) / "site"
        cls.written = lookbook_html.build(cls.out)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_every_page_is_built_with_an_index(self):
        pages = sorted(p.stem + ".html" for p in DESIGN.glob("*.md"))
        for name in pages + ["index.html", "components.html"]:
            with self.subTest(page=name):
                self.assertIn(name, self.written)
                self.assertTrue((self.out / name).is_file())
        self.assertEqual((self.out / "index.html").read_bytes(), (self.out / "LOOKBOOK.html").read_bytes())

    def test_every_heading_of_the_markdown_has_its_anchor(self):
        for md in DESIGN.glob("*.md"):
            built = (self.out / (md.stem + ".html")).read_text(encoding="utf-8")
            text = re.sub(r"^```.*?^```", "", md.read_text(encoding="utf-8"), flags=re.M | re.S)
            for heading in re.findall(r"^#{1,6} (.+)$", text, flags=re.M):
                with self.subTest(page=md.name, heading=heading):
                    self.assertIn(f'id="{lookbook_html.slug(lookbook_html.plain(heading))}"', built)

    def test_every_image_is_copied_and_every_local_target_resolves(self):
        for html_file in self.out.glob("*.html"):
            text = re.sub(r"<script>.*?</script>", "", html_file.read_text(encoding="utf-8"), flags=re.S)
            for target in re.findall(r'(?:src|href|data-src|data-light|data-dark)="([^"]+)"', text):
                if re.match(r"^[a-z]+:", target) or target.startswith("#"):
                    continue
                with self.subTest(page=html_file.name, target=target):
                    self.assertTrue((self.out / target.split("#")[0]).is_file())

    def test_it_is_offline(self):
        for html_file in self.out.glob("*.html"):
            text = html_file.read_text(encoding="utf-8")
            with self.subTest(page=html_file.name):
                self.assertNotRegex(text, r"<script[^>]+src=|<link[^>]+href=\"https?:|@import|url\(https?:")

    def test_the_components_page_lists_the_across_surfaces_table(self):
        rows = lookbook_html.across_surfaces((DESIGN / "LOOKBOOK.md").read_text(encoding="utf-8"))
        self.assertGreater(len(rows), 10)
        text = (self.out / "components.html").read_text(encoding="utf-8")
        for row in rows:
            with self.subTest(component=row["name"]):
                self.assertIn(f'id="{lookbook_html.slug(row["name"])}"', text)
        self.assertIn('class="col empty"', text)  # Share nearby is not in Big Picture

    def test_two_builds_write_the_same_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            again = Path(tmp) / "site"
            lookbook_html.build(again)
            for html_file in self.out.glob("*.html"):
                with self.subTest(page=html_file.name):
                    self.assertEqual(html_file.read_bytes(), (again / html_file.name).read_bytes())

    def test_main_builds_where_it_is_told(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(lookbook_html.main([str(Path(tmp) / "x")]), 0)
            self.assertTrue((Path(tmp) / "x" / "index.html").is_file())
            self.assertIn("index.html", out.getvalue())
            # A rebuild replaces the old site.
            with redirect_stdout(io.StringIO()):
                lookbook_html.main([str(Path(tmp) / "x")])

    def test_it_never_empties_a_folder_it_did_not_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            keep = Path(tmp) / "notes.txt"
            keep.write_text("mine", encoding="utf-8")
            with self.assertRaises(SystemExit):
                lookbook_html.build(Path(tmp))
            self.assertEqual(keep.read_text(encoding="utf-8"), "mine")
            empty = Path(tmp) / "empty"
            empty.mkdir()
            lookbook_html.clear(empty)
            self.assertTrue((empty / lookbook_html.STAMP).is_file())


if __name__ == "__main__":
    unittest.main()
