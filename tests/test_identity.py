"""Which known dump is a file? No-Intro and Redump by checksum (issue 1211).

Every test builds a tiny dump list of its own from synthetic files: nothing
is downloaded, and no real DAT is involved.
"""

import hashlib
import json
import os
import sqlite3
import unittest
import zipfile
import zlib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from openemux.core import hasher, identity, rom_files


def crc(data):
    return format(zlib.crc32(data) & 0xFFFFFFFF, "08X")


def sha1(data):
    return hashlib.sha1(data).hexdigest().upper()


def build_index(path, dumps, meta=None):
    """Write a dump list at ``path``. ``dumps``: ``(system, name, source,
    [file bytes...], extra)`` with ``extra`` the region, languages, revision
    and game key; a file given as a tuple is ``(size, crc, sha1)`` itself."""
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.executescript(identity.SCHEMA)
    rows = {"format": identity.FORMAT_VERSION, "version": "v1"}
    rows.update(meta or {})
    conn.executemany("INSERT INTO meta VALUES (?, ?)", [(k, v) for k, v in rows.items() if v is not None])
    for dump_id, (system, name, source, files, extra) in enumerate(dumps, start=1):
        conn.execute(
            "INSERT INTO dumps VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (dump_id, system, name, extra[3], extra[0], extra[1], extra[2], source, len(files)),
        )
        for data in files:
            size, file_crc, file_sha1 = data if isinstance(data, tuple) else (len(data), crc(data), sha1(data))
            conn.execute("INSERT INTO files VALUES (?, ?, ?, ?)", (dump_id, size, file_crc, file_sha1))
    conn.commit()
    conn.close()
    return path


BODY = bytes(range(256)) * 64
TRACK1 = b"\x01" * 2352 * 3
TRACK2 = b"\x02" * 2352 * 2
SMB = ("FC", "Super Mario Bros. (World) (Rev 1)", identity.SOURCE_NO_INTRO, [BODY],
       ("World", "", "Rev 1", "super mario bros."))
DISC = ("PS", "Game (Europe) (En,Fr,De)", identity.SOURCE_REDUMP, [TRACK1, TRACK2],
        ("Europe", "En, Fr, De", "", "game"))


class _Case(unittest.TestCase):
    def setUp(self):
        hasher.forget_rom_digests()
        self.addCleanup(hasher.forget_rom_digests)
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.db = build_index(self.tmp / "index" / "identity.db", [SMB, DISC])
        self.index = identity.IdentityIndex(self.db, shipped_zip=self.tmp / "none.zip")
        # A store of its own, never the shared one of the default path.
        self.cache = identity.IdentityCache(rom_files.RomFileStore(self.tmp / "rom_files.json"))
        self.addCleanup(rom_files.forget_stores)
        self.identifier = identity.Identifier(self.index, self.cache)

    def file(self, name, data):
        path = self.tmp / name
        path.write_bytes(data)
        return path

    def cue(self, name, *tracks):
        lines = "".join(f'FILE "{track}" BINARY\n  TRACK 01 MODE2/2352\n' for track in tracks)
        path = self.tmp / name
        path.write_text(lines)
        return path

    def disc(self, name="Game.cue"):
        self.file("t1.bin", TRACK1)
        self.file("t2.bin", TRACK2)
        return self.cue(name, "t1.bin", "t2.bin")


class IndexTests(_Case):
    def test_a_folder_named_with_uri_characters_still_opens(self):
        # "#" and "%41" mean something in a URI; the list is read all the
        # same, and nothing is created beside its folder (issue 1435).
        parent = self.tmp / "parent"
        db = build_index(parent / "My #1 games" / "a%41b" / "identity.db", [SMB])
        index = identity.IdentityIndex(db, shipped_zip=self.tmp / "none.zip")
        self.assertEqual(index.version(), "v1")
        self.assertEqual(os.listdir(parent), ["My #1 games"])
        self.assertEqual(os.listdir(parent / "My #1 games"), ["a%41b"])

    def test_extracts_the_shipped_list(self):
        shipped = self.tmp / "identity.db.zip"
        with zipfile.ZipFile(shipped, "w") as archive:
            archive.write(self.db, identity.DB_FILENAME)
        index = identity.IdentityIndex(self.tmp / "out" / "identity.db", shipped_zip=shipped)
        self.assertEqual(index.version(), "v1")
        self.assertTrue((self.tmp / "out" / "identity.db").exists())
        # Already extracted and not older: read as it is.
        index.reload()
        self.assertTrue(index.available())

    def test_a_newer_shipped_list_replaces_the_extracted_one(self):
        out = build_index(self.tmp / "out" / "identity.db", [SMB], meta={"version": "old"})
        os.utime(out, (1, 1))
        shipped = self.tmp / "identity.db.zip"
        with zipfile.ZipFile(shipped, "w") as archive:
            archive.write(self.db, identity.DB_FILENAME)
        self.assertEqual(identity.IdentityIndex(out, shipped_zip=shipped).version(), "v1")

    def test_a_new_list_is_seen_whatever_its_mtime(self):
        # Flatpak installs every file with an mtime of 0: the shipped list is
        # told apart by its contents, not by its date.
        index = identity.IdentityIndex(self.tmp / "out" / "identity.db", shipped_zip=self.tmp / "identity.db.zip")
        old = build_index(self.tmp / "old.db", [SMB], meta={"version": "old"})
        with zipfile.ZipFile(index.shipped_zip, "w") as archive:
            archive.write(old, identity.DB_FILENAME)
        self.assertEqual(index.version(), "old")
        index.shipped_zip.unlink()
        with zipfile.ZipFile(index.shipped_zip, "w") as archive:
            archive.write(self.db, identity.DB_FILENAME)
        os.utime(index.shipped_zip, (0, 0))
        index.reload()
        self.assertEqual(index.version(), "v1")

    def test_the_same_list_is_not_extracted_again(self):
        shipped = self.tmp / "identity.db.zip"
        with zipfile.ZipFile(shipped, "w") as archive:
            archive.write(self.db, identity.DB_FILENAME)
        index = identity.IdentityIndex(self.tmp / "out" / "identity.db", shipped_zip=shipped)
        self.assertTrue(index.available())
        index.reload()
        with patch.object(identity.shutil, "copyfileobj", side_effect=AssertionError("extracted again")):
            self.assertEqual(index.version(), "v1")

    def test_a_shipped_zip_without_the_list_keeps_the_extracted_one(self):
        shipped = self.tmp / "identity.db.zip"
        with zipfile.ZipFile(shipped, "w") as archive:
            archive.writestr("other.txt", "nothing")
        self.assertEqual(identity.IdentityIndex(self.db, shipped_zip=shipped).version(), "v1")

    def test_no_list_at_all(self):
        index = identity.IdentityIndex(self.tmp / "nothing.db", shipped_zip=self.tmp / "none.zip")
        self.assertEqual(index.version(), "")
        self.assertFalse(index.available())
        self.assertEqual(index.query("SELECT 1"), [])

    def test_a_broken_shipped_zip_is_no_list(self):
        shipped = self.file("identity.db.zip", b"not a zip")
        index = identity.IdentityIndex(self.tmp / "out" / "identity.db", shipped_zip=shipped)
        self.assertFalse(index.available())
        self.assertEqual(list((self.tmp / "out").iterdir()), [])

    def test_an_extraction_cut_short_leaves_no_temporary_file(self):
        shipped = self.tmp / "identity.db.zip"
        with zipfile.ZipFile(shipped, "w") as archive:
            archive.write(self.db, identity.DB_FILENAME)
        index = identity.IdentityIndex(self.tmp / "out" / "identity.db", shipped_zip=shipped)
        with patch.object(identity.shutil, "copyfileobj", side_effect=OSError("disk full")):
            self.assertFalse(index.available())
        self.assertEqual(list((self.tmp / "out").iterdir()), [])

    def test_the_default_place(self):
        with patch.object(identity, "store_path", return_value=self.tmp / "store"):
            index = identity.IdentityIndex()
        self.assertEqual(index.db_path, self.tmp / "store" / identity.DB_FILENAME)
        self.assertEqual(index.shipped_zip, identity.DEFAULT_SHIPPED_ZIP)

    def test_a_corrupt_list_is_no_list(self):
        bad = self.file("bad.db", b"garbage" * 100)
        self.assertFalse(identity.IdentityIndex(bad, shipped_zip=self.tmp / "none.zip").available())

    def test_another_format_is_not_read(self):
        other = build_index(self.tmp / "other.db", [SMB], meta={"format": "99"})
        self.assertFalse(identity.IdentityIndex(other, shipped_zip=self.tmp / "none.zip").available())

    def test_a_list_without_a_version_is_still_one(self):
        bare = build_index(self.tmp / "bare.db", [SMB], meta={"version": None})
        self.assertEqual(identity.IdentityIndex(bare, shipped_zip=self.tmp / "none.zip").version(), "unversioned")

    def test_a_failing_query_answers_nothing(self):
        self.assertTrue(self.index.available())
        self.assertEqual(self.index.query("SELECT nope FROM nowhere"), [])

    def test_an_unknown_dump_id(self):
        self.assertEqual(self.index.describe(999).status, identity.UNKNOWN)


class CacheTests(_Case):
    def test_round_trip(self):
        self.cache.put("/roms/a.gb", {"stamp": "1:2", "kind": "none"})
        again = identity.IdentityCache(rom_files.RomFileStore(self.cache.store_file))
        self.assertEqual(again.get("/roms/a.gb"), {"stamp": "1:2", "kind": "none"})

    def test_bad_entries_are_dropped(self):
        self.cache.store_file.write_text(json.dumps({
            "/a": {"identity": {"stamp": "1", "kind": "file", "hashes": []}},
            "/b": {"identity": {"stamp": "1", "kind": "what"}},
            "/c": {"identity": {"kind": "none"}},
            "/d": {"identity": "text"},
        }))
        again = identity.IdentityCache(rom_files.RomFileStore(self.cache.store_file))
        self.assertEqual([path for path in ("/a", "/b", "/c", "/d") if again.get(path)], ["/a"])

    def test_the_store_is_shared_by_path(self):
        with patch.object(rom_files, "store_path", return_value=self.tmp / "default.json"):
            cache = identity.IdentityCache()
            self.assertEqual(cache.store_file, self.tmp / "default.json")
            self.assertIs(identity.IdentityCache(self.tmp / "default.json").files, cache.files)

    def test_a_failed_save_is_not_fatal(self):
        with patch.object(rom_files, "atomic_write_text", side_effect=OSError("full")):
            self.cache.put("/a", {"stamp": "1", "kind": "none"})
        self.assertEqual(self.cache.get("/a")["kind"], "none")

    def test_follows_renames_and_deletions(self):
        self.cache.put("/a", {"stamp": "1", "kind": "none"})
        self.cache.mark_filled("/a")
        self.cache.mark_filled("/missing")
        self.cache.repath("/a", "/b")
        self.cache.repath("/missing", "/c")
        self.assertIsNone(self.cache.get("/a"))
        self.assertTrue(self.cache.get("/b")["filled"])
        self.cache.forget("/b")
        self.cache.forget("/b")
        self.assertIsNone(self.cache.get("/b"))

    def test_an_unusable_entry_is_not_marked(self):
        self.cache.files.put("/a", rom_files.IDENTITY, {"stamp": "1", "kind": "bogus"})
        self.cache.mark_filled("/a")
        self.assertNotIn("filled", self.cache.files.get("/a", rom_files.IDENTITY))

    def test_marked_filled_without_a_save(self):
        self.cache.put("/a", {"stamp": "1", "kind": "none"}, save=False)
        self.cache.mark_filled("/a", save=False)
        self.assertFalse(self.cache.store_file.exists())
        self.assertTrue(self.cache.get("/a")["filled"])


class CartridgeTests(_Case):
    def test_a_headered_nes_file_is_verified(self):
        rom = self.file("smb.nes", b"NES\x1a" + bytes(12) + BODY)
        answer = self.identifier.identify(rom, "FC", [".nes"])
        self.assertEqual(
            answer,
            identity.Identification(identity.VERIFIED, SMB[1], "World", "", "Rev 1",
                                    identity.SOURCE_NO_INTRO, "super mario bros."),
        )

    def test_a_headerless_one_too(self):
        rom = self.file("smb.nes", BODY)
        self.assertEqual(self.identifier.identify(rom, "FC").status, identity.VERIFIED)

    def test_a_zipped_one_too(self):
        archive = self.tmp / "smb.zip"
        with zipfile.ZipFile(archive, "w") as handle:
            handle.writestr("Super Mario Bros.nes", b"NES\x1a" + bytes(12) + BODY)
        self.assertEqual(self.identifier.identify(archive, "FC", [".nes"]).status, identity.VERIFIED)

    def test_another_console_does_not_match(self):
        rom = self.file("smb.gb", BODY)
        self.assertEqual(self.identifier.identify(rom, "GB").status, identity.UNKNOWN)

    def test_a_modified_file_is_not_recognized(self):
        rom = self.file("hack.nes", BODY[:-1] + b"!")
        self.assertEqual(self.identifier.identify(rom, "FC").status, identity.UNKNOWN)

    def test_a_crc_collision_is_caught_by_the_sha1(self):
        db = build_index(self.tmp / "collide.db", [
            ("GB", "Fake (World)", identity.SOURCE_NO_INTRO, [(len(BODY), crc(BODY), "0" * 40)], ("", "", "", "fake")),
        ])
        identifier = identity.Identifier(identity.IdentityIndex(db, self.tmp / "none.zip"), self.cache)
        rom = self.file("game.gb", BODY)
        self.assertEqual(identifier.identify(rom, "GB").status, identity.UNKNOWN)

    def test_a_list_without_sha1_matches_on_crc_and_size(self):
        db = build_index(self.tmp / "crc.db", [
            ("GB", "Plain (World)", identity.SOURCE_NO_INTRO, [(len(BODY), crc(BODY), None)], ("World", "", "", "plain")),
        ])
        identifier = identity.Identifier(identity.IdentityIndex(db, self.tmp / "none.zip"), self.cache)
        self.assertEqual(identifier.identify(self.file("game.gb", BODY), "GB").name, "Plain (World)")

    def test_an_unreadable_archive_is_not_checked(self):
        archive = self.file("empty.zip", b"")
        with zipfile.ZipFile(archive, "w") as handle:
            handle.writestr("readme.txt", b"x")
        self.assertEqual(self.identifier.identify(archive, "FC", [".nes"]).status, identity.NOT_CHECKED)


class DiscTests(_Case):
    def test_every_track_matches(self):
        answer = self.identifier.identify(self.disc(), "PS")
        self.assertEqual((answer.status, answer.name, answer.languages), (identity.VERIFIED, DISC[1], "En, Fr, De"))

    def test_tracks_in_another_order_still_match(self):
        self.file("t1.bin", TRACK1)
        self.file("t2.bin", TRACK2)
        cue = self.cue("Swapped.cue", "t2.bin", "t1.bin")
        self.assertEqual(self.identifier.identify(cue, "PS").status, identity.VERIFIED)

    def test_a_missing_track_is_not_recognized(self):
        self.file("t1.bin", TRACK1)
        cue = self.cue("Game.cue", "t1.bin", "t2.bin")
        self.assertEqual(self.identifier.identify(cue, "PS").status, identity.UNKNOWN)

    def test_a_changed_track_is_not_recognized(self):
        self.file("t1.bin", TRACK1)
        self.file("t2.bin", b"\x03" * len(TRACK2))
        cue = self.cue("Game.cue", "t1.bin", "t2.bin")
        self.assertEqual(self.identifier.identify(cue, "PS").status, identity.UNKNOWN)

    def test_a_first_track_with_another_sha1_is_not_recognized(self):
        db = build_index(self.tmp / "disc.db", [
            ("PS", "Other (USA)", identity.SOURCE_REDUMP,
             [(len(TRACK1), crc(TRACK1), "0" * 40), TRACK2], ("USA", "", "", "other")),
        ])
        identifier = identity.Identifier(identity.IdentityIndex(db, self.tmp / "none.zip"), self.cache)
        self.assertEqual(identifier.identify(self.disc(), "PS").status, identity.UNKNOWN)

    def test_a_sheet_naming_nothing_is_not_recognized(self):
        cue = self.file("Empty.cue", b"REM nothing\n")
        self.assertEqual(self.identifier.identify(cue, "PS").status, identity.UNKNOWN)

    def test_a_single_image_is_a_one_track_dump(self):
        db = build_index(self.tmp / "iso.db", [
            ("PSP", "Portable (USA)", identity.SOURCE_REDUMP, [BODY], ("USA", "", "", "portable")),
        ])
        identifier = identity.Identifier(identity.IdentityIndex(db, self.tmp / "none.zip"), self.cache)
        self.assertEqual(identifier.identify(self.file("game.iso", BODY), "PSP").status, identity.VERIFIED)

    def test_an_m3u_is_verified_when_each_disc_is(self):
        self.disc("Disc 1.cue")
        self.file("Disc 2.iso", BODY)
        db = build_index(self.tmp / "set.db", [
            DISC, ("PS", "Game (Europe) (Disc 2)", identity.SOURCE_REDUMP, [BODY], ("Europe", "", "", "game")),
        ])
        identifier = identity.Identifier(identity.IdentityIndex(db, self.tmp / "none.zip"), self.cache)
        playlist = self.tmp / "Game.m3u"
        playlist.write_text("Disc 1.cue\nDisc 2.iso\n")
        self.assertEqual(identifier.identify(playlist, "PS").name, DISC[1])
        # One disc unknown: the set is not verified.
        playlist.write_text("Disc 1.cue\nDisc 2.iso\n")
        self.file("Disc 2.iso", BODY + b"!")
        self.assertEqual(identifier.identify(playlist, "PS").status, identity.UNKNOWN)

    def test_an_m3u_of_compressed_or_missing_discs_is_not_checked(self):
        playlist = self.tmp / "Game.m3u"
        for listed in ("Disc 1.chd\n", "Gone.cue\n", ""):
            with self.subTest(listed=listed):
                if listed.startswith("Disc"):
                    self.file("Disc 1.chd", b"chd")
                playlist.write_text(listed + "# a comment\n" * bool(listed))
                os.utime(playlist, ns=(len(listed), len(listed)))
                answer = self.identifier.identify(playlist, "PS")
                self.assertEqual(answer.status, identity.NOT_CHECKED if listed else identity.UNKNOWN)


class WhatIsReadTests(_Case):
    def test_compressed_images_are_never_read(self):
        chd = self.file("game.chd", b"MComprHD")
        with patch.object(identity, "read_entry", side_effect=AssertionError("read")):
            self.assertEqual(self.identifier.identify(chd, "PS").status, identity.NOT_CHECKED)
            self.assertFalse(self.identifier.needs_reading(chd, "PS"))
        self.assertTrue(identity.is_compressed(Path("x.RVZ")))

    def test_arcade_is_not_identified_here(self):
        rom = self.file("sf2.zip", b"zip")
        self.assertIsNone(self.identifier.identify(rom, "ARCADE"))
        self.assertFalse(self.identifier.needs_reading(rom, "ARCADE"))
        self.assertFalse(identity.Identifier.applies_to(""))

    def test_a_console_the_list_has_nothing_for_is_never_read(self):
        # Issue 1392: it could only end in "Not recognized".
        rom = self.file("game.3ds", b"rom")
        with patch.object(identity, "read_entry", side_effect=AssertionError("read")):
            self.assertIsNone(self.identifier.identify(rom, "N3DS"))
            self.assertFalse(self.identifier.needs_reading(rom, "N3DS"))

    def test_without_a_list_nothing_is_read(self):
        identifier = identity.Identifier(identity.IdentityIndex(self.tmp / "no.db", self.tmp / "none.zip"), self.cache)
        rom = self.file("smb.nes", BODY)
        with patch.object(identity, "read_entry", side_effect=AssertionError("read")):
            self.assertEqual(identifier.identify(rom, "FC").status, identity.NOT_CHECKED)
        self.assertFalse(identifier.available())

    def test_read_once_and_kept_while_the_file_stays(self):
        rom = self.file("smb.nes", BODY)
        self.assertTrue(self.identifier.needs_reading(rom, "FC"))
        self.identifier.identify(rom, "FC")
        self.assertFalse(self.identifier.needs_reading(rom, "FC"))
        fresh = identity.Identifier(self.index, identity.IdentityCache(rom_files.RomFileStore(self.cache.store_file)))
        with patch.object(identity, "read_entry", side_effect=AssertionError("read")):
            self.assertEqual(fresh.identify(rom, "FC").status, identity.VERIFIED)
        rom.write_bytes(BODY + b"!")
        self.assertTrue(fresh.needs_reading(rom, "FC"))
        self.assertEqual(fresh.identify(rom, "FC").status, identity.UNKNOWN)

    def test_a_changed_track_is_read_again(self):
        cue = self.disc()
        self.identifier.identify(cue, "PS")
        self.assertFalse(self.identifier.needs_reading(cue, "PS"))
        (self.tmp / "t2.bin").write_bytes(TRACK2 + b"!")
        self.assertTrue(self.identifier.needs_reading(cue, "PS"))

    def test_without_reading_an_unread_file_is_pending(self):
        rom = self.file("smb.nes", BODY)
        self.assertEqual(self.identifier.identify(rom, "FC", read=False).status, identity.PENDING)
        self.assertEqual(self.identifier.identify(self.tmp / "gone.nes", "FC").status, identity.PENDING)
        self.assertFalse(self.identifier.needs_reading(self.tmp / "gone.nes", "FC"))

    def test_a_read_limit_skips_big_files(self):
        cue = self.disc()
        self.assertEqual(self.identifier.identify(cue, "PS", read_limit=100).status, identity.PENDING)
        self.assertEqual(self.identifier.identify(cue, "PS", read_limit=10**9).status, identity.VERIFIED)
        self.assertEqual(identity._read_size(self.tmp / "gone.bin"), 0)

    def test_a_new_list_rematches_without_reading(self):
        rom = self.file("smb.nes", BODY)
        self.assertEqual(self.identifier.identify(rom, "FC").status, identity.VERIFIED)
        build_index(self.tmp / "new.db", [], meta={"version": "v2"}).replace(self.db)
        self.index.reload()
        with patch.object(identity, "read_entry", side_effect=AssertionError("read")):
            self.assertEqual(self.identifier.identify(rom, "FC").status, identity.UNKNOWN)

    def test_the_answer_is_remembered(self):
        rom = self.file("smb.nes", BODY)
        first = self.identifier.identify(rom, "FC")
        with patch.object(identity, "match_entry", side_effect=AssertionError("matched")):
            self.assertEqual(self.identifier.identify(rom, "FC"), first)
            self.assertEqual(self.identifier.cached_answer(rom), first)


class CachedAnswerTests(_Case):
    def test_reads_nothing(self):
        rom = self.file("smb.nes", BODY)
        self.assertIsNone(self.identifier.cached_answer(rom))
        self.identifier.entry(rom, "FC")
        self.identifier._answers.clear()
        with patch.object(identity, "read_entry", side_effect=AssertionError("read")):
            self.assertEqual(self.identifier.cached_answer(rom).status, identity.VERIFIED)

    def test_not_checked_without_a_list_or_for_a_compressed_file(self):
        self.cache.put(self.tmp / "game.chd", {"stamp": "1", "kind": "none", "system": "PS"})
        self.assertEqual(self.identifier.cached_answer(self.tmp / "game.chd").status, identity.NOT_CHECKED)
        self.cache.put(self.tmp / "game.gb", {"stamp": "1", "kind": "file", "hashes": [], "system": "GB"})
        identifier = identity.Identifier(identity.IdentityIndex(self.tmp / "no.db", self.tmp / "none.zip"), self.cache)
        self.assertEqual(identifier.cached_answer(self.tmp / "game.gb").status, identity.NOT_CHECKED)

    def test_an_entry_without_a_console_is_nothing(self):
        self.cache.put(self.tmp / "old.gb", {"stamp": "1", "kind": "none"})
        self.assertIsNone(self.identifier.cached_answer(self.tmp / "old.gb"))


class FilledAndFollowingTests(_Case):
    def test_filled_survives_a_new_read(self):
        rom = self.file("smb.nes", BODY)
        self.identifier.entry(rom, "FC")
        self.assertFalse(self.identifier.is_filled(rom))
        self.identifier.mark_filled(rom)
        rom.write_bytes(BODY + b"!")
        self.identifier.entry(rom, "FC")
        self.assertTrue(self.identifier.is_filled(rom))

    def test_rename_and_delete(self):
        rom = self.file("smb.nes", BODY)
        self.identifier.identify(rom, "FC")
        moved = rom.with_name("moved.nes")
        rom.rename(moved)
        self.identifier.repath(rom, moved)
        self.assertEqual(self.identifier.cached_answer(moved).status, identity.VERIFIED)
        self.identifier.forget(moved)
        self.assertIsNone(self.identifier.cached_answer(moved))


class MetadataFieldsTests(unittest.TestCase):
    def test_only_a_verified_dump_gives_fields(self):
        verified = identity.Identification(identity.VERIFIED, "G (USA) (Rev 1)", "USA", "", "Rev 1", "no-intro", "g")
        self.assertEqual(identity.metadata_fields(verified), {"region": "USA", "version": "Rev 1"})
        self.assertEqual(identity.metadata_fields(identity._answer(identity.UNKNOWN)), {})
        self.assertEqual(identity.metadata_fields(None), {})


class KnownAnswerTests(_Case):
    """What the main thread may ask: no list opened, no file read (issue 1272)."""

    def test_the_version_is_known_only_once_loaded(self):
        self.assertIsNone(self.index.loaded_version())
        self.assertEqual(self.index.version(), "v1")
        self.assertEqual(self.index.loaded_version(), "v1")
        self.index.reload()
        self.assertIsNone(self.index.loaded_version())

    def test_the_version_is_asked_without_waiting_for_an_extraction(self):
        # version() holds the lock for as long as the extraction takes.
        self.assertEqual(self.index.version(), "v1")
        with self.index._lock:
            self.assertEqual(self.index.loaded_version(), "v1")

    def test_nothing_before_the_list_is_loaded(self):
        rom = self.file("smb.nes", BODY)
        self.cache.put(rom, {"stamp": identity._stamp(rom), "kind": "none", "system": "FC"})
        self.assertIsNone(self.identifier.known_answer(rom, "FC"))

    def test_the_answer_a_match_left(self):
        rom = self.file("smb.nes", BODY)
        self.assertEqual(self.identifier.identify(rom, "FC").status, identity.VERIFIED)
        with patch.object(self.index, "query", side_effect=AssertionError("queried")), \
                patch.object(identity, "read_entry", side_effect=AssertionError("read")):
            self.assertEqual(self.identifier.known_answer(rom).name, SMB[1])
            self.assertEqual(self.identifier.known_answer(rom, "FC").status, identity.VERIFIED)

    def test_read_but_not_matched_since(self):
        rom = self.file("smb.nes", BODY)
        self.identifier.entry(rom, "FC")
        self.assertIsNone(self.identifier.known_answer(rom))
        self.index.version()
        self.assertIsNone(self.identifier.known_answer(rom))
        self.assertIsNone(self.identifier.known_answer(self.tmp / "never.nes", "FC"))

    def test_not_identified_here(self):
        self.index.version()
        self.assertIsNone(self.identifier.known_answer(self.tmp / "game.zip", "MAME"))
        self.assertIsNone(self.identifier.known_answer(self.tmp / "unknown.bin"))

    def test_not_checked_without_a_list_or_for_a_compressed_image(self):
        self.index.version()
        self.assertEqual(self.identifier.known_answer(self.tmp / "game.chd", "PS").status, identity.NOT_CHECKED)
        bare = identity.Identifier(identity.IdentityIndex(self.tmp / "no.db", self.tmp / "none.zip"), self.cache)
        bare.index.version()
        self.assertEqual(bare.known_answer(self.tmp / "smb.nes", "FC").status, identity.NOT_CHECKED)

    def test_a_rename_keeps_the_answer(self):
        rom = self.file("smb.nes", BODY)
        self.identifier.identify(rom, "FC")
        moved = self.tmp / "moved.nes"
        rom.rename(moved)
        self.identifier.repath(rom, moved)
        self.assertEqual(self.identifier.known_answer(moved).status, identity.VERIFIED)
        self.assertIsNone(self.identifier.known_answer(rom))
        self.identifier.repath(self.tmp / "never.nes", self.tmp / "still-never.nes")
        self.assertIsNone(self.identifier.known_answer(self.tmp / "still-never.nes"))


class SharedTests(unittest.TestCase):
    def tearDown(self):
        identity.reset_shared_identifier()
        rom_files.forget_stores()

    def test_one_shared_identifier(self):
        identity.reset_shared_identifier()
        nowhere = lambda name: Path("/nonexistent") / name  # noqa: E731
        with patch.object(identity, "store_path", side_effect=nowhere), \
                patch.object(rom_files, "store_path", side_effect=nowhere):
            first = identity.shared_identifier()
        self.assertIs(identity.shared_identifier(), first)
        mine = identity.Identifier(first.index, first.cache)
        identity.reset_shared_identifier(mine)
        self.assertIs(identity.shared_identifier(), mine)


if __name__ == "__main__":
    unittest.main()
