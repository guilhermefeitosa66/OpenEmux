#!/usr/bin/env python3
"""Build the browsable lookbook (issue 1246): ``docs/design/*.md`` → static HTML.

    make lookbook                              # build/lookbook/index.html
    python3 tools/lookbook_html.py [OUT_DIR]   # the same, somewhere else

The Markdown in ``docs/design/`` stays the one source: agents read it and
GitHub renders it. This turns it, plus the images the galleries generate
(``tools/lookbook_gallery.py`` for the desktop and Big Picture,
``tools/lookbook_android.py`` for the Compose previews), into a site a
developer opens with ``xdg-open``: a sidebar with every page and entry, a
search box, the light/dark toggle (pages and images both), the variants of
each image (state, theme, layout) side by side, color tokens drawn as
swatches, the spacing, radius and type scales drawn to size, gaps marked, and
a "Components" page that puts each component's desktop, Big Picture and
Android entries next to each other (from the "Across surfaces" table of
``LOOKBOOK.md``).

Self-contained and offline: one stylesheet and one script, inline; no font,
script or style is fetched. Deterministic: two builds of the same tree write
the same bytes, so the output is not committed (``build/`` is ignored) and the
tests build it instead.

Standard library only. The Markdown it understands is the subset the lookbook
is written in: headings, paragraphs, lists (nested by indent), tables, code
fences, quotes, rules, links, images, inline code, bold and italic, and two
invisible directives in HTML comments::

    <!-- lookbook:scale spacing Desktop 0 2 4 6 8 10 12 -->
    <!-- lookbook:scale radius Android 6 8 10 12 14 16 -->
    <!-- lookbook:scale type "Big Picture" 15 18 22 24 26 40 58 -->

which draw a scale where they stand (GitHub shows nothing for them).
"""

import html
import json
import re
import shlex
import shutil
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DESIGN = REPO / "docs" / "design"
OUT = REPO / "build" / "lookbook"
#: Where links out of ``docs/design`` point: the repository on GitHub, so a
#: link to ``../PRODUCT.md`` or to a source file opens rendered.
GITHUB = "https://github.com/guilhermefeitosa66/OpenEmux/blob/develop/"
#: Page order in the sidebar; any other page follows, by name.
ORDER = ["LOOKBOOK.md", "foundations.md", "desktop.md", "big-picture.md",
         "android.md", "patterns.md", "gaps.md", "UX_REVIEW.md"]
SURFACES = ["Desktop", "Big Picture", "Android"]
#: ``<slug>.<variant>.webp``: the variants of ``<slug>.webp``.
VARIANT = re.compile(r"^(?P<base>[^.]+)\.(?P<variant>[a-z0-9-]+(?:\.[a-z0-9-]+)*)\.(?:webp|png)$")
HEX = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")
SCALE = re.compile(r"^<!--\s*lookbook:scale\s+(.*?)\s*-->$")


# -- Markdown ---------------------------------------------------------------

def slug(text):
    """GitHub's anchor for a heading (the one ``tests/test_lookbook_doc.py`` checks)."""
    text = re.sub(r"[`*]", "", text.strip().lower())
    return re.sub(r"[^\w\- ]", "", text).replace(" ", "-")


def plain(text):
    """The inline Markdown of ``text`` as plain words, for the search index."""
    text = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    return re.sub(r"[`*_]", "", text).strip()


class Links:
    """Rewrites the targets of links and images for the built site."""

    def __init__(self, pages):
        self.pages = set(pages)

    def __call__(self, target):
        if re.match(r"^[a-z]+:", target) or target.startswith("#"):
            return target
        path, _, anchor = target.partition("#")
        if path in self.pages:
            return path[:-3] + ".html" + (f"#{anchor}" if anchor else "")
        if path.startswith("img/"):
            return target
        resolved = (DESIGN / path).resolve()
        try:
            relative = resolved.relative_to(REPO)
        except ValueError:
            # Outside the repository (``../../openemux-android/...``): no
            # page to open offline, keep the text only.
            return None
        return GITHUB + relative.as_posix() + (f"#{anchor}" if anchor else "")


def inline(text, links):
    """Inline Markdown → HTML: code, images, links, bold, italic; the rest escaped."""
    out = []
    pos = 0
    token = re.compile(
        r"(?P<code>`+)(?P<codebody>.+?)(?P=code)"
        r"|!\[(?P<alt>[^\]]*)\]\((?P<src>[^)\s]+)\)"
        r"|\[(?P<label>(?:[^\[\]]|\[[^\]]*\])*)\]\((?P<href>[^)\s]+)\)"
        r"|\*\*(?P<bold>.+?)\*\*"
        r"|(?<![\w*])\*(?P<em>[^*\s][^*]*?)\*(?![\w*])"
        r"|(?<!\w)_(?P<em2>[^_\s][^_]*?)_(?!\w)"
    )
    for match in token.finditer(text):
        out.append(html.escape(text[pos:match.start()], quote=False))
        pos = match.end()
        if match.group("code"):
            body = match.group("codebody").strip()
            swatch = (f'<span class="swatch" style="background:{body}"></span>'
                      if HEX.match(body) else "")
            out.append(f"{swatch}<code>{html.escape(body, quote=False)}</code>")
        elif match.group("src") is not None:
            out.append(image(match.group("alt"), match.group("src"), links))
        elif match.group("href") is not None:
            label = inline(match.group("label"), links)
            href = links(match.group("href"))
            if href is None:
                out.append(label)
            else:
                out.append(f'<a href="{html.escape(href)}">{label}</a>')
        elif match.group("bold") is not None:
            out.append(f"<strong>{inline(match.group('bold'), links)}</strong>")
        else:
            body = match.group("em") or match.group("em2")
            out.append(f"<em>{inline(body, links)}</em>")
    out.append(html.escape(text[pos:], quote=False))
    return "".join(out)


def image(alt, src, links):
    """An image with its variants: ``img/x/y.webp`` plus ``y.light.webp`` etc."""
    if Gallery.current and src.startswith("img/") and ".." not in src.split("/"):
        return Gallery.current.figure(src, alt)
    target = links(src)
    if target is None:
        return f'<span class="missing-image">{html.escape(alt)}</span>'
    return f'<img src="{html.escape(target)}" alt="{html.escape(alt)}" loading="lazy">'


def split_row(line):
    line = line.strip()
    if line.startswith("|"):
        line = line[1:]
    if line.endswith("|") and not line.endswith("\\|"):
        line = line[:-1]
    cells, cell, code = [], "", False
    for ch in line:
        if ch == "`":
            code = not code
        if ch == "|" and not code:
            cells.append(cell.strip())
            cell = ""
        else:
            cell += ch
    cells.append(cell.strip())
    return cells


LIST_ITEM = re.compile(r"^(?P<indent> *)(?P<marker>[-*+]|\d+\.) +(?P<body>.*)$")


def render_list(lines, links):
    """Nested lists from indented items; continuation lines join their item."""
    items = []  # (indent, ordered, text)
    for line in lines:
        match = LIST_ITEM.match(line)
        if match:
            items.append([len(match.group("indent")), match.group("marker")[0].isdigit(),
                          match.group("body")])
        elif items:
            items[-1][2] += " " + line.strip()

    def build(start, indent):
        ordered = items[start][1]
        tag = "ol" if ordered else "ul"
        out = [f"<{tag}>"]
        i = start
        while i < len(items) and items[i][0] >= indent:
            if items[i][0] > indent:
                sub, i = build(i, items[i][0])
                out[-1] = out[-1][: -len("</li>")] + sub + "</li>"
                continue
            out.append(f"<li>{inline(items[i][2], links)}</li>")
            i += 1
        out.append(f"</{tag}>")
        return "".join(out), i

    html_out = []
    i = 0
    while i < len(items):
        chunk, i = build(i, items[i][0])
        html_out.append(chunk)
    return "".join(html_out)


def render_scale(spec):
    """``kind surface values...`` → the scale drawn to size."""
    words = shlex.split(spec)
    kind, surface, values = words[0], words[1], words[2:]
    cells = []
    for value in values:
        n = float(value)
        label = html.escape(value)
        if kind == "spacing":
            sample = f'<span class="bar" style="width:{n:g}px"></span>'
        elif kind == "radius":
            sample = f'<span class="corner" style="border-radius:{n:g}px"></span>'
        else:
            sample = f'<span class="type" style="font-size:{n:g}px">Aa</span>'
        cells.append(f'<div class="step">{sample}<span class="value">{label}</span></div>')
    return (f'<figure class="scale scale-{html.escape(kind)}"><figcaption>'
            f'{html.escape(surface)} {html.escape(kind)}</figcaption>'
            f'<div class="steps">{"".join(cells)}</div></figure>')


class Page:
    """One Markdown page: its HTML body, headings and search entries."""

    def __init__(self, path, links):
        self.path = path
        self.name = path.name
        self.html_name = path.stem + ".html"
        self.links = links
        self.headings = []  # (level, text, anchor)
        self.sections = []  # (anchor, title, text) for the search index
        self.images = {}    # anchor -> [image src] of that section
        self.title = path.stem
        self.body = self.render(path.read_text(encoding="utf-8"))

    def anchor(self, text):
        base = slug(plain(text))
        anchor, n = base, 1
        taken = {a for _, _, a in self.headings}
        while anchor in taken:
            anchor = f"{base}-{n}"
            n += 1
        return anchor

    def render(self, text):
        lines = text.split("\n")
        out = []
        para = []
        current = None  # anchor of the section the text belongs to
        stack = []  # (level, anchor): enclosing sections
        words = {}

        def note(content):
            for _, anchor in stack:
                words.setdefault(anchor, []).append(plain(content))

        def flush():
            if para:
                content = " ".join(s.strip() for s in para)
                note(content)
                if re.fullmatch(r"!\[[^\]]*\]\([^)\s]+\)", content):
                    out.append(inline(content, self.links))  # a figure, not a paragraph
                else:
                    out.append(f"<p>{inline(content, self.links)}</p>")
                for src in re.findall(r"!\[[^\]]*\]\(([^)\s]+)\)", content):
                    for _, anchor in stack:
                        self.images.setdefault(anchor, []).append(src)
                para.clear()

        i = 0
        while i < len(lines):
            line = lines[i]
            stripped = line.strip()
            heading = re.match(r"^(#{1,6}) +(.*?) *#*$", line)
            if stripped.startswith("```"):
                flush()
                fence = stripped[:3]
                lang = stripped[3:].strip()
                body = []
                i += 1
                while i < len(lines) and not lines[i].strip().startswith(fence):
                    body.append(lines[i])
                    i += 1
                cls = f' class="lang-{html.escape(lang)}"' if lang else ""
                out.append(f"<pre><code{cls}>{html.escape(chr(10).join(body), quote=False)}</code></pre>")
                i += 1
                continue
            if heading:
                flush()
                level = len(heading.group(1))
                title = heading.group(2)
                anchor = self.anchor(title)
                if level == 1 and self.title == self.path.stem:
                    self.title = plain(title)
                self.headings.append((level, plain(title), anchor))
                while stack and stack[-1][0] >= level:
                    stack.pop()
                stack.append((level, anchor))
                current = anchor
                self.sections.append((anchor, plain(title)))
                out.append(f'<h{level} id="{anchor}"><a class="self" href="#{anchor}">'
                           f'{inline(title, self.links)}</a></h{level}>')
                i += 1
                continue
            scale = SCALE.match(stripped)
            if scale:
                flush()
                out.append(render_scale(scale.group(1)))
                i += 1
                continue
            if stripped.startswith("<!--"):
                flush()
                while i < len(lines) and "-->" not in lines[i]:
                    i += 1
                i += 1
                continue
            if re.match(r"^(-{3,}|\*{3,})$", stripped):
                flush()
                out.append("<hr>")
                i += 1
                continue
            if stripped.startswith("|") and i + 1 < len(lines) and re.match(
                    r"^\s*\|?\s*:?-{3,}", lines[i + 1]):
                flush()
                header = split_row(line)
                i += 2
                rows = []
                while i < len(lines) and lines[i].strip().startswith("|"):
                    rows.append(split_row(lines[i]))
                    i += 1
                note(" ".join(header + [c for r in rows for c in r]))
                head = "".join(f"<th>{inline(c, self.links)}</th>" for c in header)
                body = "".join(
                    "<tr>" + "".join(f"<td>{inline(c, self.links)}</td>" for c in row) + "</tr>"
                    for row in rows)
                out.append(f'<div class="table"><table><thead><tr>{head}</tr></thead>'
                           f"<tbody>{body}</tbody></table></div>")
                continue
            if stripped.startswith(">"):
                flush()
                quote = []
                while i < len(lines) and lines[i].strip().startswith(">"):
                    quote.append(re.sub(r"^\s*> ?", "", lines[i]))
                    i += 1
                content = " ".join(q.strip() for q in quote)
                note(content)
                gap = re.match(r"^\*\*Gap ([A-Z]+-\d+)\.\*\*", content)
                cls = ' class="gap"' if gap else ""
                ident = f' id="gap-{gap.group(1).lower()}"' if gap else ""
                out.append(f"<blockquote{cls}{ident}><p>{inline(content, self.links)}</p></blockquote>")
                continue
            if LIST_ITEM.match(line):
                flush()
                block = []
                while i < len(lines) and lines[i].strip() and (
                        LIST_ITEM.match(lines[i]) or lines[i].startswith(" ")):
                    block.append(lines[i])
                    i += 1
                note(" ".join(block))
                out.append(render_list(block, self.links))
                continue
            if not stripped:
                flush()
                i += 1
                continue
            if stripped.startswith("![") and para:
                # An image on its own line ends the paragraph above it.
                flush()
            para.append(line)
            if stripped.startswith("!["):
                flush()
            i += 1
        flush()
        self.words = {a: " ".join(w) for a, w in words.items()}
        return "\n".join(out)


# -- Images -----------------------------------------------------------------

class Gallery:
    """The images under ``img/`` and their variants, with ``gallery.json``'s notes."""

    current = None

    def __init__(self, design):
        self.design = design
        self.variants = {}  # "img/x/y.webp" -> [(variant, "img/x/y.v.webp")]
        self.used = set()
        manifest = design / "img" / "gallery.json"
        self.notes = json.loads(manifest.read_text(encoding="utf-8")) if manifest.exists() else {}
        for path in sorted((design / "img").rglob("*")):
            if path.suffix not in (".webp", ".png"):
                continue
            match = VARIANT.match(path.name)
            if match:
                base = path.parent.relative_to(design).as_posix() + "/" + match.group("base") + path.suffix
                self.variants.setdefault(base, []).append(
                    (match.group("variant"), path.relative_to(design).as_posix()))

    def label(self, variant):
        return variant.replace(".", " · ").replace("-", " ")

    def source(self, src):
        info = self.notes.get("images", {}).get(src.removeprefix("img/"), {})
        return info.get("generator", "")

    def figure(self, src, alt):
        self.used.add(src)
        variants = self.variants.get(src, [])
        light = next((v for name, v in variants if name == "light"), None)
        for _, v in variants:
            self.used.add(v)
        attrs = f' data-dark="{html.escape(src)}"'
        if light:
            attrs += f' data-light="{html.escape(light)}"'
        generator = self.source(src)
        badge = (f'<span class="generator">{html.escape(generator)}</span>' if generator else "")
        strip = ""
        if variants:
            thumbs = [f'<button class="variant current" data-src="{html.escape(src)}">'
                      f'<img src="{html.escape(src)}" alt="" loading="lazy"><span>default</span></button>']
            for name, v in variants:
                thumbs.append(
                    f'<button class="variant" data-src="{html.escape(v)}">'
                    f'<img src="{html.escape(v)}" alt="" loading="lazy">'
                    f"<span>{html.escape(self.label(name))}</span></button>")
            strip = f'<div class="variants">{"".join(thumbs)}</div>'
        return (f'<figure class="shot"{attrs}><img class="main" src="{html.escape(src)}" '
                f'alt="{html.escape(alt)}" loading="lazy"><figcaption>{html.escape(alt)}{badge}'
                f"</figcaption>{strip}</figure>")


# -- Site -------------------------------------------------------------------

def page_order(path):
    return (ORDER.index(path.name) if path.name in ORDER else len(ORDER), path.name)


def across_surfaces(lookbook_text):
    """The rows of ``LOOKBOOK.md``'s "Across surfaces" table: name and one link per surface."""
    section = re.search(r"^## Across surfaces\n(.*?)(?=^## |\Z)", lookbook_text, re.M | re.S)
    if not section:
        return []
    rows = []
    lines = [line for line in section.group(1).splitlines() if line.strip().startswith("|")]
    if len(lines) < 2:
        return []
    header = split_row(lines[0])
    for line in lines[2:]:
        cells = split_row(line)
        row = {"name": plain(cells[0])}
        for surface, cell in zip(header[1:], cells[1:]):
            link = re.search(r"\]\(([^)\s]+)\)", cell)
            row[surface] = (link.group(1), plain(cell)) if link else (None, plain(cell))
        rows.append(row)
    return rows


def components_page(rows, pages, links):
    """Each component's entries per surface, side by side with their first image."""
    by_name = {p.name: p for p in pages}
    blocks = []
    for row in rows:
        cols = []
        for surface in SURFACES:
            target, text = row.get(surface, (None, ""))
            if not target:
                cols.append(f'<div class="col empty"><h4>{surface}</h4><p>{html.escape(text or "not shown")}</p></div>')
                continue
            page_name, _, anchor = target.partition("#")
            page = by_name.get(page_name)
            shots = page.images.get(anchor, []) if page else []
            shot = Gallery.current.figure(shots[0], text) if shots else ""
            href = links(target)
            cols.append(f'<div class="col"><h4>{surface}</h4><p><a href="{html.escape(href)}">'
                        f"{html.escape(text)}</a></p>{shot}</div>")
        anchor = slug(row["name"])
        blocks.append(f'<section class="component" id="{anchor}"><h2><a class="self" href="#{anchor}">'
                      f'{html.escape(row["name"])}</a></h2><div class="cols">{"".join(cols)}</div></section>')
    intro = ('<h1 id="components">Components across surfaces</h1><p>Each component\'s entry on the '
             "desktop, in Big Picture and on Android, side by side. The rows come from the "
             '<a href="LOOKBOOK.html#across-surfaces">Across surfaces</a> table of the lookbook.</p>')
    return intro + "\n".join(blocks)


def sidebar(pages, active):
    items = []
    for page in pages:
        cls = ' class="active"' if page.name == active else ""
        subs = "".join(
            f'<li class="h{level}"><a href="{page.html_name}#{anchor}">{html.escape(text)}</a></li>'
            for level, text, anchor in page.headings if level in (2, 3) and text != "Contents")
        items.append(f'<li{cls}><a class="page" href="{page.html_name}">{html.escape(page.title)}</a>'
                     f'<ul>{subs}</ul></li>')
        if page.name == "LOOKBOOK.md":
            cls = ' class="active"' if active == "components" else ""
            items.append(f'<li{cls}><a class="page" href="components.html">Components across surfaces</a></li>')
    return "".join(items)


def document(title, nav, body, index_js):
    return f"""<!DOCTYPE html>
<html lang="en" data-scheme="dark">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)} · OpenEmux lookbook</title>
<style>{CSS}</style>
</head>
<body>
<header class="top"><a class="home" href="index.html">OpenEmux lookbook</a>
<input id="search" type="search" placeholder="Search the lookbook" aria-label="Search the lookbook">
<button id="scheme" type="button" aria-label="Switch light and dark">Light</button></header>
<div class="layout">
<nav class="sidebar" aria-label="Pages"><ul>{nav}</ul></nav>
<main><div id="results" hidden></div><article>{body}</article></main>
</div>
<script>const INDEX = {index_js};
{JS}</script>
</body>
</html>
"""


STAMP = ".lookbook-build"


def clear(out):
    """Empty ``out`` for a new build: only a folder this tool wrote, or an empty one."""
    if out.exists():
        if any(out.iterdir()) and not (out / STAMP).is_file():
            raise SystemExit(f"lookbook_html: {out} is not empty and is not a lookbook build; "
                             "pick a new folder")
        shutil.rmtree(out)
    out.mkdir(parents=True)
    (out / STAMP).write_text("built by tools/lookbook_html.py; removed on the next build\n",
                             encoding="utf-8")


def build(out=OUT, design=DESIGN):
    """Write the site into ``out``; returns the list of pages written."""
    paths = sorted(design.glob("*.md"), key=page_order)
    links = Links([p.name for p in paths])
    Gallery.current = gallery = Gallery(design)
    try:
        pages = [Page(path, links) for path in paths]
        index = []
        for page in pages:
            for anchor, title in page.sections:
                text = page.words.get(anchor, "")
                index.append({"p": page.html_name, "a": anchor, "t": title,
                              "g": page.title, "x": text[:400]})
        rows = across_surfaces((design / "LOOKBOOK.md").read_text(encoding="utf-8"))
        components = components_page(rows, pages, links)
        index_js = json.dumps(index, ensure_ascii=False, sort_keys=True).replace("</", "<\\/")
        clear(out)
        written = []
        for page in pages:
            (out / page.html_name).write_text(
                document(page.title, sidebar(pages, page.name), page.body, index_js), encoding="utf-8")
            written.append(page.html_name)
        (out / "components.html").write_text(
            document("Components across surfaces", sidebar(pages, "components"), components, index_js),
            encoding="utf-8")
        written.append("components.html")
        shutil.copyfile(out / "LOOKBOOK.html", out / "index.html")
        written.append("index.html")
        for src in sorted(gallery.used):
            target = out / src
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(design / src, target)
        return written
    finally:
        Gallery.current = None


CSS = """
:root{--bg:#16161a;--fg:#ececf1;--muted:#a1a1ad;--panel:#1f1f25;--line:#33333d;--accent:#9d7bf5;--gap:#3a2a12;--gapline:#e5a50a;--code:#2a2a32}
[data-scheme=light]{--bg:#fafafb;--fg:#1e1e24;--muted:#5e5e6a;--panel:#efeff3;--line:#d6d6de;--accent:#6b3fd4;--gap:#fff4dc;--gapline:#c88800;--code:#e8e8ee}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.55 system-ui,-apple-system,"Segoe UI",Cantarell,sans-serif}
a{color:var(--accent)}
.top{position:sticky;top:0;z-index:2;display:flex;gap:12px;align-items:center;padding:10px 18px;background:var(--panel);border-bottom:1px solid var(--line)}
.top .home{font-weight:700;color:var(--fg);text-decoration:none;margin-right:auto}
#search{width:min(420px,50vw);padding:7px 10px;border-radius:8px;border:1px solid var(--line);background:var(--bg);color:var(--fg)}
#scheme{padding:7px 12px;border-radius:8px;border:1px solid var(--line);background:var(--bg);color:var(--fg);cursor:pointer}
.layout{display:flex}
.sidebar{position:sticky;top:53px;align-self:flex-start;width:290px;flex:none;height:calc(100vh - 53px);overflow:auto;padding:14px 10px 40px;border-right:1px solid var(--line);font-size:13.5px}
.sidebar ul{list-style:none;margin:0;padding:0}
.sidebar li>ul{display:none;padding-left:10px}
.sidebar li.active>ul{display:block}
.sidebar a{display:block;padding:3px 8px;border-radius:6px;color:var(--fg);text-decoration:none}
.sidebar a:hover{background:var(--code)}
.sidebar .page{font-weight:600;margin-top:6px}
.sidebar li.active>.page{background:var(--code)}
.sidebar .h3 a{color:var(--muted);padding-left:16px}
main{flex:1;min-width:0;padding:10px 40px 80px;max-width:1180px}
h1,h2,h3,h4{line-height:1.25}
h2{margin-top:2.2em;padding-top:.4em;border-top:1px solid var(--line)}
h3{margin-top:1.8em}
.self{color:inherit;text-decoration:none}
code{background:var(--code);padding:1px 5px;border-radius:5px;font-size:.9em}
pre{background:var(--code);padding:12px 14px;border-radius:8px;overflow:auto}
pre code{background:none;padding:0}
.table{overflow:auto}
table{border-collapse:collapse;margin:1em 0;font-size:14px}
th,td{border:1px solid var(--line);padding:5px 9px;text-align:left;vertical-align:top}
th{background:var(--panel)}
blockquote{margin:1em 0;padding:4px 14px;border-left:4px solid var(--line);color:var(--muted)}
blockquote.gap{background:var(--gap);border-left-color:var(--gapline);color:var(--fg);border-radius:0 8px 8px 0}
.swatch{display:inline-block;width:.95em;height:.95em;border-radius:3px;margin-right:3px;vertical-align:-2px;border:1px solid var(--line)}
figure{margin:1.2em 0}
figure.shot img.main{max-width:100%;height:auto;border-radius:8px;display:block;box-shadow:0 2px 14px rgba(0,0,0,.35)}
figcaption{color:var(--muted);font-size:13px;margin-top:6px}
.generator{margin-left:8px;padding:1px 7px;border-radius:999px;border:1px solid var(--line);font-size:11px}
.variants{display:flex;flex-wrap:wrap;gap:8px;margin-top:8px}
.variant{display:flex;flex-direction:column;align-items:center;gap:3px;padding:4px;border:1px solid var(--line);border-radius:8px;background:var(--panel);color:var(--fg);cursor:pointer;font-size:11px}
.variant img{width:110px;height:70px;object-fit:cover;border-radius:4px}
.variant.current{border-color:var(--accent)}
.scale{background:var(--panel);border-radius:8px;padding:10px 14px}
.steps{display:flex;flex-wrap:wrap;gap:14px;align-items:flex-end}
.step{display:flex;flex-direction:column;align-items:center;gap:4px}
.step .value{font-size:12px;color:var(--muted)}
.bar{display:block;height:14px;background:var(--accent);min-width:1px}
.corner{display:block;width:44px;height:44px;border:2px solid var(--accent);background:var(--code)}
.type{line-height:1}
.component .cols{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:18px}
.component .col.empty{color:var(--muted)}
#results{background:var(--panel);border-radius:8px;padding:6px 14px;margin:10px 0}
#results a{display:block;padding:6px 0;border-bottom:1px solid var(--line);text-decoration:none}
#results small{display:block;color:var(--muted)}
@media (max-width:860px){.sidebar{display:none}main{padding:10px 16px}.component .cols{grid-template-columns:1fr}}
"""

JS = r"""
(function(){
  const root=document.documentElement, button=document.getElementById('scheme');
  function apply(s){root.dataset.scheme=s;button.textContent=s==='dark'?'Light':'Dark';
    document.querySelectorAll('figure.shot').forEach(f=>{const src=f.dataset[s]||f.dataset.dark;
      const main=f.querySelector('img.main');if(main&&f.dataset.light){main.src=src;
      f.querySelectorAll('.variant').forEach(v=>v.classList.toggle('current',v.dataset.src===src));}});
    try{localStorage.setItem('lookbook-scheme',s)}catch(e){}}
  let saved='dark';try{saved=localStorage.getItem('lookbook-scheme')||'dark'}catch(e){}
  apply(saved);
  button.addEventListener('click',()=>apply(root.dataset.scheme==='dark'?'light':'dark'));
  document.addEventListener('click',e=>{const v=e.target.closest('.variant');if(!v)return;
    const f=v.closest('figure');f.querySelector('img.main').src=v.dataset.src;
    f.querySelectorAll('.variant').forEach(x=>x.classList.toggle('current',x===v));});
  const box=document.getElementById('search'), results=document.getElementById('results');
  function esc(t){return t.replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]))}
  box.addEventListener('input',()=>{const q=box.value.trim().toLowerCase();
    if(!q){results.hidden=true;results.innerHTML='';return;}
    const words=q.split(/\s+/);
    const hits=INDEX.map(e=>{const t=e.t.toLowerCase(),x=e.x.toLowerCase();
      if(!words.every(w=>t.includes(w)||x.includes(w)))return null;
      return [words.every(w=>t.includes(w))?0:1,e];}).filter(Boolean).sort((a,b)=>a[0]-b[0]).slice(0,40);
    results.hidden=false;
    results.innerHTML=hits.length?hits.map(([_,e])=>'<a href="'+e.p+'#'+e.a+'">'+esc(e.t)+'<small>'+esc(e.g)+' · '+esc(e.x.slice(0,140))+'</small></a>').join(''):'<p>No entry matches.</p>';});
})();
"""


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    out = Path(argv[0]).resolve() if argv else OUT
    written = build(out)
    print(f"{len(written)} pages in {out}; open {out / 'index.html'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
