"""The host's join QR code, in the dialog and in Big Picture (issue 1354).

``segno`` is optional, so the drawing is a fake that records what it was
asked to draw and answers with a one-pixel PNG; one test draws with the real
``segno`` where it is installed.
"""

import base64
import importlib.util
import unittest
from unittest import mock

from tests.bigpicture_harness import BigPictureCase
from tests.gtk_display import HAVE_DISPLAY, needs_display

if HAVE_DISPLAY:
    from gi.repository import Gtk

    from openemux.core import netplay_link, netplay_relay
    from openemux.ui import netplay_dialogs

#: A valid 1 x 1 PNG, for a texture GTK can load.
PIXEL = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)
LAN_LINK = "openemux://play?v=1&address=192.168.1.20&code=K7MQ2P"


def _t(key, **params):
    return key


class _Drawn:
    """``qr.png_bytes`` that remembers every text it drew."""

    def __init__(self, png=PIXEL):
        self.png = png
        self.texts = []

    def __call__(self, text, scale=4, fit=None):
        self.texts.append((text, fit))
        return self.png


def _invite():
    return netplay_relay.encode_invite("madrid", bytes(range(1, 13)), "K7MQ2P")


@needs_display
class HostDialogQrTests(unittest.TestCase):
    def setUp(self):
        self.real_png_bytes = netplay_dialogs.qr.png_bytes
        self.drawn = _Drawn()
        patcher = mock.patch.object(netplay_dialogs.qr, "png_bytes", self.drawn)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _dialog(self, addresses=("192.168.1.20", "10.0.0.5")):
        return netplay_dialogs.HostDialog(
            _t, "Super Game", "Super Nintendo", list(addresses), "K7MQ2P", on_cancel=None,
            on_mode=lambda _mode: None,
        )

    def test_same_network_shows_the_address_and_the_code(self):
        dialog = self._dialog()
        self.assertTrue(dialog.qr_box.get_visible())
        self.assertEqual(self.drawn.texts, [(LAN_LINK, netplay_dialogs.QR_SIZE)])
        self.assertEqual(dialog.qr_picture.link, LAN_LINK)
        self.assertIsNotNone(dialog.qr_picture.get_paintable())
        self.assertTrue(dialog.qr_picture.has_css_class("share-qr"))

    def test_no_address_no_qr(self):
        dialog = self._dialog(())
        self.assertFalse(dialog.qr_box.get_visible())
        self.assertEqual(self.drawn.texts, [])

    def test_over_the_internet_the_invite_once_ready(self):
        dialog = self._dialog()
        dialog.mode_buttons[netplay_dialogs.INTERNET].set_active(True)
        self.assertFalse(dialog.qr_box.get_visible())
        dialog.show_invite(_invite(), "madrid")
        self.assertTrue(dialog.qr_box.get_visible())
        self.assertEqual(dialog.qr_picture.link, netplay_link.invite_link(_invite()))
        self.assertEqual(netplay_link.read_link(dialog.qr_picture.link), {"invite": _invite()})

    def test_back_on_the_network_and_after_a_relay_failure(self):
        dialog = self._dialog()
        dialog.mode_buttons[netplay_dialogs.INTERNET].set_active(True)
        dialog.show_invite(_invite(), "madrid")
        dialog.mode_buttons[netplay_dialogs.LAN].set_active(True)
        self.assertTrue(dialog.qr_box.get_visible())
        self.assertEqual(dialog.qr_picture.link, LAN_LINK)
        dialog.mode_buttons[netplay_dialogs.INTERNET].set_active(True)
        self.assertFalse(dialog.qr_box.get_visible())
        dialog.show_relay_failed("No relay")
        self.assertTrue(dialog.qr_box.get_visible())
        self.assertEqual(dialog.qr_picture.link, LAN_LINK)

    def test_drawn_again_only_when_the_link_changes(self):
        dialog = self._dialog()
        dialog.show_waiting()
        dialog.show_joiner_failed("Ana doesn't have it")
        self.assertTrue(dialog.qr_box.get_visible())
        self.assertEqual(len(self.drawn.texts), 1)

    def test_starting_hides_it(self):
        dialog = self._dialog()
        dialog.show_starting("Ana")
        self.assertFalse(dialog.qr_box.get_visible())

    def test_without_segno_nothing_shows(self):
        self.drawn.png = None
        dialog = self._dialog()
        self.assertFalse(dialog.qr_box.get_visible())
        self.assertIsNone(dialog.qr_picture.link)
        self.assertTrue(dialog.fields.get_visible())

    def test_the_picture_is_read_through_its_caption(self):
        picture = netplay_dialogs.qr_picture(_t, 100)
        self.assertIsNone(picture.link)
        self.assertEqual(picture.size, 100)
        self.assertFalse(netplay_dialogs.show_link(picture, None))
        self.assertEqual(picture.get_accessible_role(), Gtk.AccessibleRole.PRESENTATION)

    @unittest.skipUnless(importlib.util.find_spec("segno"), "segno is not installed (optional)")
    def test_a_real_qr_with_segno(self):  # pragma: no cover - only where segno is installed
        with mock.patch.object(netplay_dialogs.qr, "png_bytes", self.real_png_bytes):
            texture = netplay_dialogs.qr_texture(LAN_LINK)
        self.assertGreater(texture.get_width(), 100)
        self.assertLessEqual(texture.get_width(), netplay_dialogs.QR_SIZE)


@needs_display
class BigPictureHostQrTests(BigPictureCase):
    def setUp(self):
        super().setUp()
        self.drawn = _Drawn()
        patcher = mock.patch.object(netplay_dialogs.qr, "png_bytes", self.drawn)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.shell.open_details(self.rom("SFC"))
        self.pump()

    def host(self, addresses=("192.168.1.20",)):
        page = self.shell.netplay_host_page(
            self.win.t, "Super Game", "Super Nintendo", list(addresses), "K7MQ2P", on_cancel=lambda: None,
        )
        page.present(self.win)
        self.pump()
        return page

    def test_the_qr_panel_after_the_code(self):
        page = self.host()
        self.assertIsNotNone(page.qr_panel)
        self.assertIs(page.code_panel.get_next_sibling(), page.qr_panel)
        self.assertEqual(page.code_panel.get_valign(), Gtk.Align.CENTER)
        self.assertEqual(self.drawn.texts, [(LAN_LINK, 240)])
        page.show_starting("Ana")
        self.assertFalse(page.fields.get_visible())
        page.close()

    def test_several_addresses_put_it_under_the_values(self):
        page = self.host(("192.168.1.20", "172.17.0.1", "10.8.0.2"))
        self.assertIs(page.fields.get_next_sibling(), page.qr_panel)
        self.assertEqual(page.code_panel.get_valign(), Gtk.Align.FILL)
        page.show_starting("Ana")
        self.assertFalse(page.qr_panel.get_visible())
        page.show_waiting()
        self.assertTrue(page.qr_panel.get_visible())
        page.close()

    def test_no_address_or_no_segno_no_panel(self):
        page = self.host(())
        self.assertIsNone(page.qr_panel)
        page.close()
        self.drawn.png = None
        page = self.host()
        self.assertIsNone(page.qr_panel)
        page.close()


if __name__ == "__main__":
    unittest.main()
