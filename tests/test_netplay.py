"""Playing a two-player game on the same network: the core (issue 1075)."""

import hashlib
import socket
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from openemux.core import netplay
from openemux.core.netplay import (
    CLIENT,
    CONNECT_FAILED,
    DIFFERENT_GAME,
    HOST,
    INTRUDER,
    JOINED,
    MISSING_GAME,
    PEER_LEFT,
    WRONG_PASSWORD,
    NetplayLaunch,
    NetplayLogWatcher,
)


class AllowlistTests(unittest.TestCase):
    def test_the_four_consoles_of_the_study(self):
        for console in ("FC", "NES", "SFC", "SNES", "MD", "SMS"):
            self.assertTrue(netplay.console_allowed(console), console)
        for console in ("GBA", "PS", "N64", None):
            self.assertFalse(netplay.console_allowed(console), console)

    def test_a_core_counts_by_its_stem_on_any_platform(self):
        self.assertTrue(netplay.core_allowed("SFC", "snes9x_libretro.so"))
        self.assertTrue(netplay.core_allowed("SNES", "/cores/snes9x_libretro.dll"))
        self.assertTrue(netplay.core_allowed("SMS", "gearsystem_libretro.so"))
        self.assertFalse(netplay.core_allowed("SFC", "bsnes_libretro.so"))
        self.assertFalse(netplay.core_allowed("GBA", "mgba_libretro.so"))
        self.assertFalse(netplay.core_allowed("SFC", ""))
        self.assertFalse(netplay.core_allowed("SFC", None))

    def test_the_local_file_of_a_core_named_on_another_system(self):
        from openemux.core.platform import CORE_SUFFIX

        self.assertEqual(netplay.local_core_filename("snes9x_libretro.dll"), f"snes9x_libretro{CORE_SUFFIX}")
        self.assertEqual(netplay.local_core_filename("/x/snes9x_libretro.so"), f"snes9x_libretro{CORE_SUFFIX}")

    def test_an_android_core_is_the_same_core(self):
        # Issue 1284: the Android app names its files <stem>_android.so.
        from openemux.core.platform import CORE_SUFFIX

        self.assertEqual(netplay.core_id_stem("snes9x_libretro_android.so"), "snes9x_libretro")
        self.assertEqual(netplay.core_id_stem("/data/cores/snes9x_libretro.dylib"), "snes9x_libretro")
        self.assertEqual(netplay.core_id_stem("android_libretro.so"), "android_libretro")
        self.assertEqual(netplay.core_id_stem(None), "")
        self.assertTrue(netplay.core_allowed("MD", "genesis_plus_gx_libretro_android.so"))
        self.assertFalse(netplay.core_allowed("SFC", "bsnes_libretro_android.so"))
        self.assertEqual(
            netplay.local_core_filename("snes9x_libretro_android.so"), f"snes9x_libretro{CORE_SUFFIX}"
        )

    def test_allowed_core_names_go_through_the_namer(self):
        names = netplay.allowed_core_names("MD", lambda filename: filename.upper())
        self.assertEqual(names, ["GENESIS_PLUS_GX_LIBRETRO.SO", "PICODRIVE_LIBRETRO.SO"])
        self.assertEqual(netplay.allowed_core_names("GBA", str), [])


class CodeTests(unittest.TestCase):
    def test_a_new_code_is_six_unambiguous_characters(self):
        code = netplay.new_code()
        self.assertEqual(len(code), netplay.CODE_LENGTH)
        self.assertTrue(set(code) <= set(netplay.CODE_ALPHABET))
        for ambiguous in "01OIL":
            self.assertNotIn(ambiguous, netplay.CODE_ALPHABET)

    def test_the_choice_is_injectable(self):
        self.assertEqual(netplay.new_code(choice=lambda alphabet: alphabet[0]), "222222")

    def test_typing_is_forgiving(self):
        self.assertEqual(netplay.normalize_code(" k7m-q2p "), "K7MQ2P")
        self.assertEqual(netplay.normalize_code(None), "")

    def test_shown_in_two_groups(self):
        self.assertEqual(netplay.format_code("k7mq2p"), "K7M-Q2P")
        self.assertEqual(netplay.format_code("a"), "A")
        self.assertEqual(netplay.format_code(""), "")

    def test_the_field_types_the_codes_way(self):
        mask = netplay.mask_code
        self.assertEqual(mask("k7p"), "K7P")
        self.assertEqual(mask("k7p4"), "K7P-4")
        self.assertEqual(mask("K7P4QX"), "K7P-4QX")
        # Pasted forms, a seventh character, and what the alphabet leaves out.
        self.assertEqual(mask("k7p 4qx"), "K7P-4QX")
        self.assertEqual(mask("k7p-4qx"), "K7P-4QX")
        self.assertEqual(mask("K7P-4QXZ"), "K7P-4QX")
        self.assertEqual(mask("0O1IL-# "), "")
        # Deleting the dash, or the character after it.
        self.assertEqual(mask("K7P4QX"), "K7P-4QX")
        self.assertEqual(mask("K7P-"), "K7P")
        self.assertEqual(mask(None), "")
        self.assertEqual(netplay.normalize_code(mask("k7p4qx")), "K7P4QX")


class NickTests(unittest.TestCase):
    def test_the_computer_name_kept_plain_and_short(self):
        self.assertEqual(netplay.default_nick(lambda: "living-room-pc"), "living-room-pc")
        self.assertEqual(netplay.default_nick(lambda: "sala<>ção"), "salao")
        self.assertEqual(len(netplay.default_nick(lambda: "x" * 80)), netplay.NICK_MAX)

    def test_no_name_falls_back(self):
        self.assertEqual(netplay.default_nick(lambda: ""), "OpenEmux")
        self.assertEqual(netplay.default_nick(lambda: None), "OpenEmux")

        def _broken():
            raise OSError("no hostname")

        self.assertEqual(netplay.default_nick(_broken), "OpenEmux")

    def test_a_nick_from_the_network_loses_control_characters(self):
        self.assertEqual(netplay.clean_nick(" Ana\x00\x1b[31m\x7f "), "Ana[31m")
        self.assertEqual(netplay.clean_nick(None), "")
        self.assertEqual(len(netplay.clean_nick("y" * 99)), netplay.NICK_MAX)


class _Sock:
    def __init__(self, address="192.168.1.20", fail_connect=False):
        self.address = address
        self.fail_connect = fail_connect
        self.closed = False

    def connect(self, _target):
        if self.fail_connect:
            raise OSError("unreachable")

    def getsockname(self):
        return (self.address, 40000)

    def close(self):
        self.closed = True


class AddressTests(unittest.TestCase):
    def test_the_default_route_address(self):
        sock = _Sock()
        self.assertEqual(netplay._primary_address(lambda *_: sock), "192.168.1.20")
        self.assertTrue(sock.closed)

    def test_no_socket_no_route_or_loopback_is_none(self):
        def _no_socket(*_args):
            raise OSError("no")

        self.assertIsNone(netplay._primary_address(_no_socket))
        self.assertIsNone(netplay._primary_address(lambda *_: _Sock(fail_connect=True)))
        self.assertIsNone(netplay._primary_address(lambda *_: _Sock("127.0.1.1")))
        self.assertIsNone(netplay._primary_address(lambda *_: _Sock("0.0.0.0")))
        self.assertIsNone(netplay._primary_address(lambda *_: _Sock("")))

    def test_the_primary_first_then_the_others_without_link_local(self):
        found = netplay.local_addresses(
            primary=lambda: "192.168.1.20",
            others=lambda: ["10.0.0.5", "192.168.1.20", "169.254.3.3"],
        )
        self.assertEqual(found, ["192.168.1.20", "10.0.0.5"])
        self.assertEqual(netplay.local_addresses(primary=lambda: None, others=lambda: []), [])

    def test_the_others_come_from_share_nearby_by_default(self):
        with mock.patch(
            "openemux.core.share.discovery.local_ipv4_addresses", return_value=["10.1.1.1"]
        ):
            self.assertEqual(netplay.local_addresses(primary=lambda: None), ["10.1.1.1"])

    def test_the_real_lookup_runs(self):
        # Whatever this machine has, the answer is a list of IPv4 strings.
        for address in netplay.local_addresses():
            socket.inet_aton(address)


class MatchingTheGameTests(unittest.TestCase):
    def setUp(self):
        self._dir = TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.base = Path(self._dir.name)

    def _rom(self, name, data):
        path = self.base / name
        path.write_bytes(data)
        return {"name": Path(name).stem, "path": str(path)}

    def test_the_hash_is_of_the_whole_file(self):
        rom = self._rom("a.sfc", b"x" * 3000)
        self.assertEqual(
            netplay.file_sha256(rom["path"], chunk_size=1024),
            hashlib.sha256(b"x" * 3000).hexdigest(),
        )

    def test_the_same_file_is_found_by_size_then_hash(self):
        other = self._rom("Other.sfc", b"abc")
        same_size = self._rom("Same Size.sfc", b"zzzz")
        wanted = self._rom("Super Game.sfc", b"game")
        digest = hashlib.sha256(b"game").hexdigest()
        hashed = []

        def _digest(path):
            hashed.append(path)
            return netplay.file_sha256(path)

        rom, reason = netplay.find_matching_rom(
            [other, same_size, {"name": "gone"}, wanted], digest, 4, "Super Game", digest=_digest
        )
        self.assertIs(rom, wanted)
        self.assertIsNone(reason)
        self.assertEqual(hashed, [same_size["path"], wanted["path"]])

    def test_a_game_of_the_same_name_in_another_version(self):
        rom = self._rom("Super Game (USA).sfc", b"v1.1")
        found, reason = netplay.find_matching_rom([rom], "0" * 64, 4, "super game (usa)")
        self.assertIsNone(found)
        self.assertEqual(reason, DIFFERENT_GAME)

    def test_the_name_index_counts_as_well_as_the_file_name(self):
        rom = {"name": "Chrono Trigger", "path": str(self.base / "ct.sfc")}
        self.assertEqual(
            netplay.find_matching_rom([rom], "0" * 64, 4, "Chrono Trigger")[1], DIFFERENT_GAME
        )

    def test_nothing_like_it(self):
        rom = self._rom("Other.sfc", b"v1.1")
        self.assertEqual(netplay.find_matching_rom([rom], "0" * 64, 4, "Super Game"), (None, MISSING_GAME))
        self.assertEqual(netplay.find_matching_rom([rom], "0" * 64, 4, ""), (None, MISSING_GAME))

    def test_an_unreadable_file_is_passed_over(self):
        rom = self._rom("a.sfc", b"game")

        def _broken(_path):
            raise OSError("gone")

        self.assertEqual(netplay.find_matching_rom([rom], "0" * 64, 4, "x", digest=_broken), (None, MISSING_GAME))


class LaunchTests(unittest.TestCase):
    def test_the_host_flags(self):
        launch = NetplayLaunch(HOST, "K7MQ2P", "pc", "snes9x_libretro.so")
        self.assertFalse(launch.is_client)
        self.assertEqual(launch.cli_args(), ["--host", "--port", "55435", "--nick", "pc"])

    def test_the_client_flags(self):
        launch = NetplayLaunch(CLIENT, "K7MQ2P", "pc", "snes9x_libretro.so", address="192.168.1.20", port=5000)
        self.assertTrue(launch.is_client)
        self.assertEqual(
            launch.cli_args(), ["--connect", "192.168.1.20", "--port", "5000", "--nick", "pc"]
        )

    def test_never_announced_and_one_connection(self):
        overrides = NetplayLaunch(HOST, "K7MQ2P", "pc", "x").runtime_overrides()
        self.assertEqual(overrides["netplay_public_announce"], '"false"')
        self.assertEqual(overrides["netplay_max_connections"], '"1"')
        self.assertEqual(overrides["netplay_use_mitm_server"], '"false"')
        self.assertEqual(overrides["netplay_nat_traversal"], '"false"')
        # No RetroArch password: a stock client would ask the person for it.
        self.assertEqual(overrides["netplay_password"], '""')
        self.assertEqual(overrides["netplay_allow_pausing"], '"false"')
        self.assertEqual(overrides["cheevos_enable"], '"false"')
        self.assertEqual(overrides["rewind_enable"], '"false"')
        self.assertEqual(overrides["savestate_auto_load"], '"false"')

    def test_the_hotkeys_that_break_a_session_are_unbound(self):
        host = NetplayLaunch(HOST, "C", "pc", "x").runtime_overrides()
        client = NetplayLaunch(CLIENT, "C", "pc", "x").runtime_overrides()
        for overrides in (host, client):
            for key in ("input_pause_toggle", "input_toggle_fast_forward_btn", "input_rewind_axis",
                        "input_hold_slowmotion_mbtn"):
                self.assertEqual(overrides[key], '"nul"', key)
        self.assertNotIn("input_load_state", host)
        self.assertEqual(client["input_load_state"], '"nul"')
        self.assertEqual(client["input_load_state_btn"], '"nul"')

    def test_a_quote_or_line_break_cannot_reach_the_file(self):
        overrides = NetplayLaunch(HOST, 'A"B', 'pc"\nx = "1', "x").runtime_overrides()
        self.assertEqual(overrides["netplay_nickname"], '"pcx = 1"')


#: RetroArch 1.22.2's own lines, as they reach the launch log.
HOST_LOG = """\
[INFO] [Netplay] You have joined as player 1
[INFO] [Netplay] A netplay client has disconnected
[INFO] [Netplay] Ana has joined as player 2
[INFO] [Netplay] Ana has disconnected
"""


class LogWatcherTests(unittest.TestCase):
    def setUp(self):
        self._dir = TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.log = Path(self._dir.name) / "launch.log"
        self.log.write_text("", encoding="utf-8")

    def _append(self, text):
        with open(self.log, "a", encoding="utf-8") as handle:
            handle.write(text)

    def test_the_host_ignores_a_hangup_before_anyone_joined(self):
        watcher = NetplayLogWatcher(str(self.log), HOST)
        self._append(HOST_LOG)
        self.assertEqual(watcher.poll(), [JOINED, PEER_LEFT])
        self.assertTrue(watcher.joined)
        self.assertEqual(watcher.poll(), [])

    def test_the_host_sees_a_player_leave_and_a_failed_start(self):
        watcher = NetplayLogWatcher(str(self.log), HOST)
        self._append("[Netplay] Failed to initialize netplay\n")
        self.assertEqual(watcher.poll(), [CONNECT_FAILED])
        self._append("[Netplay] Bob has joined as player 2\n[Netplay] Player 2 has left the game\n")
        self.assertEqual(watcher.poll(), [JOINED, PEER_LEFT])
        self._append("[Netplay] Something else\n")
        self.assertEqual(watcher.poll(), [])

    def test_the_host_stops_a_player_the_check_did_not_let_in(self):
        watcher = NetplayLogWatcher(str(self.log), HOST, peer_nick="Ana")
        self._append("[INFO] [Netplay] Mallory has joined as player 2\n")
        self.assertEqual(watcher.poll(), [INTRUDER])
        self.assertFalse(watcher.joined)

    def test_the_host_lets_the_checked_player_in(self):
        watcher = NetplayLogWatcher(str(self.log), HOST, peer_nick=" Ana\x07")
        self._append(HOST_LOG)
        self.assertEqual(watcher.poll(), [JOINED, PEER_LEFT])

    def test_a_player_renamed_for_sharing_the_hosts_name_is_still_the_player(self):
        # RetroArch's select_nickname: "steamdeck" joining "steamdeck" is
        # "steamdeck (2)"; a long name is cut so the whole fits 31 bytes.
        watcher = NetplayLogWatcher(str(self.log), HOST, peer_nick="steamdeck")
        self._append("[Netplay] steamdeck (2) has joined as player 2\n")
        self.assertEqual(watcher.poll(), [JOINED])
        long = "x" * netplay.NICK_MAX
        self.assertTrue(netplay.same_player(long[:27] + " (2)", long))
        self.assertFalse(netplay.same_player("x" * 5 + " (2)", long))
        self.assertFalse(netplay.same_player("mallory (2)", "steamdeck"))
        self.assertFalse(netplay.same_player("mallory", "steamdeck"))

    def test_the_client(self):
        watcher = NetplayLogWatcher(str(self.log), CLIENT)
        self._append("[Netplay] Incorrect password\n[Netplay] Failed to connect to host\n")
        self.assertEqual(watcher.poll(), [WRONG_PASSWORD, CONNECT_FAILED])
        self._append("[Netplay] Netplay disconnected\n")
        self.assertEqual(watcher.poll(), [CONNECT_FAILED])
        self._append("[Netplay] You have joined as player 2\n[Netplay] Ana has joined as player 1\n")
        self.assertEqual(watcher.poll(), [JOINED])
        self._append("[Netplay] Netplay disconnected\n")
        self.assertEqual(watcher.poll(), [PEER_LEFT])

    def test_a_half_written_line_waits_for_its_end(self):
        watcher = NetplayLogWatcher(str(self.log), CLIENT)
        self._append("[Netplay] You have joined as pl")
        self.assertEqual(watcher.poll(), [])
        self._append("ayer 2\n")
        self.assertEqual(watcher.poll(), [JOINED])

    def test_no_log_is_no_event(self):
        self.assertEqual(NetplayLogWatcher(str(self.log) + ".missing", HOST).poll(), [])
        self.assertEqual(NetplayLogWatcher(None, HOST).poll(), [])


if __name__ == "__main__":
    unittest.main()
