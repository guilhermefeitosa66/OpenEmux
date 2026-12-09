"""The shared test vectors of the play-together check (issue 1284).

``tests/fixtures/netplay/check_vectors.json`` holds whole host/joiner
transcripts, proofs, core identities and verdicts, written down for both apps:
the desktop replays them here against ``netplay_check``, and the Android app's
tests copy the same file. ``docs/NETPLAY_PROTOCOL.md`` is the prose.
"""

import json
import socket
import threading
import unittest
from pathlib import Path
from unittest import mock

from openemux.core import netplay, netplay_check
from openemux.core.netplay_check import CheckError, CheckServer, check_over, judge_offer, proof_for

VECTORS = json.loads(
    (Path(__file__).parent / "fixtures" / "netplay" / "check_vectors.json").read_text(encoding="utf-8")
)


def _peer(sock, lines, side, received):
    """Plays every line not from ``side``, and reads the ones that are, into ``received``."""
    line = netplay_check._Line(sock)
    for step in lines:
        try:
            if step["from"] == side:
                received.append(line.receive())
            else:
                line.send(step["message"])
        except (CheckError, OSError):
            return
    sock.close()


def _replay(case, transcript, side, run):
    """Runs ``run(socket)`` as ``side`` against the scripted other end."""
    mine, theirs = socket.socketpair()
    case.addCleanup(mine.close)
    case.addCleanup(theirs.close)
    received = []
    thread = threading.Thread(target=_peer, args=(theirs, transcript["lines"], side, received), daemon=True)
    thread.start()
    mine.settimeout(5)
    result = run(mine)
    thread.join(5)
    expected = [step["message"] for step in transcript["lines"] if step["from"] == side]
    case.assertEqual(received, expected, transcript["name"])
    return result


class TheFileTests(unittest.TestCase):
    def test_it_speaks_this_protocol_and_these_ports(self):
        self.assertEqual(VECTORS["protocol"], netplay_check.PROTOCOL)
        self.assertEqual(VECTORS["ports"], {"netplay": netplay.NETPLAY_PORT, "check": netplay.CHECK_PORT})

    def test_the_allowlist_is_the_apps(self):
        self.assertEqual({k: tuple(v) for k, v in VECTORS["allowed_cores"].items()}, netplay.ALLOWED_CORES)

    def test_every_transcript_is_replayed_from_some_side(self):
        for transcript in VECTORS["transcripts"]:
            self.assertTrue(set(transcript["sides"]) <= {"host", "joiner"}, transcript["name"])
            self.assertTrue(transcript["sides"], transcript["name"])


class ProofTests(unittest.TestCase):
    def test_every_proof(self):
        for vector in VECTORS["proofs"]:
            self.assertEqual(proof_for(vector["code"], vector["nonce"]), vector["proof"], vector["code"])


class CoreIdentityTests(unittest.TestCase):
    def test_every_filename_has_its_stem_and_consoles(self):
        for vector in VECTORS["core_ids"]:
            filename = vector["filename"]
            self.assertEqual(netplay.core_id_stem(filename), vector["stem"], filename)
            allowed = [console for console in netplay.ALLOWED_CORES if netplay.core_allowed(console, filename)]
            self.assertEqual(allowed, vector["allowed_on"], filename)


class HostSideTests(unittest.TestCase):
    """This computer hosts; the joiner's lines are the file's."""

    def test_every_transcript(self):
        for transcript in VECTORS["transcripts"]:
            if "host" not in transcript["sides"]:
                continue
            with self.subTest(transcript["name"]):
                reports, started = [], []

                def start_host(nick, transcript=transcript):
                    started.append(nick)
                    return transcript["host_start"]

                server = CheckServer(
                    transcript["offer"], transcript["code"], lambda status, nick: reports.append([status, nick]),
                    start_host, nonce=lambda transcript=transcript: transcript["nonce"],
                )
                server.failed_proofs = transcript["failed_proofs_before"]

                def run(sock, server=server):
                    try:
                        server.handle(netplay_check._Line(sock))
                    finally:
                        sock.close()

                _replay(self, transcript, "host", run)
                self.assertEqual(reports, transcript["host_reports"])
                self.assertEqual(server.failed_proofs, transcript["failed_proofs_after"])
                self.assertEqual(server.started, (transcript["joiner_result"] or {}).get("go") is not None)


class JoinerSideTests(unittest.TestCase):
    """This computer joins; the host's lines are the file's."""

    def test_every_transcript(self):
        for transcript in VECTORS["transcripts"]:
            if "joiner" not in transcript["sides"]:
                continue
            with self.subTest(transcript["name"]):
                judged = []

                def judge(offer, transcript=transcript):
                    judged.append(offer)
                    return transcript["joiner_status"]

                def run(sock, transcript=transcript, judge=judge):
                    try:
                        offer, go = check_over(sock, transcript["joiner_code"], judge, nick=transcript["joiner_nick"])
                    except CheckError as exc:
                        return {"error": exc.code}
                    self.assertEqual(offer, transcript["offer"])
                    return {"go": go}

                result = _replay(self, transcript, "joiner", run)
                self.assertEqual(result, transcript["joiner_result"])
                offered = any("offer" in step["message"] for step in transcript["lines"])
                self.assertEqual(judged, [transcript["offer"]] if offered else [])


class _Catalog:
    """The joiner's installed cores, by stem, so the vectors hold on every OS."""

    def __init__(self, installed):
        self.installed = installed

    def is_installed(self, filename):
        return netplay.core_id_stem(filename) in self.installed

    def identity_for(self, filename):
        core = self.installed[netplay.core_id_stem(filename)]
        return core["name"], core["version"]


class JudgingTests(unittest.TestCase):
    def test_every_verdict(self):
        for vector in VECTORS["judging"]:
            with self.subTest(vector["name"]):
                files = {rom["path"]: rom for rom in vector["library"]}
                roms = [{"name": rom["name"], "path": rom["path"], "console": "SFC"} for rom in vector["library"]]
                picked = next((rom for rom in roms if rom["path"] == vector["picked"]), None)

                def find(roms, sha256, size, title, files=files):
                    return netplay.find_matching_rom(
                        roms, sha256, size, title, digest=lambda path: files[path]["sha256"]
                    )

                with mock.patch.object(netplay.os.path, "getsize", lambda path, files=files: files[path]["size"]):
                    status, _rom = judge_offer(
                        vector["offer"], roms, _Catalog(vector["installed"]), find=find, picked=picked
                    )
                self.assertEqual(status, vector["expected"])


if __name__ == "__main__":
    unittest.main()
