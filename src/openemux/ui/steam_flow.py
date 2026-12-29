"""Add to Steam, remove from Steam, and keep Steam's shortcuts in step (issue 1164).

Every write goes through :meth:`SteamFlow._write`: with Steam running it asks
first ("Close Steam" or "Cancel"), closes Steam with ``steam -shutdown``,
writes on a worker and starts Steam again. Each write also brings every
shortcut OpenEmux made before up to date -- a game renamed, moved or deleted
since -- so nothing has to run in the background.

The file work is :mod:`openemux.core.steam_shortcuts`; the artwork is
:mod:`openemux.core.steamgriddb`, used only with the user's own key.
"""

import logging
import threading
from collections import Counter
from pathlib import Path

import gi

gi.require_version("Adw", "1")
gi.require_version("Gtk", "4.0")
from gi.repository import Adw, GLib, Gtk

from openemux.core import steam_shortcuts as steam
from openemux.core import steamgriddb as sgdb
from openemux.core.mcp.launch import package_kind
from openemux.core.paths import is_running_in_flatpak
from openemux.core.rom_naming import base_title
from openemux.core.scraper import find_local_art
from openemux.core.systems import get_system_display_name

logger = logging.getLogger(__name__)


#: What each write says when it is done.
DONE_KEYS = {
    "added": "steam.toast.added",
    "removed": "steam.toast.removed",
    "app_added": "steam.toast.app_added",
    "app_removed": "steam.toast.app_removed",
    "updated": "steam.toast.updated",
}


def flow_for(window):
    """The window's Steam flow, or None when it has none (a test's stand-in window)."""
    flow = getattr(window, "steam", None)
    return flow if isinstance(flow, SteamFlow) else None


def command_box(command):
    """A shell command to copy: monospace, selectable, one argument per line.

    Wrapped as prose it broke inside a flag ("--talk-" / "name=..."). The
    lines end in a backslash, so the text pastes into a shell as it is.
    """
    shown = " \\\n  ".join(_command_lines(command))
    label = Gtk.Label(label=shown, xalign=0, selectable=True)
    label.add_css_class("monospace")
    for side in ("top", "bottom", "start", "end"):
        getattr(label, f"set_margin_{side}")(12)
    box = Gtk.Box()
    box.add_css_class("card")
    box.append(label)
    box.label = label
    return box


def _command_lines(command):
    """``flatpak override --user`` and then each later argument on a line of its own."""
    words = command.split(" ")
    return [" ".join(words[:3]), *words[3:]]


def _run_in_worker(target):
    """Run ``target`` on a daemon thread; the one seam the tests replace."""
    threading.Thread(target=target, name="openemux-steam", daemon=True).start()


def convert_for_steam(source, target_stem):
    """Write ``source`` where Steam reads it: copied when it is PNG or JPEG, else as PNG.

    The artwork mirror and SteamGridDB serve WebP, which Steam does not read.
    """
    source = Path(source)
    if source.suffix.lower() in steam.STEAM_IMAGE_EXTS:
        return steam.copy_image(source, target_stem)
    from openemux.ui.image_files import load_texture

    texture = load_texture(source)
    if texture is None:
        raise steam.SteamError(f"{source.name} could not be read")
    target = target_stem.with_name(target_stem.name + ".png")
    if not texture.save_to_png(str(target)):
        raise steam.SteamError(f"{target.name} could not be written")
    return target


class Target:
    """Where a write goes: one Steam install and one of its accounts."""

    def __init__(self, install, account):
        self.install = install
        self.account = account

    @property
    def label(self):
        name = self.account.name
        return f"{name} (Flatpak)" if self.install.flatpak else name


class SteamFlow:
    """The window's way to Steam: menus and Settings call in here."""

    def __init__(self, window, home=None, in_flatpak=None, kind=None):
        self.win = window
        config = window.config_manager
        self.store = steam.SteamStore(config.store_path("steam"))
        self.keys = sgdb.KeyStore(config.store_path("steamgriddb"))
        #: None: :func:`steam.default_home`, asked on every use.
        self.home = Path(home) if home is not None else None
        self.in_flatpak = is_running_in_flatpak() if in_flatpak is None else in_flatpak
        self.kind = kind
        #: True while a write is on the worker: a second one waits its turn.
        self.busy = False
        #: Called after every write, so Settings can show what is in Steam.
        self.listeners = []
        #: Called with the game after the picker saved its artwork, so Game
        #: details can show it (issue 1298).
        self.art_listeners = []
        #: Where messages go: Settings puts its own here while it is open,
        #: or they would land on the window hidden behind it.
        self.toaster = None

    def _say(self, text, timeout=3):
        (self.toaster or self.win._toast)(text, timeout=timeout)

    # ----- where Steam is ---------------------------------------------------
    def targets(self):
        """Every account of every Steam on this machine, the last signed in first."""
        if not steam.SUPPORTED:
            return []
        found = []
        for install in steam.find_installs(self.home or steam.default_home()):
            found.extend(Target(install, a) for a in steam.list_accounts(install))
        found.sort(key=lambda t: not t.account.most_recent)
        return found

    def available(self):
        return bool(self.targets())

    def target(self):
        """The account shortcuts go to: the one chosen in Settings, else the last signed in."""
        targets = self.targets()
        chosen = self.store.account()
        for target in targets:
            if target.account.id == chosen:
                return target
        return targets[0] if targets else None

    def set_account(self, account_id):
        self.store.set_account(account_id)

    # ----- what is in Steam ---------------------------------------------------
    def is_added(self, rom):
        return self.store.is_added(rom["path"])

    def app_added(self):
        return self.store.is_added(steam.APP_KEY)

    def has_key(self):
        return bool(self.keys.get())

    # ----- the actions ------------------------------------------------------
    def add_roms(self, roms):
        roms = [r for r in roms or [] if r and r.get("path")]
        if roms:
            self._write(add=roms, verb="added", count=len(roms))

    def remove_roms(self, roms):
        keys = [r["path"] for r in roms or [] if r and r.get("path")]
        if keys:
            self._write(remove=keys, verb="removed", count=len(keys))

    def toggle_roms(self, roms):
        """The menu's one item: remove when every game is in Steam, else add."""
        owned = self.store.owned()
        if roms and all(r.get("path") in owned for r in roms):
            self.remove_roms(roms)
        else:
            self.add_roms(roms)

    def add_app(self):
        self._write(app=True, verb="app_added", count=1)

    def remove_app(self):
        self._write(remove=[steam.APP_KEY], verb="app_removed", count=1)

    def update(self):
        self._write(verb="updated", count=0)

    # ----- the write ----------------------------------------------------------
    def _write(self, add=(), remove=(), app=False, verb="updated", count=0):
        t = self.win.t
        if self.busy:
            self._say(t("steam.toast.busy"))
            return
        target = self.target()
        if target is None:
            self._say(t("steam.toast.not_found"), timeout=6)
            return
        job = {"add": list(add), "remove": list(remove), "app": app, "verb": verb, "count": count}
        if self.in_flatpak:
            # The sandbox can neither see Steam nor close it (issue 1558).
            self._ask_to_close_by_hand(target, job)
            return
        if steam.steam_running():
            self._ask_to_close(target, job)
            return
        self._start(target, job, restart=False)

    def _ask_to_close(self, target, job):
        t = self.win.t
        body = t("steam.close.body")
        if target.install.flatpak:
            body += "\n\n" + t("steam.flatpak.body")
        dialog = Adw.AlertDialog(heading=t("steam.close.heading"), body=body)
        if target.install.flatpak:
            dialog.set_extra_child(command_box(steam.flatpak_steam_override()))
        dialog.add_response("cancel", t("dialog.cancel"))
        dialog.add_response("close", t("steam.close.confirm"))
        dialog.set_response_appearance("close", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("close")
        dialog.set_close_response("cancel")

        def _on_response(_dialog, response):
            if response == "close":
                self._start(target, job, restart=True)

        dialog.connect("response", _on_response)
        dialog.present(self.win)

    def _ask_to_close_by_hand(self, target, job):
        """From the Flatpak: ask the user to close Steam, then write.

        Steam rewrites its shortcuts when it exits, so a change made while it
        runs is lost. The Flatpak cannot tell whether it runs, nor close and
        start it again, so the user is asked to, and Steam is not restarted.
        """
        t = self.win.t
        body = t("steam.sandbox.body")
        if target.install.flatpak:
            body += "\n\n" + t("steam.flatpak.body")
        dialog = Adw.AlertDialog(heading=t("steam.sandbox.heading"), body=body)
        if target.install.flatpak:
            dialog.set_extra_child(command_box(steam.flatpak_steam_override()))
        dialog.add_response("cancel", t("dialog.cancel"))
        dialog.add_response("closed", t("steam.sandbox.confirm"))
        dialog.set_response_appearance("closed", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("closed")
        dialog.set_close_response("cancel")

        def _on_response(_dialog, response):
            if response == "closed":
                self._start(target, job, restart=False)

        dialog.connect("response", _on_response)
        dialog.present(self.win)

    def _start(self, target, job, restart):
        self.busy = True
        task = self.win.tasks.begin("steam", self.win.t("steam.banner.writing"))

        def _work():
            try:
                result = self.run_job(target, job, restart)
            except Exception as exc:
                logger.exception("steam: write failed")
                result = {"error": str(exc)}
            GLib.idle_add(self._finish, target, job, task, result)

        _run_in_worker(_work)

    def run_job(self, target, job, restart=False):
        """The worker's part: close Steam, gather the art, write, start Steam."""
        if restart and not steam.shutdown_steam(target.install):
            return {"error": self.win.t("steam.toast.close_failed")}
        if self.store.account() != target.account.id:
            # The owned list belongs to one account: the first write pins it,
            # and an account gone from this machine hands over to the one
            # written now with that account's own list, never this one's.
            self.store.set_account(target.account.id)
        try:
            shortcuts, remove, art_notes = self._plan(target, job)
            library = steam.SteamLibrary(target.install, target.account.id, convert=convert_for_steam)
            owned, report = library.apply(shortcuts, remove, self.store.owned())
            self.store.set_owned(owned)
        finally:
            if restart:
                steam.start_steam(target.install)
        return {"report": report, **art_notes}

    # -- what to write ------------------------------------------------------------
    def _plan(self, target, job):
        """``(shortcuts, remove_keys, art_notes)`` for one write.

        The games asked for, plus every shortcut made before: a game still in
        the library is brought up to date, one that is gone is removed.
        """
        owned = self.store.owned()
        removing = set(job["remove"])
        wanted = {r["path"]: r for r in job["add"]}
        earlier = [k for k in owned if k != steam.APP_KEY and k not in wanted and k not in removing]
        found = {r["path"]: r for r in self.win.playlist_manager.entries_for_paths(earlier)}
        remove = list(removing) + [k for k in earlier if k not in found]

        art = _ArtGatherer(self)
        shortcuts = []
        for rom in job["add"]:
            shortcuts.append(self._shortcut_for(target, rom, art, keep_only=False))
        for key in earlier:
            if key in found:
                shortcuts.append(self._shortcut_for(target, found[key], art, keep_only=True))
        _unique_names(shortcuts, {**found, **wanted})
        if job["app"] or (steam.APP_KEY in owned and steam.APP_KEY not in removing):
            shortcuts.append(
                steam.Shortcut(steam.APP_KEY, "OpenEmux", self._launch(target, ["--big-picture"]),
                               keep_only=not job["app"])
            )
        return shortcuts, remove, art.notes()

    def _launch(self, target, args):
        kind = self.kind or package_kind()
        return steam.launch_for([*steam.host_command(kind), *args], steam_flatpak=target.install.flatpak)

    def _title(self, rom):
        return self.win.game_metadata.title(rom["path"]) or rom["name"]

    def _shortcut_for(self, target, rom, art, keep_only):
        path = rom["path"]
        launch = self._launch(target, ["--play", path])
        images = {}
        cover = find_local_art(Path(self.win.roms_path), rom["console"], rom["name"])
        if cover is not None:
            images["portrait"] = cover
        images.update(art.for_rom(rom, have_cover=cover is not None, refresh=keep_only))
        return steam.Shortcut(path, self._title(rom), launch, images, keep_only=keep_only)

    # ----- the end of a write ---------------------------------------------------
    def _finish(self, target, job, task, result):
        self.busy = False
        self.win.tasks.finish(task)
        t = self.win.t
        if "error" in result:
            self._say(t("steam.toast.failed", error=result["error"]), timeout=8)
            return GLib.SOURCE_REMOVE
        self._say(t(DONE_KEYS[job["verb"]], count=job["count"]))
        if result.get("unmatched"):
            self._say(t("steam.toast.no_art", count=result["unmatched"]), timeout=8)
        if result.get("skipped"):
            self._say(t("steam.toast.art_skipped"), timeout=8)
        if result.get("key_refused"):
            self._say(t("steam.toast.key_refused"), timeout=8)
        if target.install.flatpak and job["verb"] in ("added", "app_added"):
            self._flatpak_hint()
        for listener in list(self.listeners):
            listener()
        return GLib.SOURCE_REMOVE

    def _flatpak_hint(self):
        """A Flatpak Steam can start OpenEmux only once it may talk to Flatpak: say how."""
        t = self.win.t
        command = steam.flatpak_steam_override()
        dialog = Adw.AlertDialog(heading=t("steam.flatpak.heading"), body=t("steam.flatpak.body"))
        dialog.set_extra_child(command_box(command))
        dialog.add_response("copy", t("steam.flatpak.copy"))
        dialog.add_response("ok", t("steam.flatpak.done"))
        dialog.set_response_appearance("ok", Adw.ResponseAppearance.SUGGESTED)

        def _on_response(_dialog, response):
            if response == "copy":
                self.win.get_clipboard().set(command)

        dialog.connect("response", _on_response)
        dialog.present(self.win)

    # ----- SteamGridDB, from the picker -------------------------------------------
    def art_target(self, rom):
        """``(title, year, directory, stem)`` for a game's Steam artwork."""
        from openemux.core.steamgriddb import cache_dir, year_of

        title = self.win.game_metadata.title(rom["path"]) or base_title(rom["name"])
        year = year_of(self.win.game_metadata.value(rom["path"], "release_date"))
        return title, year, cache_dir(Path(self.win.roms_path), rom["console"]), rom["name"]

    def open_artwork(self, rom):
        from openemux.ui.steam_artwork_dialog import SteamArtworkDialog

        SteamArtworkDialog(self.win, self, rom).present(self.win)

    def artwork_changed(self, rom):
        """The game's kept images changed on disk: tell whoever shows them.

        Also after a save that failed halfway, which may have removed some.
        A listener that fails is logged and skipped: it must not cost the
        others, nor the Steam write that follows a save.
        """
        for listener in list(self.art_listeners):
            try:
                listener(rom)
            except Exception:  # noqa: BLE001 - a listener's bug stays its own
                logger.exception("Steam artwork listener failed")

    def artwork_saved(self, rom):
        """The picker saved: a game in Steam gets the new art on a write now."""
        self.artwork_changed(rom)
        if self.is_added(rom):
            self.add_roms([rom])
        else:
            self._say(self.win.t("steam.art.saved"))


def _unique_names(shortcuts, roms):
    """Give games that share a title names of their own, in place.

    Steam's id is the command plus the name, and the command is the same
    OpenEmux for every game: two games called "Tetris" would be one shortcut
    with one set of artwork. The console tells most apart; the file name the
    rest (region variants on one console).
    """
    for describe in (
        lambda rom: get_system_display_name(rom["console"]),
        lambda rom: Path(rom["path"]).name,
    ):
        counts = Counter(s.name for s in shortcuts)
        for shortcut in shortcuts:
            if counts[shortcut.name] > 1 and shortcut.key in roms:
                shortcut.name = f"{shortcut.name} ({describe(roms[shortcut.key])})"


class _ArtGatherer:
    """SteamGridDB artwork for the games of one write.

    Without a key it does nothing. A refused key or SteamGridDB out of reach
    stops it for the rest of the write -- the shortcuts are still written,
    with the art already kept.
    """

    def __init__(self, flow):
        self.flow = flow
        key = flow.keys.get()
        self.client = sgdb.Client(key) if key else None
        self.unmatched = 0
        self.skipped = False
        self.key_refused = False

    def notes(self):
        return {"unmatched": self.unmatched, "skipped": self.skipped, "key_refused": self.key_refused}

    def for_rom(self, rom, have_cover, refresh):
        if self.client is None:
            return {}
        art = self._fetch(rom, have_cover, refresh)
        if have_cover:
            # A portrait the user picked in "Steam artwork…" wins over the cover.
            _title, _year, directory, stem = self.flow.art_target(rom)
            kept = sgdb.cached_art(directory, stem)
            if "portrait" in kept:
                art["portrait"] = kept["portrait"]
        return art

    def _fetch(self, rom, have_cover, refresh):
        title, year, directory, stem = self.flow.art_target(rom)
        slots = sgdb.DEFAULT_SLOTS + (() if have_cover else ("portrait",))
        choice = self.flow.store.art_choice(rom["path"])
        if self.skipped or self.key_refused or (refresh and choice.get("none")):
            # Out of reach, or no match last time: what is kept, no network.
            kept = sgdb.cached_art(directory, stem)
            return {s: kept[s] for s in slots if s in kept}
        try:
            art, choice, status = sgdb.fetch_art(self.client, title, year, directory, stem, choice, slots)
        except sgdb.AuthError:
            self.key_refused = True
            return {}
        except sgdb.Unavailable:
            self.skipped = True
            kept = sgdb.cached_art(directory, stem)
            return {s: kept[s] for s in slots if s in kept}
        if status == sgdb.NO_MATCH:
            self.unmatched += 1
            self.flow.store.set_art_choice(rom["path"], {"none": True})
        elif status == sgdb.FETCHED:
            self.flow.store.set_art_choice(rom["path"], choice)
        return art
