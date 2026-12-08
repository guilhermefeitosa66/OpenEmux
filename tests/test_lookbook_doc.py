"""The design lookbook in ``docs/design/`` and the places that point to it (issue 1246).

The lookbook is what contributors and their agents read before building UI and
what reviews cite. These tests keep it navigable and honest: every page is
linked from ``LOOKBOOK.md``, every link, anchor and image resolves, images stay
lossless WebP, the gap index matches the gaps written on the pages, and the
contributor documents keep pointing at it.
"""

import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DESIGN = REPO / "docs" / "design"
LOOKBOOK = DESIGN / "LOOKBOOK.md"

# [text](target) and ![alt](target) -- the target up to the closing parenthesis.
LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")
GAP = re.compile(r"^> \*\*Gap ([A-Z]+-\d+)\.\*\*", re.MULTILINE)
INDEXED_GAP = re.compile(r"^- \*\*([A-Z]+-\d+)\*\*", re.MULTILINE)
FENCE = re.compile(r"^```.*?^```", re.MULTILINE | re.DOTALL)


def _pages():
    return sorted(DESIGN.glob("*.md"))


def _text(path):
    # Code fences hold templates, not links.
    return FENCE.sub("", path.read_text(encoding="utf-8"))


def _slug(heading):
    """GitHub's anchor for a heading: lower case, punctuation dropped."""
    heading = re.sub(r"[`*_]", "", heading.strip().lower())
    return re.sub(r"[^\w\- ]", "", heading).replace(" ", "-")


def _anchors_of(path):
    text = _text(path)
    return {_slug(h) for h in re.findall(r"^#{1,6} (.+)$", text, flags=re.MULTILINE)}


def _relative_targets(text):
    for target in LINK.findall(text):
        if re.match(r"^[a-z]+:", target):
            continue
        yield target


class LookbookLinksTests(unittest.TestCase):
    def test_lookbook_links_every_page(self):
        text = _text(LOOKBOOK)
        for page in _pages():
            if page == LOOKBOOK:
                continue
            with self.subTest(page=page.name):
                self.assertIn(f"]({page.name})", text)

    def test_relative_links_and_anchors_resolve(self):
        checked = 0
        for page in _pages():
            for target in _relative_targets(_text(page)):
                path, _, anchor = target.partition("#")
                resolved = (page.parent / path).resolve() if path else page
                with self.subTest(page=page.name, target=target):
                    self.assertTrue(resolved.exists())
                    if anchor and resolved.suffix == ".md":
                        self.assertIn(anchor, _anchors_of(resolved))
                checked += 1
        self.assertGreater(checked, 0)

    def test_slug_matches_github(self):
        self.assertEqual(_slug("1. Color roles"), "1-color-roles")
        self.assertEqual(_slug("Segments (view switch)"), "segments-view-switch")
        self.assertEqual(_slug("Empty, loading and error states"), "empty-loading-and-error-states")

    def test_fenced_templates_are_not_links(self):
        self.assertEqual(_text_of("a\n```\n![x](img/none.webp)\n```\nb"), "a\n\nb")


def _text_of(raw):
    return FENCE.sub("", raw)


class LookbookImagesTests(unittest.TestCase):
    def test_images_are_lossless_webp(self):
        images = sorted((DESIGN / "img").rglob("*.*"))
        self.assertTrue(images)
        for image in images:
            with self.subTest(image=str(image.relative_to(DESIGN))):
                self.assertEqual(image.suffix, ".webp")
                head = image.read_bytes()[:16]
                self.assertEqual(head[:4], b"RIFF")
                self.assertEqual(head[8:12], b"WEBP")
                # VP8L is the lossless bitstream; VP8X wraps it (or a lossy one).
                self.assertIn(b"VP8L", image.read_bytes()[:4096])

    def test_every_image_is_used(self):
        used = set()
        for page in _pages():
            for target in _relative_targets(_text(page)):
                if target.startswith("img/"):
                    used.add(target)
        for image in sorted((DESIGN / "img").rglob("*.webp")):
            with self.subTest(image=image.name):
                self.assertIn(str(image.relative_to(DESIGN)), used)


class GapIndexTests(unittest.TestCase):
    def test_index_matches_the_pages(self):
        on_pages = set()
        for page in _pages():
            if page.name == "gaps.md":
                continue
            on_pages |= set(GAP.findall(page.read_text(encoding="utf-8")))
        indexed = INDEXED_GAP.findall((DESIGN / "gaps.md").read_text(encoding="utf-8"))
        self.assertTrue(on_pages)
        self.assertEqual(len(indexed), len(set(indexed)), "a gap is indexed twice")
        self.assertEqual(set(indexed), on_pages)


class PointersToLookbookTests(unittest.TestCase):
    def test_contributor_documents_point_to_it(self):
        for name in ("CLAUDE.md", "AGENTS.md", "CONTRIBUTING.md", ".github/pull_request_template.md"):
            with self.subTest(document=name):
                text = (REPO / name).read_text(encoding="utf-8")
                self.assertTrue("docs/design/LOOKBOOK.md" in text, f"{name} does not point to the lookbook")

    def test_product_doc_points_to_it(self):
        text = (REPO / "docs" / "PRODUCT.md").read_text(encoding="utf-8")
        self.assertIn("(design/LOOKBOOK.md)", text)

    def test_review_procedure_exists(self):
        self.assertTrue((DESIGN / "UX_REVIEW.md").is_file())


if __name__ == "__main__":
    unittest.main()
