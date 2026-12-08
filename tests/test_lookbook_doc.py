"""The design lookbook in ``docs/design/`` and the places that point to it (issue 1246).

The lookbook is what contributors and their agents read before building UI and
what reviews cite. These tests keep it navigable and honest: every page is
linked from ``LOOKBOOK.md``, every link, anchor and image resolves, images stay
lossless WebP, the gap index matches the gaps written on the pages, and the
contributor documents keep pointing at it.
"""

import json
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
    heading = re.sub(r"[`*]", "", heading.strip().lower())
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
        self.assertEqual(_slug("The `bp_back` link"), "the-bp_back-link")

    def test_fenced_templates_are_not_links(self):
        self.assertEqual(_text_of("a\n```\n![x](img/none.webp)\n```\nb"), "a\n\nb")


def _text_of(raw):
    return FENCE.sub("", raw)


def _webp_bitstream(data):
    """The FourCC of a WebP's image chunk: ``VP8L`` lossless, ``VP8 `` lossy.

    A simple file starts with its image chunk; an extended one (``VP8X``)
    may carry ICC, EXIF, XMP or animation chunks first, so walk them.
    """
    if data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        return None
    offset = 12
    while offset + 8 <= len(data):
        fourcc = data[offset:offset + 4]
        if fourcc in (b"VP8L", b"VP8 "):
            return fourcc
        size = int.from_bytes(data[offset + 4:offset + 8], "little")
        offset += 8 + size + (size & 1)
    return None


class WebpBitstreamTests(unittest.TestCase):
    @staticmethod
    def _chunk(fourcc, payload):
        pad = b"\0" if len(payload) & 1 else b""
        return fourcc + len(payload).to_bytes(4, "little") + payload + pad

    def _webp(self, *chunks):
        body = b"WEBP" + b"".join(chunks)
        return b"RIFF" + len(body).to_bytes(4, "little") + body

    def test_simple_lossless_and_lossy(self):
        self.assertEqual(_webp_bitstream(self._webp(self._chunk(b"VP8L", b"x"))), b"VP8L")
        self.assertEqual(_webp_bitstream(self._webp(self._chunk(b"VP8 ", b"xy"))), b"VP8 ")

    def test_extended_file_with_a_large_profile_first(self):
        data = self._webp(
            self._chunk(b"VP8X", b"\0" * 10),
            self._chunk(b"ICCP", b"\0" * 5001),
            self._chunk(b"VP8L", b"x"),
        )
        self.assertEqual(_webp_bitstream(data), b"VP8L")

    def test_not_a_webp_or_no_image_chunk(self):
        self.assertIsNone(_webp_bitstream(b"\x89PNG\r\n\x1a\n" + b"\0" * 8))
        self.assertIsNone(_webp_bitstream(self._webp(self._chunk(b"VP8X", b"\0" * 10))))


class LookbookImagesTests(unittest.TestCase):
    def test_images_are_lossless_webp(self):
        images = sorted(p for p in (DESIGN / "img").rglob("*.*") if p.name != "gallery.json")
        self.assertTrue(images)
        for image in images:
            with self.subTest(image=image.relative_to(DESIGN).as_posix()):
                self.assertEqual(image.suffix, ".webp")
                self.assertEqual(_webp_bitstream(image.read_bytes()), b"VP8L")

    def test_every_image_is_used(self):
        """Each image is on a page, or a variant (``x.light.webp``) of one that is."""
        used = set()
        for page in _pages():
            for target in _relative_targets(_text(page)):
                if target.startswith("img/"):
                    used.add(target)
        for image in sorted((DESIGN / "img").rglob("*.webp")):
            name = image.relative_to(DESIGN).as_posix()
            stem = name[: -len(".webp")]
            linked = any(stem == u[: -len(".webp")] or stem.startswith(u[: -len(".webp")] + ".")
                         for u in used if u.endswith(".webp"))
            with self.subTest(image=name):
                self.assertTrue(linked, f"{name} is on no page")

    def test_gallery_manifest_lists_every_image(self):
        """``img/gallery.json`` says what made each image (issue 1246)."""
        manifest = json.loads((DESIGN / "img" / "gallery.json").read_text(encoding="utf-8"))["images"]
        on_disk = {p.relative_to(DESIGN / "img").as_posix() for p in (DESIGN / "img").rglob("*.webp")}
        self.assertEqual(set(manifest), on_disk)
        for name, info in manifest.items():
            with self.subTest(image=name):
                self.assertIn(info["generator"], ("gallery", "compose", "capture"))
                if info["generator"] == "capture":
                    self.assertTrue(info.get("reason"), "a hand capture says why no gallery makes it")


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
