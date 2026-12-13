# PyInstaller recipe for OpenEmux.app, for the build Mac's arch. Run through build.sh,
# which stages the sources into OPENEMUX_SRC and turns the result into a .dmg.
#
# GTK 4, libadwaita, their typelibs, the gdk-pixbuf loaders (WebP included),
# the GSettings schemas and the icon themes come from Homebrew (MacPorts on Intel); PyInstaller's
# gi hooks collect them and repoint every dylib into the bundle.
#
# The openemux package is collected as plain .py files, not into the PYZ
# archive: modules find their assets through Path(__file__), and those paths
# have to exist on disk.
import os
import sys
from pathlib import Path

HERE = Path(SPECPATH)
REPO = HERE.parent.parent
SRC = Path(os.environ.get("OPENEMUX_SRC") or REPO / "src")

sys.path.insert(0, str(SRC))
from openemux import __version__  # noqa: E402
from openemux.i18n import SUPPORTED_LOCALES  # noqa: E402

APP_ID = "io.github.guilhermefeitosa66.OpenEmux"
PACKAGE = SRC / "openemux"

# Every module, found by walking the tree rather than importing it: several
# are imported lazily (openemux.app only once the process is prepared), so the
# static analysis alone would miss them, and importing the UI to list it
# would open a display at build time.
modules = sorted(
    ".".join(path.relative_to(SRC).with_suffix("").parts).removesuffix(".__init__")
    for path in PACKAGE.rglob("*.py")
)
# Everything else in the package -- images, CSS, SVG shells, themes.
datas = [
    (str(path), str(path.parent.relative_to(SRC)))
    for path in PACKAGE.rglob("*")
    if path.is_file() and path.suffix not in (".py", ".pyc") and "__pycache__" not in path.parts
]

a = Analysis(
    [str(HERE / "entry.py")],
    pathex=[str(SRC)],
    datas=datas,
    hiddenimports=modules,
    hookspath=[],
    hooksconfig={
        "gi": {
            "module-versions": {"Gtk": "4.0", "Gdk": "4.0", "Gsk": "4.0", "Adw": "1", "Rsvg": "2.0"},
            "icons": ["Adwaita", "hicolor"],
            "themes": [],
            "languages": list(SUPPORTED_LOCALES),
        },
    },
    runtime_hooks=[str(HERE / "rthook_openemux.py")],
    # python-xlib retitles RetroArch's X11 window; there is no X11 here.
    excludes=["tkinter", "Xlib"],
    module_collection_mode={"openemux": "py"},
    noarchive=False,
)
# SDL2, how the app reads gamepads (core/gamepad_sdl.py, loaded with ctypes, so
# no analysis finds it). Homebrew's SDL2 is sdl2-compat, which dlopens
# libSDL3.0.dylib -- that exact name -- from beside itself; both go into
# Contents/Frameworks, where gamepad_sdl.library_names() looks first in a frozen
# app. Shipped under the versioned name: as libSDL3.dylib, sdl2-compat would not
# find it and SDL2 would fail to load on a Mac without Homebrew. MacPorts'
# libsdl2 (the Intel build) is SDL2 itself, with no SDL3 behind it.
DEPS_LIB = Path(os.environ.get("OPENEMUX_DEPS_PREFIX") or "/opt/homebrew") / "lib"
SDL2 = DEPS_LIB / "libSDL2-2.0.0.dylib"
SDL3 = DEPS_LIB / "libSDL3.0.dylib"
a.binaries += [("libSDL2-2.0.0.dylib", str(SDL2.resolve()), "BINARY")]
if SDL3.exists():
    a.binaries += [
        ("libSDL3.0.dylib", str(SDL3.resolve()), "BINARY"),
        # And under the unversioned name PR 1101 shipped it as, which its Mac
        # test passed with: unverified which one sdl2-compat asks for, so both.
        ("libSDL3.dylib", str(SDL3.resolve()), "BINARY"),
    ]

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="OpenEmux",
    console=False,
    argv_emulation=False,
    target_arch=os.environ.get("OPENEMUX_TARGET_ARCH", "arm64"),
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(exe, a.binaries, a.datas, name="OpenEmux")
app = BUNDLE(
    coll,
    name="OpenEmux.app",
    icon=os.environ.get("OPENEMUX_ICNS"),
    bundle_identifier=APP_ID,
    version=__version__,
    info_plist={
        "CFBundleName": "OpenEmux",
        "CFBundleDisplayName": "OpenEmux",
        "CFBundleShortVersionString": __version__,
        "CFBundleVersion": __version__,
        # The macOS the bundled Homebrew bottles were built for (build.sh).
        "LSMinimumSystemVersion": os.environ["OPENEMUX_MIN_MACOS"],
        "LSApplicationCategoryType": "public.app-category.games",
        "NSHighResolutionCapable": True,
        "NSHumanReadableCopyright": "MIT License",
        # Share Nearby (issue 1222): macOS 15 asks before an app talks to the
        # local network, shows this reason, and lets Bonjour browse only the
        # service types listed here.
        "NSLocalNetworkUsageDescription": (
            "OpenEmux finds other devices on this network and sends them games and saves "
            "when you use Share Nearby."
        ),
        "NSBonjourServices": ["_openemux._tcp"],
    },
)
