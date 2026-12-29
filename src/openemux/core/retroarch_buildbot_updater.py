import json
import logging
import os
import re
import shutil
import time
import urllib.parse
import zipfile
import zlib
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from openemux.core.atomic_write import atomic_write_text
from openemux.core.check_schedule import CORE_INDEX, retry_after_seconds
from openemux.core.extra_cores import is_extra_core
from openemux.core.paths import flatpak_retroarch_dir, get_project_root
from openemux.core.platform import CORE_SUFFIX
# Aliased: this class already has a ``bundled_core_dir`` attribute meaning the
# retroarch-assets directory, and the two must not be confused.
from openemux.core.platform import bundled_core_dir as platform_bundled_core_dir
from openemux.core.state_recovery import quarantine_state_file
from openemux.core import system_packs
from openemux.core.video_driver import effective_video_driver, preset_backends

logger = logging.getLogger(__name__)

HREF_PATTERN = re.compile(r'href=["\']?([^"\'>\s]+)', re.IGNORECASE)
# The buildbot serves "<core>_libretro.so.zip" for Linux and
# "<core>_libretro.dll.zip" for Windows, from platform-specific directories, so
# the extension is built from the running platform rather than hardcoded.
_CORE_SUFFIX_RE = re.escape(CORE_SUFFIX)
CORE_ARCHIVE_PATTERN = re.compile(r".+_libretro" + _CORE_SUFFIX_RE + r"\.zip$", re.IGNORECASE)
CORE_SO_PATTERN = re.compile(r".+_libretro" + _CORE_SUFFIX_RE + r"$", re.IGNORECASE)

#: Retry pacing for a failed artifact. Three immediate retries against a host
#: that just refused is a burst, not a retry (issue #240); the delay doubles
#: and stops growing at the cap.
RETRY_BASE_DELAY_SECONDS = 1.0
MAX_RETRY_DELAY_SECONDS = 10.0

#: Statuses worth another attempt. Anything else the host said on purpose --
#: a 404 is not going to become a file, and waiting seven seconds to hear it
#: three more times costs a first boot real time.
RETRYABLE_STATUSES = (408, 425, 429, 500, 502, 503, 504)

#: Ceiling on ``parallel_downloads``: the buildbot is somebody else's server.
MAX_PARALLEL_DOWNLOADS = 8

#: Copy buffer. Artifacts are streamed rather than buffered whole, so this is
#: the memory a download costs regardless of the core's size.
DOWNLOAD_CHUNK_BYTES = 256 * 1024

#: The two shader packs, by the preset backend each one serves.
SHADER_PACKS = {"glsl": "shaders_glsl", "slang": "shaders_slang"}

#: The part of RetroArch's ``assets.zip`` OpenEmux keeps (issue 1108). The
#: notification widgets read their fonts from ``ozone/`` and their icons from
#: ``xmb/monochrome/png``; the Ozone menu needs both too, XMB's default theme
#: is ``monochrome`` and GLUI reads ``glui/``. ``pkg/`` holds the OSD font and
#: the fallback fonts for CJK and other scripts -- its top level only, the
#: subfolders are console-port artwork. The other XMB themes and the menu
#: sounds stay out: 20 MiB on disk instead of the archive's whole 90.
MENU_ASSET_TREES = ("ozone/", "xmb/monochrome/", "glui/")
MENU_ASSET_FLAT_DIRS = ("pkg/",)
MENU_ASSET_FILES = ("COPYING",)

#: Files whose presence means the subset is installed: without the two Ozone
#: faces the widgets fall back to RetroArch's bitmap font -- the blocky,
#: oversized text of issue 1108 -- and without the icons the messages lose
#: theirs.
MENU_ASSET_MARKERS = (
    "ozone/regular.ttf",
    "ozone/bold.ttf",
    "xmb/monochrome/png/menu_check.png",
)

#: Where the subset lives, under OpenEmux's runtime directory. OpenEmux's own,
#: never the user's ``~/.config/retroarch/assets`` (issue #118).
MENU_ASSETS_DIRNAME = "retroarch_assets"

#: The buildbot's per-core index beside the listing: one ``<date> <crc32>
#: <core>.zip`` line per core, the CRC being the extracted core's. It is what
#: RetroArch's own Core Updater compares (issue 1360). The date is no use for
#: that: the nightly tree rebuilds almost every core every night, and a rebuild
#: of unchanged source is byte for byte the same core.
CORE_INDEX_NAME = ".index-extended"

#: The local CRC32 of each installed core, so a second check does not read
#: every core again. Keyed by filename, valid while size and mtime hold. An
#: entry may also hold ``index_crc``: the index CRC an update installed that
#: core against, which keeps it current while the index lists that CRC even
#: when the CRC does not describe the file the buildbot serves (issue 1370).
CORE_CHECKSUMS_FILE = "core_checksums.json"

class DownloadCancelled(Exception):
    """A download stopped because its cancel event was set."""


class _CancellableStream:
    """A readable stream that stops at the next read once ``cancel_event`` is set.

    ``shutil.copyfileobj`` reads in chunks, so a cancel reaches a large
    download within one chunk instead of after the whole file (issue 1108).
    """

    def __init__(self, source, cancel_event):
        self._source = source
        self._cancel_event = cancel_event

    def read(self, size=-1):
        if self._cancel_event.is_set():
            raise DownloadCancelled()
        return self._source.read(size)


#: What ``_install_artifact`` returns for an artifact it never started because
#: the sweep was cancelled -- neither a success nor a failure.
_CANCELLED = object()


def shader_pack_for(video_driver_setting):
    """The shader pack the given ``video_driver`` setting can load, or ``None``.

    A shader preset is not portable across drivers (``core/video_driver.py``):
    Linux's default ``gl`` reads ``.glslp`` and Windows' ``d3d11`` reads
    ``.slangp``. The first boot waits for this pack only; the other one is of
    no use until the user changes driver, so it arrives in the background
    (issue #442). ``None`` for a driver that loads no preset at all.
    """
    backends = preset_backends(effective_video_driver(video_driver_setting))
    return SHADER_PACKS[backends[0]] if backends else None


def is_menu_asset(member_name):
    """Whether an ``assets.zip`` member belongs to the subset OpenEmux keeps."""
    if member_name in MENU_ASSET_FILES or member_name.startswith(MENU_ASSET_TREES):
        return True
    return any(
        member_name.startswith(prefix) and "/" not in member_name[len(prefix):]
        for prefix in MENU_ASSET_FLAT_DIRS
    )


def menu_assets_dir(runtime_dir):
    """The directory the menu asset subset is installed in."""
    return Path(runtime_dir) / MENU_ASSETS_DIRNAME


def has_menu_assets(directory):
    """Whether ``directory`` holds the subset the widgets and menus need."""
    return all((Path(directory) / marker).is_file() for marker in MENU_ASSET_MARKERS)


class RetroArchBuildbotUpdater:
    def __init__(self, config_manager, schedule=None):
        self.config_manager = config_manager
        #: The online-check record (issue 1423): a Retry-After the buildbot
        #: asked for holds every read of the core index, the player's too.
        self.schedule = schedule
        self.settings = self.config_manager.get_retroarch_updater_settings()
        self.runtime_dir = self.config_manager.get_runtime_dir()
        self.cache_dir = self.runtime_dir / "buildbot_cache"
        self.core_dir = self._resolve_core_dir()
        self.shader_glsl_dir = self.runtime_dir / "shaders_glsl"
        self.shader_slang_dir = self.runtime_dir / "shaders_slang"
        self.menu_assets_dir = menu_assets_dir(self.runtime_dir)
        self.system_packs_dir = system_packs.packs_dir(self.runtime_dir)
        self.project_root = get_project_root()
        self.bundled_core_dir = self.project_root / "vendors" / "retroarch-assets" / "cores"
        self.bundled_shader_glsl_dir = self.project_root / "vendors" / "retroarch-assets" / "shaders_glsl"
        self.bundled_shader_slang_dir = self.project_root / "vendors" / "retroarch-assets" / "shaders_slang"

    def _resolve_core_dir(self):
        configured = self.settings.get("core_dir")
        if configured:
            return Path(configured).expanduser()
        # Windows downloads into the bundled RetroArch's own cores directory.
        # It runs portable, and writing to %APPDATA%\RetroArch instead would
        # modify a RetroArch the user installed themselves -- which issue #118
        # requires us to leave alone.
        bundled = platform_bundled_core_dir(get_project_root())
        if bundled:
            return bundled
        # The Flatpak's own RetroArch reads its cores from its own folder in
        # the sandbox, never the Flathub RetroArch's (issue 1558).
        own = flatpak_retroarch_dir()
        if own is not None:
            return own / "cores"
        candidates = [
            Path.home() / ".config" / "retroarch" / "cores",
            Path.home() / ".var" / "app" / "org.libretro.RetroArch" / "config" / "retroarch" / "cores",
        ]
        for candidate in candidates:
            if candidate.exists():
                return candidate
        return candidates[0]

    def ensure_environment(self):
        self.runtime_dir.mkdir(parents=True, exist_ok=True)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.core_dir.mkdir(parents=True, exist_ok=True)
        self.shader_glsl_dir.mkdir(parents=True, exist_ok=True)
        self.shader_slang_dir.mkdir(parents=True, exist_ok=True)
        return {
            "core_dir": str(self.core_dir),
            "cache_dir": str(self.cache_dir),
            "shader_glsl_dir": str(self.shader_glsl_dir),
            "shader_slang_dir": str(self.shader_slang_dir),
        }

    def fetch_manifest(self):
        base_url = self.settings.get("cores_base_url", "")
        if not base_url:
            return []
        html = self._fetch_text(base_url)
        artifacts = []
        seen = set()
        for href in HREF_PATTERN.findall(html):
            href = href.strip()
            if not href:  # pragma: no cover - HREF_PATTERN never matches empty
                continue
            parsed_href = urllib.parse.unquote(href)
            filename = os.path.basename(parsed_href)
            if not filename:
                continue
            if not (CORE_ARCHIVE_PATTERN.match(filename) or CORE_SO_PATTERN.match(filename)):
                continue
            if filename in seen:
                continue
            seen.add(filename)
            url = urllib.parse.urljoin(base_url, href)
            if filename.endswith(".zip"):
                core_name = filename[:-4]
                artifact_type = "zip"
            else:
                core_name = filename
                artifact_type = "raw"
            artifacts.append(
                {
                    "filename": filename,
                    "url": url,
                    "type": artifact_type,
                    "core_name": core_name,
                }
            )
        artifacts.sort(key=lambda item: item["filename"].lower())
        logger.info("buildbot manifest loaded: total=%d", len(artifacts))
        return artifacts

    def download_all(self, on_progress=None, only=None, skip=None, cancel_event=None):
        """Download the cores the buildbot lists, and report what happened.

        Every core by default. ``only`` restricts the sweep to those core
        filenames and ``skip`` leaves those out, which is how the first boot
        waits for the cores a console names and fetches the rest after the
        window opens (issue #442). A name in ``only`` the buildbot does not
        list is not a failure: some cores are not built for every architecture,
        and the console says so on its own. ``cancel_event``, once set, stops
        the sweep before any artifact it has not started yet; those are
        counted as ``cancelled``, not as failures.

        Never raises for a network problem. The bootstrap step above this one
        decides what a failure means -- on a package that bundles cores it
        falls back to those and carries on -- and it can only decide if it is
        told (issue #211). An exception escaping here skipped that decision
        entirely and marked the whole first boot as failed, so installing
        offline from a .deb that already ships the cores ended at "bootstrap
        failed" instead of a working app.
        """
        if not self.settings.get("enabled", True):
            return {"total": 0, "downloaded": 0, "failed": 0, "failures": [], "skipped": True}

        self.ensure_environment()
        try:
            artifacts = self.fetch_manifest()
        except Exception as exc:
            logger.warning("buildbot manifest unavailable: error=%s", exc)
            return self._core_download_failure("manifest", str(exc))

        total = len(artifacts)
        if total == 0:
            # Not "nothing to do": the updater is on, so either the listing
            # page changed shape under the scraper, the URL is wrong, or there
            # is no URL at all. Reporting success here recorded the step as
            # completed -- and a completed step is never re-run, so the user
            # was left with no cores and no way for the bootstrap to fix it.
            reason = (
                "no cores_base_url configured"
                if not self.settings.get("cores_base_url", "")
                else "the core listing was empty"
            )
            logger.warning("buildbot core listing yielded nothing: reason=%s", reason)
            return self._core_download_failure("listing", reason)

        # Filtered only now: an empty listing is a broken listing whatever the
        # caller asked for, while a filter that keeps nothing is just done.
        unlisted = []
        if only is not None:
            wanted = set(only)
            unlisted = sorted(wanted - {artifact["core_name"] for artifact in artifacts})
            artifacts = [artifact for artifact in artifacts if artifact["core_name"] in wanted]
        if skip:
            unwanted = set(skip)
            artifacts = [artifact for artifact in artifacts if artifact["core_name"] not in unwanted]
        total = len(artifacts)

        downloaded = 0
        failed = 0
        cancelled = 0
        failures = []
        workers = self._download_workers()
        completed = 0

        logger.info("buildbot core download starting: total=%d workers=%d", total, workers)
        with ThreadPoolExecutor(
            max_workers=workers, thread_name_prefix="openemux-core-dl"
        ) as pool:
            pending = {
                pool.submit(self._install_artifact, artifact, cancel_event): artifact
                for artifact in artifacts
            }
            # Progress is reported from here, on completion, so the counter
            # only ever grows even though the downloads finish out of order.
            for future in as_completed(pending):
                artifact = pending[future]
                completed += 1
                error = future.result()
                if error is None:
                    downloaded += 1
                elif error is _CANCELLED:
                    cancelled += 1
                else:
                    failed += 1
                    failures.append({"artifact": artifact["filename"], "error": error})
                if on_progress:
                    on_progress(
                        {
                            "type": "download_progress",
                            "current": completed,
                            "total": total,
                            "core_name": artifact["core_name"],
                        }
                    )

        # Arrival order is not meaningful with a pool; report them by name.
        failures.sort(key=lambda entry: entry["artifact"])

        summary = {
            "total": total,
            "downloaded": downloaded,
            "failed": failed,
            "cancelled": cancelled,
            "failures": failures,
            "core_dir": str(self.core_dir),
            # The names in ``only`` the buildbot does not build here (#512).
            "unlisted": unlisted,
        }
        logger.info(
            "buildbot core download finished: total=%d downloaded=%d failed=%d cancelled=%d",
            total,
            downloaded,
            failed,
            cancelled,
        )
        return summary

    def _install_artifact(self, artifact, cancel_event=None):
        """Fetch and install one artifact. Returns an error string, or None.

        Never raises: it runs on a pool, and one core the buildbot is missing
        must not take the sweep down with it. Returns ``_CANCELLED`` without
        touching the network once ``cancel_event`` is set.
        """
        if cancel_event is not None and cancel_event.is_set():
            return _CANCELLED
        try:
            self._download_and_install(artifact)
            return None
        except Exception as exc:  # noqa: BLE001 - reported, not raised
            logger.warning(
                "buildbot core download failed: core=%s error=%s", artifact["filename"], exc
            )
            return str(exc)

    def _download_workers(self):
        """How many artifacts to fetch at once.

        ``parallel_downloads`` has sat in the config -- and in the settings the
        user can edit -- since the updater was written, and nothing ever read
        it: the sweep ran one artifact at a time on one thread, so a first boot
        took as long as the sum of every download in a manifest of a hundred
        and more (issue #240). Capped, because the buildbot is somebody else's
        server.

        The fallback is the cap rather than a number of its own. It used to be
        a literal 4, which was the shipped default at the time and stopped
        being it when ``UPDATER_DEFAULTS`` moved to 8 (issue #442) -- exactly
        the second copy of a settings value that issue #239 went and removed
        everywhere else. A settings dict with no ``parallel_downloads`` in it
        now behaves like a shipped config, whatever the shipped config says.
        """
        try:
            configured = int(self.settings.get("parallel_downloads", MAX_PARALLEL_DOWNLOADS))
        except (TypeError, ValueError):
            configured = MAX_PARALLEL_DOWNLOADS
        return max(1, min(configured, MAX_PARALLEL_DOWNLOADS))

    def _core_download_failure(self, artifact, error):
        """A summary shaped like a real one, carrying a single failure.

        ``failed >= 1`` is the signal the bootstrap step reads to consult the
        bundled assets, so a whole-phase failure has to arrive counted.
        """
        return {
            "total": 0,
            "downloaded": 0,
            "failed": 1,
            "failures": [{"artifact": artifact, "error": error}],
            "core_dir": str(self.core_dir),
        }

    def _fetch_text(self, url):
        # Imported here, not at module scope: urllib.request brings http.client
        # and ssl with it -- ~13 ms of every launch -- and only the three
        # methods that talk to the buildbot need it (issue #364).
        import urllib.request

        timeout = max(5, int(self.settings.get("request_timeout_sec", 30)))
        # url is the configured https RetroArch buildbot base
        with urllib.request.urlopen(url, timeout=timeout) as resp:  # nosec B310
            return resp.read().decode("utf-8", errors="replace")

    def _download_and_install(self, artifact):
        temp_file = self.cache_dir / artifact["filename"]
        try:
            self._download_file_with_retries(artifact["url"], temp_file)
            if artifact["type"] == "zip":
                self._extract_zip_core(temp_file, artifact["core_name"])
            else:
                target_path = self.core_dir / artifact["core_name"]
                with open(temp_file, "rb") as handle:
                    self._stream_to_file(handle, target_path)
        finally:
            # The name says temp but nothing ever removed it, and nothing ever
            # read it back either -- the next run re-downloads regardless. A
            # full core sweep left hundreds of megabytes here, and the same
            # again after every update (issue #221).
            self._discard(temp_file)

    @staticmethod
    def _discard(path):
        """Remove a finished download; never the reason an install fails."""
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        except OSError as exc:
            logger.debug("buildbot cache file not removed: path=%s error=%s", path, exc)

    def _download_file_with_retries(self, url, destination, cancel_event=None, retries=None):
        """Fetch ``url`` into ``destination``, streamed, with a backoff.

        Two things this used to get wrong (issue #240): the retries fired back
        to back, so a host that had just failed got three more requests inside
        a millisecond; and the whole artifact was read into a bytes object
        before anything was written, which for a MAME-class core is hundreds of
        megabytes of resident memory per download.
        """
        import urllib.error
        import urllib.request

        if retries is None:
            retries = self.settings.get("retries", 3)
        retries = max(0, int(retries))
        timeout = max(5, int(self.settings.get("request_timeout_sec", 30)))
        last_error = None
        for attempt in range(retries + 1):
            if attempt:
                delay = min(
                    RETRY_BASE_DELAY_SECONDS * (2 ** (attempt - 1)),
                    MAX_RETRY_DELAY_SECONDS,
                )
                logger.info(
                    "buildbot retrying: url=%s attempt=%d/%d in=%.1fs error=%s",
                    url, attempt + 1, retries + 1, delay, last_error,
                )
                time.sleep(delay)
            try:
                # url is an https artifact link from the RetroArch buildbot listing
                with urllib.request.urlopen(url, timeout=timeout) as resp:  # nosec B310
                    source = resp if cancel_event is None else _CancellableStream(resp, cancel_event)
                    self._stream_to_file(source, destination)
                return
            except DownloadCancelled:
                raise
            except Exception as exc:  # noqa: BLE001 - retried or re-raised below
                last_error = exc
                if not self._is_retryable(exc):
                    break
        raise RuntimeError(f"download failed for {url}: {last_error}")

    @staticmethod
    def _is_retryable(exc):
        """Whether another attempt could plausibly go differently."""
        import urllib.error

        if isinstance(exc, urllib.error.HTTPError):
            return exc.code in RETRYABLE_STATUSES
        # A transport error -- unreachable, reset, timed out -- is exactly what
        # a retry is for.
        return True

    def _extract_zip_core(self, archive_path, fallback_core_name):
        with zipfile.ZipFile(archive_path, "r") as archive:
            members = archive.namelist()
            selected = None
            for member in members:
                if member.endswith("/") or "__MACOSX" in member:
                    continue
                basename = os.path.basename(member)
                if CORE_SO_PATTERN.match(basename):
                    selected = member
                    break
            if not selected:
                raise RuntimeError(f"zip has no core {CORE_SUFFIX} file: {archive_path}")

            target_name = os.path.basename(selected) or fallback_core_name
            target_path = self.core_dir / target_name
            # Streamed out of the archive: reading the decompressed core into
            # memory first doubled the spike the download already caused, and
            # the biggest cores are the ones that can least afford it (#240).
            with archive.open(selected, "r") as member:
                self._stream_to_file(member, target_path)

    def download_shader_packs_if_missing(self, on_progress=None, packs=None):
        """Fetch the shader packs that are not on disk yet.

        Both by default; ``packs`` names the ones to consider
        (``"shaders_glsl"``, ``"shaders_slang"``), so the first boot can wait
        for the one the video driver reads and leave the other for later
        (issue #442).
        """
        if not self.settings.get("enabled", True):
            return {
                "total": 0,
                "downloaded": 0,
                "skipped": 0,
                "failed": 0,
                "failures": [],
                "targets": [str(self.shader_glsl_dir), str(self.shader_slang_dir)],
                "disabled": True,
            }

        self.ensure_environment()
        all_packs = [
            ("shaders_glsl", self.settings.get("shader_glsl_url", ""), self.shader_glsl_dir, ".glslp"),
            ("shaders_slang", self.settings.get("shader_slang_url", ""), self.shader_slang_dir, ".slangp"),
        ]
        if packs is not None:
            packs = [pack for pack in all_packs if pack[0] in packs]
        else:
            packs = all_packs
        summary = {
            "total": len(packs),
            "downloaded": 0,
            "skipped": 0,
            "failed": 0,
            "failures": [],
            "targets": [str(target_dir) for _, _, target_dir, _ in packs],
        }

        for index, (pack_name, url, target_dir, extension) in enumerate(packs, start=1):
            if on_progress:
                on_progress(
                    {
                        "type": "download_progress",
                        "current": index,
                        "total": len(packs),
                        "core_name": pack_name,
                    }
                )
            if not url:
                summary["failed"] += 1
                summary["failures"].append({"artifact": pack_name, "error": "missing url"})
                continue
            if self._directory_has_files_with_extension(target_dir, extension):
                summary["skipped"] += 1
                continue
            archive_path = self.cache_dir / f"{pack_name}.zip"
            try:
                self._download_file_with_retries(url, archive_path)
                self._extract_shader_archive(archive_path, pack_name, target_dir)
                if self._directory_has_files_with_extension(target_dir, extension):
                    summary["downloaded"] += 1
                else:
                    raise RuntimeError(f"pack extracted with no {extension} presets")
            except Exception as exc:
                summary["failed"] += 1
                summary["failures"].append({"artifact": pack_name, "error": str(exc)})
                logger.warning("buildbot shader download failed: pack=%s error=%s", pack_name, exc)
            finally:
                # Extracted or not, the zip has served its purpose: the shader
                # packs are tens of megabytes each (issue #221).
                self._discard(archive_path)
        return summary

    def download_menu_assets_if_missing(self, on_progress=None, cancel_event=None):
        """Fetch the fonts and icons RetroArch's notifications and menus read.

        The vendored Linux RetroArch is an unwrapped AppImage with no
        ``assets/`` of its own, and RetroArch's default ``assets_directory``
        is empty unless the user once ran a stock RetroArch and pressed
        "Update Assets". Without the Ozone faces every notification and the
        menu fell back to the built-in bitmap font: pixelated and out of
        proportion with the window (issue 1108). The subset is extracted next
        to its final place and moved in only once it is complete, so a cut
        download never leaves a tree that looks installed; the zip is deleted
        either way, like the shader packs'.
        """
        target = self.menu_assets_dir
        summary = {
            "total": 1,
            "downloaded": 0,
            "skipped": 0,
            "failed": 0,
            "failures": [],
            "target": str(target),
        }
        if not self.settings.get("enabled", True):
            summary.update(total=0, disabled=True)
            return summary
        if has_menu_assets(target):
            summary["skipped"] = 1
            return summary
        if cancel_event is not None and cancel_event.is_set():
            summary["cancelled"] = 1
            return summary
        if on_progress:
            on_progress(
                {
                    "type": "download_progress",
                    "current": 1,
                    "total": 1,
                    "core_name": MENU_ASSETS_DIRNAME,
                }
            )
        url = self.settings.get("assets_url", "")
        if not url:
            summary["failed"] = 1
            summary["failures"].append({"artifact": MENU_ASSETS_DIRNAME, "error": "missing url"})
            return summary

        self.ensure_environment()
        archive_path = self.cache_dir / "assets.zip"
        staging = target.with_name(f"{MENU_ASSETS_DIRNAME}.part")
        try:
            self._download_file_with_retries(url, archive_path, cancel_event=cancel_event)
            shutil.rmtree(staging, ignore_errors=True)
            self._extract_menu_assets(archive_path, staging, cancel_event=cancel_event)
            if not has_menu_assets(staging):
                raise RuntimeError("archive has no Ozone fonts or menu icons")
            # Whatever an earlier, incomplete install left goes only now
            # that its replacement is whole.
            shutil.rmtree(target, ignore_errors=True)
            staging.replace(target)
            summary["downloaded"] = 1
        except DownloadCancelled:
            summary["cancelled"] = 1
            logger.info("buildbot menu assets download cancelled")
        except Exception as exc:
            summary["failed"] = 1
            summary["failures"].append({"artifact": MENU_ASSETS_DIRNAME, "error": str(exc)})
            logger.warning("buildbot menu assets download failed: error=%s", exc)
        finally:
            # 75 MB of zip for 20 MiB kept: never left in the cache.
            self._discard(archive_path)
            shutil.rmtree(staging, ignore_errors=True)
        return summary

    def download_system_packs_if_missing(self, on_progress=None, cancel_event=None, packs=None, quick=False, refresh=False):
        """Fetch the system files a core reads from its system folder (issue 1359).

        Each pack (``system_packs.PACKS``, or ``packs``) not already whole in
        the runtime folder is downloaded, its top folder extracted next to its
        final place and moved in only once it has every required file, with
        the zip's SHA-256 as its marker; the zip is deleted either way. A
        launch then puts it where the core reads it (``system_packs.place``).
        ``quick`` tries once, without the retries: a launch is waiting on it.
        Two downloads of the same pack (the start-up pass and a launch) never
        run at once: the second waits and finds the pack in place.
        ``refresh`` downloads the packs again even when whole, after an update
        of the core that reads them (issue 1513).
        """
        packs = list(system_packs.PACKS if packs is None else packs)
        summary = {"total": len(packs), "downloaded": 0, "skipped": 0, "failed": 0, "failures": []}
        if not self.settings.get("enabled", True):
            summary.update(total=0, disabled=True)
            return summary
        for index, pack in enumerate(packs, start=1):
            target = system_packs.pack_dir(self.runtime_dir, pack)
            if not refresh and system_packs.pack_ready(self.runtime_dir, pack):
                summary["skipped"] += 1
                continue
            if cancel_event is not None and cancel_event.is_set():
                summary["cancelled"] = 1
                break
            if on_progress:
                on_progress(
                    {
                        "type": "download_progress",
                        "current": index,
                        "total": len(packs),
                        "core_name": pack.name,
                    }
                )
            url = self.settings.get("system_pack_url", "")
            if not url:
                summary["failed"] += 1
                summary["failures"].append({"artifact": pack.name, "error": "missing url"})
                continue
            try:
                with system_packs.PACK_LOCK:
                    if not refresh and system_packs.pack_ready(self.runtime_dir, pack):
                        summary["skipped"] += 1
                        continue
                    self._download_system_pack(
                        pack, url.format(name=pack.name), target, cancel_event, quick=quick
                    )
                summary["downloaded"] += 1
            except DownloadCancelled:
                summary["cancelled"] = 1
                logger.info("buildbot system pack download cancelled: pack=%s", pack.name)
                break
            except Exception as exc:
                summary["failed"] += 1
                summary["failures"].append({"artifact": pack.name, "error": str(exc)})
                logger.warning("buildbot system pack download failed: pack=%s error=%s", pack.name, exc)
        return summary

    def _download_system_pack(self, pack, url, target, cancel_event=None, quick=False):
        """Download ``pack`` from ``url`` and install it whole at ``target``."""
        self.ensure_environment()
        archive_path = self.cache_dir / f"{pack.name}.zip"
        staging = target.with_name(f"{pack.name}.part")
        try:
            self._download_file_with_retries(
                url, archive_path, cancel_event=cancel_event, retries=0 if quick else None
            )
            shutil.rmtree(staging, ignore_errors=True)
            self._extract_system_pack(archive_path, pack, staging, cancel_event=cancel_event)
            if not system_packs.has_pack(staging, pack):
                raise RuntimeError(f"archive has no {pack.top}/{pack.required[0]}")
            system_packs.write_stamp(staging, system_packs.file_sha256(archive_path))
            shutil.rmtree(target, ignore_errors=True)
            staging.replace(target)
            logger.info("buildbot system pack installed: pack=%s target=%s", pack.name, target)
        finally:
            self._discard(archive_path)
            shutil.rmtree(staging, ignore_errors=True)

    def _extract_system_pack(self, archive_path, pack, target_dir, cancel_event=None):
        """Extract the members under the pack's top folder into ``target_dir``."""
        prefix = f"{pack.top}/"
        target_dir.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(archive_path, "r") as archive:
            for member in archive.namelist():
                if cancel_event is not None and cancel_event.is_set():
                    raise DownloadCancelled()
                if member.endswith("/") or not member.startswith(prefix):
                    continue
                destination = self._safe_destination(target_dir, member[len(prefix):])
                if destination is None:
                    logger.warning("buildbot %s archive: skipping unsafe member: %s", pack.name, member)
                    continue
                with archive.open(member, "r") as source:
                    self._stream_to_file(source, destination)

    def _extract_menu_assets(self, archive_path, target_dir, cancel_event=None):
        """Extract the ``is_menu_asset`` members of ``archive_path``."""
        target_dir.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(archive_path, "r") as archive:
            for member in archive.namelist():
                if cancel_event is not None and cancel_event.is_set():
                    raise DownloadCancelled()
                if member.endswith("/") or not is_menu_asset(member):
                    continue
                destination = self._safe_destination(target_dir, member)
                if destination is None:
                    logger.warning("buildbot assets archive: skipping unsafe member: %s", member)
                    continue
                with archive.open(member, "r") as source:
                    self._stream_to_file(source, destination)

    def install_core_info(self, on_progress=None):
        """Install the libretro ``.info`` files beside the cores, and report it.

        ``core_info_base_url`` sat in the defaults from the start and nothing
        read it, so no ``.info`` was ever installed and the core pickers named
        every core after its filename and could not match one to a console by
        its ``database`` field (issue #442). One archive of a few hundred
        kilobytes, extracted flat into ``core_dir``, where ``CoreCatalog``
        already looks for it. Never raises: missing names are cosmetic, and
        the first boot must not fail over them.
        """
        summary = {"total": 1, "downloaded": 0, "installed": 0, "failed": 0, "failures": []}
        if not self.settings.get("enabled", True):
            summary.update(total=0, disabled=True)
            return summary
        url = self.settings.get("core_info_base_url", "")
        if not url:
            summary.update(failed=1, failures=[{"artifact": "core_info", "error": "missing url"}])
            return summary

        self.ensure_environment()
        if on_progress:
            on_progress({"type": "download_progress", "current": 1, "total": 1, "core_name": "core_info"})
        archive_path = self.cache_dir / "core_info.zip"
        try:
            self._download_file_with_retries(url, archive_path)
            summary["installed"] = self._extract_core_info(archive_path)
            summary["downloaded"] = 1
        except Exception as exc:  # noqa: BLE001 - reported, not raised
            summary["failed"] = 1
            summary["failures"].append({"artifact": "core_info", "error": str(exc)})
            logger.warning("buildbot core info download failed: error=%s", exc)
        finally:
            self._discard(archive_path)
        return summary

    def _extract_core_info(self, archive_path):
        installed = 0
        with zipfile.ZipFile(archive_path, "r") as archive:
            for member in archive.namelist():
                # Flat: the archive keeps every file at its root, and the
                # catalog only looks beside the cores. Anything else in there
                # (the core_info.refresh marker) is not ours to install. Only
                # the basename is ever used, so no member name can steer the
                # write outside core_dir (issue #222).
                name = os.path.basename(member)
                if not name.endswith(".info"):
                    continue
                destination = self.core_dir / name
                with archive.open(member, "r") as source:
                    self._stream_to_file(source, destination)
                installed += 1
        if not installed:
            raise RuntimeError(f"core info archive has no .info files: {archive_path}")
        logger.info("buildbot core info installed: total=%d dir=%s", installed, self.core_dir)
        return installed

    # -- updating installed cores (issue 1360) ---------------------------------
    def fetch_core_index(self):
        """The buildbot's CRC32 of every core it builds here, by core filename.

        Raises when the index cannot be read or says nothing: without it there
        is no telling an outdated core from a current one, and re-downloading
        every core blind is not an update.
        """
        base_url = self.settings.get("cores_base_url", "")
        if not base_url:
            raise RuntimeError("no cores_base_url configured")
        if self.schedule is not None:
            self.schedule.ensure_allowed(CORE_INDEX)
        try:
            text = self._fetch_text(urllib.parse.urljoin(base_url, CORE_INDEX_NAME))
        except Exception as exc:
            if self.schedule is not None and retry_after_seconds(exc):
                self.schedule.record(CORE_INDEX, error=exc, keep_result=True)
            raise
        index = {}
        for line in text.splitlines():
            parts = line.split()
            if len(parts) != 3:
                continue
            _date, crc, filename = parts
            if not filename.endswith(".zip") or not CORE_ARCHIVE_PATTERN.match(filename):
                continue
            try:
                int(crc, 16)
            except ValueError:
                continue
            index[filename[:-4]] = crc.lower().zfill(8)
        if not index:
            raise RuntimeError("the core index lists no cores")
        return index

    def _checksums_file(self):
        return self.runtime_dir / CORE_CHECKSUMS_FILE

    def _load_checksums(self):
        path = self._checksums_file()
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as exc:
            quarantine_state_file(path, exc)
            return {}
        if not isinstance(raw, dict):
            return {}
        return {name: entry for name, entry in raw.items() if isinstance(entry, dict)}

    def _save_checksums(self, checksums):
        try:
            atomic_write_text(
                self._checksums_file(), json.dumps(checksums, indent=1, sort_keys=True)
            )
        except OSError as exc:
            logger.warning("core checksums not saved: error=%s", exc)

    def local_core_crc(self, path, checksums):
        """The CRC32 of an installed core, as eight hex digits.

        Read from ``checksums`` while the file's size and mtime still match
        what was recorded, computed (streamed) and recorded otherwise.
        """
        stat = path.stat()
        cached = checksums.get(path.name)
        if (
            cached
            and cached.get("size") == stat.st_size
            and cached.get("mtime_ns") == stat.st_mtime_ns
            and isinstance(cached.get("crc"), str)
        ):
            return cached["crc"]
        crc = 0
        with open(path, "rb") as handle:
            for chunk in iter(lambda: handle.read(DOWNLOAD_CHUNK_BYTES), b""):
                crc = zlib.crc32(chunk, crc)
        value = format(crc & 0xFFFFFFFF, "08x")
        entry = {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns, "crc": value}
        # Only the timestamp moved (a touch, a copy): still the file the index
        # entry was installed as, so its record stays (issue 1370).
        if cached and cached.get("crc") == value and "index_crc" in cached:
            entry["index_crc"] = cached["index_crc"]
        checksums[path.name] = entry
        return value

    def outdated_cores(self, index, cancel_event=None):
        """The installed cores the index has another build of, by filename.

        Only the cores in OpenEmux's own download folder that the buildbot
        lists: a distribution's cores, the bundled ones and OpenEmux's optional
        cores are somebody else's to update.
        """
        if not self.core_dir.is_dir():
            return []
        checksums = self._load_checksums()
        stale = []
        for path in sorted(self.core_dir.iterdir()):
            if cancel_event is not None and cancel_event.is_set():
                break
            name = path.name
            if name not in index or is_extra_core(name) or not path.is_file():
                continue
            try:
                crc = self.local_core_crc(path, checksums)
            except OSError as exc:
                logger.warning("core not checked: core=%s error=%s", name, exc)
                continue
            if crc == index[name] or checksums[name].get("index_crc") == index[name]:
                continue
            stale.append(name)
        self._save_checksums(self._keep_index_records(checksums))
        return stale

    def _keep_index_records(self, checksums):
        """``checksums`` with the ``index_crc`` an update recorded meanwhile.

        The start-up check may run beside an update (issue 1370): its snapshot
        was loaded before the update recorded which index entry a core was
        installed against, and saving it as it is would drop that record. An
        entry on disk for the same file (size, mtime and CRC) keeps its own.
        """
        for name, entry in self._load_checksums().items():
            ours = checksums.get(name)
            same = ours is not None and all(
                ours.get(key) == entry.get(key) for key in ("size", "mtime_ns", "crc")
            )
            if same and "index_crc" in entry and "index_crc" not in ours:
                ours["index_crc"] = entry["index_crc"]
        return checksums

    def check_core_updates(self, cancel_event=None):
        """The installed cores with a newer build. Raises when it cannot tell."""
        return self.outdated_cores(self.fetch_core_index(), cancel_event=cancel_event)

    def update_installed_cores(self, on_progress=None, on_outdated=None, cancel_event=None, only=None):
        """Replace the installed cores the buildbot has another build of.

        ``only`` limits it to those filenames: a console's cores, when its
        page offers their updates (issue 1394).

        Each core is downloaded into the cache and swapped in by a rename
        (``_stream_to_file``), so a failed or cancelled download leaves the old
        core where it was. ``on_outdated`` is told the names before any
        download starts. The ``.info`` files are refreshed when a core was
        replaced. Never raises.
        """
        summary = {
            "outdated": [],
            "downloaded": 0,
            "failed": 0,
            "failures": [],
            "cancelled": False,
            "disabled": False,
            "error": None,
        }
        if not self.settings.get("enabled", True):
            summary["disabled"] = True
            return summary
        try:
            index = self.fetch_core_index()
            outdated = self.outdated_cores(index, cancel_event=cancel_event)
            if only is not None:
                wanted = set(only)
                outdated = [name for name in outdated if name in wanted]
        except Exception as exc:  # noqa: BLE001 - reported, not raised
            logger.warning("core update check failed: error=%s", exc)
            summary["error"] = str(exc)
            return summary
        summary["outdated"] = outdated
        if cancel_event is not None and cancel_event.is_set():
            summary["cancelled"] = True
            return summary
        if not outdated:
            return summary
        if on_outdated:
            on_outdated(outdated)
        before = self._load_checksums()
        result = self.download_all(on_progress=on_progress, only=outdated, cancel_event=cancel_event)
        summary["downloaded"] = int(result.get("downloaded", 0))
        summary["failed"] = int(result.get("failed", 0))
        summary["failures"] = list(result.get("failures") or [])
        # Listed in the index but not on the page the download scrapes: still
        # outdated, so a failure, never "up to date".
        for name in result.get("unlisted") or []:
            summary["failures"].append({"artifact": name, "error": "not in the core listing"})
            summary["failed"] += 1
        summary["cancelled"] = bool(
            result.get("cancelled") or (cancel_event is not None and cancel_event.is_set())
        )
        if summary["downloaded"]:
            self.install_core_info()
            self._record_updated_cores(outdated, index, before)
            # A newer core may want newer system files (Dolphin's Sys): its
            # pack comes down again, and the next launch puts it in place.
            refreshed = system_packs.packs_of_cores(outdated)
            if refreshed and not summary["cancelled"]:
                summary["packs"] = self.download_system_packs_if_missing(
                    cancel_event=cancel_event, packs=refreshed, refresh=True
                )
        logger.info(
            "core update finished: outdated=%d downloaded=%d failed=%d cancelled=%s",
            len(outdated),
            summary["downloaded"],
            summary["failed"],
            summary["cancelled"],
        )
        return summary

    def _record_updated_cores(self, names, index, before):
        """Hash the cores an update replaced and note the index entry of each.

        Hashed now, while their bytes are in the page cache, so the next check
        reads nothing. A core whose file changed since ``before`` (the entries
        recorded ahead of the download) was replaced, so it is the build the
        index listed as ``index[name]`` when the update began: that CRC is kept
        beside the file's own, and the next check takes the core as current
        while the index still lists it, even where the index's CRC does not
        describe the file the buildbot serves (issue 1370, PPSSPP on Android).
        """
        checksums = self._load_checksums()
        for name in names:
            path = self.core_dir / name
            old = before.get(name) or {}
            try:
                stat = path.stat()
                replaced = (old.get("size"), old.get("mtime_ns")) != (stat.st_size, stat.st_mtime_ns)
                crc = self.local_core_crc(path, checksums)
            except OSError:
                checksums.pop(name, None)
                continue
            if not replaced:
                continue
            checksums[name]["index_crc"] = index[name]
            if crc != index[name]:
                logger.warning(
                    "core does not match the buildbot index: core=%s index_crc=%s actual_crc=%s",
                    name,
                    index[name],
                    crc,
                )
        self._save_checksums(checksums)

    def _directory_has_files_with_extension(self, directory, extension):
        if not directory.exists():
            return False
        for candidate in directory.rglob(f"*{extension}"):
            if candidate.is_file():
                return True
        return False

    def _directory_has_cores(self, directory):
        if not directory.exists():
            return False
        for candidate in directory.rglob(f"*_libretro{CORE_SUFFIX}"):
            if candidate.is_file():
                return True
        return False

    def has_local_core_assets(self):
        return any(
            self._directory_has_cores(directory)
            for directory in (self.core_dir, self.bundled_core_dir)
        )

    def has_local_shader_assets(self):
        glsl_ok = any(
            self._directory_has_files_with_extension(directory, ".glslp")
            for directory in (self.shader_glsl_dir, self.bundled_shader_glsl_dir)
        )
        slang_ok = any(
            self._directory_has_files_with_extension(directory, ".slangp")
            for directory in (self.shader_slang_dir, self.bundled_shader_slang_dir)
        )
        return glsl_ok or slang_ok

    def has_local_runtime_assets(self):
        return self.has_local_core_assets() and self.has_local_shader_assets()

    def _extract_shader_archive(self, archive_path, pack_name, target_dir):
        target_dir.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(archive_path, "r") as archive:
            members = [member for member in archive.namelist() if member and not member.endswith("/")]
            preferred_prefix = f"{pack_name}/"
            preferred = [member for member in members if member.startswith(preferred_prefix)]
            selected = preferred if preferred else members

            if not selected:
                raise RuntimeError(f"empty shader archive: {archive_path}")

            for member in selected:
                relative = member
                if member.startswith(preferred_prefix):
                    relative = member[len(preferred_prefix):]
                destination = self._safe_destination(target_dir, relative)
                if destination is None:
                    logger.warning(
                        "buildbot shader archive: skipping unsafe member: pack=%s member=%s",
                        pack_name,
                        member,
                    )
                    continue
                destination.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(member, "r") as source:
                    self._stream_to_file(source, destination)

    @staticmethod
    def _safe_destination(target_dir, member_name):
        """Resolve an archive member under target_dir, or None if it escapes.

        Archive member names are attacker-controlled data, so three shapes have
        to be refused before anything is written (issue #222): an absolute name,
        which `Path.__truediv__` would let win over `target_dir` entirely; a name
        with `..` anywhere in it, embedded ones included; and an empty name.
        """
        if not member_name:
            return None
        relative_path = Path(member_name)
        if relative_path.is_absolute():
            return None
        root = Path(os.path.abspath(target_dir))
        destination = Path(os.path.abspath(root / relative_path))
        if destination == root or root not in destination.parents:
            return None
        return destination

    def _stream_to_file(self, source, target_path):
        """Copy a readable stream into ``target_path``, whole or not at all.

        Replaces the read-it-all-then-write pair this module used everywhere:
        the peak memory of an install is now one buffer rather than the size of
        the artifact (issue #240). Still atomic -- a half-written core under
        the final name would be loaded by RetroArch and fail at dlopen.
        """
        target_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = target_path.with_suffix(target_path.suffix + ".part")
        try:
            with open(tmp_path, "wb") as handle:
                shutil.copyfileobj(source, handle, DOWNLOAD_CHUNK_BYTES)
            tmp_path.replace(target_path)
        finally:
            # A copy that failed part-way must not leave its .part behind for
            # the next run to trip over.
            self._discard(tmp_path)
