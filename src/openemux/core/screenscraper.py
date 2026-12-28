"""ScreenScraper.fr API v2 client (the cover art and cartridge label source).

Why this exists
---------------
libretro's thumbnail repository only carries No-Intro-named box art. ScreenScraper
additionally carries the *cartridge label* ("support-texture") media, and matches
by ROM hash rather than by filename, so it resolves many ROMs libretro misses.

What the API actually requires (per https://www.screenscraper.fr/webapi2.php)
-----------------------------------------------------------------------------
* Base URL: ``https://api.screenscraper.fr/api2/``.
* Every request requires ``devid`` + ``devpassword`` (a *developer* account,
  granted by ScreenScraper staff on request) plus ``softname`` and ``output``.
  **Anonymous access is not possible** -- the docs are explicit that developer
  credentials are mandatory.
* ``ssid`` + ``sspassword`` are the *end user's* ScreenScraper account. They are
  technically optional, but without them a request runs on the developer's own
  quota, which is tiny. Each user is expected to supply their own account.
* Quotas are per-minute and per-day and scale with the user's contribution level
  (data or financial). HTTP 429 means the concurrent-thread limit was hit; HTTP
  430 means "your scrape quota is exceeded for today".
* The API may only be integrated into freely distributed applications.

Release builds embed the project's developer credentials at build time
(``core/embedded_credentials.py``), and a fresh install has this source on
(issue #455); the user may add their own account in Preferences for their own
quota. When anything is missing -- a source checkout with no ``.env`` -- or
fails, we return no candidates so the caller falls back to the next provider.
Nothing in here ever raises into the sync loop.
"""
import json
import logging
import re
import threading
import time
import urllib.parse
from pathlib import Path

from openemux.core import archives
from openemux.core.arcade import is_arcade
from openemux.core.hasher import rom_digests, rom_identity
from openemux.core.systems import get_supported_extensions, resolve_system_id

logger = logging.getLogger(__name__)

API_BASE = "https://api.screenscraper.fr/api2/"
JEU_INFOS_ENDPOINT = API_BASE + "jeuInfos.php"

SOFTNAME = "OpenEmux"

# The API punishes bursts (HTTP 429 = thread limit reached), so serialise calls
# and keep a conservative floor between them.
MIN_REQUEST_INTERVAL_SECONDS = 1.0

REQUEST_TIMEOUT_SECONDS = 15

# HTTP status codes the API uses for quota/throttling. 429 = too many
# simultaneous threads for this account, 430 = daily scrape quota exhausted.
QUOTA_STATUS_CODES = (429, 430)

# HTTP status codes that mean "this account may not ask": a bad login, a
# banned or unvalidated account, an outdated client.
REFUSED_STATUS_CODES = (401, 403, 426)

# What one request came back as. NOT_FOUND is the ordinary "no such game";
# the rest are reasons the API never answered the question at all.
STATUS_OK = "ok"
STATUS_NOT_FOUND = "not_found"
STATUS_REFUSED = "refused"
STATUS_QUOTA = "quota"
STATUS_UNREACHABLE = "unreachable"
STATUS_MALFORMED = "malformed"
STATUS_NO_CREDENTIALS = "no_credentials"

# The problems a sync reports to the user, from the one they can act on first.
PROBLEM_REFUSED = "refused"
PROBLEM_QUOTA = "quota"
PROBLEM_UNREACHABLE = "unreachable"
_PROBLEM_PRECEDENCE = (PROBLEM_REFUSED, PROBLEM_QUOTA, PROBLEM_UNREACHABLE)

# Many Game Boy libraries keep .gb and .gbc dumps in one folder (dual-mode
# carts), so a game ScreenScraper files under the other system gets one more
# try there before it counts as not found (issue #506).
_SIBLING_SYSTEMS = {"GB": "GBC", "GBC": "GB"}

# Parameters that must never reach a log line or an error message.
_SECRET_PARAMS = ("devpassword", "sspassword", "devid", "ssid")

# ScreenScraper `systemeid` values mapped onto OpenEmux canonical system ids
# (src/openemux/core/systems.py). Numbers come from ScreenScraper's
# systemesListe.php platform table.
SYSTEM_ID_MAP = {
    "MD": 1,
    "SMS": 2,
    "FC": 3,
    "SFC": 4,
    "GB": 9,
    "GBC": 10,
    "VB": 11,
    "GBA": 12,
    "GC": 13,
    "WII": 16,
    "N64": 14,
    "NDS": 15,
    "N3DS": 17,
    "S32X": 19,
    "MCD": 20,
    "GG": 21,
    "SATURN": 22,
    "DC": 23,
    "NGP": 25,
    "A2600": 26,
    "LYNX": 28,
    "PCE": 31,
    "A5200": 40,
    "A7800": 41,
    "WS": 45,
    "CV": 48,
    "PS": 57,
    "PS2": 58,
    "PSP": 61,
    "VECTREX": 102,
    "O2": 104,
    "FDS": 106,
    "SG1000": 109,
    "PCECD": 114,
    "INTV": 115,
    "POKEMINI": 211,
    # ScreenScraper's arcade system ("Mame"), where FinalBurn Neo sets are
    # found by their file name (issue 1142).
    "ARCADE": 75,
}

# ScreenScraper media `type` names, in preference order per OpenEmux art kind.
# "box-2D" is the flat 2D box scan.
#
# For the cartridge kind the only usable media is "support-texture": the label
# artwork alone, scanned flat, which is what a cartridge frame's `label-clip`
# slot expects. Its sibling "support-2D" is a photo of the *whole cartridge*
# (plastic shell included) and must not be used as a fallback -- compositing it
# into a frame yields a cartridge pasted inside a cartridge. Frames render a
# blank label when no art is found, which is the better degradation.
MEDIA_TYPES_BY_KIND = {
    "boxart": ("box-2D", "box-texture", "box-3D"),
    "cartridge_label": ("support-texture",),
}

DEFAULT_ART_KIND = "boxart"

# ScreenScraper region codes, most-preferred first. "wor" = world, "ss" =
# ScreenScraper's own generic/neutral entry.
DEFAULT_REGION_PRIORITY = ("wor", "us", "eu", "jp", "ss")

# Maps OpenEmux's libretro-style region names onto ScreenScraper region codes so
# the user's existing `region_priority` setting carries over.
_LIBRETRO_REGION_TO_SS = {
    "USA": "us",
    "WORLD": "wor",
    "EUROPE": "eu",
    "JAPAN": "jp",
}

_rate_limit_lock = threading.Lock()
_last_request_at = [0.0]


def throttle():
    """Serialise requests and keep MIN_REQUEST_INTERVAL_SECONDS between them.

    Public because the *media* downloads go to a ScreenScraper host too and
    used to skip this entirely: the API call for a ROM waited its second and
    then the image fetch that followed it did not (issue #220).
    """
    with _rate_limit_lock:
        elapsed = time.monotonic() - _last_request_at[0]
        wait = MIN_REQUEST_INTERVAL_SECONDS - elapsed
        if wait > 0:
            time.sleep(wait)
        _last_request_at[0] = time.monotonic()


#: Consecutive 429s before ScreenScraper is given up on for the rest of a run.
#: 429 means "too many simultaneous threads", which is transient -- the sync
#: already serialises API calls, so seeing it repeatedly means something else
#: is using the account, and asking faster will not help.
MAX_CONSECUTIVE_THROTTLES = 3


class ScreenScraperRun:
    """What the API said during one sync run: the quota latch and the report.

    **The latch.** Remembers that the API said it is done answering.

    Every quota answer used to cost the same as a successful one: the client
    logged the 429/430 and returned "no candidates" without remembering it, so
    after the daily quota ran out each remaining ROM still waited its second in
    the throttle and still spent a request (issue #220).

    430 (daily quota exhausted) closes the latch at once -- nothing later in
    the run can change that answer. 429 (thread limit) is transient and only
    closes it after MAX_CONSECUTIVE_THROTTLES in a row; a successful request
    forgets them.

    **The report.** Every request's outcome is noted, so the end of the sync
    can tell the user that ScreenScraper refused or never answered, instead
    of counting those ROMs as plain misses (issue #506).

    Thread-safe: the sync fans out across ROMs and they share one run.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._closed = False
        self._throttles = 0
        self._outcomes = set()

    @property
    def closed(self):
        with self._lock:
            return self._closed

    def note_status(self, status):
        """Record an HTTP status. Returns True when this closed the latch."""
        with self._lock:
            if self._closed:
                return False
            if status == 430:
                self._closed = True
                self._throttles = 0
                logger.warning(
                    "screenscraper giving up for this run: daily quota exhausted (status=430)"
                )
                return True
            if status == 429:
                self._throttles += 1
                if self._throttles >= MAX_CONSECUTIVE_THROTTLES:
                    self._closed = True
                    logger.warning(
                        "screenscraper giving up for this run: %d consecutive thread-limit"
                        " refusals (status=429)",
                        self._throttles,
                    )
                    return True
            return False

    def note_success(self):
        with self._lock:
            self._throttles = 0

    def note_outcome(self, status):
        """Record what one lookup came back as (a ``STATUS_*`` value)."""
        with self._lock:
            self._outcomes.add(status)

    def worst_problem(self, labels=False):
        """The ``PROBLEM_*`` to report for this run, or None.

        A run that only ever saw answers and "not found" has nothing to
        report. Missing developer credentials only count for a label pass:
        ScreenScraper is the only source of labels, while box art has others
        that may well have answered.
        """
        with self._lock:
            outcomes = set(self._outcomes)
            closed = self._closed
        problems = set()
        if STATUS_REFUSED in outcomes or (labels and STATUS_NO_CREDENTIALS in outcomes):
            problems.add(PROBLEM_REFUSED)
        if closed:
            problems.add(PROBLEM_QUOTA)
        if outcomes & {STATUS_UNREACHABLE, STATUS_MALFORMED}:
            problems.add(PROBLEM_UNREACHABLE)
        return worst_problem_of(problems)


# The name the latch was introduced under (issue #220).
QuotaLatch = ScreenScraperRun


def worst_problem_of(problems):
    """The most actionable of several ``PROBLEM_*`` values (Nones ignored)."""
    for problem in _PROBLEM_PRECEDENCE:
        if problem in problems:
            return problem
    return None


def redact(text):
    """Strip credential values out of a URL or message before logging it."""
    if text is None:
        return text
    result = str(text)
    for param in _SECRET_PARAMS:
        result = _redact_param(result, param)
    return result


def _redact_param(text, param):
    out = []
    index = 0
    needle = param + "="
    while True:
        found = text.find(needle, index)
        if found == -1:
            out.append(text[index:])
            return "".join(out)
        out.append(text[index:found])
        out.append(needle + "***")
        end = found + len(needle)
        while end < len(text) and text[end] not in "&#":
            end += 1
        index = end


def get_screenscraper_system_id(console):
    """Return the ScreenScraper `systemeid` for an OpenEmux console, or None."""
    return SYSTEM_ID_MAP.get(resolve_system_id(console))


def normalize_art_kind(value):
    if value in MEDIA_TYPES_BY_KIND:
        return value
    return DEFAULT_ART_KIND


def region_priority_for(region_priority=None):
    """Translate OpenEmux region names to ScreenScraper codes, keeping order."""
    if not region_priority:
        return list(DEFAULT_REGION_PRIORITY)
    codes = []
    for region in region_priority:
        code = _LIBRETRO_REGION_TO_SS.get(str(region).strip().upper())
        if code and code not in codes:
            codes.append(code)
    for code in DEFAULT_REGION_PRIORITY:
        if code not in codes:
            codes.append(code)
    return codes


def compute_md5(rom_path, chunk_size=65536):
    """MD5 of a ROM file as an uppercase hex string, or None if unreadable."""
    try:
        return rom_digests(rom_path, chunk_size)[1]
    except OSError as exc:
        logger.debug("screenscraper md5 unavailable: error=%s", exc)
        return None


def compute_crc(rom_path):
    """CRC32 of a ROM file as an uppercase hex string, or None if unreadable."""
    try:
        return rom_digests(rom_path)[0]
    except OSError as exc:
        logger.debug("screenscraper crc unavailable: error=%s", exc)
        return None


class ScreenScraperCredentials:
    """Credentials bundle. Never logged; `__repr__` is deliberately opaque."""

    def __init__(self, devid="", devpassword="", user="", password=""):
        self.devid = (devid or "").strip()
        self.devpassword = (devpassword or "").strip()
        self.user = (user or "").strip()
        self.password = password or ""

    def is_usable(self):
        """The API rejects every request without developer credentials."""
        return bool(self.devid and self.devpassword)

    def __repr__(self):
        return "<ScreenScraperCredentials devid=*** ssid=*** (redacted)>"

    __str__ = __repr__


def build_jeu_infos_url(
    credentials,
    systemeid,
    rom_name,
    crc=None,
    md5=None,
    rom_size=None,
    romtype="rom",
    game_id=None,
):
    """Build the jeuInfos.php query URL. Returns None without credentials.

    ``game_id`` asks for one game by ScreenScraper's own id (``gameid``,
    issue 1217): nothing about the ROM is sent then, as webapi2 documents.
    """
    if credentials is None or not credentials.is_usable():
        return None

    params = [
        ("devid", credentials.devid),
        ("devpassword", credentials.devpassword),
        ("softname", SOFTNAME),
        ("output", "json"),
    ]
    if credentials.user:
        params.append(("ssid", credentials.user))
        params.append(("sspassword", credentials.password))
    if game_id:
        params.append(("gameid", str(game_id)))
        return JEU_INFOS_ENDPOINT + "?" + urllib.parse.urlencode(params)
    if systemeid is not None:
        params.append(("systemeid", str(systemeid)))
    params.append(("romtype", romtype))
    if rom_name:
        params.append(("romnom", rom_name))
    if crc:
        params.append(("crc", crc))
    if md5:
        params.append(("md5", md5))
    if rom_size:
        params.append(("romtaille", str(rom_size)))

    return JEU_INFOS_ENDPOINT + "?" + urllib.parse.urlencode(params)


def _media_entries(payload):
    """Pull response.jeu.medias out of a decoded payload, defensively."""
    if not isinstance(payload, dict):
        return []
    response = payload.get("response")
    if not isinstance(response, dict):
        return []
    jeu = response.get("jeu")
    if not isinstance(jeu, dict):
        return []
    medias = jeu.get("medias")
    if not isinstance(medias, list):
        return []
    return [entry for entry in medias if isinstance(entry, dict)]


def parse_media_urls(payload, art_kind=DEFAULT_ART_KIND, region_priority=None):
    """Select media URLs for `art_kind`, ordered by region preference.

    Returns an empty list for any malformed / empty / error payload.
    """
    entries = _media_entries(payload)
    if not entries:
        return []

    wanted_types = MEDIA_TYPES_BY_KIND[normalize_art_kind(art_kind)]
    regions = region_priority_for(region_priority)

    def region_rank(entry):
        region = str(entry.get("region") or "").strip().lower()
        if region in regions:
            return regions.index(region)
        # Region-less entries sort just after the known regions, unknown last.
        return len(regions) if not region else len(regions) + 1

    urls = []
    for media_type in wanted_types:
        matching = [
            entry
            for entry in entries
            if str(entry.get("type") or "").strip().lower() == media_type.lower()
        ]
        matching.sort(key=region_rank)
        for entry in matching:
            url = str(entry.get("url") or "").strip()
            if url and url not in urls:
                urls.append(url)
    return urls


def _fetch_json(url, opener=None, quota=None):
    """GET `url` and decode JSON: ``(payload, status)``.

    ``payload`` is None on any failure; ``status`` is the ``STATUS_*`` saying
    which one, so a refusal is not mistaken for a game without art.
    """
    # Imported here, not at module scope: urllib.request brings http.client
    # and ssl with it -- ~13 ms of every launch -- and this is the only
    # thing in the module that speaks HTTP (issue #364).
    import urllib.error
    import urllib.request

    throttle()
    try:
        open_url = opener or urllib.request.urlopen
        # url is always built by build_jeu_infos_url against a fixed https host.
        with open_url(url, timeout=REQUEST_TIMEOUT_SECONDS) as resp:  # nosec B310
            raw = resp.read()
    except urllib.error.HTTPError as exc:
        if exc.code in QUOTA_STATUS_CODES:
            logger.warning(
                "screenscraper quota/throttle: status=%s (see webapi2.php: 429 thread limit, 430 daily quota)",
                exc.code,
            )
            if quota is not None:
                quota.note_status(exc.code)
            return None, STATUS_QUOTA
        logger.info("screenscraper http_error: status=%s", exc.code)
        if exc.code == 404:
            return None, STATUS_NOT_FOUND
        if exc.code in REFUSED_STATUS_CODES:
            return None, STATUS_REFUSED
        # 423 (API closed), 5xx and anything unexpected: no answer either way.
        return None, STATUS_UNREACHABLE
    except Exception as exc:  # noqa: BLE001 - never escape into the sync loop
        logger.warning("screenscraper request_error: error=%s", redact(exc))
        return None, STATUS_UNREACHABLE

    if quota is not None:
        quota.note_success()

    if isinstance(raw, bytes):
        text = raw.decode("utf-8", errors="replace")
    else:
        text = str(raw)

    try:
        return json.loads(text), STATUS_OK
    except (ValueError, TypeError) as exc:
        # The API returns plain-text error bodies (e.g. quota messages) with a
        # 200 status in some cases; treat those as "no result".
        logger.info("screenscraper malformed_json: error=%s", redact(exc))
        return None, STATUS_MALFORMED


def _ask(url, opener, quota):
    """Fetch one jeuInfos URL and note its outcome on the run."""
    payload, status = _fetch_json(url, opener=opener, quota=quota)
    if quota is not None:
        quota.note_outcome(status)
    return payload, status


def fetch_game(
    credentials,
    console,
    rom_name,
    rom_path=None,
    opener=None,
    quota=None,
    by_checksum=True,
    game_id=None,
):
    """Ask jeuInfos.php about one ROM: ``(payload, status)``. Never raises.

    ``payload`` is None whenever there is no answer, with ``status`` saying
    why (``STATUS_NO_CREDENTIALS`` and ``STATUS_QUOTA`` included, for a call
    that never went out).

    With ``rom_path`` and ``by_checksum`` the ROM is identified by its
    content -- for a ``.zip``, the ROM inside it (issue #506) -- and
    ``romnom`` is that file's name with its extension, as webapi2 documents
    it. Without ``by_checksum`` only the name is sent: the metadata lookup's
    second try (issue 1024). A Game Boy or Game Boy Color ROM not found
    under its own system is asked for once under the other.

    ``quota`` is the ScreenScraperRun shared by one run. Once its latch is
    closed this returns immediately -- no hash, no throttle wait, no
    request -- which is the difference between a library finishing after the
    quota runs out and one spending a second per remaining ROM to be told the
    same thing again. Every request's outcome is noted on it for the report.
    """
    if credentials is None or not credentials.is_usable():
        logger.debug("screenscraper skipped: credentials not configured")
        if quota is not None:
            quota.note_outcome(STATUS_NO_CREDENTIALS)
        return None, STATUS_NO_CREDENTIALS

    if quota is not None and quota.closed:
        logger.debug("screenscraper skipped: quota exhausted earlier in this run")
        return None, STATUS_QUOTA

    systemeid = get_screenscraper_system_id(console)
    if systemeid is None:
        logger.info("screenscraper unmapped_console: console=%s", console)
        return None, STATUS_NOT_FOUND

    query = {"rom_name": rom_name}
    if game_id:
        # The game is known already (issue 1217): no hash, one request.
        query = {"rom_name": rom_name, "game_id": game_id}
    elif rom_path and is_arcade(resolve_system_id(console)):
        # An arcade set is known by its file name (issue 1142): the zip's
        # checksum matches nothing, and opening it would read megabytes for it.
        query = {"rom_name": Path(rom_path).name}
    elif rom_path and not by_checksum and not archives.is_archive(Path(rom_path)):
        # By name only: a plain file's name is all it needs, and reading a
        # disc image again just to throw the checksums away is minutes of I/O.
        query = {"rom_name": Path(rom_path).name}
    elif rom_path:
        identity = rom_identity(rom_path, get_supported_extensions(console))
        query = {"rom_name": identity.file_name or rom_name}
        if by_checksum:
            query.update(crc=identity.crc32, md5=identity.md5, rom_size=identity.size)

    url = build_jeu_infos_url(credentials=credentials, systemeid=systemeid, **query)
    if not url:
        return None, STATUS_NO_CREDENTIALS
    logger.info(
        "screenscraper lookup: console=%s systemeid=%s rom=%s url=%s",
        console,
        systemeid,
        rom_name,
        redact(url),
    )
    payload, status = _ask(url, opener, quota)

    sibling = _SIBLING_SYSTEMS.get(resolve_system_id(console))
    if status == STATUS_NOT_FOUND and sibling and not game_id and not (quota is not None and quota.closed):
        logger.info("screenscraper sibling_retry: console=%s sibling=%s", console, sibling)
        url = build_jeu_infos_url(
            credentials=credentials, systemeid=SYSTEM_ID_MAP[sibling], **query
        )
        logger.info(
            "screenscraper lookup: console=%s systemeid=%s rom=%s url=%s",
            console,
            SYSTEM_ID_MAP[sibling],
            rom_name,
            redact(url),
        )
        payload, status = _ask(url, opener, quota)
    return payload, status


def lookup_media_urls(
    credentials,
    console,
    rom_name,
    rom_path=None,
    art_kind=DEFAULT_ART_KIND,
    region_priority=None,
    opener=None,
    quota=None,
):
    """Look a ROM up and return candidate media URLs. Never raises.

    Returns [] whenever the source is unusable: no credentials, unmapped
    console, HTTP/quota error, malformed JSON, or no matching media. See
    :func:`fetch_game` for how the ROM is identified.
    """
    payload, _status = fetch_game(
        credentials, console, rom_name, rom_path=rom_path, opener=opener, quota=quota
    )
    if payload is None:
        return []

    urls = parse_media_urls(payload, art_kind=art_kind, region_priority=region_priority)
    logger.info(
        "screenscraper result: console=%s rom=%s art_kind=%s candidates=%d",
        console,
        rom_name,
        normalize_art_kind(art_kind),
        len(urls),
    )
    return urls


# -- game metadata (issue 1024) ---------------------------------------------

#: ScreenScraper region codes spelled the way a person writes them.
REGION_NAMES = {
    "wor": "World",
    "us": "USA",
    "eu": "Europe",
    "jp": "Japan",
    "fr": "France",
    "de": "Germany",
    "sp": "Spain",
    "it": "Italy",
    "uk": "United Kingdom",
    "br": "Brazil",
    "kr": "Korea",
    "cn": "China",
    "tw": "Taiwan",
    "au": "Australia",
    "ca": "Canada",
    "nl": "Netherlands",
    "se": "Sweden",
    "asi": "Asia",
}

#: The No-Intro tags of a file name that say which revision it is:
#: "(Rev 1)", "(Rev A)", "(v1.1)".
_VERSION_TAG_RE = re.compile(r"\((Rev [0-9A-Z]+|v\d+(?:\.\d+)*[a-z]?)\)", re.IGNORECASE)


def _text(value):
    """The ``text`` of a ``{"id", "text"}`` node, or a plain string, stripped."""
    if isinstance(value, dict):
        value = value.get("text")
    if isinstance(value, (str, int, float)) and not isinstance(value, bool):
        return str(value).strip()
    return ""


def _by_region(entries, regions):
    """The ``text`` of a ``[{"region", "text"}]`` list in region preference."""
    if not isinstance(entries, list):
        return ""
    ranked = []
    for entry in entries:
        if not isinstance(entry, dict) or not _text(entry):
            continue
        region = str(entry.get("region") or "").strip().lower()
        rank = regions.index(region) if region in regions else len(regions)
        ranked.append((rank, _text(entry)))
    ranked.sort(key=lambda item: item[0])
    return ranked[0][1] if ranked else ""


def _english_name(node):
    """The English name of a genre/family node (``noms``), else the first."""
    if not isinstance(node, dict):
        return ""
    names = [n for n in node.get("noms") or [] if isinstance(n, dict) and _text(n)]
    for name in names:
        if str(name.get("langue") or "").lower() == "en":
            return _text(name)
    return _text(names[0]) if names else ""


def _principal(nodes):
    """The node flagged ``principale`` in a list, else the first one."""
    nodes = [n for n in nodes if isinstance(n, dict)] if isinstance(nodes, list) else []
    for node in nodes:
        if str(node.get("principale") or "") == "1":
            return node
    return nodes[0] if nodes else None


def _matched_rom(jeu):
    """The ROM ScreenScraper matched: ``jeu.rom``, else the first of ``roms``."""
    rom = jeu.get("rom")
    if isinstance(rom, dict):
        return rom
    roms = jeu.get("roms")
    if isinstance(roms, list):
        for rom in roms:
            if isinstance(rom, dict):
                return rom
    return {}


def _list_field(node, key):
    """A ``{"<key>": [...]}`` list of strings joined by ", "."""
    values = node.get(key) if isinstance(node, dict) else None
    if not isinstance(values, list):
        return []
    return [str(v).strip() for v in values if isinstance(v, (str, int)) and str(v).strip()]


def parse_game_metadata(payload, region_priority=None):
    """The metadata fields a jeuInfos answer carries, by our field keys.

    Only what the answer actually holds comes back; anything malformed is
    skipped rather than raised. Keys are those of
    :data:`openemux.core.game_metadata.FIELDS`, plus ``title`` (the name
    ScreenScraper uses, shown but never put over the user's display name).
    """
    if not isinstance(payload, dict):
        return {}
    response = payload.get("response")
    jeu = response.get("jeu") if isinstance(response, dict) else None
    if not isinstance(jeu, dict):
        return {}
    regions = region_priority_for(region_priority)
    rom = _matched_rom(jeu)
    fields = {
        "title": _by_region(jeu.get("noms"), regions),
        "developer": _text(jeu.get("developpeur")),
        "publisher": _text(jeu.get("editeur")),
        "players": _text(jeu.get("joueurs")),
        "release_date": _by_region(jeu.get("dates"), regions),
        "genre": _english_name(_principal(jeu.get("genres"))),
        "series": _english_name(_principal(jeu.get("familles"))),
        "product_code": _text(rom.get("romserial")),
    }
    rom_regions = rom.get("regions")
    names = _list_field(rom_regions, "regions_en") or [
        REGION_NAMES.get(code.lower(), code.upper())
        for code in _list_field(rom_regions, "regions_shortname")
    ]
    fields["region"] = ", ".join(names)
    languages = _list_field(rom.get("langues"), "langues_shortname")
    fields["languages"] = ", ".join(code.capitalize() for code in languages)
    tag = _VERSION_TAG_RE.search(_text(rom.get("romfilename")))
    fields["version"] = tag.group(1) if tag else ""
    # ScreenScraper flags a hack's ROM (issue 1086): its version is the
    # hack's, which the lookup then keeps in Hack version.
    fields["rom_hack"] = "1" if str(rom.get("hack") or "") == "1" else ""
    return {key: value for key, value in fields.items() if value}


def parse_game_id(payload):
    """ScreenScraper's id of the game a jeuInfos answer is about, or ""."""
    if not isinstance(payload, dict):
        return ""
    response = payload.get("response")
    jeu = response.get("jeu") if isinstance(response, dict) else None
    if not isinstance(jeu, dict):
        return ""
    value = str(jeu.get("id") or "").strip()
    return value if value.isdigit() else ""


def lookup_game(
    credentials,
    console,
    rom_name,
    rom_path=None,
    region_priority=None,
    opener=None,
    quota=None,
    game_id=None,
):
    """Look a game up for its metadata: ``(fields, by, status, game_id)``.
    Never raises.

    By ScreenScraper's own id first when one is known (issue 1217), then by
    checksum; only when ScreenScraper says it does not know that ROM, once
    more by name alone (issue 1024). ``by`` is ``"id"``, ``"checksum"`` or
    ``"name"`` for whichever answered, None when none did; ``status`` is the
    last request's ``STATUS_*``; ``game_id`` the id of the game found ("").
    """
    # An arcade set is asked for by its file name alone (fetch_game sends no
    # checksum for one), so a second, identical try would only spend quota.
    by_checksum_first = rom_path and not is_arcade(resolve_system_id(console))
    attempts = (("checksum", True), ("name", False)) if by_checksum_first else (("name", False),)
    if game_id:
        attempts = (("id", True),) + attempts
    status = STATUS_NOT_FOUND
    for by, by_checksum in attempts:
        payload, status = fetch_game(
            credentials,
            console,
            rom_name,
            rom_path=rom_path,
            opener=opener,
            quota=quota,
            by_checksum=by_checksum,
            game_id=game_id if by == "id" else None,
        )
        if payload is not None:
            fields = parse_game_metadata(payload, region_priority=region_priority)
            logger.info(
                "screenscraper metadata: console=%s rom=%s by=%s fields=%d",
                console,
                rom_name,
                by,
                len(fields),
            )
            return fields, by, status, parse_game_id(payload)
        if status != STATUS_NOT_FOUND:
            break
    return {}, None, status, ""


def lookup_game_metadata(
    credentials,
    console,
    rom_name,
    rom_path=None,
    region_priority=None,
    opener=None,
    quota=None,
):
    """:func:`lookup_game` without the id: ``(fields, by, status)``."""
    fields, by, status, _game_id = lookup_game(
        credentials,
        console,
        rom_name,
        rom_path=rom_path,
        region_priority=region_priority,
        opener=opener,
        quota=quota,
    )
    return fields, by, status
