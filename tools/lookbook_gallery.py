#!/usr/bin/python3
"""The desktop lookbook gallery (issue 1246): every desktop and Big Picture
image of ``docs/design/`` rendered from the real window, by one command.

    make lookbook-shots                       # in your own devbox; writes docs/design/img/
    make lookbook-shots ONLY='desktop/toast*' # some scenes
    make lookbook-check                       # render to a temp dir, list what changed

What runs underneath, inside the devbox (``DEVBOX_DISPLAY`` is required: the
gallery refuses to draw on any other display)::

    dbus-run-session -- /usr/bin/python3 tools/lookbook_gallery.py [--only GLOB] [--themes dark,light]
                                                                   [--out DIR] [--check] [--list]

Each *scene* (``tools/lookbook_scenes.py``) is one image of the lookbook, named
after it (``desktop/toast`` → ``docs/design/img/desktop/toast.webp``). For
every scene the gallery builds a real ``OpenEmuxWindow`` over a throwaway home
holding the fictional demo library (``tools/demo_library.py``), the way
``tests/window_harness.py`` does (no navigator thread, no startup scan, no
network), puts the window in the scene's state through the app's own methods,
lets the idle loop settle and captures the window's region of the display, so
popovers and menus are in the picture. Then the same scene in every theme it
asks for: the base image is the dark theme, ``<slug>.light.webp`` the light
one, ``<slug>.<theme>.webp`` a ready-made theme.

Images are lossless WebP (GdkPixbuf's saver in the devbox writes lossless
only), TrueColor, at 1x. ``docs/design/img/gallery.json`` records, for every
image under ``img/``, what made it: ``gallery`` (this tool), ``compose``
(``tools/lookbook_android.py``) or ``capture`` (taken by hand, with the
reason). ``--check`` renders into a temporary folder and compares each image
with the committed one, so a pull request that changes a component sees which
images moved; ``ux-review`` starts from that list.

Images are reproducible in the devbox only: another machine has other fonts.

Tooling only: nothing under ``src/`` imports this and it is not packaged.
"""

import argparse
import fnmatch
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DESIGN = REPO / "docs" / "design"
IMG = DESIGN / "img"
MANIFEST = IMG / "gallery.json"
#: The themes every scene is drawn in unless it asks for more.
BASE_THEMES = ("dark", "light")
#: Per-pixel channel difference below which two renders are "the same" for
#: ``--check`` (antialiasing moves a little between runs).
CHANNEL_TOLERANCE = 24
#: Share of pixels that may differ beyond that before an image counts as changed.
PIXEL_TOLERANCE = 0.002


def variant_name(slug, theme):
    """``desktop/toast`` + ``light`` → ``desktop/toast.light.webp``; dark is the base."""
    return f"{slug}.webp" if theme == "dark" else f"{slug}.{theme}.webp"


def load_manifest(path=MANIFEST):
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {"images": {}}


def write_manifest(data, path=MANIFEST):
    data = {"images": dict(sorted(data.get("images", {}).items()))}
    path.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def record(manifest, slug, theme, scene):
    manifest.setdefault("images", {})[variant_name(slug, theme)] = {
        "generator": "gallery",
        "scene": slug,
        "theme": theme,
        "state": scene.state,
        "surface": slug.split("/", 1)[0],
    }


def differs(a_pixels, b_pixels, channel=CHANNEL_TOLERANCE, share=PIXEL_TOLERANCE):
    """Two same-size RGBA buffers: do they differ beyond the tolerances?"""
    if len(a_pixels) != len(b_pixels):
        return True
    if a_pixels == b_pixels:
        return False
    step = 4
    changed = 0
    for i in range(0, len(a_pixels), step):
        if max(abs(a_pixels[i + k] - b_pixels[i + k]) for k in range(3)) > channel:
            changed += 1
    return changed / max(1, len(a_pixels) // step) > share


def select(scenes, patterns):
    if not patterns:
        return list(scenes)
    return [s for s in scenes if any(fnmatch.fnmatch(s.slug, p) for p in patterns)]


def parse_args(argv):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--only", action="append", default=[], metavar="GLOB",
                        help="scenes to render, by slug (desktop/toast, big-picture/*)")
    parser.add_argument("--themes", default=None,
                        help="override the themes of every scene (comma separated)")
    parser.add_argument("--out", type=Path, default=IMG, help="where the images go (default docs/design/img)")
    parser.add_argument("--check", action="store_true",
                        help="render to a temporary folder and list the images that differ from the committed ones")
    parser.add_argument("--list", action="store_true", help="list the scenes and exit")
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--job", action="append", default=[], help=argparse.SUPPRESS)
    return parser.parse_args(argv)


def require_private_display():
    """The box's own display, never the developer's screen."""
    display = os.environ.get("DEVBOX_DISPLAY") or os.environ.get("LOOKBOOK_DISPLAY")
    if not display:
        raise SystemExit("lookbook_gallery: run it in your devbox (make lookbook-shots); "
                         "no DEVBOX_DISPLAY, and the host's screen is never drawn on")
    os.environ["DISPLAY"] = display
    os.environ.pop("WAYLAND_DISPLAY", None)
    os.environ["GDK_BACKEND"] = "x11"
    os.environ["GSK_RENDERER"] = "cairo"
    # cairo repaints only what the render nodes say changed, and a glyph can
    # ink a pixel outside its node: a page switched away leaves such pixels
    # on the screen the capture reads. A full redraw per frame leaves none.
    os.environ["GSK_DEBUG"] = "full-redraw"
    os.environ["GTK_A11Y"] = "none"
    os.environ["ADW_DISABLE_PORTAL"] = "1"
    os.environ["GTK_USE_PORTAL"] = "0"
    os.environ["LANG"] = os.environ["LC_ALL"] = "C.UTF-8"


def main(argv=None):
    args = parse_args(sys.argv[1:] if argv is None else argv)
    sys.path.insert(0, str(REPO / "src"))
    sys.path.insert(0, str(REPO / "tools"))
    sys.path.insert(0, str(REPO))
    import lookbook_scenes

    if args.list:
        for scene in lookbook_scenes.SCENES:
            print(f"{scene.slug:40} {','.join(scene.themes)}  {scene.state}")
        return 0
    require_private_display()
    if args.worker:
        return work(lookbook_scenes, args)
    scenes = select(lookbook_scenes.SCENES, args.only)
    if not scenes:
        raise SystemExit("lookbook_gallery: no scene matches " + " ".join(args.only))
    out = Path(tempfile.mkdtemp(prefix="lookbook-check-")) if args.check else args.out
    manifest = load_manifest(out / "gallery.json") if not args.check else {"images": {}}
    if not args.check and out != IMG and MANIFEST.exists() and not (out / "gallery.json").exists():
        manifest = load_manifest(MANIFEST)
    jobs = [(scene, theme) for scene in scenes
            for theme in (args.themes.split(",") if args.themes else scene.themes)]
    started = time.monotonic()
    # The workers' throwaway homes live here, so the ones a crashed worker left go too.
    homes = Path(tempfile.mkdtemp(prefix="lookbook-homes-"))
    os.environ["LOOKBOOK_TMP"] = str(homes)
    try:
        done, failures = run_jobs(jobs, out)
    finally:
        shutil.rmtree(homes, ignore_errors=True)
    for scene, theme in done:
        record(manifest, scene.slug, theme, scene)
    if args.check:
        changed = compare(out, manifest)
        shutil.rmtree(out, ignore_errors=True)
        for name in changed:
            print(f"changed {name}")
        print(f"{len(changed)} image(s) differ from docs/design/img")
        return 1 if changed or failures else 0
    write_manifest(manifest, out / "gallery.json")
    print(f"{len(scenes)} scene(s) in {time.monotonic() - started:.0f} s; {len(failures)} failed")
    return 1 if failures else 0


def job_id(scene, theme):
    return f"{scene.slug}@{theme}"


def run_jobs(jobs, out, spawn=subprocess.Popen):
    """Render ``jobs`` in a worker process; one that dies is restarted after the job it died on.

    GTK can take the whole process down (a segfault in a widget the scene left
    behind), and nothing in that process can report it. The parent keeps the
    list: what the worker printed ``ok`` for is done, the job it was on when
    it died is a failure, and a new worker takes the rest.
    """
    by_id = {job_id(scene, theme): (scene, theme) for scene, theme in jobs}
    pending = [job_id(scene, theme) for scene, theme in jobs]
    done, failures = [], []
    while pending:
        command = [sys.executable, str(Path(__file__).resolve()), "--worker", "--out", str(out)]
        for ident in pending:
            command += ["--job", ident]
        worker = spawn(command, stdout=subprocess.PIPE, text=True)
        for line in worker.stdout:
            print(line, end="", flush=True)
            words = line.split()
            status, ident = (words + ["", ""])[:2]
            if ident in by_id and ident in pending:
                pending.remove(ident)
                (done if status == "ok" else failures).append(by_id[ident])
        worker.wait()
        if pending and worker.returncode != 0:
            crashed = pending.pop(0)
            failures.append(by_id[crashed])
            print(f"FAIL {crashed}: the worker died (exit {worker.returncode})", flush=True)
        elif pending:
            for ident in pending:
                failures.append(by_id[ident])
                print(f"FAIL {ident}: the worker ended without rendering it", flush=True)
            break
    return done, failures


def work(lookbook_scenes, args):
    """The worker: render each ``--job`` and print ``ok <job>`` / ``fail <job>``."""
    from lookbook_stage import Stage

    scenes = {scene.slug: scene for scene in lookbook_scenes.SCENES}
    stage = Stage()
    try:
        for ident in args.job:
            slug, _, theme = ident.rpartition("@")
            scene = scenes[slug]
            target = args.out / variant_name(slug, theme)
            try:
                stage.render(scene, theme, target)
            except Exception as error:  # noqa: BLE001 - report and go on with the rest
                print(f"fail {ident} {error!r}", flush=True)
                continue
            print(f"ok {ident}", flush=True)
    finally:
        stage.close()
    return 0


def compare(rendered, manifest):
    import gi

    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import GdkPixbuf

    changed = []
    for name in sorted(manifest["images"]):
        new, old = rendered / name, IMG / name
        if not old.exists():
            changed.append(name + " (new)")
            continue
        a = GdkPixbuf.Pixbuf.new_from_file(str(new)).add_alpha(False, 0, 0, 0)
        b = GdkPixbuf.Pixbuf.new_from_file(str(old)).add_alpha(False, 0, 0, 0)
        if (a.get_width(), a.get_height()) != (b.get_width(), b.get_height()) or differs(
                a.get_pixels(), b.get_pixels()):
            changed.append(name)
    return changed


if __name__ == "__main__":
    sys.exit(main())
