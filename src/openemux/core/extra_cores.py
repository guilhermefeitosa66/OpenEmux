"""Optional cores OpenEmux builds itself and downloads on request (issue 1025).

PokeDaisy's libretro cores are not on the RetroArch buildbot, and OpenEmux
does not download binaries from a third-party site: a core is code RetroArch
runs on the user's machine. So they are built from PokeDaisy's source in our
own repository, ``openemux-cores``, and published there as GitHub releases
with a ``manifest.json`` naming each core's SHA-256.

This module is the app's side of that:

* :data:`EXTRA_CORES`, what exists and which consoles each core runs. They are
  never in a console's ``runtime_core_candidates``, so Automatic, the first
  boot and the core repair never fetch them; only a user choosing one does.
* :class:`ExtraCoreInstaller`, which reads the manifest, downloads a core and
  its ``.info``, checks both against the manifest and only then moves them
  into the core directory; and which, at start-up, brings an installed core
  up to date when the manifest names a different build.

Inside Flatpak nothing is downloaded, as for every other core: RetroArch's
Flatpak manages its own cores, and OpenEmux does not write binaries into it.
"""

import hashlib
import json
import logging
import os
import tempfile
import threading
from pathlib import Path

from openemux.core.atomic_write import atomic_write_text
from openemux.core.check_schedule import OPTIONAL_CORES, RateLimited, retry_after_seconds
from openemux.core.paths import is_running_in_flatpak, store_path
from openemux.core.platform import BUILDBOT_OS, CORE_SUFFIX, MACHINE, core_stem
from openemux.core.state_recovery import quarantine_state_file

logger = logging.getLogger(__name__)

#: Where the releases live. ``latest`` always serves the newest build's
#: manifest; the manifest names the release each core is downloaded from.
CORES_REPOSITORY = "https://github.com/guilhermefeitosa66/openemux-cores"
MANIFEST_URL = CORES_REPOSITORY + "/releases/latest/download/manifest.json"
ASSET_URL = CORES_REPOSITORY + "/releases/download/{release}/{asset}"

#: The manifest layout this app reads; a newer one is refused, not guessed at.
MANIFEST_SCHEMA = 1

#: PokeDaisy's attribution, verbatim: its licence's section 7(b) term binds
#: this exact text wherever the cores are credited.
POKEDAISY_ATTRIBUTION = "Based on PokeDaisy by Lidor Itzhari - https://github.com/lidor30/pokedaisy"
POKEDAISY_URL = "https://github.com/lidor30/pokedaisy"

#: Every optional core, spelled ``.so`` like the catalogs in ``systems.py``:
#: the platform's extension is put on at lookup time.
EXTRA_CORES = {
    "pokedaisy_gbc_libretro.so": {
        "name": "PokeDaisy (Game Boy, Game Boy Color)",
        "consoles": ("GB", "GBC"),
    },
    "pokedaisy_gba_libretro.so": {
        "name": "PokeDaisy (Game Boy Advance)",
        "consoles": ("GBA",),
    },
    "pokedaisy_ds_libretro.so": {
        "name": "PokeDaisy (Nintendo DS)",
        "consoles": ("NDS",),
    },
}

#: The outcomes of :meth:`ExtraCoreInstaller.install`.
READY = "ready"
FAILED = "failed"
MISMATCH = "mismatch"
CANCELLED = "cancelled"
UNAVAILABLE = "unavailable"

DOWNLOAD_CHUNK_BYTES = 256 * 1024

# One lock per core, shared by every installer in the process.
_INSTALL_LOCKS = {}
_INSTALL_LOCKS_GUARD = threading.Lock()


def _entry(filename):
    if not filename:
        return None
    return EXTRA_CORES.get(core_stem(filename) + ".so")


def is_extra_core(filename):
    """Whether ``filename`` (either extension) is one of :data:`EXTRA_CORES`."""
    return _entry(filename) is not None


def extra_core_name(filename):
    """The core's name for a picker, or ``""`` for a core that is not ours."""
    entry = _entry(filename)
    return entry["name"] if entry else ""


def extra_cores_for_console(console):
    """The optional cores that run ``console``, with this platform's extension."""
    return [
        core_stem(name) + CORE_SUFFIX
        for name, entry in EXTRA_CORES.items()
        if console in entry["consoles"]
    ]


class ManifestError(Exception):
    """The manifest could not be read, or does not say what this app needs."""


def parse_manifest(raw):
    """Check a manifest's shape and return it, or raise :class:`ManifestError`."""
    try:
        data = json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise ManifestError(f"not JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ManifestError("not an object")
    if data.get("schema") != MANIFEST_SCHEMA:
        raise ManifestError(f"schema {data.get('schema')!r}, expected {MANIFEST_SCHEMA}")
    if not isinstance(data.get("release"), str) or not data["release"]:
        raise ManifestError("no release")
    if not isinstance(data.get("cores"), list) or not isinstance(data.get("info"), dict):
        raise ManifestError("no cores")
    return data


class ExtraCoreInstaller:
    """Download, verify and install the optional cores.

    ``opener`` stands in for ``urllib.request.urlopen`` in tests; ``core_dir``
    is where the buildbot's cores go too (the updater's), so the launcher and
    the pickers find these the same way.
    """

    def __init__(self, config_manager, core_dir, record_file=None, opener=None, schedule=None):
        self.config_manager = config_manager
        #: The online-check record (issue 1423): the weekly start-up check and
        #: any Retry-After GitHub asked for. None: no record, as in most tests.
        self.schedule = schedule
        self.core_dir = Path(core_dir)
        self.record_file = Path(record_file) if record_file is not None else store_path("extra_cores")
        self._opener = opener
        settings = config_manager.get_retroarch_updater_settings()
        self.enabled = bool(settings.get("enabled", True))
        try:
            self.timeout = max(5, int(settings.get("request_timeout_sec", 30)))
        except (TypeError, ValueError):
            # A hand-edited config must not keep the window from opening.
            self.timeout = 30

    # -- network -------------------------------------------------------------
    def _open(self, url):
        if self._opener is not None:
            return self._opener(url, timeout=self.timeout)
        import urllib.request

        request = urllib.request.Request(url, headers={"User-Agent": "OpenEmux"})
        return urllib.request.urlopen(request, timeout=self.timeout)  # nosec B310 - fixed https URL

    def available(self):
        """Whether this install may download cores at all."""
        return self.enabled and not is_running_in_flatpak()

    def fetch_manifest(self):
        """The latest release's manifest; raises :class:`ManifestError`.

        Not while GitHub's ``Retry-After`` holds, even for a download the
        player asked for; a 429 that carries one is recorded (issue 1423).
        """
        if self.schedule is not None:
            try:
                self.schedule.ensure_allowed(OPTIONAL_CORES)
            except RateLimited as exc:
                raise ManifestError(str(exc)) from exc
        try:
            with self._open(MANIFEST_URL) as response:
                raw = response.read()
        except Exception as exc:
            if self.schedule is not None and retry_after_seconds(exc):
                self.schedule.record(OPTIONAL_CORES, error=exc)
            raise ManifestError(f"download failed: {exc}") from exc
        return parse_manifest(raw)

    @staticmethod
    def entry_for(manifest, filename):
        """The manifest's entry for ``filename`` on this OS and CPU, or ``None``."""
        stem = core_stem(filename)
        for core in manifest["cores"]:
            if (
                isinstance(core, dict)
                and core.get("core") == stem
                and core.get("os") == BUILDBOT_OS
                and core.get("arch") == MACHINE
                and core.get("asset")
                and core.get("sha256")
            ):
                return core
        return None

    def _download(self, url, target, expected, cancel_event):
        """Fetch ``url`` beside ``target`` when its SHA-256 is ``expected``.

        Returns ``(state, staged)``: ``READY`` with the path of a verified file
        that is not yet under the name RetroArch loads, or ``MISMATCH`` /
        ``CANCELLED`` with ``None``. The staged name is unique, so two
        downloads of the same core (a pick and a launch) never write the same
        file. A transport error raises; nothing is left behind either way.
        """
        target.parent.mkdir(parents=True, exist_ok=True)
        handle_fd, staged = tempfile.mkstemp(prefix=target.name + ".", suffix=".part", dir=target.parent)
        staged = Path(staged)
        digest = hashlib.sha256()
        keep = False
        try:
            # The descriptor is wrapped first, so a request that fails still
            # closes it: Windows cannot delete a file that is held open.
            with os.fdopen(handle_fd, "wb") as handle, self._open(url) as response:
                while True:
                    if cancel_event is not None and cancel_event.is_set():
                        return CANCELLED, None
                    block = response.read(DOWNLOAD_CHUNK_BYTES)
                    if not block:
                        break
                    digest.update(block)
                    handle.write(block)
            if digest.hexdigest() != str(expected).lower():
                logger.warning("%s: SHA-256 %s, the manifest says %s", url, digest.hexdigest(), expected)
                return MISMATCH, None
            keep = True
            return READY, staged
        finally:
            if not keep:
                staged.unlink(missing_ok=True)

    # -- install -------------------------------------------------------------
    def install(self, filename, on_progress=None, cancel_event=None, manifest=None):
        """Install ``filename``: one of the outcomes at the top of this module.

        One install of a given core at a time, whoever asks (a picker, a
        launch, the start-up update): the second waits and finds it done.
        """
        if not is_extra_core(filename):
            return FAILED
        if not self.available():
            return UNAVAILABLE
        stem = core_stem(filename)
        with _INSTALL_LOCKS_GUARD:
            lock = _INSTALL_LOCKS.setdefault(stem, threading.Lock())
        with lock:
            return self._install(filename, stem, on_progress, cancel_event, manifest)

    def _install(self, filename, stem, on_progress, cancel_event, manifest):
        try:
            manifest = manifest or self.fetch_manifest()
        except ManifestError as exc:
            logger.warning("optional cores: %s", exc)
            return FAILED
        entry = self.entry_for(manifest, filename)
        if entry is None:
            logger.warning("optional cores: %s has no build for %s/%s", filename, BUILDBOT_OS, MACHINE)
            return UNAVAILABLE
        info = manifest["info"].get(stem)
        release = manifest["release"]
        steps = [(entry["asset"], self.core_dir / (stem + CORE_SUFFIX), entry["sha256"])]
        if isinstance(info, dict) and info.get("asset") and info.get("sha256"):
            steps.append((info["asset"], self.core_dir / (stem + ".info"), info["sha256"]))
        # Both files are downloaded and verified before either is moved into
        # place: a core never ends up beside the wrong build's .info.
        staged = []
        try:
            for index, (asset, target, expected) in enumerate(steps, start=1):
                try:
                    state, path = self._download(
                        ASSET_URL.format(release=release, asset=asset), target, expected, cancel_event
                    )
                except Exception as exc:
                    logger.warning("optional cores: %s: %s", asset, exc)
                    return FAILED
                if state != READY:
                    return state
                staged.append((path, target))
                if on_progress is not None:
                    on_progress({"type": "download_progress", "current": index, "total": len(steps), "core_name": stem})
            while staged:
                path, target = staged.pop()
                os.replace(path, target)
        finally:
            for path, _target in staged:
                path.unlink(missing_ok=True)
        self._remember(stem, release, entry["sha256"])
        return READY

    # -- what is installed ---------------------------------------------------
    def load_record(self):
        try:
            raw = json.loads(self.record_file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as exc:
            quarantine_state_file(self.record_file, exc)
            return {}
        if not isinstance(raw, dict) or not isinstance(raw.get("cores"), dict):
            return {}
        return {k: v for k, v in raw["cores"].items() if isinstance(v, dict)}

    def _remember(self, stem, release, sha256):
        record = self.load_record()
        record[stem] = {"release": release, "sha256": sha256}
        try:
            atomic_write_text(self.record_file, json.dumps({"version": 1, "cores": record}, indent=2, sort_keys=True))
        except OSError as exc:
            logger.warning("optional cores: record not written: %s", exc)

    def outdated(self, manifest):
        """The installed optional cores the manifest has another build of."""
        stale = []
        for stem, seen in sorted(self.load_record().items()):
            filename = stem + CORE_SUFFIX
            if not (self.core_dir / filename).is_file():
                continue
            entry = self.entry_for(manifest, filename)
            if entry is not None and entry["sha256"] != seen.get("sha256"):
                stale.append(filename)
        return stale

    def _record_check(self, error):
        if self.schedule is not None:
            self.schedule.record(OPTIONAL_CORES, error=error)

    def update_installed(self, cancel_event=None):
        """Bring every installed optional core up to the manifest's build.

        Asks the network nothing when none is installed, nor before a week has
        passed since the last check (issue 1423), whose run is recorded failed
        or not. Returns the filenames updated; never raises.
        """
        if not self.available() or not self.load_record():
            return []
        if self.schedule is not None and not self.schedule.due(OPTIONAL_CORES):
            return []
        try:
            manifest = self.fetch_manifest()
        except ManifestError as exc:
            logger.info("optional cores: no update check: %s", exc)
            self._record_check(exc)
            return []
        self._record_check(None)
        updated = []
        for filename in self.outdated(manifest):
            if self.install(filename, cancel_event=cancel_event, manifest=manifest) == READY:
                updated.append(filename)
        return updated
