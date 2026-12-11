"""The two dialogs of playing together, and its alerts (issue 1075).

The host's dialog shows this computer's address and the one-time code, and
waits; the joiner's takes them. Over the internet (issue 1283) the host's
shows an invite instead, and the joiner pastes it where the address goes.
Neither does any work: the coordinator (``netplay_coordinator``) drives both,
calling the ``show_*`` methods from the main loop.
"""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GLib, Gtk

from openemux.core import netplay, netplay_link, netplay_relay
from openemux.core.share import qr

#: The host's two ways to play, as the mode toggle names them.
LAN = "lan"
INTERNET = "internet"

#: Width of both dialogs, as in the design.
DIALOG_WIDTH = 400
#: How long a copy button says "Copied".
COPIED_SECONDS = 2
#: Most pixels across the join QR code in the host's dialog (issue 1354):
#: about Share nearby's address QR, which a phone reads at arm's length.
QR_SIZE = 200


def qr_texture(text, fit=QR_SIZE):
    """``text`` as a QR code at most ``fit`` pixels wide, or ``None`` without ``segno`` (issue 1354)."""
    png = qr.png_bytes(text, fit=fit)
    if png is None:
        return None
    return Gdk.Texture.new_from_bytes(GLib.Bytes.new(png))


def qr_picture(t, size=QR_SIZE):
    """The join QR's picture, empty until it has a link to show.

    Its size is its texture's, drawn at a whole number of pixels per module
    up to ``size``, so the code stays sharp. White behind the code
    (``.share-qr``) whatever the theme, so a camera reads it in dark mode too.
    """
    # The text next to it says what it is; read once, not twice (issue 1354).
    picture = Gtk.Picture(
        halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER, can_shrink=False,
        accessible_role=Gtk.AccessibleRole.PRESENTATION,
    )
    picture.add_css_class("share-qr")
    picture.size = size
    picture.link = None
    return picture


def show_link(picture, link):
    """Draw ``link`` in ``picture``; ``False`` (and nothing drawn) when there is none."""
    if link is None:
        return False
    if link != picture.link:
        texture = qr_texture(link, picture.size)
        if texture is None:
            return False
        picture.set_paintable(texture)
        picture.link = link
    return True


def _label(text="", classes=(), wrap=True, xalign=0.5):
    label = Gtk.Label(label=text, wrap=wrap, xalign=xalign, justify=Gtk.Justification.CENTER)
    for css in classes:
        label.add_css_class(css)
    return label


def region_name(t, region):
    """A relay region as the user reads it: "Madrid", "São Paulo"."""
    return t(f"netplay.relay.region.{region}")


def _mode_toggle(t, on_toggled):
    """"On this network" / "Over the internet": two linked toggle buttons.

    The ``ChoiceRow`` pattern of the theme editor; ``Adw.ToggleGroup`` needs
    libadwaita 1.7, and the floor is 1.5.
    """
    box = Gtk.Box(halign=Gtk.Align.CENTER)
    box.add_css_class("linked")
    lan = Gtk.ToggleButton(label=t("netplay.mode.lan"), active=True)
    internet = Gtk.ToggleButton(label=t("netplay.mode.internet"))
    internet.set_group(lan)
    lan.connect("toggled", on_toggled, LAN)
    internet.connect("toggled", on_toggled, INTERNET)
    box.append(lan)
    box.append(internet)
    box.update_property([Gtk.AccessibleProperty.LABEL], [t("netplay.host.title")])
    return box, {LAN: lan, INTERNET: internet}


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


class _DesignWidth(Gtk.Widget):
    """Holds the dialogs' column and asks for ``DIALOG_WIDTH`` whatever shows.

    A dialog that follows its content would otherwise narrow when only short
    lines are left (the host's "Starting…") and jump sideways between states.
    Only the natural width is raised: the minimum stays the column's, so a
    narrow window still fits it. A ``Gtk.Widget`` of its own rather than a
    box subclass, because a box's layout manager measures instead of its
    ``do_measure``.
    """

    def __init__(self, child):
        super().__init__()
        self.child = child
        child.set_parent(self)

    def do_get_request_mode(self):
        # The column's wrapped labels: its height depends on the width.
        return self.child.get_request_mode()

    def do_measure(self, orientation, for_size):
        minimum, natural, baseline_min, baseline_nat = self.child.measure(orientation, for_size)
        if orientation == Gtk.Orientation.HORIZONTAL:
            natural = max(natural, DIALOG_WIDTH)
        return minimum, natural, baseline_min, baseline_nat

    def do_size_allocate(self, width, height, baseline):
        self.child.allocate(width, height, baseline, None)

    def do_dispose(self):
        if self.child is not None:
            self.child.unparent()
            self.child = None
        Gtk.Widget.do_dispose(self)


def _page(dialog):
    """``dialog``'s body: a header bar and a padded, scrollable column.

    The dialog follows its content's size (issue 1350): lines that show
    after it opened (the relay, the status, a notice) grow it, and hiding
    them shrinks it, instead of pushing the buttons past its bottom edge.
    ``_DesignWidth`` asks for ``DIALOG_WIDTH`` and the clamp caps it there; the
    scroller passes that width on, and only scrolls once the window is too
    short for the whole column.
    """
    dialog.set_follows_content_size(True)
    column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
    column.set_margin_top(6)
    column.set_margin_bottom(24)
    column.set_margin_start(24)
    column.set_margin_end(24)
    clamp = Adw.Clamp(maximum_size=DIALOG_WIDTH, child=_DesignWidth(column))
    scroller = Gtk.ScrolledWindow(
        hscrollbar_policy=Gtk.PolicyType.NEVER, propagate_natural_width=True, propagate_natural_height=True,
    )
    scroller.set_child(clamp)
    view = Adw.ToolbarView()
    header = Adw.HeaderBar()
    header.set_show_end_title_buttons(False)
    header.set_show_start_title_buttons(False)
    view.add_top_bar(header)
    view.set_content(scroller)
    dialog.set_child(view)
    return column


class HostDialog(Adw.Dialog):
    """"Play together": the address, the code, and the wait for a joiner."""

    def __init__(self, t, game, console, addresses, code, on_cancel, clipboard=None, on_mode=None):
        super().__init__()
        self.t = t
        self.code = code
        self._on_cancel = on_cancel
        self._clipboard = clipboard
        #: ``on_mode(mode)``: the host picked "On this network" or "Over the
        #: internet". Without it the toggle is not shown.
        self._on_mode = on_mode
        self.mode = LAN
        self.invite = None
        self.addresses = list(addresses)
        self._syncing = False
        self.set_title(t("netplay.host.title"))
        column = _page(self)

        column.append(_label(t("netplay.host.subtitle", game=game, console=console), ("dim-label",)))
        self.mode_box, self.mode_buttons = _mode_toggle(t, self._mode_toggled)
        self.mode_box.set_visible(on_mode is not None)
        column.append(self.mode_box)
        self.instruction = _label(t("netplay.host.instruction"))
        column.append(self.instruction)
        self.internet_instruction = _label(t("netplay.host.instruction.internet"))
        column.append(self.internet_instruction)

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
        self.invite_group = Adw.PreferencesGroup()
        self.invite_row = self._field(t("netplay.host.invite"), "", ("monospace",), self.invite_group)
        column.append(self.invite_group)
        # The same values for a phone to scan (issue 1354).
        self.qr_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.qr_picture = qr_picture(t)
        self.qr_box.append(self.qr_picture)
        self.qr_box.append(_label(t("netplay.host.qr"), ("dim-label", "caption")))
        self.qr_box.set_visible(False)
        column.append(self.qr_box)

        self.notice = _notice()
        column.append(self.notice)
        self.status_row, self.spinner, self.status = _status()
        column.append(self.status_row)
        self.footnote = _label(
            t("netplay.host.footnote", port=netplay.NETPLAY_PORT, check_port=netplay.CHECK_PORT),
            ("dim-label", "caption"),
        )
        column.append(self.footnote)
        self.internet_footnote = _label("", ("dim-label", "caption"))
        column.append(self.internet_footnote)

        self.cancel_button = Gtk.Button(label=t("netplay.cancel"), halign=Gtk.Align.CENTER)
        self.cancel_button.add_css_class("pill")
        self.cancel_button.connect("clicked", lambda _b: self.close())
        column.append(self.cancel_button)
        self.connect("closed", self._on_closed)
        self.show_waiting()

    def _field(self, title, value, value_classes, group=None):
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
        button.connect("clicked", lambda b: self.copy(row.get_subtitle(), b))
        row.add_suffix(button)
        row.copy_button = button
        (group or self.fields).add(row)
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

    # -- the mode ---------------------------------------------------------------
    def _mode_toggled(self, button, mode):
        if self._syncing or not button.get_active() or mode == self.mode:
            return
        self.mode = mode
        self.notice.set_visible(False)
        if mode == INTERNET:
            self.show_connecting()
        else:
            self.show_waiting()
        if self._on_mode is not None:
            self._on_mode(mode)

    def set_mode(self, mode):
        """Select ``mode`` on the toggle without telling the coordinator."""
        self.mode = mode
        self._syncing = True
        try:
            self.mode_buttons[mode].set_active(True)
        finally:
            self._syncing = False

    def _show_lan(self, lan, internet):
        """Which mode's instruction, values and footnote show."""
        self.instruction.set_visible(lan)
        self.fields.set_visible(lan)
        self.footnote.set_visible(lan)
        self.internet_instruction.set_visible(internet)
        self.invite_group.set_visible(internet and self.invite is not None)
        self.internet_footnote.set_visible(internet and self.invite is not None)
        self._show_qr(lan or (internet and self.invite is not None))

    def _show_qr(self, wanted):
        """The QR of what the joiner types now: the address and code, or the invite."""
        link = None
        if wanted:
            link = netplay_link.host_link(self.mode == INTERNET, self.addresses, self.code, self.invite)
        self.qr_box.set_visible(show_link(self.qr_picture, link))

    # -- states, driven by the coordinator ------------------------------------
    def show_waiting(self):
        internet = self.mode == INTERNET
        self._show_lan(not internet, internet)
        self.status.set_label(self.t("netplay.host.waiting"))
        self.status_row.set_visible(True)
        self.spinner.start()

    def show_connecting(self):
        """Over the internet, while a relay is found and a session opened: no invite yet."""
        self.invite = None
        self._show_lan(False, False)
        self.status.set_label(self.t("netplay.host.connecting"))
        self.status_row.set_visible(True)
        self.spinner.start()

    def show_invite(self, invite, region):
        """The relay opened a session: the invite to send, and which relay it goes through."""
        self.invite = invite
        self.invite_row.set_subtitle(invite)
        self.internet_footnote.set_label(
            self.t("netplay.host.footnote.internet", region=region_name(self.t, region))
        )
        self.show_waiting()

    def show_relay_failed(self, text):
        """No relay could be used: say so, and back to "On this network"."""
        self.invite = None
        self.set_mode(LAN)
        self.notice.set_label(text)
        self.notice.set_visible(True)
        self.show_waiting()

    def show_joiner_failed(self, text):
        """A joiner did not pass the check; the code still works for another try."""
        self.notice.set_label(text)
        self.notice.set_visible(True)
        self.show_waiting()
        self.instruction.set_visible(False)
        self.footnote.set_visible(False)
        self.internet_instruction.set_visible(False)
        self.internet_footnote.set_visible(False)

    def show_starting(self, name):
        self._show_lan(False, False)
        self.mode_box.set_visible(False)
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

    An invite (issue 1283) goes where the address goes: the code comes from
    it, its field stops taking typing, and a line says which relay the game
    goes through. An invite pasted into the code field moves up.
    """

    def __init__(self, t, on_join, on_cancel=None, address="", game="", console=""):
        super().__init__()
        self.t = t
        self._on_join = on_join
        self._on_cancel = on_cancel
        self.busy = False
        self._masking = False
        #: The relay region of the invite in the address field, else ``None``.
        self.invite_region = None
        self.set_title(t("netplay.join.title"))
        column = _page(self)

        self.subtitle = _label(t("netplay.host.subtitle", game=game, console=console), ("dim-label",))
        self.subtitle.set_visible(bool(game))
        column.append(self.subtitle)
        self.instruction = _label(t("netplay.join.instruction"), ("dim-label",))
        column.append(self.instruction)
        group = Adw.PreferencesGroup()
        self.address_row = Adw.EntryRow(title=t("netplay.join.address_or_invite"))
        self.address_row.set_text(address)
        self.address_row.connect("changed", lambda *_: self._read_invite())
        self.code_row = Adw.EntryRow(title=t("netplay.join.code"))
        self.code_row.add_css_class("monospace")
        self.code_row.connect("changed", lambda *_: self._mask())
        for row in (self.address_row, self.code_row):
            row.connect("changed", lambda *_: self._sync())
            row.connect("entry-activated", lambda *_: self.join())
            group.add(row)
        self.set_focus(self.code_row if address else self.address_row)
        column.append(group)
        self.relay_line = _label("", ("dim-label", "caption"))
        self.relay_line.set_visible(False)
        column.append(self.relay_line)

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
        if self.invite_region is None and netplay_relay.looks_like_invite(text) and self._is_invite(text):
            # An invite pasted into the code: it belongs in the address.
            self._masking = True
            try:
                self.code_row.set_text("")
            finally:
                self._masking = False
            self.address_row.set_text(text.strip())
            return
        masked = netplay.mask_code(text)
        if masked == text:
            return
        self._masking = True
        try:
            self.code_row.set_text(masked)
        finally:
            self._masking = False
        GLib.idle_add(self._cursor_to_end)

    @staticmethod
    def _is_invite(text):
        try:
            netplay_relay.read_invite(text)
        except ValueError:
            return False
        return True

    def _read_invite(self):
        """The address field holds an invite, or stopped holding one: the code follows."""
        try:
            region, _session, code = netplay_relay.read_invite(self.address_row.get_text())
        except ValueError:
            region = None
        if region is not None:
            self.invite_region = region
            self._masking = True
            try:
                self.code_row.set_text(netplay.format_code(code))
            finally:
                self._masking = False
            self.relay_line.set_label(self.t("netplay.join.via_relay", region=region_name(self.t, region)))
        elif self.invite_region is not None:
            self.invite_region = None
            self._masking = True
            try:
                self.code_row.set_text("")
            finally:
                self._masking = False
        self.relay_line.set_visible(self.invite_region is not None)
        self._sync()

    def _cursor_to_end(self):
        self.code_row.set_position(-1)
        return GLib.SOURCE_REMOVE

    def _sync(self):
        address, code = self.values()
        ready = bool(address) and len(code) == netplay.CODE_LENGTH and not self.busy
        self.join_button.set_sensitive(ready)
        self.join_button.set_visible(not self.busy)
        self.address_row.set_sensitive(not self.busy)
        self.code_row.set_sensitive(not self.busy and self.invite_region is None)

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


def internet_warning(parent, t, on_answer):
    """The warning before the first game over the internet; ``on_answer(accepted)``."""
    dialog = Adw.AlertDialog(heading=t("netplay.warning.heading"), body=t("netplay.warning.body"))
    dialog.add_response("cancel", t("netplay.cancel"))
    dialog.add_response("accept", t("netplay.warning.accept"))
    dialog.set_response_appearance("accept", Adw.ResponseAppearance.SUGGESTED)
    dialog.set_default_response("accept")
    dialog.set_close_response("cancel")
    dialog.connect("response", lambda _d, response: on_answer(response == "accept"))
    dialog.present(parent)
    return dialog


def alert(parent, t, heading, body, show_log=None):
    """A plain message with one OK button.

    ``show_log``, when given, adds "Show log" before it and is called when
    that is chosen (issue 1343).
    """
    dialog = Adw.AlertDialog(heading=heading, body=body)
    if show_log is not None:
        dialog.add_response("log", t("toast.show_log"))

        def _on_response(_dialog, response):
            if response == "log":
                show_log()

        dialog.connect("response", _on_response)
    dialog.add_response("ok", t("netplay.ok"))
    dialog.set_response_appearance("ok", Adw.ResponseAppearance.SUGGESTED)
    dialog.set_default_response("ok")
    dialog.set_close_response("ok")
    dialog.present(parent)
    return dialog
