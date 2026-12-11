"""Playing together in Big Picture: the host's page and the joiner's (issue 1258).

The desktop's two dialogs (``netplay_dialogs``) ask for an address and a code
in text fields, which a pad cannot type into, and a dialog is a small thing
on a television. In the mode the coordinator gets these two pages instead,
with the dialogs' interface: ``present``, ``close``, ``finish`` and the
``show_*`` states. Nothing here does any work; the coordinator drives both.

A page leaves the stack by B, by its back link, by ``close`` or by the mode
ending; any of those is the dialog's Cancel, and the coordinator hears it
once. ``finish`` takes the page away without it: the game is starting.
"""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Gtk

from openemux.core import netplay, netplay_link
from openemux.ui.netplay_dialogs import qr_picture, show_link
from openemux.ui.bigpicture.widgets import ROW_ACTION, ROW_TEXT, BigPage, Row, body, note


def _panel(title, value, *value_classes):
    """A value to read from the couch and type on the other device."""
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    box.add_css_class("bp-panel")
    box.add_css_class("bp-netplay-field")
    heading = Gtk.Label(label=title)
    heading.add_css_class("bp-row-subtitle")
    box.append(heading)
    label = Gtk.Label(label=value, selectable=False)
    label.add_css_class("bp-pane-title")
    for css in value_classes:
        label.add_css_class(css)
    box.append(label)
    box.value_label = label
    return box


#: Most pixels across the join QR on a television (issue 1354).
QR_SIZE = 240


def _qr_panel(t, addresses, code):
    """The address and the code as a QR code, for a phone; ``None`` when there is none to draw."""
    picture = qr_picture(t, QR_SIZE)
    if not show_link(picture, netplay_link.host_link(False, addresses, code)):
        return None
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    box.add_css_class("bp-panel")
    box.add_css_class("bp-netplay-field")
    heading = Gtk.Label(label=t("netplay.host.qr"), wrap=True, max_width_chars=24)
    heading.set_justify(Gtk.Justification.CENTER)
    heading.add_css_class("bp-row-subtitle")
    box.append(heading)
    box.append(picture)
    box.picture = picture
    return box


def _notice():
    """A check that failed: said in the page, in the warning color."""
    label = body("")
    label.add_css_class("bp-netplay-notice")
    label.set_visible(False)
    return label


def _status():
    """A spinner and its line, centred: "Waiting for the other player…"."""
    row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14, halign=Gtk.Align.CENTER)
    spinner = Gtk.Spinner()
    label = body("")
    row.append(spinner)
    row.append(label)
    return row, spinner, label


class _NetplayPage(BigPage):
    """What both pages share: being a dialog to the coordinator."""

    context = "bp-page"

    def __init__(self, shell, title, crumbs, tag, on_cancel):
        super().__init__(shell, title, crumbs=crumbs, tag=tag)
        self.t = shell.win.t
        self._on_cancel = on_cancel
        self._gone = False
        self._watch = None
        # The other pages' top-left way back (issue 1274), doing what B does:
        # off the page, and the coordinator told once.
        self.back_link = self.add_back_link(self.t("big_picture.back_to_details"), self.close)

    def present(self, _parent=None):
        """Show the page, or bring it back on top (the coordinator's ``busy``)."""
        self.shell.push(self)
        if self._watch is None and not self._gone:
            # Every way off the stack changes the visible page: a pop (B), a
            # tab switch and the mode ending (a replace, which emits no
            # "popped" and does not hide a page that is not mapped).
            self._watch = self.shell.nav.connect("notify::visible-page", self._on_stack_changed)

    def _in_stack(self):
        stack = self.shell.nav.get_navigation_stack()
        return any(stack.get_item(index) is self for index in range(stack.get_n_items()))

    def close(self):
        """The dialog's Cancel: off the stack, and the coordinator told."""
        if self._in_stack():
            if self.shell.visible_page() is self:
                self.shell.pop()
            else:
                self.shell.nav.pop_to_page(self)
                self.shell.pop()
        self._closed()

    def finish(self):
        """Away without a cancel: the game is starting, or the other player joined."""
        self._on_cancel = None
        self.close()

    def _on_stack_changed(self, *_args):
        # Under the keyboard page is not gone; off the stack is.
        if not self._in_stack():
            self._closed()

    def _closed(self):
        if self._gone:
            return
        self._gone = True
        if self._watch is not None:
            self.shell.nav.disconnect(self._watch)
            self._watch = None
        self.spinner.stop()
        callback, self._on_cancel = self._on_cancel, None
        if callback is not None:
            callback()


class NetplayHostPage(_NetplayPage):
    """"Play together": the address and the code, large, and the wait."""

    def __init__(self, shell, t, game, console, addresses, code, on_cancel):
        super().__init__(
            shell, t("netplay.host.title"), [game, t("netplay.host.title")], "bp-netplay-host", on_cancel,
        )
        self.code = code
        column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        column.set_halign(Gtk.Align.CENTER)
        self.subtitle = note(t("netplay.host.subtitle", game=game, console=console))
        self.subtitle.set_justify(Gtk.Justification.CENTER)
        self.subtitle.set_xalign(0.5)
        column.append(self.subtitle)
        self.instruction = body(t("netplay.host.instruction.big_picture"))
        self.instruction.set_justify(Gtk.Justification.CENTER)
        self.instruction.set_xalign(0.5)
        column.append(self.instruction)

        self.fields = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=24, halign=Gtk.Align.CENTER)
        self.address_panels = [_panel(t("netplay.host.address"), address) for address in addresses]
        if not addresses:
            # Nothing to type: the page still opens, and says why.
            self.address_panels = [_panel(t("netplay.host.address"), t("netplay.host.no_address"))]
            self.address_panels[0].value_label.remove_css_class("bp-pane-title")
            self.address_panels[0].value_label.add_css_class("bp-body")
            self.address_panels[0].value_label.set_wrap(True)
        for panel in self.address_panels:
            self.fields.append(panel)
        self.code_panel = _panel(t("netplay.host.code"), netplay.format_code(code), "monospace")
        self.fields.append(self.code_panel)
        column.append(self.fields)
        # The same, for a phone to scan (issue 1354), beside them: below, the
        # page scrolls on a 720p screen. With several addresses the row is
        # already wide, so it goes below them after all.
        self.qr_panel = _qr_panel(t, addresses, code)
        if self.qr_panel is not None and len(self.address_panels) == 1:
            for panel in (*self.address_panels, self.code_panel):
                panel.set_valign(Gtk.Align.CENTER)
            self.fields.append(self.qr_panel)
        elif self.qr_panel is not None:
            self.qr_panel.set_halign(Gtk.Align.CENTER)
            column.append(self.qr_panel)

        self.notice = _notice()
        column.append(self.notice)
        self.status_row, self.spinner, self.status = _status()
        column.append(self.status_row)
        self.footnote = note(t("netplay.host.footnote", port=netplay.NETPLAY_PORT, check_port=netplay.CHECK_PORT))
        self.footnote.set_justify(Gtk.Justification.CENTER)
        self.footnote.set_xalign(0.5)
        column.append(self.footnote)
        # Something the pad can rest on: B cancels, and so does A on it.
        self.cancel_row = Row(t("netplay.cancel"), kind=ROW_ACTION, on_activate=self.close)
        column.append(self.cancel_row)
        self.body.append(self.scrolled(column))
        self.show_waiting()

    # -- states, driven by the coordinator ------------------------------------
    def _show_values(self, shown):
        """The address, the code and their QR, wherever the QR sits."""
        self.fields.set_visible(shown)
        if self.qr_panel is not None:
            self.qr_panel.set_visible(shown)

    def show_waiting(self):
        self.instruction.set_visible(True)
        self._show_values(True)
        self.footnote.set_visible(True)
        self.status.set_label(self.t("netplay.host.waiting"))
        self.spinner.start()

    def show_joiner_failed(self, text):
        """A joiner did not pass the check; the code still works for another try."""
        self.notice.set_label(text)
        self.notice.set_visible(True)
        self.show_waiting()
        self.instruction.set_visible(False)
        self.footnote.set_visible(False)

    def show_starting(self, name):
        self.instruction.set_visible(False)
        self._show_values(False)
        self.footnote.set_visible(False)
        self.notice.set_visible(False)
        self.status.set_label(self.t("netplay.host.starting", name=name))
        self.spinner.start()

    def focus_default(self):
        return self.cancel_row.grab_focus()

    def hints(self, g, t):
        # The pad rests on "Cancel", so A cancels here as much as B does.
        return [(g["confirm"], t("netplay.cancel")), (g["back"], t("netplay.cancel"))]


class NetplayJoinPage(_NetplayPage):
    """"Join someone's game": the address and the code typed with the pad, then Join."""

    def __init__(self, shell, t, on_join, on_cancel=None, address="", game="", console=""):
        super().__init__(
            shell, t("netplay.join.title"), [game, t("netplay.join.title")], "bp-netplay-join", on_cancel,
        )
        self._on_join = on_join
        self.busy = False
        self.address = address or ""
        self.code = ""
        column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        self.subtitle = note(t("netplay.host.subtitle", game=game, console=console))
        self.subtitle.set_visible(bool(game))
        column.append(self.subtitle)
        column.append(body(t("netplay.join.instruction")))
        self.address_row = Row(t("netplay.join.address"), kind=ROW_TEXT, on_activate=self._edit_address)
        self.code_row = Row(t("netplay.join.code"), kind=ROW_TEXT, on_activate=self._edit_code)
        self.code_row.value_label.add_css_class("monospace")
        self.join_row = Row(t("netplay.join.join"), kind=ROW_ACTION, primary=True, on_activate=self.join)
        for row in (self.address_row, self.code_row, self.join_row):
            column.append(row)
        self.notice = _notice()
        column.append(self.notice)
        self.status_row, self.spinner, self.status = _status()
        self.status_row.set_visible(False)
        column.append(self.status_row)
        # While checking, the rows above are hidden or insensitive: the pad
        # rests here instead of falling out of the page onto the rail.
        self.cancel_row = Row(t("netplay.cancel"), kind=ROW_ACTION, on_activate=self.close)
        self.cancel_row.set_visible(False)
        column.append(self.cancel_row)
        self.body.append(self.scrolled(column))
        # A on Join joins, A elsewhere changes a value: redraw on the way in and out.
        self._focus_watch = self.shell.win.connect("notify::focus-widget", self._refresh_hints)
        self._sync()

    def _refresh_hints(self, *_args):
        self.shell.win.navigation.refresh_hints(force=True)

    def _closed(self):
        if self._focus_watch is not None:
            self.shell.win.disconnect(self._focus_watch)
            self._focus_watch = None
        super()._closed()

    def values(self):
        return self.address.strip(), netplay.normalize_code(self.code)

    def _sync(self):
        self.address_row.set_value(self.address)
        self.code_row.set_value(self.code)
        address, code = self.values()
        ready = bool(address) and len(code) == netplay.CODE_LENGTH and not self.busy
        self.join_row.set_sensitive(ready)
        self.join_row.set_visible(not self.busy)
        for row in (self.address_row, self.code_row):
            row.set_sensitive(not self.busy)
        self.cancel_row.set_visible(self.busy)

    # -- typing with the on-screen keyboard ------------------------------------
    def _crumbs(self, key):
        return [self.t("netplay.join.title"), self.t(key)]

    def _edit_address(self):
        self.shell.open_text_entry(
            self.t("netplay.join.address"), self.address, self._set_address,
            crumbs=self._crumbs("netplay.join.address"),
        )

    def _set_address(self, text):
        self.address = text.strip()
        self._sync()

    def _edit_code(self):
        self.shell.open_text_entry(
            self.t("netplay.join.code"), self.code, self._set_code,
            max_length=len(netplay.format_code("X" * netplay.CODE_LENGTH)),
            crumbs=self._crumbs("netplay.join.code"),
        )

    def _set_code(self, text):
        """The code the code's way: capitals, ``K7P-4QX``, nothing else."""
        self.code = netplay.mask_code(text)
        self._sync()

    def join(self):
        address, code = self.values()
        if self.busy or not address or len(code) != netplay.CODE_LENGTH:
            return False
        self._on_join(address, code)
        return True

    # -- states, driven by the coordinator ------------------------------------
    def show_checking(self, text=None):
        self.busy = True
        self.notice.set_visible(False)
        self.status.set_label(text or self.t("netplay.join.checking"))
        self.status_row.set_visible(True)
        self.spinner.start()
        self._sync()
        self.focus_default()

    def show_error(self, text):
        """The check failed: say why, keep what was typed, Join works again."""
        self.busy = False
        self.spinner.stop()
        self.status_row.set_visible(False)
        self.notice.set_label(text)
        self.notice.set_visible(True)
        self._sync()
        self.focus_default()

    def focus_default(self):
        """The first thing still missing, else Join; while checking, Cancel."""
        if self.busy:
            return self.cancel_row.grab_focus()
        address, code = self.values()
        if not address:
            return self.address_row.grab_focus()
        if len(code) != netplay.CODE_LENGTH:
            return self.code_row.grab_focus()
        return self.join_row.grab_focus()

    def hints(self, g, t):
        if self.busy:
            return [(g["confirm"], t("netplay.cancel")), (g["back"], t("netplay.cancel"))]
        on_join = self.shell.win.get_focus() is self.join_row
        confirm = t("netplay.join.join") if on_join else t("big_picture.hints.change")
        return [(g["confirm"], confirm), (g["back"], t("netplay.cancel"))]


__all__ = ["NetplayHostPage", "NetplayJoinPage"]
