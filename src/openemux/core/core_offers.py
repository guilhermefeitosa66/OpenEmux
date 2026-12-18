"""What the library offers about cores: the missing ones and the outdated ones.

A console with games and no core that can run them, or installed cores with a
newer build on the buildbot, is said where the player is looking -- the console
page for that console, the rest of the library for all of them -- with one
action that fixes it (issue 1394). This module decides *what* is offered; the
window's banner (``openemux.ui.core_offers_ui``) and Big Picture's show it.

No GTK here: everything takes plain values, so the rules are tested without a
display.
"""

from dataclasses import dataclass, field

from openemux.core.systems import get_downloadable_core_candidates, resolve_system_id

#: The start-up check's answer: the buildbot's index was read.
CHECK_OK = "ok"
#: The check was tried and failed (offline, most likely): nothing is offered.
CHECK_OFFLINE = "offline"
#: The check is not allowed (start-up checks off): no update is ever offered,
#: and a download is offered on what is known locally.
CHECK_OFF = "off"

#: The two kinds of offer.
OFFER_DOWNLOAD = "download"
OFFER_UPDATE = "update"


@dataclass
class CoreOfferState:
    """Everything the banners read, computed off the main thread."""

    checked: str = CHECK_OFF
    #: The filenames the buildbot builds here, when the check read its index.
    index: frozenset = None
    #: Installed cores with another build on the buildbot, by filename.
    outdated: list = field(default_factory=list)
    #: Consoles with games and no core, with the cores a download would fetch.
    missing: dict = field(default_factory=dict)
    #: Each console's installed cores that are in ``outdated``.
    outdated_by_console: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Offer:
    """One offer: what to do, for which consoles, on which cores."""

    kind: str
    #: The consoles it is about, in the library's order (one on a console page).
    consoles: tuple
    #: The core filenames the action downloads or updates.
    cores: tuple
    #: The scope it was made for: a console id, or ``None`` for the library.
    console: str = None


def missing_cores(consoles, has_core, index=None, unavailable=()):
    """``{console: [cores to download]}`` for each console no core can run.

    ``has_core(console)`` says whether some installed core runs it (the
    launcher's own resolution, so a distribution's or the user's RetroArch
    counts). The cores offered are the console's downloadable candidates --
    never an opt-in core, which only comes down on purpose -- limited to what
    ``index`` lists when the buildbot was asked, and never one this version
    already knows is not built here. A console left with nothing to download
    is not listed: an offer that cannot work is not made.
    """
    skip = set(unavailable or ())
    missing = {}
    for console in consoles:
        if has_core(console):
            continue
        cores = [
            name
            for name in get_downloadable_core_candidates(console)
            if name not in skip and (index is None or name in index)
        ]
        if cores:
            missing[console] = cores
    return missing


def outdated_by_console(consoles, outdated, cores_for_console):
    """``{console: [outdated cores]}`` from each console's installed cores.

    ``cores_for_console(console)`` lists the filenames of the installed cores
    that can run it, as the pickers do.
    """
    stale = set(outdated or ())
    if not stale:
        return {}
    result = {}
    for console in consoles:
        names = [name for name in cores_for_console(console) if name in stale]
        if names:
            result[console] = names
    return result


def _console_offer(state, console):
    if console in state.missing:
        return Offer(OFFER_DOWNLOAD, (console,), tuple(state.missing[console]), console)
    if console in state.outdated_by_console:
        return Offer(OFFER_UPDATE, (console,), tuple(state.outdated_by_console[console]), console)
    return None


def offer_for(state, scope, visible_consoles):
    """The offer for ``scope``, or ``None``.

    A console page (``scope`` one of ``visible_consoles``) is offered its own
    missing cores, else its own updates. Any other scope -- All Games,
    Favorites, a collection -- is the library: the cores of every console with
    games and none, else every update. A download comes before an update: a
    console that cannot play at all matters more than a newer build.
    """
    if state is None or state.checked == CHECK_OFFLINE:
        return None
    visible = list(visible_consoles or ())
    console = resolve_system_id(scope) if scope else None
    if console and console in visible:
        return _console_offer(state, console)
    consoles = [name for name in visible if name in state.missing]
    if consoles:
        cores = []
        for name in consoles:
            cores.extend(core for core in state.missing[name] if core not in cores)
        return Offer(OFFER_DOWNLOAD, tuple(consoles), tuple(cores))
    if state.outdated:
        consoles = tuple(name for name in visible if name in state.outdated_by_console)
        return Offer(OFFER_UPDATE, consoles, tuple(state.outdated))
    return None


__all__ = [
    "CHECK_OFF",
    "CHECK_OFFLINE",
    "CHECK_OK",
    "CoreOfferState",
    "OFFER_DOWNLOAD",
    "OFFER_UPDATE",
    "Offer",
    "missing_cores",
    "offer_for",
    "outdated_by_console",
]
