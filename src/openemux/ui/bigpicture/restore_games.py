"""Big Picture's "Show Games" of a restore (issue 1479).

The desktop's preview dialog lists the games of a backup beside the choice of
Replace or Merge; on a TV that is two pages: the restore's dialog with the
counts, and this one, the same list (``library_restore_dialog.GameList``) in
Big Picture's rows. B goes back to the dialog.
"""

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk

from openemux.ui.bigpicture.widgets import BigPage, body
from openemux.ui.library_restore_dialog import GameList


class RestoreGamesPage(BigPage):
    """The games a restore in ``mode`` would bring, read only."""

    def __init__(self, shell, preview, mode, crumbs, lead, on_back):
        t = shell.t
        super().__init__(shell, t("library_backup.preview.games"), crumbs=crumbs, tag="bp-restore-games")
        self.on_back = on_back
        self.games = GameList(t, preview, shell.win.config_manager.get_roms_path(), big=True)
        self.games.set_mode(mode)
        self.body.append(body(lead))
        scroller = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER, child=self.games.view)
        self.body.append(scroller)
        self._popped = shell.nav.connect("popped", self._on_popped)

    def _on_popped(self, nav, page):
        if page is not self:
            return
        nav.disconnect(self._popped)
        on_back, self.on_back = self.on_back, None
        if on_back is not None:
            on_back()

    def focus_default(self):
        return self.games.view.grab_focus()

    def hints(self, g, t):
        return [(g["back"], t("hints.back"))]
