"""The two dialogs of playing together, and its alerts (issue 1075).

The host's dialog shows this computer's address and the one-time code, and
waits; the joiner's takes them. Neither does any work: the coordinator
(``netplay_coordinator``) drives both, calling the ``show_*`` methods from the
main loop.
"""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GLib, Gtk

from openemux.core import netplay

#: Width of both dialogs, as in the design.
DIALOG_WIDTH = 400
#: How long a copy button says "Copied".
COPIED_SECONDS = 2


def _label(text="", classes=(), wrap=True, xalign=0.5):
    label = Gtk.Label(label=text, wrap=wrap, xalign=xalign, justify=Gtk.Justification.CENTER)
    for css in classes:
        label.add_css_class(css)
    return label


def _notice():
    """The warning box: a joiner that failed the check, an inline error."""
    box = Gtk.Label(wrap=True, xalign=0.0)
    box.add_css_class("netplay-notice")
    box.add_css_class("warning")
    box.set_visible(False)
    return box


def _status():
    """A spinner and its line, centred: "Waiting for the other player…"."""
    row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, halign=Gtk.Align.CENTER)
    spinner = Gtk.Spinner()
    label = Gtk.Label(wrap=True)
    row.append(spinner)
    row.append(label)
    return row, spinner, label


def _page(title):
    """An ``Adw.Dialog`` body: a header bar and a padded, scrollable column."""
    column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
    column.set_margin_top(6)
    column.set_margin_bottom(24)
    column.set_margin_start(24)
    column.set_margin_end(24)
    clamp = Adw.Clamp(maximum_size=DIALOG_WIDTH, child=column)
    scroller = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, propagate_natural_height=True)
    scroller.set_child(clamp)
    view = Adw.ToolbarView()
    header = Adw.HeaderBar()
    header.set_show_end_title_buttons(False)
    header.set_show_start_title_buttons(False)
    view.add_top_bar(header)
    view.set_content(scroller)
    return view, column


class HostDialog(Adw.Dialog):
    """"Play together": the address, the code, and the wait for a joiner."""

    def __init__(self, t, game, console, addresses, code, on_cancel, clipboard=None):
        super().__init__()
        self.t = t
        self.code = code
        self._on_cancel = on_cancel
        self._clipboard = clipboard
        self.set_title(t("netplay.host.title"))
        self.set_content_width(DIALOG_WIDTH)
        view, column = _page(t("netplay.host.title"))
        self.set_child(view)

        column.append(_label(t("netplay.host.subtitle", game=game, console=console), ("dim-label",)))
        self.instruction = _label(t("netplay.host.instruction"))
        column.append(self.instruction)

        self.fields = Adw.PreferencesGroup()
        self.address_rows = []
        for address in addresses:
            row = self._field(t("netplay.host.address"), address, ("heading",))
            self.address_rows.append(row)
        if not addresses:
            # Nothing to type: the dialog still opens, and says why.
            row = Adw.ActionRow(title=t("netplay.host.address"), subtitle=t("netplay.host.no_address"))
            row.add_css_class("property")
            self.fields.add(row)
        self.code_row = self._field(t("netplay.host.code"), netplay.format_code(code), ("netplay-code", "monospace"))
        column.append(self.fields)

        self.notice = _notice()
        column.append(self.notice)
        self.status_row, self.spinner, self.status = _status()
        column.append(self.status_row)
        self.footnote = _label(
            t("netplay.host.footnote", port=netplay.NETPLAY_PORT, check_port=netplay.CHECK_PORT),
            ("dim-label", "caption"),
        )
        column.append(self.footnote)

        self.cancel_button = Gtk.Button(label=t("netplay.cancel"), halign=Gtk.Align.CENTER)
        self.cancel_button.add_css_class("pill")
        self.cancel_button.connect("clicked", lambda _b: self.close())
        column.append(self.cancel_button)
        self.connect("closed", self._on_closed)
        self.show_waiting()

    def _field(self, title, value, value_classes):
        """A row with a value to type on the other computer, and a copy button."""
        row = Adw.ActionRow(title=title, subtitle=value)
        row.add_css_class("property")
        row.set_subtitle_selectable(True)
        for css in value_classes:
            row.add_css_class(css)
        button = Gtk.Button(icon_name="edit-copy-symbolic", valign=Gtk.Align.CENTER)
        button.add_css_class("flat")
        button.set_tooltip_text(self.t("netplay.host.copy"))
        button.update_property([Gtk.AccessibleProperty.LABEL], [f"{self.t('netplay.host.copy')}: {title}"])
        button.connect("clicked", lambda b, v=value: self.copy(v, b))
        row.add_suffix(button)
        row.copy_button = button
        self.fields.add(row)
        return row

    def copy(self, value, button=None):
        """Put ``value`` on the clipboard, without the code's grouping space."""
        text = netplay.normalize_code(value) if value == netplay.format_code(self.code) else value
        clipboard = self._clipboard or Gdk.Display.get_default().get_clipboard()
        clipboard.set(text)
        if button is not None:
            button.set_tooltip_text(self.t("netplay.host.copied"))
            GLib.timeout_add_seconds(
                COPIED_SECONDS, lambda: button.set_tooltip_text(self.t("netplay.host.copy")) and False
            )
        return text

    # -- states, driven by the coordinator ------------------------------------
    def show_waiting(self):
        self.instruction.set_visible(True)
        self.fields.set_visible(True)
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
        self.fields.set_visible(False)
        self.footnote.set_visible(False)
        self.notice.set_visible(False)
        self.status.set_label(self.t("netplay.host.starting", name=name))
        self.spinner.start()

    def _on_closed(self, *_args):
        self.spinner.stop()
        callback, self._on_cancel = self._on_cancel, None
        if callback is not None:
            callback()

    def finish(self):
        """Close without counting it as a cancel: the other player joined."""
        self._on_cancel = None
        self.close()


class JoinDialog(Adw.Dialog):
    """"Join someone's game" on ``game``: the host's address and code, then the check.

    The address comes filled in with the last host reached, and then the
    cursor waits in the code (issue 1105). The code field types the code's
    own way: capitals, ``K7P-4QX``, nothing outside its alphabet.
    """

    def __init__(self, t, on_join, on_cancel=None, address="", game="", console=""):
        super().__init__()
        self.t = t
        self._on_join = on_join
        self._on_cancel = on_cancel
        self.busy = False
        self._masking = False
        self.set_title(t("netplay.join.title"))
        self.set_content_width(DIALOG_WIDTH)
        view, column = _page(t("netplay.join.title"))
        self.set_child(view)

        self.subtitle = _label(t("netplay.host.subtitle", game=game, console=console), ("dim-label",))
        self.subtitle.set_visible(bool(game))
        column.append(self.subtitle)
        self.instruction = _label(t("netplay.join.instruction"), ("dim-label",))
        column.append(self.instruction)
        group = Adw.PreferencesGroup()
        self.address_row = Adw.EntryRow(title=t("netplay.join.address"))
        self.address_row.set_text(address)
        self.code_row = Adw.EntryRow(title=t("netplay.join.code"))
        self.code_row.add_css_class("monospace")
        self.code_row.connect("changed", lambda *_: self._mask())
        for row in (self.address_row, self.code_row):
            row.connect("changed", lambda *_: self._sync())
            row.connect("entry-activated", lambda *_: self.join())
            group.add(row)
        self.set_focus(self.code_row if address else self.address_row)
        column.append(group)

        self.notice = _notice()
        column.append(self.notice)
        self.status_row, self.spinner, self.status = _status()
        self.status_row.set_visible(False)
        column.append(self.status_row)

        buttons = Gtk.Box(spacing=12, halign=Gtk.Align.CENTER, homogeneous=True)
        self.cancel_button = Gtk.Button(label=t("netplay.cancel"))
        self.cancel_button.add_css_class("pill")
        self.cancel_button.connect("clicked", lambda _b: self.close())
        self.join_button = Gtk.Button(label=t("netplay.join.join"))
        self.join_button.add_css_class("pill")
        self.join_button.add_css_class("suggested-action")
        self.join_button.connect("clicked", lambda _b: self.join())
        buttons.append(self.cancel_button)
        buttons.append(self.join_button)
        column.append(buttons)
        self.connect("closed", self._on_closed)
        self._sync()

    def values(self):
        return self.address_row.get_text().strip(), netplay.normalize_code(self.code_row.get_text())

    def _mask(self):
        """Re-type the code the code's way; the cursor goes to the end.

        The cursor is moved once the key press is over: GTK places it after
        the typed character when ``changed`` returns, which after an added
        dash would leave it before the last character.
        """
        if self._masking:
            return
        text = self.code_row.get_text()
        masked = netplay.mask_code(text)
        if masked == text:
            return
        self._masking = True
        try:
            self.code_row.set_text(masked)
        finally:
            self._masking = False
        GLib.idle_add(self._cursor_to_end)

    def _cursor_to_end(self):
        self.code_row.set_position(-1)
        return GLib.SOURCE_REMOVE

    def _sync(self):
        address, code = self.values()
        ready = bool(address) and len(code) == netplay.CODE_LENGTH and not self.busy
        self.join_button.set_sensitive(ready)
        self.join_button.set_visible(not self.busy)
        for row in (self.address_row, self.code_row):
            row.set_sensitive(not self.busy)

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

    def show_error(self, text):
        """The check failed: say why, keep what was typed, Join works again."""
        self.busy = False
        self.spinner.stop()
        self.status_row.set_visible(False)
        self.notice.set_label(text)
        self.notice.set_visible(True)
        self._sync()

    def _on_closed(self, *_args):
        self.spinner.stop()
        callback, self._on_cancel = self._on_cancel, None
        if callback is not None:
            callback()

    def finish(self):
        """Close because the game is starting, not as a cancel."""
        self._on_cancel = None
        self.close()


def alert(parent, t, heading, body):
    """A plain message with one OK button."""
    dialog = Adw.AlertDialog(heading=heading, body=body)
    dialog.add_response("ok", t("netplay.ok"))
    dialog.set_response_appearance("ok", Adw.ResponseAppearance.SUGGESTED)
    dialog.set_default_response("ok")
    dialog.set_close_response("ok")
    dialog.present(parent)
    return dialog
