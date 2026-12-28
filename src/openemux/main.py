import os
import re
import sys
import logging
import importlib.util
import traceback
from pathlib import Path
import shutil

from openemux import __version__
from openemux.core.atomic_write import atomic_write_text
from openemux.core.paths import (
    bytecode_cache_dir,
    default_config_dir,
    get_project_root,
    is_running_in_appimage,
    is_running_in_flatpak,
    migrate_legacy_config_dir,
    portable_root,
)
from openemux.core.platform import IS_MACOS, IS_WINDOWS
from openemux.core.portable import apply_portable_environment
from openemux.core.startup_logging import (
    append_startup_error,
    configure_startup_logging,
    route_glib_messages,
)


def _ensure_gtk_typelibs():
    """Make GTK4/Adwaita typelibs resolvable when the host ships the runtime
    libraries but not the GObject-introspection typelibs.

    Some distros (e.g. Linux Mint) install ``libgtk-4-1`` / ``libadwaita-1-0``
    yet leave ``gir1.2-gtk-4.0`` / ``gir1.2-adw-1`` out, so ``gi.require_version``
    fails even though the shared libraries are present. When that happens, fall
    back to the typelibs vendored in ``AppDir/`` (same GTK/Adw versions), pointed
    to via ``GI_TYPELIB_PATH`` which GObject-introspection reads at lookup time.

    No-op inside the AppImage and when the system already provides the typelibs.
    Installing ``gir1.2-gtk-4.0`` / ``gir1.2-adw-1`` (``make install-sys-deps``)
    remains the recommended system-wide setup.

    Linux-only. On Windows the typelibs sit inside the MSYS2 prefix (or the
    shipped bundle, where the launcher sets GI_TYPELIB_PATH), and every path
    probed below is meaningless.
    """
    # macOS: Homebrew's (or the bundle's) GObject-introspection already knows
    # its own typelib directory.
    if IS_WINDOWS or IS_MACOS or is_running_in_appimage():
        return

    system_dirs = [
        "/usr/lib/x86_64-linux-gnu/girepository-1.0",
        "/usr/lib64/girepository-1.0",
        "/usr/lib/girepository-1.0",
    ]
    if any(os.path.exists(os.path.join(d, "Gtk-4.0.typelib")) for d in system_dirs):
        return  # system typelibs already available

    try:
        project_root = Path(get_project_root())
    except Exception:
        return

    candidate = project_root / "AppDir" / "usr" / "lib" / "x86_64-linux-gnu" / "girepository-1.0"
    if (candidate / "Gtk-4.0.typelib").exists() and (candidate / "Adw-1.typelib").exists():
        existing = os.environ.get("GI_TYPELIB_PATH", "")
        parts = [str(candidate)] + ([existing] if existing else [])
        os.environ["GI_TYPELIB_PATH"] = os.pathsep.join(parts)
        logging.getLogger(__name__).info(
            "Using vendored GTK typelibs from %s (install gir1.2-gtk-4.0 / "
            "gir1.2-adw-1 for a system-wide setup)",
            candidate,
        )


#: Written under the config directory before GTK comes up in the AppImage and
#: removed once the first frame has been drawn; see _configure_gtk_renderer.
RENDERER_PROBE_NAME = "renderer-probe"

#: The probe file this process wrote, or None when it wrote none.
_renderer_probe = None


def renderer_probe_path(config_dir=None):
    return Path(config_dir if config_dir is not None else default_config_dir()) / "runtime" / RENDERER_PROBE_NAME


def _configure_gtk_renderer(config_dir=None):
    """Try GTK's own renderer in the AppImage, and fall back after a crash.

    GTK4's GPU renderer can hard-crash (SIGSEGV, no Python traceback) at
    window realization when the AppImage's bundled GTK stack runs against the
    host's own GL/Vulkan drivers -- a common failure on fresh Debian/Mesa
    combos -- which is why the AppImage used to force the Cairo software
    renderer unconditionally. That made every AppImage user pay for a
    software blur per cartridge on every scroll frame (issue 903), on
    machines where the GPU renderer would have worked.

    So the AppImage now *tries* GTK's default: a marker is written before
    GTK initialises and removed after the first frame has been drawn
    (:func:`clear_renderer_probe`). A marker still there at the next start
    means the last attempt never drew a frame -- the renderer crashed the
    process -- and this machine gets Cairo. Removing the marker file is how
    to try the GPU again after a driver update; an app update tries it again
    on its own.

    A marker counts as a crash only when this same version wrote it (issue
    1474). Every AppImage up to 1.29.3 left one behind after every normal
    session -- the process that cleared it was a second copy of this module,
    see the end of this file -- so a marker with no version, or another one,
    proves nothing and is tried over. The same rule is what retries the GPU
    once after each update on a machine whose driver really did crash.

    ``GSK_RENDERER`` set by the user wins over all of this, on the AppImage
    and elsewhere; outside the AppImage GTK picks for itself as before.
    """
    global _renderer_probe
    _renderer_probe = None
    log = logging.getLogger(__name__)
    if not is_running_in_appimage():
        return
    if os.environ.get("GSK_RENDERER"):
        log.info("gsk renderer: %s (GSK_RENDERER set by the user)", os.environ["GSK_RENDERER"])
        return
    probe = renderer_probe_path(config_dir)
    if probe.exists():
        written_by = _read_probe(probe).get("version")
        if written_by == __version__:
            os.environ["GSK_RENDERER"] = "cairo"
            log.warning(
                "gsk renderer: cairo -- the last attempt at the GPU renderer did not "
                "reach its first frame (remove %s to try it again)",
                probe,
            )
            return
        log.info(
            "gsk renderer: the probe at %s is from %s, not a crash of this one",
            probe,
            f"version {written_by}" if written_by else "an earlier version",
        )
    try:
        probe.parent.mkdir(parents=True, exist_ok=True)
        probe.write_text(f"pid={os.getpid()}\nversion={__version__}\n", encoding="utf-8")
    except OSError as exc:
        # Nowhere to leave a note for the next start: the safe choice is
        # the one that cannot crash.
        os.environ["GSK_RENDERER"] = "cairo"
        log.warning("gsk renderer: cairo -- could not write the probe %s: %s", probe, exc)
        return
    _renderer_probe = probe
    log.info("gsk renderer: trying GTK's default; probe at %s", probe)


def clear_renderer_probe(window=None):
    """The first frame was drawn: the GPU renderer works here. Drop the marker.

    Called by the application a moment after the main window is presented.
    ``window`` is only asked which renderer GTK actually picked, for the log.
    """
    global _renderer_probe
    log = logging.getLogger(__name__)
    name = _renderer_name(window)
    if name:
        log.info("gsk renderer in use: %s", name)
    probe, _renderer_probe = _renderer_probe, None
    if probe is None:
        return False
    try:
        probe.unlink()
    except OSError as exc:
        log.warning("gsk renderer: could not remove the probe %s: %s", probe, exc)
        return False
    return True


def discard_renderer_probe():
    """This process got back from ``app.run()``: whatever it did, it did not crash.

    The renderer failure the marker is about is a hard crash, so a process that
    returns never proves it. It still leaves the marker behind when it drew no
    frame: a second launch handed over to the instance already running, a
    window closed within the grace period (issue 1474). Removed only while it
    still names this process, so a second launch never takes away the marker
    of an instance that is starting at the same moment.
    """
    global _renderer_probe
    probe, _renderer_probe = _renderer_probe, None
    if probe is None:
        return False
    if _read_probe(probe).get("pid") != str(os.getpid()):
        return False
    try:
        probe.unlink()
    except OSError:
        return False
    return True


def _read_probe(path):
    """The ``key=value`` lines of a probe file; empty when it cannot be read."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return {}
    fields = {}
    for line in text.splitlines():
        key, sep, value = line.partition("=")
        if sep:
            fields[key.strip()] = value.strip()
    return fields


def _renderer_name(window):
    """The GSK renderer class drawing ``window``, or None when it cannot say."""
    if window is None:
        return None
    try:
        renderer = window.get_renderer()
    except Exception:  # noqa: BLE001 - a window stand-in, or one not realized
        return None
    return type(renderer).__name__ if renderer is not None else None


def _ensure_pixbuf_loaders():
    """Windows: build gdk-pixbuf's loader cache before anything decodes an image.

    Has to happen before ``gi.repository`` is imported -- gdk-pixbuf reads
    GDK_PIXBUF_MODULE_FILE once, when it initialises -- which is what puts it
    in this function rather than in the application. See
    ``core/pixbuf_loaders`` for why the cache cannot be written at build time.
    """
    if not IS_WINDOWS:
        return
    from openemux.core.pixbuf_loaders import ensure_loaders_cache

    try:
        ensure_loaders_cache(get_project_root())
    except Exception:  # noqa: BLE001 - a blank cover must not stop start-up
        logging.getLogger(__name__).warning(
            "gdk-pixbuf: preparing the loader cache failed", exc_info=True
        )


#: Whether prepare_process() has already run in this process.
_prepared = False


def _redirect_bytecode_cache(package_dir=None):
    """Give the interpreter somewhere writable to keep this install's bytecode.

    The .deb and .rpm install to ``/opt/openemux``, which the user running the
    app cannot write. CPython still tries to put ``__pycache__`` beside the
    sources, fails, and silently falls back to compiling in memory -- so every
    launch reparses and recompiles the whole app, roughly 36k lines across 98
    modules, and throws the result away at exit (issue #364). Pointing
    ``sys.pycache_prefix`` at the user's cache directory gives that work a
    place to land, and it is paid once instead of always.

    Redirecting is per-interpreter for free: CPython names each file
    ``<module>.cpython-<version>.pyc``, so a machine that moves from Python
    3.12 to 3.13 recompiles once and the two caches sit side by side without
    ever being mistaken for each other. That is the whole reason the packages
    cannot simply ship bytecode: one .deb serves Ubuntu 24.04 through 26.04,
    whose interpreters do not agree on the magic number.

    Deliberately narrow -- it stands down in three cases:

    * **The tree is writable.** A source checkout, `make run` and the devbox
      cache beside the sources the way every Python developer expects, and no
      surprise directory appears under ``~/.cache``.
    * **The install already carries bytecode for this interpreter.** The
      AppImage, the Flatpak and the Windows bundle each pin the interpreter
      they run, so their builds compile ahead of time and the cache is valid
      before the first launch -- there is nothing left to redirect, and
      redirecting would *hide* what the build produced.
    * **The user has already decided**, through ``PYTHONPYCACHEPREFIX`` or
      ``PYTHONDONTWRITEBYTECODE``.
    """
    if sys.dont_write_bytecode or sys.pycache_prefix is not None:
        return
    # ``package_dir`` is the seam the tests use; nothing else passes it.
    package_dir = Path(package_dir) if package_dir else Path(__file__).resolve().parent
    if os.access(package_dir, os.W_OK):
        return
    try:
        if os.path.exists(importlib.util.cache_from_source(str(package_dir / "main.py"))):
            return
    except (NotImplementedError, ValueError):
        # No bytecode path for this source (a frozen or namespace loader).
        # Nothing to look for, and nothing that says the redirect is wrong.
        pass
    try:
        cache_dir = bytecode_cache_dir()
        cache_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        # A read-only home, a full disk, an unusual sandbox. Recompiling every
        # launch is slow; refusing to start over a *cache* would be worse.
        return
    sys.pycache_prefix = str(cache_dir)


def prepare_process():
    """Everything that has to happen before the GTK stack is imported.

    Deliberately *not* run at import time. It used to be five bare calls at
    module level, so importing anything at all out of ``main`` -- which two
    test files do -- migrated the developer's real config directory, read
    their real config, redirected the root logger into a FileHandler on
    ``~/.openemux/runtime/openemux_startup.log`` and replaced
    ``sys.excepthook`` and ``threading.excepthook`` for the whole process
    (issue #244).

    Runs once per process. ``configure_startup_logging`` uses
    ``force=True``, so a second call would swap the root handlers out and log
    the start-up context line again -- and calling it after GTK is imported is
    too late for the two environment variables set here anyway.
    """
    global _prepared
    if _prepared:
        return
    _prepared = True
    # Before anything resolves a per-user directory: a portable Windows install
    # keeps GLib's, fontconfig's and tempfile's writes in its own folder
    # (issue #766). A no-op everywhere else.
    apply_portable_environment()
    # Next: everything below this line imports, and each import that lands
    # before the redirect is one more module the packaged install recompiles
    # on every launch.
    _redirect_bytecode_cache()
    # Before anything opens the config dir, the start-up log included: an
    # import from the profile staged by the last run is swapped in now, while
    # no file in the folder is open (issue #768). The bytecode cache is under
    # data/cache, outside the folders the swap renames.
    import_result = _apply_pending_portable_import()
    # Before logging: the start-up log lives in the config dir, which a legacy
    # one may still be on its way to.
    migrate_legacy_config_dir()
    configure_startup_logging()
    # After the migration, since the renderer probe lives in the config dir,
    # and after the log is open, so the pick is on record (issue 903).
    _configure_gtk_renderer()
    if import_result is not None:
        logging.info("portable import at start-up: %s", import_result)
    _declare_windows_app_id()
    _ensure_gtk_typelibs()
    _ensure_pixbuf_loaders()
    # GDK's own messages in the log too: its Wayland backend says why before
    # it calls exit(1), and only on the terminal (issue 1425). Last, once the
    # typelibs are found; still before GTK picks a display.
    route_glib_messages()


def _apply_pending_portable_import():
    """:func:`apply_pending_import`, never fatal: the old folder stays in use.

    Imported here, not at the top: it brings PyYAML in, which a launch with
    nothing staged -- every launch off a portable install -- never needs.
    """
    if portable_root() is None:
        return None
    try:
        from openemux.core.portable_import import apply_pending_import

        return apply_pending_import()
    except Exception:
        append_startup_error(
            "Could not apply the staged portable import", exc_text=traceback.format_exc()
        )
        return "error"


def _declare_windows_app_id():
    """Tell the Windows shell this ``pythonw.exe`` is OpenEmux (issue #509).

    Process-wide, so it has to land before the first window exists -- which is
    before GTK is imported, which is here. After the start-up log is set up, so
    a failure reaches it. Only in the packaged bundle: the launcher exports its
    own path, and with nothing to relaunch there is nothing to declare.
    """
    if not IS_WINDOWS:
        return
    from openemux.core import win32_shell

    if win32_shell.launcher_path() is not None:
        win32_shell.set_process_app_id(APP_ID)


def build_application():
    """Prepare the process, then hand back the application object.

    The GTK import and the application class live in ``openemux.app``, reached
    only from here: importing ``gi.repository.Gtk`` runs ``Gtk.init()``, which
    *opens the display*, so what the preparation puts in the environment
    (``GSK_RENDERER``) has to be there before that import rather than after.
    """
    prepare_process()
    from openemux.app import OpenEmuxApplication

    return OpenEmuxApplication()


APP_ID = "io.github.guilhermefeitosa66.OpenEmux"

#: Prefixes the .deb/.rpm install into. A project root under one of these means
#: the app is running from a package rather than from a source checkout.
SYSTEM_INSTALL_PREFIXES = ("/opt/", "/usr/")


def _is_packaged_install(project_root):
    # SYSTEM_INSTALL_PREFIXES are POSIX paths, and the string concat below
    # assumes a "/" separator, so neither means anything on Windows. There the
    # bundle launcher says so explicitly instead.
    if IS_WINDOWS:
        return bool(os.environ.get("OPENEMUX_PACKAGED"))
    root = f"{Path(project_root).resolve()}/"
    return root.startswith(SYSTEM_INSTALL_PREFIXES)


#: The menu entry a source run writes. Only its command has ever differed.
_DESKTOP_ENTRY = (
    "[Desktop Entry]\n"
    "Type=Application\n"
    "Version=1.0\n"
    "Name=OpenEmux\n"
    "Exec={command}\n"
    f"Icon={APP_ID}\n"
    "Terminal=false\n"
    "Categories=Game;\n"
    f"StartupWMClass={APP_ID}\n"
)

#: Matches that entry and nothing else: one with a key, an option or a wrapper
#: of the user's own is the user's. The second command is the one written up to
#: 1.30.0, which lacked PYTHONPATH and never started (issue 1506): two paths,
#: unquoted, so a third one (" /") is a wrapper.
_GENERATED_DESKTOP_ENTRY = re.compile(
    re.escape(_DESKTOP_ENTRY).replace(
        re.escape("{command}"),
        r'(?:env "PYTHONPATH=(.*)" "/(?:(?!" ").)*" "\1/openemux/main\.py"'
        r"|/(?:(?! /).)* /(?:(?! /).)*/src/openemux/main\.py)",
    )
)

#: What the desktop entry specification wants escaped in a quoted argument of
#: ``Exec``. A backslash is doubled once more for the file's own escaping.
_EXEC_ESCAPES = str.maketrans(
    {'"': '\\\\"', "`": "\\\\`", "$": "\\\\$", "\\": "\\" * 4, "%": "%%"}
)


def _user_data_dir():
    return Path.home() / ".local" / "share"


def _user_desktop_entry():
    return _user_data_dir() / "applications" / f"{APP_ID}.desktop"


def _installed_desktop_entry_exists():
    """True when a package, the Flatpak included, has a menu entry of its own.

    The user's own data folder does not count, though some sessions list it in
    ``XDG_DATA_DIRS``: the entry there is the one a source run writes.
    """
    user_data = os.path.realpath(_user_data_dir())
    data_dirs = os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"
    return any(
        os.path.isabs(data_dir)
        and os.path.realpath(data_dir) != user_data
        and os.path.isfile(os.path.join(data_dir, "applications", f"{APP_ID}.desktop"))
        for data_dir in data_dirs.split(":")
    )


def _source_run_command(source_dir):
    """The ``Exec`` value that starts this checkout, or None when none can.

    ``env`` sets ``PYTHONPATH`` as ``make run`` does. It takes a program with
    "=" in its path for one more variable, and ``PYTHONPATH`` is split on ":".
    A name that is not UTF-8 has no place in an entry, nor a control character.
    """
    paths = (f"PYTHONPATH={source_dir}", sys.executable, f"{source_dir}/openemux/main.py")
    if (
        "=" in sys.executable
        or ":" in str(source_dir)
        or re.search(r"[\x00-\x1f\x7f\ud800-\udfff]", "".join(paths))
    ):
        return None
    return " ".join(["env", *(f'"{path.translate(_EXEC_ESCAPES)}"' for path in paths)])


def _remove_generated_desktop_entry():
    """Drop a user-level entry a previous source run wrote, if it is still ours.

    ``~/.local/share/applications`` takes precedence over
    ``/usr/share/applications``, so an entry left behind by running from a
    checkout shadows the one a .deb/.rpm installs -- the menu then points at
    the developer tree (or at nothing, once that tree moves) instead of the
    installed app. Only a file that still matches what we generate is removed,
    so a hand-written entry is never touched.
    """
    desktop_target = _user_desktop_entry()
    try:
        if _GENERATED_DESKTOP_ENTRY.fullmatch(desktop_target.read_text(encoding="utf-8")):
            desktop_target.unlink()
            logging.getLogger(__name__).info(
                "removed the desktop entry a source run wrote: %s", desktop_target
            )
    except (OSError, UnicodeDecodeError):
        pass


def _ensure_desktop_integration():
    # freedesktop .desktop entries mean nothing on Windows, and a Start Menu
    # shortcut is the installer's job -- an app run from a source checkout has
    # no business writing one. The same holds for a macOS .app bundle.
    if IS_WINDOWS or IS_MACOS:
        return

    project_root = get_project_root()

    # A packaged install ships its own desktop file and icon. Writing a
    # user-level copy would shadow the package's entry with one pointing at
    # this interpreter, which is exactly how an installed app ends up
    # unreachable from the menu.
    if is_running_in_appimage() or is_running_in_flatpak() or _is_packaged_install(project_root):
        _remove_generated_desktop_entry()
        return

    # The same when a package is installed beside this checkout: the menu is the
    # package's. Its icon too, which a copy in the user's folder would replace.
    command = _source_run_command(project_root / "src")
    if command is None or _installed_desktop_entry_exists():
        _remove_generated_desktop_entry()
        return

    logo_path = project_root / "src" / "openemux" / "ui" / "assets" / "images" / "logo.png"
    if not logo_path.exists():
        return

    icon_target = _user_data_dir() / "icons" / "hicolor" / "512x512" / "apps" / f"{APP_ID}.png"
    icon_target.parent.mkdir(parents=True, exist_ok=True)
    if not icon_target.exists() or icon_target.stat().st_mtime < logo_path.stat().st_mtime:
        shutil.copy2(logo_path, icon_target)

    desktop_target = _user_desktop_entry()
    desktop_target.parent.mkdir(parents=True, exist_ok=True)
    desktop_content = _DESKTOP_ENTRY.replace("{command}", command)
    try:
        current = desktop_target.read_text(encoding="utf-8")
    except FileNotFoundError:
        current = None
    except UnicodeDecodeError:
        return
    # Anything else there is the user's own.
    if current is None or (
        current != desktop_content and _GENERATED_DESKTOP_ENTRY.fullmatch(current)
    ):
        # Atomically: an entry cut short would match nothing, and so stay for
        # good, hiding the package's once one is installed.
        atomic_write_text(desktop_target, desktop_content)


def main():
    if len(sys.argv) == 3 and sys.argv[1] == "--undo-folder-op":
        # Support only (issue 1147): no window, no GTK, the app closed.
        from openemux.core.folder_ops import undo_from_command_line

        return undo_from_command_line(sys.argv[2])
    try:
        prepare_process()
        # GLib on its own, before the application object exists: it pulls in no
        # GTK and opens no display, so the program name is set before anything
        # can read it for a window's WM_CLASS. main.py imports nothing from
        # gi at module level any more.
        from gi.repository import GLib

        GLib.set_prgname(APP_ID)
        _ensure_desktop_integration()
        app = build_application()
        try:
            return app.run(sys.argv)
        finally:
            discard_renderer_probe()
    except Exception:
        append_startup_error(
            "Unhandled startup exception in openemux.main",
            exc_text=traceback.format_exc(),
        )
        logging.exception("Unhandled startup exception")
        raise

if __name__ == "__main__":  # pragma: no cover - run in a subprocess by test_startup_preparation
    # Run as a script -- the AppImage starts ``python3 .../openemux/main.py``,
    # the .deb/.rpm/Windows launchers ``-m openemux.main`` -- this file is the
    # module ``__main__``, and everything else that imports ``openemux.main``
    # gets a second copy with module state of its own. The renderer probe
    # was written by one copy and cleared by the other, which had none, so
    # every AppImage start after the first was on Cairo (issue 1474). One
    # copy owns the state: the package's.
    from openemux.main import main as _package_main

    sys.exit(_package_main())
