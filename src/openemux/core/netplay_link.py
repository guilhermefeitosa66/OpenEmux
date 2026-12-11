"""The join link a host shows as a QR code, for a phone to scan (issue 1354).

Everything a joiner types, in one line a camera reads:

- on the same network, ``openemux://play?v=1&address=192.168.1.20&code=K7P4QX``;
- over the internet, ``openemux://play?v=1&invite=1-MADRID-K7P-4QX-...``.

``v`` is the format's version and comes first, so a later format is refused
by name rather than misread, as the invite's own leading digit is. Unknown
parameters are ignored. ``docs/NETPLAY_PROTOCOL.md`` (section 14) is the
reference both apps follow, and ``tests/fixtures/netplay/link_vectors.json``
pins it down.
"""

import re
from urllib.parse import parse_qs, urlencode, urlsplit

from openemux.core import netplay, netplay_relay

LINK_VERSION = "1"
SCHEME = "openemux"
HOST = "play"
#: The longest address a link carries: a DNS name's limit.
ADDRESS_MAX = 253
_ADDRESS = re.compile(r"[A-Za-z0-9.:\-\[\]%_]+")


class LinkError(ValueError):
    """Not a join link this OpenEmux reads; ``reason`` is ``"invalid"`` or ``"version"``."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def _clean_address(address):
    address = str(address or "").strip()
    if not address or len(address) > ADDRESS_MAX or not _ADDRESS.fullmatch(address):
        return None
    return address


def _clean_code(code):
    code = netplay.normalize_code(code)
    if len(code) != netplay.CODE_LENGTH or any(c not in netplay.CODE_ALPHABET for c in code):
        return None
    return code


def _link(params):
    return f"{SCHEME}://{HOST}?" + urlencode([("v", LINK_VERSION), *params])


def lan_link(address, code):
    """The link to join on the same network: ``address`` and the one-time ``code``."""
    clean = _clean_address(address)
    if clean is None:
        raise ValueError("not an address")
    code = _clean_code(code)
    if code is None:
        raise ValueError("not a one-time code")
    return _link([("address", clean), ("code", code)])


def invite_link(invite):
    """The link to join over the internet: the relay's ``invite``, as the host shows it."""
    invite = str(invite or "").strip()
    netplay_relay.decode_invite(invite)  # raises InviteError, a ValueError
    return _link([("invite", invite)])


def host_link(internet, addresses, code, invite=None):
    """What the host's QR carries now, or ``None`` when there is nothing to carry.

    On the same network, the first of ``addresses`` (the default route's, the
    one the dialog lists first) and ``code``; over the internet, ``invite``
    once the relay opened a session.
    """
    if internet:
        return invite_link(invite) if invite else None
    for address in addresses or ():
        if _clean_address(address) is not None:
            return lan_link(address, code)
    return None


def read_link(text):
    """``{"address", "code"}`` or ``{"invite"}`` from a scanned link.

    Raises ``LinkError``: ``version`` for a link of another format version (or
    carrying an invite of a newer format), ``invalid`` for anything else.
    """
    try:
        parts = urlsplit(str(text or "").strip())
        query = parse_qs(parts.query, keep_blank_values=True)
    except ValueError as exc:
        raise LinkError("invalid") from exc
    if parts.scheme.lower() != SCHEME or parts.netloc.lower() != HOST or parts.path not in ("", "/"):
        raise LinkError("invalid")
    version = query.get("v")
    if not version or len(version) != 1 or not version[0]:
        raise LinkError("invalid")
    if version[0] != LINK_VERSION:
        raise LinkError("version")

    def one(name):
        values = query.get(name)
        if values is None:
            return None
        if len(values) != 1:
            raise LinkError("invalid")
        return values[0]

    address, code, invite = one("address"), one("code"), one("invite")
    if invite is not None:
        if address is not None or code is not None:
            raise LinkError("invalid")
        try:
            netplay_relay.decode_invite(invite)
        except netplay_relay.InviteError as exc:
            raise LinkError(exc.reason) from exc
        return {"invite": invite.strip()}
    address, code = _clean_address(address), _clean_code(code)
    if address is None or code is None:
        raise LinkError("invalid")
    return {"address": address, "code": code}
