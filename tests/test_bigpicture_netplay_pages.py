"""Playing together in Big Picture: the host's and the joiner's pages (issue 1258).

Built against the real window with the mode on: the pages are pushed on the
real shell, B goes through the real navigator, and the keyboard page is the
shell's own. The coordinator's side (which view it makes) is checked both
against the real window and against the fake one of ``test_netplay_ui``.
"""

# Builds real windows through tests.window_harness (via BigPictureCase): CI runs this
# module in the windowed process, with the other window tests.

import unittest
from unittest import mock

from tests.bigpicture_harness import BigPictureCase
from tests.gtk_display import HAVE_DISPLAY, needs_display

if HAVE_DISPLAY:
    from openemux.ui import netplay_coordinator as coordinator_module
    from openemux.ui.bigpicture.chooser import TextEntryPage
    from openemux.ui.bigpicture.netplay_pages import NetplayHostPage, NetplayJoinPage


class _PagesCase(BigPictureCase):
    def setUp(self):
        super().setUp()
        self.cancelled = []
        self.joins = []
        self.game = self.rom("SFC")
        self.page_shown = self.shell.open_details(self.game)
        self.pump()

    def host(self, addresses=("192.168.1.20",)):
        page = self.shell.netplay_host_page(
            self.win.t, "Super Game", "Super Nintendo", list(addresses), "K7MQ2P",
            on_cancel=lambda: self.cancelled.append(True),
        )
        page.present(self.win)
        self.pump()
        return page

    def join(self, address=""):
        page = self.shell.netplay_join_page(
            self.win.t, lambda a, c: self.joins.append((a, c)), on_cancel=lambda: self.cancelled.append(True),
            address=address, game="Super Game", console="Super Nintendo",
        )
        page.present(self.win)
        self.pump()
        return page

    def glyphs(self):
        return self.win.navigation.glyphs()


@needs_display
class HostPageTests(_PagesCase):
    def test_the_address_and_the_code_large(self):
        page = self.host(("192.168.1.20", "10.0.0.5"))
        self.assertIsInstance(page, NetplayHostPage)
        self.assertIs(self.visible_page(), page)
        self.assertEqual(page.get_tag(), "bp-netplay-host")
        self.assertEqual(
            [panel.value_label.get_label() for panel in page.address_panels], ["192.168.1.20", "10.0.0.5"]
        )
        self.assertEqual(page.code_panel.value_label.get_label(), "K7M-Q2P")
        self.assertEqual(page.instruction.get_label(), self.said("netplay.host.instruction.big_picture"))
        self.assertEqual(page.status.get_label(), self.said("netplay.host.waiting"))
        self.assertFalse(page.notice.get_visible())
        self.assertIs(self.focus_widget(), page.cancel_row)
        g = self.glyphs()
        self.assertEqual(
            page.hints(g, self.win.t),
            [(g["confirm"], self.said("netplay.cancel")), (g["back"], self.said("netplay.cancel"))],
        )

    def test_no_address_says_so(self):
        page = self.host(())
        self.assertEqual(len(page.address_panels), 1)
        self.assertEqual(page.address_panels[0].value_label.get_label(), self.said("netplay.host.no_address"))

    def test_a_failed_joiner_then_starting(self):
        page = self.host()
        page.show_joiner_failed("Ana doesn't have it")
        self.assertTrue(page.notice.get_visible())
        self.assertEqual(page.notice.get_label(), "Ana doesn't have it")
        self.assertTrue(page.fields.get_visible())
        self.assertFalse(page.instruction.get_visible())
        page.show_starting("Ana")
        self.assertFalse(page.fields.get_visible())
        self.assertFalse(page.notice.get_visible())
        self.assertEqual(page.status.get_label(), self.said("netplay.host.starting", name="Ana"))

    def test_back_cancels_once(self):
        page = self.host()
        self.press("back")
        self.assertIs(self.visible_page(), self.page_shown)
        self.assertEqual(self.cancelled, [True])
        page.close()
        self.assertEqual(self.cancelled, [True])

    def test_the_back_link_cancels_like_b(self):
        """Issue 1274: the top-left link, clicked, is B; the pad never lands on it."""
        page = self.host()
        self.assertTrue(page.back_link.has_css_class("bp-back-link"))
        self.assertEqual(page.back_link.get_label(), self.said("big_picture.back_to_details"))
        self.assertFalse(page.back_link.get_focusable())
        self.assertIs(page.back_link.get_parent(), page.body)
        self.assertIs(page.body.get_first_child(), page.back_link)
        page.back_link.emit("clicked")
        self.pump()
        self.assertIs(self.visible_page(), self.page_shown)
        self.assertEqual(self.cancelled, [True])

    def test_the_cancel_row_closes(self):
        page = self.host()
        page.cancel_row.emit("clicked")
        self.pump()
        self.assertIs(self.visible_page(), self.page_shown)
        self.assertEqual(self.cancelled, [True])

    def test_finishing_is_not_a_cancel(self):
        page = self.host()
        page.finish()
        self.pump()
        self.assertIs(self.visible_page(), self.page_shown)
        self.assertEqual(self.cancelled, [])

    def test_present_again_brings_it_back(self):
        page = self.host()
        page.present(self.win)
        self.pump()
        self.assertIs(self.visible_page(), page)
        self.assertEqual(self.cancelled, [])

    def test_leaving_the_mode_cancels(self):
        self.host()
        self.leave()
        self.assertEqual(self.cancelled, [True])


@needs_display
class JoinPageTests(_PagesCase):
    def test_a_remembered_address_puts_the_pad_on_the_code(self):
        page = self.join("192.168.1.20")
        self.assertIsInstance(page, NetplayJoinPage)
        self.assertEqual(page.get_tag(), "bp-netplay-join")
        self.assertTrue(page.subtitle.get_visible())
        self.assertEqual(page.address_row.value_label.get_label(), "192.168.1.20")
        self.assertIs(self.focus_widget(), page.code_row)
        self.assertFalse(page.join_row.get_sensitive())
        g = self.glyphs()
        self.assertEqual(
            page.hints(g, self.win.t),
            [(g["confirm"], self.said("big_picture.hints.change")), (g["back"], self.said("netplay.cancel"))],
        )

    def test_without_an_address_the_pad_starts_there(self):
        page = self.join()
        self.assertIs(self.focus_widget(), page.address_row)

    def test_typing_the_address_and_the_code_on_the_keyboard(self):
        page = self.join()
        page.address_row.emit("clicked")
        self.pump()
        entry = self.visible_page()
        self.assertIsInstance(entry, TextEntryPage)
        # Under the keyboard page the join page is only hidden, not gone.
        self.assertEqual(self.cancelled, [])
        entry._on_osk_done("  192.168.1.20 ")
        self.pump()
        self.assertIs(self.visible_page(), page)
        self.assertEqual(page.address, "192.168.1.20")
        page.code_row.emit("clicked")
        self.pump()
        entry = self.visible_page()
        self.assertEqual(entry.osk.max_length, len("K7P-4QX"))
        entry._on_osk_done("k7p4qx0")
        self.pump()
        self.assertEqual(page.code, "K7P-4QX")
        self.assertEqual(page.code_row.value_label.get_label(), "K7P-4QX")
        self.assertTrue(page.join_row.get_sensitive())
        self.assertTrue(page.focus_default())
        self.assertIs(self.focus_widget(), page.join_row)
        g = self.glyphs()
        # On Join, A joins, and the bar says so.
        self.assertEqual(
            page.hints(g, self.win.t),
            [(g["confirm"], self.said("netplay.join.join")), (g["back"], self.said("netplay.cancel"))],
        )
        page.join_row.emit("clicked")
        self.assertEqual(self.joins, [("192.168.1.20", "K7P4QX")])

    def test_the_cancel_row_while_checking(self):
        page = self.join("192.168.1.20")
        self.assertFalse(page.cancel_row.get_visible())
        page._set_code("K7P4QX")
        page.show_checking()
        self.assertIs(self.focus_widget(), page.cancel_row)
        page.cancel_row.emit("clicked")
        self.pump()
        self.assertIs(self.visible_page(), self.page_shown)
        self.assertEqual(self.cancelled, [True])
        # Gone, the page no longer listens to the window's focus.
        self.assertIsNone(page._focus_watch)
        page._closed()

    def test_join_waits_for_an_address_and_a_whole_code(self):
        page = self.join("192.168.1.20")
        self.assertFalse(page.join())
        page._set_code("K7P")
        self.assertFalse(page.join())
        page._set_code("K7P4QX")
        page.show_checking()
        self.assertFalse(page.join())
        self.assertEqual(self.joins, [])

    def test_checking_then_an_error_keeps_what_was_typed(self):
        page = self.join("192.168.1.20")
        page._set_code("K7P4QX")
        page.show_checking()
        self.assertTrue(page.status_row.get_visible())
        self.assertEqual(page.status.get_label(), self.said("netplay.join.checking"))
        self.assertFalse(page.join_row.get_visible())
        self.assertFalse(page.address_row.get_sensitive())
        self.assertTrue(page.cancel_row.get_visible())
        self.assertIs(self.focus_widget(), page.cancel_row)
        self.assertTrue(page.focus_default())
        g = self.glyphs()
        self.assertEqual(
            page.hints(g, self.win.t),
            [(g["confirm"], self.said("netplay.cancel")), (g["back"], self.said("netplay.cancel"))],
        )
        page.show_checking("starting")
        self.assertEqual(page.status.get_label(), "starting")
        page.show_error("wrong code")
        self.assertFalse(page.status_row.get_visible())
        self.assertTrue(page.notice.get_visible())
        self.assertEqual(page.notice.get_label(), "wrong code")
        self.assertTrue(page.join_row.get_visible())
        self.assertEqual(page.values(), ("192.168.1.20", "K7P4QX"))
        self.assertIs(self.focus_widget(), page.join_row)

    def test_back_cancels_and_finishing_does_not(self):
        self.join()
        self.press("back")
        self.assertIs(self.visible_page(), self.page_shown)
        self.assertEqual(self.cancelled, [True])
        other = self.join()
        other.finish()
        self.pump()
        self.assertIs(self.visible_page(), self.page_shown)
        self.assertEqual(self.cancelled, [True])

    def test_the_back_link_cancels_like_b(self):
        page = self.join()
        self.assertFalse(page.back_link.get_focusable())
        self.assertEqual(page.back_link.get_label(), self.said("big_picture.back_to_details"))
        page.back_link.emit("clicked")
        self.pump()
        self.assertIs(self.visible_page(), self.page_shown)
        self.assertEqual(self.cancelled, [True])

    def test_closed_from_under_the_keyboard(self):
        page = self.join()
        page.address_row.emit("clicked")
        self.pump()
        self.assertIsInstance(self.visible_page(), TextEntryPage)
        page.finish()
        self.pump()
        self.assertIs(self.visible_page(), self.page_shown)
        self.assertEqual(self.cancelled, [])

    def test_closed_when_already_off_the_stack(self):
        page = self.shell.netplay_join_page(self.win.t, lambda a, c: None, on_cancel=lambda: self.cancelled.append(1))
        page.close()
        self.assertEqual(self.cancelled, [1])
        self.assertFalse(page.subtitle.get_visible())


@needs_display
class CoordinatorInBigPictureTests(_PagesCase):
    def test_the_coordinator_opens_the_pages_in_the_mode(self):
        coordinator = self.win.netplay
        self.assertIsInstance(
            coordinator._host_view(self.win.t, "G", "C", ["1.2.3.4"], "K7MQ2P", on_cancel=None), NetplayHostPage
        )
        self.assertTrue(coordinator.join(self.game))
        self.pump()
        self.assertIsInstance(self.visible_page(), NetplayJoinPage)
        self.assertIs(coordinator.join_dialog, self.visible_page())
        self.press("back")
        self.assertIsNone(coordinator.join_dialog)

    def test_off_the_mode_the_dialogs(self):
        self.leave()
        coordinator = self.win.netplay
        with mock.patch.object(coordinator_module.netplay_dialogs, "HostDialog") as host, \
                mock.patch.object(coordinator_module.netplay_dialogs, "JoinDialog") as join:
            coordinator._host_view("a", on_cancel=None)
            coordinator._join_view("b", on_cancel=None)
        host.assert_called_once_with("a", on_cancel=None)
        join.assert_called_once_with("b", on_cancel=None)


if __name__ == "__main__":
    unittest.main()
