"""Steam artwork from SteamGridDB (issue 1164).

The API is never called: a fake opener answers. No real key appears anywhere.
"""

import io
import json
import shutil
import stat
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from openemux.core import steamgriddb as sgdb
from openemux.core.steamgriddb import AuthError, Client, Image, KeyStore, Result, Unavailable
from tests.platform_marks import posix_only

FAKE_KEY = "test-key-not-real"


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _Opener:
    """Answers by URL fragment; records every request."""

    def __init__(self, routes=None):
        self.routes = dict(routes or {})
        self.requests = []

    def __call__(self, request, timeout=None):
        self.requests.append(request)
        url = request.full_url
        for fragment, answer in self.routes.items():
            if fragment in url:
                if isinstance(answer, BaseException):
                    raise answer
                if isinstance(answer, bytes):
                    return _Response(answer)
                return _Response(json.dumps(answer).encode())
        raise AssertionError(f"unexpected request: {url}")


def _http_error(code):
    return urllib.error.HTTPError("https://x", code, "no", {}, None)


def _ok(data):
    return {"success": True, "data": data}


class KeyStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.store = KeyStore(self.tmp / "steamgriddb.config")

    def test_the_key_is_kept_and_cleared(self):
        self.assertEqual(self.store.get(), "")
        self.assertEqual(self.store.set(f"  {FAKE_KEY} "), FAKE_KEY)
        self.assertEqual(KeyStore(self.store.path).get(), FAKE_KEY)
        self.store.set("")
        self.assertEqual(self.store.get(), "")

    @posix_only("the 0o600 permission bits")
    def test_the_key_is_kept_owner_only(self):
        self.store.set(FAKE_KEY)
        self.assertEqual(stat.S_IMODE(self.store.path.stat().st_mode), 0o600)

    def test_a_damaged_file_is_kept_aside(self):
        for text in ("[]", "{bad"):
            self.store.path.write_text(text)
            with mock.patch.object(sgdb, "quarantine_state_file") as quarantine:
                self.assertEqual(self.store.get(), "")
            quarantine.assert_called_once()


class MatchingTests(unittest.TestCase):
    def test_names_compare_without_case_accents_or_punctuation(self):
        self.assertEqual(sgdb.normalize("Pokémon: Red_Version!"), "pokemon red version")
        self.assertEqual(sgdb.normalize(None), "")

    def test_the_year_comes_out_of_any_date(self):
        self.assertEqual(sgdb.year_of(1994), 1994)
        self.assertEqual(sgdb.year_of("1994-03-19"), 1994)
        self.assertEqual(sgdb.year_of(764294400), 1994)
        self.assertIsNone(sgdb.year_of("someday"))
        self.assertIsNone(sgdb.year_of(None))
        self.assertIsNone(sgdb.year_of(""))
        self.assertIsNone(sgdb.year_of(True))
        self.assertIsNone(sgdb.year_of(10 ** 20))

    def test_a_year_tells_a_shared_name_apart(self):
        results = [Result(1, "Tetris", 1984), Result(2, "Tetris", 1989), Result(3, "Tetris DX", 1998)]
        self.assertEqual(sgdb.match(results, "TETRIS", 1989).id, 2)
        self.assertIsNone(sgdb.match(results, "Tetris", 2001))
        self.assertIsNone(sgdb.match(results, "Tetris"))
        self.assertEqual(sgdb.match(results, "Tetris DX").id, 3)
        self.assertIn("Tetris", repr(results[0]))

    def test_the_one_game_of_that_name_with_no_year_still_matches(self):
        # SteamGridDB often has no release date for a game.
        self.assertEqual(sgdb.match([Result(4, "Battletoads")], "Battletoads", 1991).id, 4)
        self.assertIsNone(sgdb.match([Result(4, "Battletoads"), Result(5, "Battletoads")], "Battletoads", 1991))
        self.assertIsNone(sgdb.match([Result(4, "Battletoads", 1994)], "Battletoads", 1991))

    def test_an_image_prints_its_url(self):
        image = Image(1, "https://cdn/x.png")
        self.assertEqual(image.thumb, "https://cdn/x.png")
        self.assertIn("x.png", repr(image))


class ClientTests(unittest.TestCase):
    def test_search_sends_the_key_and_reads_the_years(self):
        opener = _Opener({"/search/autocomplete/Super%20Metroid": _ok([
            {"id": 1, "name": "Super Metroid", "release_date": 764294400, "verified": True},
            {"id": None, "name": "skipped"},
            "junk",
        ])})
        results = Client(FAKE_KEY, opener).search(" Super Metroid ")
        self.assertEqual([(r.id, r.year, r.verified) for r in results], [(1, 1994, True)])
        self.assertEqual(opener.requests[0].get_header("Authorization"), f"Bearer {FAKE_KEY}")
        self.assertEqual(Client(FAKE_KEY, opener).search("  "), [])

    def test_no_key_never_reaches_the_network(self):
        opener = _Opener()
        with self.assertRaises(AuthError):
            Client("", opener).search("x")
        self.assertEqual(opener.requests, [])

    def test_a_refused_key_and_a_down_service_are_told_apart(self):
        for error, raised in ((_http_error(401), AuthError), (_http_error(403), AuthError),
                              (_http_error(429), Unavailable), (_http_error(503), Unavailable),
                              (OSError("offline"), Unavailable)):
            with self.subTest(error=error), self.assertRaises(raised) as caught:
                Client(FAKE_KEY, _Opener({"search": error})).search("x")
            self.assertNotIn(FAKE_KEY, str(caught.exception))

    def test_a_404_is_nothing_found(self):
        self.assertEqual(Client(FAKE_KEY, _Opener({"search": _http_error(404)})).search("x"), [])

    def test_answers_that_make_no_sense_are_unavailable(self):
        for body in (b"not json", json.dumps({"success": False}).encode(), json.dumps([1]).encode()):
            with self.subTest(body=body), self.assertRaises(Unavailable):
                Client(FAKE_KEY, _Opener({"search": body})).search("x")
        self.assertEqual(Client(FAKE_KEY, _Opener({"search": {"success": True, "data": {}}})).search("x"), [])

    def test_check_key_is_one_search(self):
        opener = _Opener({"search": _ok([])})
        self.assertTrue(Client(FAKE_KEY, opener).check_key())
        self.assertEqual(len(opener.requests), 1)

    def test_images_ask_for_static_safe_pictures_and_drop_the_rest(self):
        opener = _Opener({"/heroes/game/7": _ok([
            {"id": 1, "url": "https://cdn/1.png", "thumb": "https://cdn/1t.jpg", "width": 1920, "height": 620,
             "mime": "image/png"},
            {"id": 2, "url": "https://cdn/2.png", "nsfw": True},
            {"id": 3},
            "junk",
        ])})
        images = Client(FAKE_KEY, opener).images("hero", 7)
        self.assertEqual([i.id for i in images], [1])
        url = opener.requests[0].full_url
        for part in ("types=static", "nsfw=false", "humor=false", "epilepsy=false", "dimensions=1920x620"):
            self.assertIn(part, url)

    def test_a_page_of_images_says_whether_there_are_more(self):
        # The picker loads a slot page by page (issue 1294); ``page`` counts from 0.
        rows = [{"id": n, "url": f"https://cdn/{n}.png"} for n in range(3)]
        opener = _Opener({"page=0": {"success": True, "total": 7, "data": rows},
                          "page=2": {"success": True, "total": 7, "data": rows[:1]}})
        client = Client(FAKE_KEY, opener)
        images, more = client.image_page("logo", 7, 0, limit=3)
        self.assertEqual(([i.id for i in images], more), ([0, 1, 2], True))
        self.assertIn("limit=3", opener.requests[0].full_url)
        self.assertEqual(client.image_page("logo", 7, 2, limit=3)[1], False)

    def test_without_a_total_a_full_page_means_there_may_be_more(self):
        rows = [{"id": n, "url": f"https://cdn/{n}.png"} for n in range(2)]
        opener = _Opener({"page=0": _ok(rows), "page=1": _ok(rows[:1]),
                          "page=2": {"success": True, "total": True, "data": "junk"}})
        client = Client(FAKE_KEY, opener)
        self.assertTrue(client.image_page("icon", 7, 0, limit=2)[1])
        self.assertFalse(client.image_page("icon", 7, 1, limit=2)[1])
        self.assertEqual(client.image_page("icon", 7, 2, limit=2), ([], False))

    def test_a_game_with_no_images_is_an_empty_last_page(self):
        opener = _Opener({"/grids/game/7": _http_error(404)})
        self.assertEqual(Client(FAKE_KEY, opener).image_page("wide", 7), ([], False))

    def test_a_thumbnail_gives_up_sooner_than_an_api_call(self):
        timeouts = []

        def opener(request, timeout=None):
            timeouts.append(timeout)
            return _Response(b"T")

        client = Client(FAKE_KEY, opener)
        image = Image(1, "https://cdn/1.png", "https://cdn/1t.png")
        self.assertEqual(client.thumbnail(image), b"T")
        client.fetch(image.url)
        self.assertEqual(timeouts, [sgdb.THUMB_TIMEOUT_SECONDS, sgdb.REQUEST_TIMEOUT_SECONDS])
        self.assertLess(sgdb.THUMB_TIMEOUT_SECONDS, sgdb.REQUEST_TIMEOUT_SECONDS)

    def test_images_are_downloaded_without_the_key(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        opener = _Opener({"a.jpeg": b"J", "b.gif?x=1": b"G", "c.webp": b"W", "gone": b""})
        client = Client(FAKE_KEY, opener)
        self.assertEqual(client.download("https://cdn/a.jpeg", tmp / "x").name, "x.jpg")
        self.assertEqual(client.download("https://cdn/b.gif?x=1", tmp / "y").name, "y.png")
        self.assertEqual(client.download("https://cdn/c.webp", tmp / "z").read_bytes(), b"W")
        self.assertIsNone(opener.requests[0].get_header("Authorization"))
        with self.assertRaises(Unavailable):
            client.fetch("https://cdn/gone")

    def test_only_https_images_are_fetched(self):
        # The URL comes from the API's answer: never a local file or another scheme.
        opener = _Opener()
        for url in ("file:///etc/passwd", "ftp://cdn/x.png", "http://cdn/x.png"):
            with self.subTest(url=url), self.assertRaises(Unavailable):
                Client(FAKE_KEY, opener).fetch(url)
        self.assertEqual(opener.requests, [])

    def test_a_connection_cut_mid_answer_is_unavailable(self):
        import http.client

        with self.assertRaises(Unavailable):
            Client(FAKE_KEY, _Opener({"search": http.client.IncompleteRead(b"")})).search("x")

    def test_the_real_opener_is_urllib(self):
        with mock.patch("urllib.request.urlopen", return_value=_Response(json.dumps(_ok([])).encode())) as urlopen:
            self.assertEqual(Client(FAKE_KEY).search("x"), [])
        urlopen.assert_called_once()


class CacheTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def test_the_cache_sits_in_the_console_folder(self):
        self.assertEqual(sgdb.cache_dir(self.tmp, "SFC").name, "steam")

    def test_kept_images_are_found_and_cleared(self):
        (self.tmp / "Game_hero.webp").write_bytes(b"x")
        (self.tmp / "Game_logo.png").write_bytes(b"x")
        self.assertEqual(set(sgdb.cached_art(self.tmp, "Game")), {"hero", "logo"})
        sgdb.clear_cached(self.tmp, "Game", ("hero",))
        self.assertEqual(set(sgdb.cached_art(self.tmp, "Game")), {"logo"})

    def test_a_stored_image_replaces_the_kept_one(self):
        (self.tmp / "steam").mkdir()
        (self.tmp / "steam" / "Game_hero.webp").write_bytes(b"old")
        client = Client(FAKE_KEY, _Opener({"new.png": b"new"}))
        written = sgdb.store_image(client, Image(1, "https://cdn/new.png"), self.tmp / "steam", "Game", "hero")
        self.assertEqual(sorted(p.name for p in (self.tmp / "steam").iterdir()), [written.name])


class FetchArtTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def opener(self, results=None):
        def images(endpoint):
            return _ok([{"id": 10, "url": f"https://cdn/{endpoint}10.png"},
                        {"id": 11, "url": f"https://cdn/{endpoint}11.png"}])

        return _Opener({
            "/search/": _ok(results if results is not None else [
                {"id": 5, "name": "Tetris", "release_date": 1989},
                {"id": 6, "name": "Tetris", "release_date": 1984},
            ]),
            "/grids/game/5": images("grid"),
            "/heroes/game/5": images("hero"),
            "/logos/game/5": _ok([]),
            "/icons/game/5": images("icon"),
            "cdn/": b"png",
        })

    def test_a_match_downloads_each_slot_and_remembers_the_choice(self):
        opener = self.opener()
        art, choice, status = sgdb.fetch_art(Client(FAKE_KEY, opener), "Tetris", 1989, self.tmp, "Tetris (W)")
        self.assertEqual(status, sgdb.FETCHED)
        self.assertEqual(set(art), {"wide", "hero", "icon"})
        self.assertEqual(choice, {"game": 5, "name": "Tetris", "images": {"wide": 10, "hero": 10, "icon": 10}})

    def test_with_everything_kept_nothing_is_asked(self):
        for slot in sgdb.DEFAULT_SLOTS:
            (self.tmp / f"G_{slot}.png").write_bytes(b"x")
        opener = _Opener()
        art, choice, status = sgdb.fetch_art(Client(FAKE_KEY, opener), "G", None, self.tmp, "G", {"game": 1})
        self.assertEqual((status, set(art), choice, opener.requests), (sgdb.CACHED, set(sgdb.DEFAULT_SLOTS), {"game": 1}, []))

    def test_no_match_keeps_what_is_there(self):
        (self.tmp / "G_hero.png").write_bytes(b"x")
        art, _choice, status = sgdb.fetch_art(Client(FAKE_KEY, self.opener()), "Tetris", None, self.tmp, "G")
        self.assertEqual((status, set(art)), (sgdb.NO_MATCH, {"hero"}))

    def test_a_remembered_game_and_image_are_used_again(self):
        opener = self.opener()
        choice = {"game": 5, "images": {"hero": 11}}
        art, choice, status = sgdb.fetch_art(Client(FAKE_KEY, opener), "x", None, self.tmp, "G", choice, ("hero",))
        self.assertEqual(choice["images"], {"hero": 11})
        self.assertNotIn("/search/", " ".join(r.full_url for r in opener.requests))
        self.assertTrue(any("hero11" in r.full_url for r in opener.requests))


if __name__ == "__main__":
    unittest.main()
