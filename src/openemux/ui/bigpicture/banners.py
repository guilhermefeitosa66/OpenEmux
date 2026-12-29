"""The task banners over the Shelf and the games, Android's way (issue 957).

Android shows a running task as a banner at the top of the library -- an
icon, "Fetching labels · 19 of 133", a progress line under it -- where the
desktop Big Picture had a chip in the corner. The banners mirror the
window's own state, so nothing new tracks a task: ``win.tasks`` (the task
the desktop's progress banner shows) and ``win.update_banner`` (a newer
release is out). A on the task banner offers to stop it (what the quick
menu's Stop did); A on the update banner does what the desktop banner's
button does.

A third banner is the cores offer (issue 1394): the Shelf says what the
desktop's banner says over the library (the cores of every console with games
and none, or "Update all"), the games page what it says for its scope, and A
runs the same action as the desktop's button.

The games page shows them ``compact`` (issue 1527): side by side, as chips in
its header row, the cores offer as "Cores · Update all" with the desktop's
sentence as the tooltip. The Shelf keeps the full-width banners.
"""

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk

from openemux.core.core_offers import OFFER_DOWNLOAD
from openemux.ui.bigpicture.widgets import Banner


class TaskBanners(Gtk.Box):
    """The banners a library page shows; ``sync()`` re-reads the window."""

    def __init__(self, shell, library=False, compact=False):
        orientation = Gtk.Orientation.HORIZONTAL if compact else Gtk.Orientation.VERTICAL
        super().__init__(orientation=orientation, spacing=12)
        self.shell = shell
        self.win = shell.win
        #: The Shelf speaks for the whole library; the games page for its scope.
        self.library = library
        #: Chips in a header row rather than banners across the page.
        self.compact = compact
        self.task = Banner("emblem-synchronizing-symbolic", on_activate=shell.run_task_action, compact=compact)
        self.task.set_visible(False)
        self.append(self.task)
        self.update = Banner("software-update-available-symbolic", on_activate=self._on_update, compact=compact)
        self.update.set_visible(False)
        self.append(self.update)
        self.cores = Banner("folder-download-symbolic", on_activate=self._on_cores, compact=compact)
        self.cores.set_visible(False)
        self.cores_offer = None
        self.append(self.cores)
        self.set_visible(False)

    def sync(self):
        win, t = self.win, self.win.t
        task = win.tasks.current_task()
        if task is not None:
            total = task.get("total") or 0
            current = task.get("current") or 0
            counted = total and task.get("counted", True)
            detail = t("big_picture.banner.progress", current=current, total=total) if counted else None
            self.task.show(task.get("label") or win.banner.get_title(), detail, current / total if total else None)
            self.task.set_visible(True)
        else:
            self.task.set_visible(False)
        update = win.update_banner
        if update.get_revealed() and update.get_title():
            self.update.show(update.get_title())
            self.update.set_visible(True)
        else:
            self.update.set_visible(False)
        self._sync_cores()
        self.set_visible(
            self.task.get_visible() or self.update.get_visible() or self.cores.get_visible()
        )

    def _sync_cores(self):
        offers = self.win.core_offers
        offer = offers.offer_for_scope(None if self.library else self.win.current_console)
        self.cores_offer = offer
        if offer is None:
            self.cores.set_visible(False)
            return
        icon = "folder-download-symbolic" if offer.kind == OFFER_DOWNLOAD else "software-update-available-symbolic"
        self.cores.icon.set_from_icon_name(icon)
        if self.compact:
            chip = self.win.t("big_picture.banner.cores_chip", action=offers.action_label(offer))
            self.cores.show(chip, tooltip=offers.title(offer))
        else:
            self.cores.show(offers.title(offer), offers.action_label(offer))
        self.cores.set_visible(True)

    def _on_cores(self):
        self.win.core_offers.activate(self.cores_offer)

    def _on_update(self):
        self.win._on_update_banner_clicked(self.win.update_banner)


__all__ = ["TaskBanners"]
