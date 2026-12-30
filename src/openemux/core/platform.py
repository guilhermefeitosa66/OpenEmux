"""Where OpenEmux answers "which operating system is this?".

Before issue #118 the codebase had no platform branching at all -- every OS
assumption was inlined at the point of use. This module is the single place
those questions get answered, so a port does not mean scattering ``sys.platform``
checks through the core.

It imports nothing from ``openemux`` on purpose. ``paths``, ``config`` and the
pre-``gi`` section of ``main`` all need it, and a dependency in the other
direction would make that a cycle.
"""

import os
import platform
import subprocess
import sys
from pathlib import Path

IS_WINDOWS = sys.platform == "win32"

#: macOS. Not a Linux variant here: no X11, no D-Bus session, no evdev, no
#: FHS. Cores are ``.dylib`` from the buildbot's ``apple/osx`` tree and
#: RetroArch is an ``.app`` bundle.
IS_MACOS = sys.platform == "darwin"


def _machine(raw=None):
    """The CPU architecture, spelled the way the artifacts spell it.

    ``platform.machine()`` answers with whatever the OS calls it -- ``AMD64``
    on Windows, ``x86_64`` on Linux, ``arm64`` on macOS and on some ARM
    distributions -- and every one of those means one of two things here.
    Normalising once is what lets a URL, a filename and a library directory all
    be built from the same token instead of each carrying its own spelling.
    """
    name = (raw if raw is not None else platform.machine()).strip().lower()
    if name in ("amd64", "x86_64", "x64"):
        return "x86_64"
    if name in ("arm64", "aarch64", "armv8l"):
        return "aarch64"
    return name or "x86_64"


#: This machine's architecture: ``x86_64`` or ``aarch64`` (issue #119).
MACHINE = _machine()

#: File extension of a libretro core on this platform. The catalogs in
#: ``systems.py`` and ``bios_catalog.py`` spell every core ``.so`` -- that stays
#: the canonical form, and the extension is resolved at lookup time instead
#: (see :func:`normalize_core_filename`). Editing 50+ data literals per platform
#: would be the same information written twice.
CORE_SUFFIX = ".dll" if IS_WINDOWS else ".dylib" if IS_MACOS else ".so"

#: Every core extension we recognize, regardless of the host. A user can point
#: the app at a directory holding any of them, so parsing must accept all three
#: even though only one is ever downloaded.
CORE_SUFFIXES = (".so", ".dll", ".dylib")

#: Path segment of the RetroArch buildbot that serves cores for this platform:
#: https://buildbot.libretro.com/nightly/<BUILDBOT_OS>/<BUILDBOT_ARCH>/latest/
#: macOS is two segments deep (``apple/osx``); the URL template takes it as is.
BUILDBOT_OS = "windows" if IS_WINDOWS else "apple/osx" if IS_MACOS else "linux"

#: The other half of that path. The buildbot serves 217 cores for x86_64 and
#: 153 for aarch64, so an ARM install pointed at the x86_64 tree downloads
#: cores that can never load -- and says nothing, because they download fine.
#: The apple tree spells ARM ``arm64`` where linux spells it ``aarch64``.
BUILDBOT_ARCH = "arm64" if IS_MACOS and MACHINE == "aarch64" else MACHINE

#: Every buildbot path OpenEmux might have written into a config, so a config
#: carrying another platform's default can be recognised as *a default* rather
#: than as a choice the user made (see config.migrate_cores_base_url).
#:
#: Listed as (os, arch) pairs rather than a cross product: the apple tree
#: spells ARM ``arm64``, so a product of every OS and every spelling would
#: invent trees like ``linux/arm64`` that never existed.
BUILDBOT_TREES = (
    ("linux", "x86_64"),
    ("linux", "aarch64"),
    ("windows", "x86_64"),
    ("windows", "aarch64"),
    ("apple/osx", "x86_64"),
    ("apple/osx", "arm64"),
)

#: Relative path, from the project root, of the vendored RetroArch. Managed by
#: scripts/vendor_retroarch.py -- see vendors/manifest.json.
#:
#: A binary inside a portable directory on both platforms. RetroArch dlopens its
#: cores and resolves libGL and the host's audio stack from the host, so neither
#: build is a single file: the Windows one is retroarch.exe plus its DLLs, and
#: the Linux one is this binary plus 56 libraries it finds through
#: RUNPATH=$ORIGIN/../lib. Vendoring the Linux tree rather than the AppImage
#: upstream wraps it in is what freed the packages from FUSE (issue #328).
#:
#: Architecture-aware on Linux: an x86_64 build on an ARM machine is not a
#: RetroArch that failed to launch, it is a file the kernel refuses to execute,
#: and the launcher has a fallback chain for the case where none is vendored
#: (retroarch_launcher._resolve_retroarch_binary).
#:
#: On macOS it is the executable inside the universal ``RetroArch.app`` of
#: ``RetroArch-macOS-openemux.dmg`` (one bundle, both arches): libretro's
#: ``RetroArch_Metal.app`` with OpenEmux's build of the binary (issue 1560).
VENDORED_RETROARCH = (
    "vendors/RetroArch-Win64/retroarch.exe"
    if IS_WINDOWS
    else "vendors/RetroArch-macOS/RetroArch.app/Contents/MacOS/RetroArch"
    if IS_MACOS
    else f"vendors/RetroArch-Linux-{MACHINE}/usr/bin/retroarch"
)

#: Where a user-installed RetroArch.app lives on macOS, in search order. Read
#: only: OpenEmux launches it but never writes inside the bundle.
MACOS_RETROARCH_APPS = (
    "/Applications/RetroArch.app/Contents/MacOS/RetroArch",
    "~/Applications/RetroArch.app/Contents/MacOS/RetroArch",
)

#: RetroArch's own data folder on macOS (cores, config, saves).
MACOS_RETROARCH_SUPPORT = "~/Library/Application Support/RetroArch"

#: What ``VENDORED_RETROARCH`` used to be, for a config.yaml written before
#: issue #328. Both architectures, because a config carried between machines
#: names whichever one wrote it; see config.migrate_retroarch_binary.
LEGACY_VENDORED_RETROARCH = (
    ()
    if IS_WINDOWS or IS_MACOS
    else tuple(
        f"vendors/RetroArch-Linux-{arch}.AppImage" for arch in ("x86_64", "aarch64")
    )
)


def normalize_core_filename(filename):
    """``filename`` with its core extension corrected for this platform.

    ``"snes9x_libretro.so"`` becomes ``"snes9x_libretro.dll"`` on Windows and is
    returned unchanged on Linux. Anything that does not already end in a known
    core extension passes through untouched, so an absolute path a user chose,
    or a name we do not recognize, is never rewritten behind their back.
    """
    if not filename:
        return filename
    for suffix in CORE_SUFFIXES:
        if filename.endswith(suffix):
            return filename[: -len(suffix)] + CORE_SUFFIX
    return filename


def core_stem(filename):
    """``filename`` without its core extension.

    Replaces the ``filename[:-3]`` arithmetic that predates Windows support:
    that hard-codes the length of ``".so"`` and silently truncates a character
    too few from ``".dll"``, which would key every core's ``.info`` lookup off
    ``"snes9x_libretro."``.
    """
    if not filename:
        return filename
    for suffix in CORE_SUFFIXES:
        if filename.endswith(suffix):
            return filename[: -len(suffix)]
    return filename


def cfg_path(value):
    """``value`` as RetroArch wants a path inside a ``.cfg`` file: forward slashes.

    RetroArch treats a backslash inside a quoted config value as an escape, so
    ``savestate_directory = "C:\\Users\\me\\.openemux\\states"`` is read with
    ``\\U``, ``\\m`` and ``\\.`` consumed as escapes and the directory silently
    lands somewhere else. Saves go missing and the app looks like it lost them.

    Converted on every platform, not just Windows. A backslash in a cfg value is
    wrong everywhere for the same reason, and an unconditional rule is one the
    Linux test suite can actually verify.
    """
    return str(value).replace("\\", "/")


def user_retroarch_dirs():
    """Directories where a *user-installed* RetroArch keeps its cores.

    Search only -- OpenEmux never writes here. A Windows user who already has
    RetroArch must find their install untouched after trying OpenEmux, which is
    an acceptance criterion of issue #118; downloaded cores go to the bundled
    copy instead (see :func:`bundled_core_dir`).
    """
    if IS_WINDOWS:
        appdata = os.environ.get("APPDATA")
        if not appdata:
            return []
        return [Path(appdata) / "RetroArch" / "cores"]
    if IS_MACOS:
        return [Path(MACOS_RETROARCH_SUPPORT).expanduser() / "cores"]
    # Linux keeps its equivalents in cores.core_search_dirs, which knows about
    # the Flatpak layout as well; nothing to add here.
    return []


def system_core_dirs():
    """Where the distribution's own libretro packages put their cores.

    Empty on Windows, which has no equivalent convention -- cores there come
    from the bundled portable RetroArch. The Debian multiarch directory is
    named after the host triplet, so it is the one entry here that changes with
    the architecture -- and it is the one Ubuntu and Debian actually use for
    the libretro packages (issue #119).

    One function because there used to be two copies of this list: the
    launcher's followed the machine and the core pickers' said ``x86_64``, so
    on ARM the pickers showed nothing for a console whose Automatic launch
    worked. Read at call time, so a test can fake the machine.
    """
    if IS_WINDOWS or IS_MACOS:
        # Homebrew and MacPorts package no libretro cores either.
        return []
    return [
        "/usr/lib/libretro",
        "/usr/lib64/libretro",
        f"/usr/lib/{MACHINE}-linux-gnu/libretro",
        "/usr/local/lib/libretro",
    ]


def bundled_core_dir(project_root):
    """Where cores for the vendored RetroArch live, or ``None`` when not bundled.

    The Windows build runs in portable mode -- a ``retroarch.cfg`` beside
    ``retroarch.exe`` -- so it reads its cores from its own directory rather
    than from ``%APPDATA%``. That is what keeps a user's own install out of it.
    """
    if not IS_WINDOWS:
        return None
    return Path(project_root) / "vendors" / "RetroArch-Win64" / "cores"


def installed_retroarch_apps():
    """A user-installed ``RetroArch.app`` executable on macOS, if any exist.

    Elsewhere RetroArch is found on ``PATH``; a macOS app bundle never is.
    """
    if not IS_MACOS:
        return []
    found = []
    for candidate in MACOS_RETROARCH_APPS:
        path = Path(candidate).expanduser()
        if path.exists():
            found.append(path)
    return found


def popen_kwargs():
    """Extra ``subprocess.Popen`` keywords for launching RetroArch.

    ``CREATE_NO_WINDOW`` stops a console window from flashing up behind the
    game every time a ROM starts.
    """
    if not IS_WINDOWS:
        return {}
    return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
