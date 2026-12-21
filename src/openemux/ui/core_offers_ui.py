"""The cores banner: missing and outdated cores offered where the player is (issue 1394).

A console with games and no core that runs them, or installed cores the
buildbot has rebuilt, used to be said nowhere on the library: the first was
found out at launch, the second in a 10-second toast once per OpenEmux
version. Now one ``Adw.Banner`` over the content says it for the scope on
screen -- a console page about its own cores, every other view about the whole
library -- with the one action that fixes it, and Big Picture's banners show
the same offer (``bigpicture.banners``).

The rules are in :mod:`openemux.core.core_offers`; this class owns the state,
computes it off the main thread, and runs the downloads under the task banner,
sharing the window's core-folder flag with the deferred sweep, the repair and
the update, so two jobs never write the folder at once.
"""

import logging
from threading import Event, Thread

import gi

gi.require_version("Adw", "1")
from gi.repository import Adw, GLib

from openemux import __version__
from openemux.core.core_offers import (
    CHECK_OFF,
    CHECK_OFFLINE,
    CHECK_OK,
    OFFER_DOWNLOAD,
    CoreOfferState,
    missing_cores,
    offer_for,
    outdated_by_console,
)
from openemux.core.check_schedule import CORE_INDEX, schedule_for
from openemux.core.first_boot import FirstBootBootstrapper, _first_failure_reason
from openemux.core.paths import is_running_in_flatpak
from openemux.core.retroarch_buildbot_updater import RetroArchBuildbotUpdater
from openemux.core.systems import get_system_display_name

logger = logging.getLogger(__name__)

#: The start-up check asked and has not answered yet: nothing is offered.
CHECK_PENDING = "pending"


def _cached_check(cached):
    """The check a recorded result stands for; nothing known is ``CHECK_OFF``.

    ``CHECK_OFF`` offers downloads on what is known locally and no update,
    the same as a start with the check switched off.
    """
    if not isinstance(cached, dict):
        return (CHECK_OFF, None, [])
    index, outdated = cached.get("index"), cached.get("outdated")
    if not isinstance(index, list) or not isinstance(outdated, list):
        return (CHECK_OFF, None, [])
    names = frozenset(name for name in index if isinstance(name, str))
    return (CHECK_OK, names, [name for name in outdated if name in names])


class CoreOffers:
    """The window's cores banner and the state behind it."""

    def __init__(self, win):
        self.win = win
        self.state = None
        #: What the start-up check learnt: (checked, index names, outdated).
        self._check = (CHECK_OFF, None, [])
        self.active = False
        self._generation = 0
        #: Only the latest check's answer counts (an update asks again).
        self._check_generation = 0
        #: The offer the desktop banner shows now.
        self.offer = None
        self.banner = Adw.Banner()
        self.banner.set_revealed(False)
        self.banner.connect("button-clicked", self._on_banner_clicked)

    # -- when it applies -----------------------------------------------------------
    def available(self):
        """Whether OpenEmux downloads cores here at all.

        Not inside Flatpak (RetroArch's own updater owns the cores there), not
        with the updater off, and not before the first boot completed.
        """
        if is_running_in_flatpak():
            return False
        config = self.win.config_manager
        if config.get_bootstrap_state().get("status") != "completed":
            return False
        return bool(config.get_retroarch_updater_settings()["enabled"])

    def start(self):
        """At start: ask the buildbot at most once a week, then work out the offers.

        The request is the buildbot's core index, and only with "Check for
        updates at startup" on; offline it fails quietly and nothing is
        offered this session. Within a week of the last check (issue 1423)
        nothing is asked and the offers come from what that check found.
        Returns whether anything started.
        """
        if not self.available():
            return False
        self.active = True
        if not self.win.config_manager.get_update_settings()["check_on_startup"]:
            self._check = (CHECK_OFF, None, [])
            self.refresh()
            return True
        schedule = schedule_for(self.win.config_manager)
        if schedule.due(CORE_INDEX):
            self._check_now()
            return True
        self._check = _cached_check(schedule.result(CORE_INDEX))
        logger.info("core offers: last check reused, check=%s", self._check[0])
        self.refresh()
        return True

    def _check_now(self):
        """Read the buildbot's index now, whatever the interval; the run is recorded."""
        self._check = (CHECK_PENDING, None, [])
        self._check_generation += 1
        generation = self._check_generation
        config = self.win.config_manager
        schedule = schedule_for(config)

        def _worker():
            try:
                updater = RetroArchBuildbotUpdater(config, schedule=schedule)
                index = updater.fetch_core_index()
                outdated = updater.outdated_cores(index)
                result = (CHECK_OK, frozenset(index), list(outdated))
                kept = {"index": sorted(index), "outdated": list(outdated)}
                error = None
            except Exception as exc:  # noqa: BLE001 - offline is not an error here
                logger.info("core offers: no check: %s", exc)
                result = (CHECK_OFFLINE, None, [])
                kept, error = None, exc
            # An older check answering after a newer one (an update asked
            # again meanwhile) must not overwrite what the newer one recorded.
            if generation == self._check_generation:
                schedule.record(CORE_INDEX, error=error, result=kept, keep_result=error is not None)
            GLib.idle_add(self._on_checked, result, generation)

        Thread(target=_worker, daemon=True, name="openemux-core-check").start()

    def _on_checked(self, result, generation=None):
        # An answer from before an update describes cores it replaced.
        if generation is not None and generation != self._check_generation:
            return GLib.SOURCE_REMOVE
        self._check = result
        logger.info(
            "core offers: check=%s outdated=%d", result[0], len(result[2])
        )
        self.refresh()
        return GLib.SOURCE_REMOVE

    # -- the state -------------------------------------------------------------------
    def refresh(self):
        """Work the offers out again from the disk; no network.

        After the library changed (an import adds a console) and after any job
        on the core folder. Returns whether a refresh started.
        """
        if not self.active:
            return False
        self._generation += 1
        generation = self._generation
        consoles = list(self.win.visible_consoles)
        checked, index, outdated = self._check

        def _worker():
            try:
                state = self._build_state(consoles, checked, index, outdated)
            except Exception:
                logger.exception("core offers: could not work them out")
                return
            GLib.idle_add(self._on_state, generation, state)

        Thread(target=_worker, daemon=True, name="openemux-core-offers").start()
        return True

    def refresh_idle(self):
        """:meth:`refresh` from ``GLib.idle_add``, which must not repeat it."""
        self.refresh()
        return GLib.SOURCE_REMOVE

    def _build_state(self, consoles, checked, index, outdated):
        """The offers for ``consoles``; touches the disk, so off the main thread."""
        win = self.win
        catalog = win.core_catalog
        catalog.warm_up()
        launcher = win.runtime_manager.retroarch_launcher
        stored = win.config_manager.get_unavailable_cores()
        unavailable = stored["names"] if stored["version"] == __version__ else []
        missing = missing_cores(
            consoles,
            lambda console: launcher.resolve_core_path(console) is not None,
            index=index,
            unavailable=unavailable,
        )
        by_console = outdated_by_console(
            consoles,
            outdated,
            lambda console: [core.filename for core in catalog.cores_for_console(console)],
        )
        return CoreOfferState(
            checked=checked,
            index=index,
            outdated=list(outdated),
            missing=missing,
            outdated_by_console=by_console,
        )

    def _on_state(self, generation, state):
        # A later refresh started meanwhile: its answer is the one to show.
        if generation == self._generation:
            self.state = state
            self.sync()
        return GLib.SOURCE_REMOVE

    # -- what is shown ---------------------------------------------------------------
    def offer_for_scope(self, scope):
        """The offer for ``scope`` (``None``: the library), or ``None``.

        Nothing while a job writes the core folder (the progress banner says
        what is happening), while the assets banner offers its broader retry,
        or before the start-up check answered.
        """
        win = self.win
        if not self.active or self.state is None or win._core_job_running:
            return None
        if self._check[0] in (CHECK_PENDING, CHECK_OFFLINE):
            return None
        if win.assets_banner.get_revealed():
            return None
        return offer_for(self.state, scope, win.visible_consoles)

    def title(self, offer):
        """The banner's sentence for ``offer``."""
        t = self.win.t
        count = len(offer.cores)
        if offer.kind == OFFER_DOWNLOAD:
            if offer.console:
                return t("banner.cores.missing.console", console=get_system_display_name(offer.console))
            if len(offer.consoles) == 1:
                return t(
                    "banner.cores.missing.library.one",
                    console=get_system_display_name(offer.consoles[0]),
                )
            return t("banner.cores.missing.library", count=len(offer.consoles))
        if offer.console:
            name = get_system_display_name(offer.console)
            if count == 1:
                return t("banner.cores.update.console.one", console=name)
            return t("banner.cores.update.console", count=count, console=name)
        if count == 1:
            return t("banner.cores.update.library.one")
        return t("banner.cores.update.library", count=count)

    def action_label(self, offer):
        """The button's label for ``offer``."""
        if offer.kind == OFFER_DOWNLOAD:
            return self.win.t("banner.cores.download")
        if offer.console:
            return self.win.t("banner.cores.update")
        return self.win.t("banner.cores.update_all")

    def sync(self):
        """Show the offer for the scope on screen, here and in Big Picture."""
        win = self.win
        offer = self.offer_for_scope(win.current_console)
        self.offer = offer
        if offer is not None:
            self.banner.set_title(self.title(offer))
            self.banner.set_button_label(self.action_label(offer))
        self.banner.set_revealed(offer is not None)
        shell = getattr(win, "big_picture_shell", None)
        if getattr(win, "_big_picture", False) and shell is not None:
            shell.sync_status()

    def on_core_job(self, running):
        """The window's core-folder flag changed: hide now, look again after."""
        if running:
            self.sync()
        elif not self.refresh():
            self.sync()

    # -- the actions -----------------------------------------------------------------
    def _on_banner_clicked(self, _banner):
        self.activate(self.offer)

    def activate(self, offer):
        """Run ``offer``: download its cores, or update them. Returns whether it started."""
        if offer is None:
            return False
        self.banner.set_revealed(False)
        if offer.kind == OFFER_DOWNLOAD:
            return self._start_download(offer)
        return self.win._start_core_update(only=list(offer.cores))

    def _start_download(self, offer):
        win = self.win
        if win._core_job_running:
            win._core_toast(win.t("toast.cores.verify.busy"))
            return False
        if not self.available():
            return False
        win._core_job_running = True
        cancel_event = Event()
        if offer.console:
            label = win.t(
                "status.cores.downloading_console",
                console=get_system_display_name(offer.console),
            )
        else:
            label = win.t("status.cores.repairing")
        task_id = win.tasks.begin("cores", label, on_cancel=cancel_event.set)
        cores = list(offer.cores)
        config = win.config_manager

        def _on_progress(evt):
            GLib.idle_add(
                win.tasks.update,
                task_id,
                evt.get("current", 0),
                evt.get("total", 0),
                priority=GLib.PRIORITY_DEFAULT,
            )

        def _worker():
            # The done handler is what clears the running flag (#214): a
            # worker that dies before reaching it must still reach it.
            try:
                summary = FirstBootBootstrapper(config).download_cores(
                    cores, on_progress=_on_progress, cancel_event=cancel_event
                )
            except Exception as exc:
                logger.exception("core offer download crashed")
                summary = {"failed": 1, "failures": [{"artifact": "cores", "error": str(exc)}]}
            GLib.idle_add(self._on_download_done, task_id, summary, priority=GLib.PRIORITY_DEFAULT)

        Thread(target=_worker, daemon=True, name="openemux-core-offer").start()
        return True

    def _on_download_done(self, task_id, summary):
        win = self.win
        win.tasks.finish(task_id)
        if summary.get("downloaded"):
            # One catalog for the window and the launcher (issue 908).
            win.core_catalog.refresh()
            win._warm_core_catalog()
        message = self.download_message(summary)
        if message:
            win._core_toast(*message)
        # Clearing the flag looks at the folder again (on_core_job).
        win._core_job_running = False
        return GLib.SOURCE_REMOVE

    def download_message(self, summary):
        """The toast for a finished download, as (text, timeout), or None."""
        win = self.win
        if summary.get("disabled"):
            return win.t("toast.cores.verify.disabled"), 3
        if summary.get("cancelled"):
            return None
        if summary.get("failed"):
            text = win._counted(
                "toast.cores.verify.failed",
                summary["failed"],
                error=_first_failure_reason(summary),
            )
            return text, 6
        downloaded = summary.get("downloaded", 0)
        if downloaded:
            return win._counted("toast.cores.verify.downloaded", downloaded), 3
        return None

    def after_update(self, summary):
        """An update ended (this banner's or Preferences'): ask the buildbot again.

        Which cores it replaced is only certain from a new look at the index;
        one request, and only where the start-up check is allowed to ask.
        """
        self._forget_updated(summary)
        # Pending too: a start-up check still in flight would answer with
        # what was outdated before the update.
        if not self.active or self._check[0] not in (CHECK_OK, CHECK_PENDING):
            return False
        if summary.get("error") or summary.get("disabled"):
            return False
        self._check_now()
        return True

    def _forget_updated(self, summary):
        """Drop the cores an update replaced from the recorded check (issue 1423).

        Between weekly checks the offers come from that record, so a core
        updated meanwhile would be offered again for the rest of the week.
        A cancelled update is left alone: which cores landed is not known,
        and offering one already current only finds nothing to do. Returns
        whether the record changed.
        """
        if summary.get("error") or summary.get("cancelled") or not summary.get("downloaded"):
            return False
        failed = {str(item.get("artifact", "")) for item in summary.get("failures") or []}
        replaced = {
            name for name in summary.get("outdated") or []
            if name not in failed and f"{name}.zip" not in failed
        }
        schedule = schedule_for(self.win.config_manager)
        kept = schedule.result(CORE_INDEX)
        if not isinstance(kept, dict) or not isinstance(kept.get("outdated"), list):
            return False
        schedule.keep(CORE_INDEX, dict(kept, outdated=[n for n in kept["outdated"] if n not in replaced]))
        return True

__all__ = ["CHECK_PENDING", "CoreOffers"]
