"""The ROM file types OpenEmux tells the desktop it can open.

A file manager offers OpenEmux in "Open With" for the MIME types the desktop
entry lists, and a double-click opens the file through
``OpenEmuxApplication.do_open``. Registering a type is a claim on every file of
that type on the user's system, so only extensions that belong to one console
are registered -- never the ones several consoles share (``.bin``, ``.iso``,
``.cue``, ``.chd``…), nor archives, which would make OpenEmux the candidate for
every disc image and zip on the machine. Those still import from inside the
app, and from "Open With" ▸ "Other Application" by hand.

Every single-console extension :mod:`openemux.core.rom_importer` knows has a
decision here, registered or excluded with the reason, and the tests fail when
a new one arrives without one. The packaged files that carry the decision --
the desktop entry's ``MimeType=``, the app's own MIME definitions and the
metainfo's ``<provides>`` -- are checked against this module too.

Pure logic, no GTK.
"""

#: Single-console extension -> the shared-mime-info type a file manager
#: gives it. Most are in freedesktop.org.xml already; the few in
#: :data:`OWN_GLOBS` are added by the app's own MIME definitions.
REGISTERED = {
    ".nes": "application/x-nes-rom",
    ".fds": "application/x-fds-disk",
    ".sfc": "application/vnd.nintendo.snes.rom",
    ".smc": "application/vnd.nintendo.snes.rom",
    ".n64": "application/x-n64-rom",
    ".z64": "application/x-n64-rom",
    ".v64": "application/x-n64-rom",
    ".gb": "application/x-gameboy-rom",
    ".gbc": "application/x-gameboy-color-rom",
    ".gba": "application/x-gba-rom",
    ".nds": "application/vnd.nintendo.nitro.rom",
    # A 3D Studio model is a .3ds too, under a type of its own (image/x-3ds):
    # the content tells them apart, and only the game's type is claimed.
    ".3ds": "application/x-nintendo-3ds-rom",
    ".cci": "application/x-nintendo-3ds-rom",
    ".cxi": "application/x-nintendo-3ds-rom",
    ".zcci": "application/x-nintendo-3ds-rom",
    ".zcxi": "application/x-nintendo-3ds-rom",
    ".3dsx": "application/x-nintendo-3ds-executable",
    ".z3dsx": "application/x-nintendo-3ds-executable",
    ".vb": "application/x-virtual-boy-rom",
    ".vboy": "application/x-virtual-boy-rom",
    ".gen": "application/x-genesis-rom",
    ".smd": "application/x-genesis-rom-smd",
    ".32x": "application/x-genesis-32x-rom",
    ".sms": "application/x-sms-rom",
    ".gg": "application/x-gamegear-rom",
    ".sg": "application/x-sg1000-rom",
    ".pce": "application/x-pc-engine-rom",
    ".sgx": "application/x-pc-engine-rom",
    ".a26": "application/x-atari-2600-rom",
    ".a52": "application/x-atari-5200-rom",
    ".a78": "application/x-atari-7800-rom",
    ".lnx": "application/x-atari-lynx-rom",
    ".ngp": "application/x-neo-geo-pocket-rom",
    ".ngc": "application/x-neo-geo-pocket-color-rom",
    ".ws": "application/x-wonderswan-rom",
    ".wsc": "application/x-wonderswan-color-rom",
    ".gcm": "application/x-gamecube-rom",
    # shared-mime-info knows a WBFS file by its magic only (issue 1513).
    ".wbfs": "application/x-wii-rom",
}

#: Extensions shared-mime-info has no glob for: the app's MIME definitions
#: (``packaging/common/io.github.guilhermefeitosa66.OpenEmux.xml``) add them.
#: ``application/x-atari-5200-rom`` is the one type it defines outright; the
#: others are globs added to types freedesktop already has.
OWN_GLOBS = (".a52", ".cxi", ".gcm", ".sgx", ".vboy", ".wbfs", ".z3dsx", ".zcci", ".zcxi")

#: The one type the app defines itself, rather than adding a glob to.
OWN_TYPES = ("application/x-atari-5200-rom",)

#: Older names of renamed or split types. shared-mime-info 2.2 renamed the
#: SNES type; 2.5 renamed the DS type and split ``.smd`` off the Genesis type.
#: A desktop on an older database (Ubuntu 22.04's 2.1, 24.04's 2.4) only knows
#: the older names, so the desktop entry lists them too.
LEGACY_ALIASES = {
    "application/vnd.nintendo.snes.rom": "application/x-snes-rom",
    "application/vnd.nintendo.nitro.rom": "application/x-nintendo-ds-rom",
    "application/x-genesis-rom-smd": "application/x-genesis-rom",
}

#: Single-console extensions deliberately not registered, with the reason.
EXCLUDED = {
    ".col": "a short generic name (colour tables, spreadsheets) with no MIME type of its own",
    ".int": "a short generic name (intermediate files, compilers) with no MIME type of its own",
    ".vec": "a short generic name (vector data) with no MIME type of its own",
    ".min": "a short generic name (minified files, minutes) with no MIME type of its own",
    ".rvz": "typed as a Wii disc too: registering it would claim Dolphin's Wii games",
    ".cso": "typed as a generic compressed ISO, which PS2 tools use as well",
    ".ciso": "a compressed-ISO format shared with PSP and PS2 tools",
    # Arcade (issue 1142) is the only console that takes a bare archive, but
    # opening every .zip and .7z on the desktop is not OpenEmux's to claim.
    ".zip": "every archive on the system; an arcade set is one only to FinalBurn Neo",
    ".7z": "every archive on the system; an arcade set is one only to FinalBurn Neo",
    ".gdi": (
        "a Dreamcast sheet whose tracks are separate files: opening it alone would "
        "import the sheet without them, until an import brings a sheet's tracks along"
    ),
    ".cdi": "typed as any DiscJuggler CD image, not only Dreamcast games",
    ".m3u": "typed as a music playlist: registering it would claim every one on the system",
}


def mime_types():
    """Every MIME type the desktop entry lists, sorted, aliases included."""
    types = set(REGISTERED.values())
    for canonical, legacy in LEGACY_ALIASES.items():
        if canonical in types:
            types.add(legacy)
    return sorted(types)


def desktop_mime_line():
    """The ``MimeType=`` value of the desktop entry (with the closing ``;``)."""
    return "".join(f"{mime};" for mime in mime_types())
