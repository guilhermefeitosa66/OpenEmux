"""Marks for tests whose subject is the platform, not OpenEmux.

The suite runs on Linux and, since issue #118, on Windows too. A handful of
tests assert things that only exist on one of them: POSIX permission bits, the
FHS install prefixes, the evdev kernel ABI, a filename holding bytes that are
not valid UTF-8. Skipping those on Windows is not lowering the bar -- the
behaviour they describe *is* a Linux behaviour, and asserting it elsewhere
would only be asserting that Windows is Windows.

Mark the narrowest thing that fits -- a method, not its class, unless the whole
class is about the platform -- and say in the reason which platform behaviour
is at stake. A bare "skipped on Windows" leaves the next reader unable to tell
a platform truth from a bug nobody got around to fixing.
"""

import sys
import unittest

IS_WINDOWS = sys.platform == "win32"
IS_LINUX = sys.platform.startswith("linux")


def posix_only(reason):
    """Skip on Windows. ``reason`` names the POSIX behaviour under test."""
    return unittest.skipIf(IS_WINDOWS, f"POSIX-only: {reason}")


IS_MACOS = sys.platform == "darwin"


def raw_byte_names(reason):
    """Skip where the filesystem refuses non-UTF-8 names: Windows and macOS.

    APFS (and HFS+) reject a name that is not valid UTF-8 with EILSEQ, so
    such a ROM cannot exist on a Mac to be scanned in the first place.
    """
    return unittest.skipIf(
        IS_WINDOWS or IS_MACOS, f"needs a filesystem that stores raw bytes: {reason}"
    )


def linux_only(reason):
    """Skip anywhere but Linux: the kernel ABI, /proc, the FHS, AppImages."""
    return unittest.skipUnless(IS_LINUX, f"Linux-only: {reason}")


def windows_only(reason):
    """Skip anywhere but Windows: the shell, COM, the Win32 window manager."""
    return unittest.skipUnless(IS_WINDOWS, f"Windows-only: {reason}")


def pin_not_macos(*module_names):
    """A ``setUpModule`` / ``tearDownModule`` pair holding ``IS_MACOS`` False.

    Many suites predate macOS and read "``IS_WINDOWS`` patched False" as
    "Linux". On a Mac host that leaves ``IS_MACOS`` True and every such test
    asserts the macOS answer instead. Pinning it in the named modules keeps
    those tests about Linux on every host; macOS answers get tests of their
    own that patch it back to True.

        setUpModule, tearDownModule = pin_not_macos("openemux.core.video_driver")
    """
    from unittest import mock

    patchers = [mock.patch(f"{name}.IS_MACOS", False) for name in module_names]

    def setup():
        for patcher in patchers:
            patcher.start()

    def teardown():
        for patcher in patchers:
            patcher.stop()

    return setup, teardown
