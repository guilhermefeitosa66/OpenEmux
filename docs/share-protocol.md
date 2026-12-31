# OpenEmux Share Protocol v1

The wire protocol of **Share nearby**: how two OpenEmux devices on the same
local network find each other, open a secure session, agree on a verification
code and offer games to each other. It is the single reference for every
implementation; the desktop one lives in `src/openemux/core/share/`, the
Android one in the `openemux-android` repository. Nothing here requires reading
either.

The key words MUST, MUST NOT, SHOULD, SHOULD NOT and MAY are to be read as in
RFC 2119.

## Contents

1. [Overview and roles](#1-overview-and-roles)
2. [Versioning](#2-versioning)
3. [Identity](#3-identity)
4. [mDNS / DNS-SD](#4-mdns--dns-sd)
5. [UDP beacon](#5-udp-beacon)
6. [The peer list](#6-the-peer-list)
7. [TLS](#7-tls)
8. [Endpoints](#8-endpoints)
9. [Verification code](#9-verification-code)
10. [Manifest schema](#10-manifest-schema)
11. [Errors](#11-errors)
12. [Privacy and security notes](#12-privacy-and-security-notes)
13. [Constants](#13-constants)

## 1. Overview and roles

- The **receiver** runs an HTTPS server. The **sender** is its client.
- A device is discoverable, and its server listens, **only while its share
  screen is open** (plus a short grace period the application chooses). A
  device that is not sharing sends nothing and listens on nothing.
- A transfer goes: discover → `GET /info` → `POST /offer` (with a commitment)
  → `POST /offer/<id>/reveal` → both screens show the same six-digit code →
  the receiver's user accepts or declines → the sender polls the answer →
  `PUT /file/...` for every accepted item.
- All payloads are JSON (UTF-8), except file bodies.

## 2. Versioning

- The protocol version is an integer. This document is version **1**.
- Every device advertises `v`, the highest version it speaks, and `vmin`, the
  lowest. Two devices are **compatible** when the ranges overlap; they then use
  the highest version both speak.
- Every request and every response MUST carry the header
  `OpenEmux-Share-Version: <n>`, the version the request is written in.
- A server that receives a request (other than `GET /info`) with the header
  missing, not a decimal integer, or a version it does not speak MUST answer
  `400` with error `incompatible_version` and these extra fields:

  ```json
  {"error": "incompatible_version", "message": "version 1 vs 2",
   "supported": {"min": 1, "max": 1}, "peer": {"min": 2, "max": 2}}
  ```

  `peer` is `null`-valued (`{"min": null, "max": null}`) when the header was
  missing or unreadable.
- `GET /info` MUST be answered whatever the version header says, so a client
  can always tell the user "version X vs Y".
- A device discovered with an unknown or unreadable version MUST still be
  listed, flagged incompatible. It MUST NOT be silently dropped.

## 3. Identity

Each device has, generated once and kept until the user resets the app's data:

| Field | Format |
| --- | --- |
| `id` | 32 lowercase hex characters (128 random bits). |
| `name` | UTF-8, at most 64 characters, user-editable. Defaults to the host name (desktop) or the device model (Android). |
| `pf` (platform) | `desktop`, `phone` or `tablet`. A receiver MUST show any other value as `desktop`. |
| certificate | X.509 v3, self-signed. ECDSA P-256 with SHA-256 is RECOMMENDED; any key TLS 1.3 accepts is valid. Subject and issuer CN `OpenEmux Share <id>`. Validity 20 years. |
| `fp` (fingerprint) | Lowercase hex of the SHA-256 of the **DER** certificate: 64 characters. Shown to users in groups of four (`ab12 cd34 …`). |

On receipt, a `name` MUST have its control characters (Unicode categories Cc and
Cf) removed, be trimmed, and be cut to 64 characters. An empty result is shown
as the first six characters of the `id`.

The private key MUST be stored readable by the app only (desktop: mode `0600`
in a `0700` directory). If the stored identity is unreadable or inconsistent
(the certificate's CN names another id, or the key does not match the
certificate), the device generates a new id, key and certificate together.

## 4. mDNS / DNS-SD

- Service type: `_openemux._tcp.local.`
- Instance name: `<name> (<first 6 characters of id>)`, cut to 63 bytes of UTF-8
  (without splitting a character).
- Port: the SRV record carries the port the HTTPS server actually listens on.
- Addresses: the A/AAAA records carry the addresses a device on the same
  network can reach. Addresses of interfaces that only lead to containers or
  virtual machines on the same computer (Docker, Podman and libvirt bridges,
  `veth`, VirtualBox and VMware host-only adapters, WSL's and Hyper-V's
  Default Switch; not an external switch, which carries the LAN)
  SHOULD be left out, unless they are all the device has; the beacon (§5) goes
  out on the same set. A resolver gets the records in no particular order, so a
  peer cannot assume the first one is the right one (§6).
- TXT record keys (all values are strings):

  | Key | Value |
  | --- | --- |
  | `id` | device id |
  | `name` | device name |
  | `pf` | platform |
  | `v` | highest protocol version, decimal |
  | `vmin` | lowest protocol version, decimal |
  | `fp` | certificate fingerprint |

- Unknown TXT keys MUST be ignored.
- A record without a valid `id` (32 hex) or `fp` (64 hex) MUST be ignored.
- A record whose `v` is missing or not a number is listed with version 0
  (incompatible). If `vmin` is missing, or greater than `v`, it is taken as `v`.
- A device MUST ignore records carrying its own `id`.
- A peer found by mDNS is removed when its service is removed.

## 5. UDP beacon

mDNS is blocked or unreliable on many networks and phones, so every device
also runs a plain multicast beacon, in parallel.

- Group `239.255.77.77`, UDP port `53318`, multicast TTL **1** (never routed
  beyond the local network).
- While discoverable, a device sends a `hello` every **2 seconds** on each of
  its IPv4 interfaces, and a `bye` when it stops.
- Payload: one UTF-8 JSON object, at most **1024 bytes**:

  ```json
  {"p": "openemux-share", "t": "hello", "id": "…", "name": "Den PC",
   "pf": "desktop", "v": 1, "vmin": 1, "port": 53319, "fp": "…"}
  ```

  `t` is `hello` or `bye`; `port` is the HTTPS server's port; `v`/`vmin` are
  numbers.
- The peer's address is the datagram's **source address**, never a field of
  the payload.
- A datagram MUST be dropped silently when it is over 1024 bytes, not JSON, not
  an object, has `p` other than `openemux-share`, `t` other than
  `hello`/`bye`, or lacks a valid `id`, `fp` or `port` (1–65535). Unknown keys
  MUST be ignored. Version handling is the same as in mDNS.
- A peer seen only by the beacon expires **7 seconds** after its last `hello`.
  A `bye` removes it at once.
- The beacon is IPv4 only in v1.
- **Android:** hold a `WifiManager.MulticastLock` while listening, or multicast
  datagrams are filtered out.

## 6. The peer list

- Peers are keyed by the pair **(`id`, `fp`)**. A device seen by mDNS and by
  the beacon is one entry; a beacon reusing a known `id` with a different
  certificate is a **second** entry, never a replacement of the first.
- Each entry carries: the paths that found it (any of `mdns`, `beacon`,
  `manual`), its addresses, port, version range and a compatible flag. The
  addresses are ordered by path, `manual` first, then `beacon` (the datagram's
  real source address), then `mdns`; IPv4 before IPv6.
- **Connecting to a peer.** A peer may have addresses this device cannot reach
  (another device's bridges, a VPN this one is not on). The sender MUST try
  them in turn before reporting `unreachable`: first the ones on a subnet of
  one of its own interfaces (its own bridges left out: they use the same
  default subnets on every computer), then the rest in the entry's order. The first
  (the likely one) and the last get the usual 10 seconds to connect (§7), those
  in between **3 seconds**, and all of them together at most **16 seconds**. The
  fingerprint is checked on each, and the first address that completes the
  handshake is used for the rest of the transfer. When none does and one of
  them presented another certificate, the error is `fingerprint_mismatch`.
- Each path lives and dies on its own (§4, §5; a `manual` entry stays until the
  user removes it). An entry disappears when its last path is gone.
- **Manual address and QR code.** When discovery cannot see a device, the user
  types its address or scans its QR code:

  ```
  openemux-share://<host>:<port>#<fp>
  ```

  `host` is an IPv4 address, a host name, or an IPv6 literal in brackets
  (`[fe80::1]`). The scheme, the port (default `53319`) and the fingerprint are
  optional when typed: `192.168.0.5`, `192.168.0.5:53319` and
  `[fe80::1]:53319` are all valid. A fingerprint, when present, is 64 hex
  characters; spaces and colons in it are ignored and it is case-insensitive.
  The QR code always carries all three parts. The client fetches `GET /info`
  from the address to fill in the entry.

## 7. TLS

- **TLS 1.3 only.** Servers and clients MUST refuse anything older.
- The server presents its self-signed certificate. There is **no CA and no host
  name check**: the client **pins** the fingerprint instead. Right after the
  handshake, before sending a single byte of HTTP, the client computes the
  SHA-256 of the DER certificate it was shown and compares it, in constant
  time, with the `fp` it expects. On mismatch it MUST close the connection and
  report `fingerprint_mismatch`.
- A manual address without a fingerprint is accepted on first contact
  (trust on first use): the client uses the fingerprint it observes, and the
  verification code (§9) is what protects that contact.
- There is no client certificate. The sender's fingerprint travels in the
  offer body and is bound into the verification code, so a forged one changes
  the code.
- Timeouts: 10 s to connect and complete the handshake (3 s for a peer's
  middle addresses, 16 s across all of them, §6), 30 s idle.
- Clients MAY open one connection per request.

## 8. Endpoints

HTTP/1.1 over the TLS session. Request and response bodies are JSON with
`Content-Type: application/json` unless stated. Request bodies MUST NOT exceed
**1 MiB** (`413 too_large`), except `PUT /file`. Unknown fields MUST be ignored
everywhere. Any other path answers `404 not_found`.

### `GET /info`

No body. Always answered (§2).

```json
{"id": "…", "name": "Den PC", "pf": "desktop", "v": 1, "vmin": 1,
 "features": ["saves_only", "save_sync"]}
```

`features` (added to protocol v1 without a version bump) lists what the
device understands beyond the base protocol; a device that predates it sends
none, and a list that is missing or unreadable means none. Unknown names
MUST be ignored. Today:

- `saves_only`: it takes a game sent as its saves alone (§10, "Saves alone").
- `save_sync`: it compares a received battery save by content, never by date
  (§10, "Save sync"). A sender MUST NOT offer battery saves, nor games sent as
  saves alone, to a receiver without it: such a receiver would replace its
  saves by date. The desktop app leaves them out and reports them skipped as
  `peer_outdated` (a reason that never crosses the wire).

### `POST /offer`

```json
{"sender": {"id": "…", "name": "Phone", "pf": "phone", "fp": "…"},
 "commit": "<64 hex>",
 "manifest": { … §10 … }}
```

- `sender.fp` is the sender's own certificate fingerprint; `commit` is defined
  in §9.
- The receiver holds **one pending incoming offer** at a time: while one is
  waiting (posted or revealed, and not yet answered or expired), another gets
  `409 busy`.
- A malformed body or manifest gets `400 bad_request`.
- Answer `201`:

  ```json
  {"offer_id": "<22 chars>", "nonce_r": "<64 hex>", "expires_in": 60}
  ```

  `offer_id` is 128 random bits in URL-safe base64 without padding. It is a
  **capability**: only the sender learns it, inside TLS, and every later
  request about the offer is authorized by knowing it.
- The offer **expires 60 seconds** after it was posted unless answered.

### `POST /offer/<offer_id>/reveal`

```json
{"nonce_s": "<64 hex>"}
```

- `404 not_found` for an unknown offer, `410 expired` for an expired one,
  `400 bad_request` if it was already revealed or `nonce_s` is not 64 hex.
- If `commit` does not match `nonce_s` (§9) the receiver answers
  `403 bad_commit` and **discards the offer**.
- Otherwise the receiver computes the code and only now shows the offer to its
  user, with the code. Answer `200 {"code": "123456"}`. The field is for
  debugging: each side MUST compute and show its own code, never the other's.

### `GET /offer/<offer_id>`

The sender polls this every second until the status is final.

```json
{"status": "accepted",
 "items": [{"id": "i1", "action": "send"},
           {"id": "i2", "action": "skip", "reason": "exists_skip"}]}
```

- `status` is one of `pending`, `accepted`, `declined`, `expired`,
  `cancelled`. Only `pending` is not final.
- `items` is present only when `accepted`: one entry per manifest item the
  receiver answered, with `action` `send` or `skip` and, for `skip`, a
  `reason`: `incompatible_state`, `exists_skip`, `unsupported_console`,
  `user_unchecked` or `invalid_item` (an item the receiver will not write: an
  unknown kind, a name it refuses, a suffix the console does not load), and
  from a `save_sync` receiver also `identical`, `receiver_newer`,
  `missing_game` and `game_running` (§10, "Save sync"). An item missing from
  the list is not to be sent. Senders MUST accept reasons they do not know
  and treat them as a skip.
- A `save_sync` receiver adds `outcome` to the entry of every battery save:
  `placed` (there was none), `replaced` (the one there is in its save
  history), `kept_local` (its own stays; the received one, when uploaded, goes
  into its save history) or `identical`. A sender MAY show it and MUST ignore
  an outcome it does not know. An entry with `action: send` and
  `outcome: kept_local` is still uploaded.
- A receiver that merges play time (§10, "Play time") adds `games` to an
  accepted answer: one entry per game it merges,
  `{"id": "g1", "playtime_seconds": 25200, "playtime_base_seconds": 18000}`,
  with its own play time of that game and, when it has one, the play time
  it last agreed on with the sender. A sender MUST ignore `games` when it
  does not merge play time, and an entry whose values are not valid.
- A finished offer is kept for at least 5 minutes so the last poll can read
  it; afterwards `404 not_found`.

### `PUT /file/<offer_id>/<item_id>`

- Body: the raw bytes of the file (`Content-Type: application/octet-stream`).
  `Content-Length` MUST equal the item's `size` in the manifest.
- Allowed only for items the receiver answered with `action: send`, each once.
  Otherwise `400 bad_request`.
- `410 cancelled`, `410 declined` or `410 expired` when the offer is in that
  state. A receiver that cancels while an upload is in progress also closes
  that connection.
- Success: `204`, no body.
- When the item carries a `sha256` and the body does not match it, or the body
  is shorter than `Content-Length`, the receiver answers `400 bad_request`
  and **aborts the whole offer**: everything received so far is discarded and
  the offer becomes `cancelled`.
- A receiver whose disk fills up while writing answers `507 no_space` and
  aborts the offer the same way.
- A receiver MAY stage the files it receives (write each one under a
  temporary name) and make them all appear only when the last one has
  arrived, so a cancelled or broken transfer leaves nothing behind. The
  desktop app does; the sender cannot tell the difference.
- Writing, verifying and placing the files is specified with the manifest
  (§10); a build that cannot receive files yet answers `501 not_implemented`.

### `POST /cancel/<offer_id>`

No body. Either the sender cancels (any state), answered `204`, or
`404 not_found` for an unknown offer. A cancel by the **receiver's** user is
learned by the sender as `status: cancelled` on its next poll, or
`410 cancelled` on its next `PUT /file`.

## 9. Verification code

Both screens show a six-digit code; the users compare them before the receiver
accepts. It is built so that a man in the middle on the LAN cannot choose its
values until the two codes collide.

- `nonce_s` (sender) and `nonce_r` (receiver): 32 random bytes each, sent as
  64 lowercase hex characters. They enter both hashes below as their **32 raw
  bytes** (decoded from hex), never as the hex text.
- `commit = hex(SHA-256("openemux-share-v1/commit" ‖ nonce_s))`, where the
  label is its ASCII bytes and `‖` is concatenation.
- `digest = SHA-256("openemux-share-v1/code" ‖ fp_sender ‖ fp_receiver ‖ nonce_s ‖ nonce_r)`,
  with each fingerprint as its **32 raw bytes** (not hex).
- `code = (first 8 bytes of digest as a big-endian unsigned 64-bit integer) mod 1 000 000`,
  zero-padded to six digits, shown as two groups: `093 444`.
- The **sender** uses as `fp_receiver` the fingerprint it observed in TLS. The
  **receiver** uses its own fingerprint, and as `fp_sender` the `sender.fp` of
  the offer.

**Why commit-reveal.** If the code were built only from the two fingerprints
and a value the receiver picks, an attacker relaying the session could try
receiver values offline until its two forged sessions gave the same code. Here
the sender is bound to `nonce_s` (through `commit`) before it learns `nonce_r`,
and the receiver picks `nonce_r` before it learns `nonce_s`. An attacker in the
middle must commit to its values on each side before seeing the other side's,
so it gets exactly one blind guess per offer: a 1-in-1 000 000 chance.

**Test vectors.** Implementations MUST reproduce these. All four are in
`tests/data/share_vectors.json`, which both apps' tests read.

| | Vector "simple" | Vector "hashed" |
| --- | --- | --- |
| `fp_sender` | `00` × 32 | `fa4651aaaa97d42e7025a83d02c8972daa23594476058bd9a945a6114e4f424c` |
| `fp_receiver` | `ff` × 32 | `3a8053a4b308d46f987514cd0a8b815564a332613ae233096eb8bc45bde816ff` |
| `nonce_s` | `11` × 32 | `69cf40308468a862a39603c13b4b3986f5668e839c2573c00fabe22bd7e4e850` |
| `nonce_r` | `22` × 32 | `8d32b8eec0d5fa7c5eccd23fcccf2256f096769e923870286c9cfe0e671eaf14` |
| `commit` | `e231904286b3293a3c8609b59297c24518d292c9a285fcb9f5f3ad892da475b6` | `8f404d2baa1389a52e1f7ddec7da235ba6a19572ca7531e735b5c9fd02040d74` |
| `code` | `435613` | `286433` |

The file also has a vector whose code starts with `0` (`093444`, to check the
padding) and the "hashed" vector with the fingerprints swapped (`163722`, to
check their order).

## 10. Manifest schema

The manifest describes everything an offer would send. This section defines
it in full; what the receiver does with it (placement, conflicts, writing)
builds on these rules.

```json
{
  "games": [
    {
      "id": "g1",
      "console": "SFC",
      "title": "Super Example",
      "metadata": {"favorite": true, "cartridge_color": "black",
                   "core": "snes9x", "shader": "crt-easymode", "playtime_seconds": 5400},
      "items": [
        {"id": "i1", "kind": "rom", "name": "Super Example (USA).sfc",
         "size": 1048576, "mtime": 1700000000, "sha256": "…"},
        {"id": "i2", "kind": "battery_save", "name": "Super Example (USA).srm",
         "size": 8192, "mtime": 1700000500},
        {"id": "i3", "kind": "state", "name": "Super Example (USA).state1",
         "size": 300000, "mtime": 1700000600,
         "state": {"core": "snes9x", "core_version": "1.62.3", "slot": 1}}
      ]
    }
  ],
  "total_size": 1356768,
  "file_count": 3
}
```

**Manifest:** `games` (array, required), `total_size` and `file_count`
(non-negative integers, required).

**Game:**

| Field | Type | Notes |
| --- | --- | --- |
| `id` | string, required | Unique within the manifest. |
| `console` | string, required | The canonical console id, from the table below. |
| `title` | string, required | Display only. |
| `items` | array, required | The game's files. |
| `metadata` | object, optional | `favorite` (bool), `cartridge_color` (string), `core` (string), `shader` (string), `playtime_seconds` (integer), `playtime_base_seconds` (integer), `info` (object, below). Every key optional. `playtime_*`: see "Play time" below. |
| `match` | object, optional | Only in a game sent as its saves alone (below): `{"name", "size", "sha256"}` of the sender's main ROM file. |

**Game info** (`metadata.info`, added to protocol v1 without a version bump: a
peer that predates it ignores the unknown key). What the user knows about the
game, as `docs/game-metadata.md` describes it: an object of string fields, every
one optional -- `subtitle`, `genre`, `series`, `players`, `version`, `region`,
`languages`, `developer`, `publisher`, `release_date`, `product_code`,
`base_game`, `hack_author`, `hack_version`, `base_rom_version`, `rating`,
`status`, `notes`. `status` is the play status, one of `want_to_play`,
`playing`, `beaten`, `completed`, `mastered`, `dropped`; any other value is
ignored. A
sender only sends fields that have a value. Each is at most 512 characters
(`notes` 4000); a receiver ignores unknown keys and non-string values, trims
what is longer, and only fills the fields it has empty for that game.

**Item:**

| Field | Type | Notes |
| --- | --- | --- |
| `id` | string, required | Unique within the manifest; used in `/file`. |
| `kind` | string, required | `rom`, `battery_save`, `state`, `cover`, `label`, `bios` or `skin`. An unknown kind MUST be answered `skip`. |
| `name` | string, required | A **bare file name**, at most 255 bytes of UTF-8. |
| `size` | integer, required | Bytes, non-negative. |
| `mtime` | number, required | Unix seconds. |
| `sha256` | string, optional | Hex SHA-256 of the content; when present the receiver MUST verify it. A `save_sync` sender always sends it for `battery_save` and `state` items. |
| `base_sha256` | string, optional | `battery_save` only: the hex SHA-256 of the version the two devices last agreed on (§10, "Save sync"). |
| `part` | object, optional | Groups the files of a multi-file unit: `{"unit": "<string>", "role": "cue" \| "bin" \| "m3u" \| "disc" \| "main"}`. A Dreamcast `.gdi` is sent as `main` with its tracks as `bin`. |
| `state` | object, optional | For `kind: state`: `{"core", "core_version", "slot"}`, `slot` being `"auto"` or 0–9. |

**Limits and rules.**

- At most **2000 items** in a manifest. More is `400 bad_request`.
- `name` is **never a path**. The receiver MUST reject (`400 bad_request`) a
  name that is empty, `.` or `..`, or contains `/`, `\`, `..` or NUL, and MUST
  compute every destination path itself; the name is used for display and as a
  suffix only. Beyond that, a receiver answers `skip` / `invalid_item` for an
  item it will not write -- the desktop app does so for a name starting with
  `.`, a `rom` whose suffix the console does not load (a unit's `bin` and
  `disc` parts excepted), a `battery_save` whose name does not start with the
  unit's main stem and a dot, and a `cover` or `label` that is not a PNG, JPEG
  or WebP.
- Unknown fields MUST be ignored.
- `tests/data/share_vectors.json` holds a `manifest_sample` (one multi-file
  game, a battery save, a state, a cover and a BIOS file) that both apps'
  tests parse.

**BIOS files.** An item of kind `bios` is a BIOS file of the game's console
(added to protocol v1 without a version bump: a peer that predates it answers the
unknown kind `skip`, and the game itself still goes).

- A BIOS belongs to a console, not a game: the sender puts each console's
  BIOS items in the **first game of that console** in the manifest only, never
  once per game.
- The sender offers only the files its BIOS catalog lists for that console
  that it actually has -- never anything else from its BIOS folder -- and
  `name` is the **catalog's spelling** of the file name (the one a core opens),
  whatever the case on the sender's disk. Each item carries a `sha256`.
- The receiver places a BIOS where its own platform looks for that console's
  BIOS (the desktop app: `<roms>/<console>/bios/`), under its own catalog's
  spelling, and answers `skip` / `invalid_item` for a name its catalog does
  not list for that console (case-insensitive match).
- The same content already there (size and `sha256`) is answered `skip` /
  `exists_skip` before any upload, so only the BIOS the receiver lacks travel.
  A different file under that name is a conflict: the receiver keeps its own
  unless its user chooses to replace it. A BIOS is placed whatever happens to
  the game's ROM (new, already there, kept beside), unless the user left the
  game or the item out.

**Saves alone.** A game whose `items` hold no `rom` item and which carries a
`match` is sent as its saves alone (added to protocol v1 without a version
bump; offered only to a receiver with `saves_only` in its `/info`).

- `match` names the sender's main ROM file: `name`, `size` and `sha256` of
  the file a single-file game is, or of a unit's main file (`cue`, `m3u`,
  `gdi`). A `match` without all three, or with a ROM item beside it, is
  ignored, and the game is then one with no ROM.
- The receiver looks for its own copy among the console's ROMs, wherever they
  sit: by content first (same size and SHA-256, whatever the file is called),
  then by name alone. The saves go beside that copy, under its stem. A copy
  found by name only is another version of the game: every save of it is a
  conflict the user decides, never placed on its own.
- No copy at all: every item is answered `skip` / `missing_game`.
- Only `battery_save` and `state` items are taken; anything else is answered
  `skip` / `invalid_item`. A saves-only game carries no `metadata`, art or
  BIOS.

**Save sync.** A `save_sync` receiver never places a battery save by its
date: clocks differ, and a newer file can hold less progress. It compares the
received save (`sha256`) with the one it has, and with the version the two
devices last agreed on -- its own record of the last save it sent to, or
received from, that device (by `sender.id`), else the item's `base_sha256`:

| The save here is… | Answer |
| --- | --- |
| the same bytes | `skip` / `identical`, outcome `identical` |
| absent | `send`, outcome `placed` |
| the agreed one (not played here since) | `send`, outcome `replaced`; the one here goes into save history first |
| different, and the received one is the agreed one (not played there since) | `skip` / `receiver_newer`, outcome `kept_local` |
| anything else (both played, or never agreed, or no `sha256`) | a conflict its user decides |

- A conflict holds the accept until the user has answered it. Keep Mine:
  `send`, outcome `kept_local`, and the received save goes into save history
  only. Take Theirs: `send`, outcome `replaced` (or `placed`). Keep Both: the
  one saved most recently is used, the other goes into save history.
- A save that replaces one goes into save history first; when that copy
  cannot be made, nothing of the offer is placed (`500 internal` on the last
  `PUT /file`; locally `history_failed`).
- Both sides record the agreed hash of every battery save that has an
  outcome, once the transfer succeeds. The record is keyed by console, the
  game's ROM (`sha256:<hex>` for a ROM of at most 64 MiB, otherwise
  `name:<lowercase stem>:<size>`) and the save's suffix, then by the other
  device's id.
- A state never replaces one there: the same bytes are `skip` / `identical`,
  otherwise it goes to the first free slot from 1 to 9, and with none free it
  is `skip` / `exists_skip`.
- The saves and states of a game running on the receiver are answered
  `skip` / `game_running`. A sender leaves out those of a game running on
  its side (it may not have written them yet).

**Play time.** `metadata.playtime_seconds` is the sender's play time of the
game, in whole seconds (added to protocol v1 without a version bump; the
rules below are the desktop app's since issue 1336). When a whole game
travels, both devices end up with the time played on both, counted once.

- A value is valid when it is a JSON integer (not a boolean) from 0 to
  3 153 600 000 (a century). Anything else is ignored: the game is not
  merged.
- The sender puts `playtime_seconds` on every game sent whole (0 included),
  and `playtime_base_seconds` when it has an agreed value for the game with
  that receiver (below). A game sent as its saves alone carries neither, and
  a game running on the sender carries no `playtime_seconds`.
- The receiver merges a game whose `playtime_seconds` is valid, that its user
  takes (the game not unchecked), whose ROM is on its side once received
  (new, kept beside, replaced, or already there with the same content: a
  different file that only shares the name is another game, and keeps its
  time) and that is not running there. It answers each such game in `games` (§8, `GET /offer`) with its
  own play time and its own agreed value.
- Both sides compute the same value from the sender's play time `S` and
  agreed value `Bs` and the receiver's `R` and `Br`: when `Bs` and `Br` are
  both present and equal (call it `B`),
  `merged = B + max(0, S − B) + max(0, R − B)`; otherwise
  `merged = max(S, R)`. Time played on each side since the last sync is
  thus added once; with no agreed value (the first share, a record lost,
  an older peer) the larger value never counts anything twice.
- Once the transfer succeeds -- the receiver's commit, the sender's last
  upload answered (or the accept, when nothing is uploaded) -- each side sets
  the game's play time to `merged`, plus whatever it played since it sent
  or answered its value, and records `merged` as the agreed value. A
  transfer that fails merges nothing.
- The agreed values live in the same sync record as the saves' (§10, "Save
  sync"), in a `play_time` section keyed by console and the game's ROM
  (`<console>|sha256:<hex>`, or `<console>|name:<lowercase stem>:<size>`
  above 64 MiB), then by the other device's id:
  `{"seconds": <integer>, "time": <unix seconds>}`. A record that cannot be
  read is empty: the next merge takes the larger value.
- An older peer ignores the keys it does not know: a desktop app from
  before this sends and reads no play time, and an Android app from before
  issue 1417 (which merges as above since) sets the received value on a game
  it did not have. Neither answers `games`, so the sender merges nothing.

**Controller skins.** An item of kind `skin` is a controller skin of the
Android app (added to protocol v1 without a version bump, as `bios` was). Only
the Android app has such skins: the desktop app neither sends nor takes one.

- A skin travels as an entry of `games` that is no game: `console` is the
  console the skin is for, `title` its name, and `items` holds that one item.
  `name` is `<name>.zip`, and the content a zip of the skin in OpenEmux's own
  skin format (`pkg/android/openemux/docs/skin-format.md` in the
  `openemux-android` repository): its `skin.json` and the images its layouts
  have, at the zip's root. It carries a `sha256`.
- A sender offers a skin only to a peer whose platform is not the desktop's
  (`/info`). A receiver that does not know the kind (the desktop app, an
  Android app from before it) answers `skip` / `invalid_item`, and the offer
  ends with nothing taken, never in an error.
- The receiver checks the upload before placing it: a zip that is not a skin
  for `console` fails the item (`400 bad_request`) and leaves nothing behind.
- A received skin is always a **new** skin of the user's own for that console,
  never written over one that is there and never put in use; when a skin there
  already shows the same name, the new one is named `name (2)`.

**Console ids:**

| Id | Console | Id | Console |
| --- | --- | --- | --- |
| `A2600` | Atari 2600 | `MCD` | Mega CD |
| `A5200` | Atari 5200 | `MD` | Mega Drive |
| `A7800` | Atari 7800 | `SMS` | Sega Master System |
| `LYNX` | Atari Lynx | `SATURN` | Sega Saturn |
| `CV` | ColecoVision | `PS` | Sony PlayStation |
| `FDS` | Famicom Disk System | `PSP` | Sony PSP |
| `FC` | Nintendo (NES) | `SFC` | Super Nintendo |
| `GB` | Game Boy | `PCE` | PC Engine |
| `GBC` | Game Boy Color | `PCECD` | PC Engine CD |
| `GBA` | Game Boy Advance | `VECTREX` | Vectrex |
| `GG` | Game Gear | `VB` | Virtual Boy |
| `INTV` | Intellivision | `WS` | WonderSwan |
| `NGP` | NeoGeo Pocket | `SG1000` | SG-1000 |
| `N64` | Nintendo 64 | `S32X` | Sega 32X |
| `NDS` | Nintendo DS | `O2` | Odyssey² |
| `GC` | Nintendo GameCube | `DC` | Sega Dreamcast |
| `N3DS` | Nintendo 3DS | `PS2` | PlayStation 2 |
| `WII` | Nintendo Wii | `POKEMINI` | Pokémon Mini |

A receiver that does not support a console answers its items
`skip` / `unsupported_console`.

## 11. Errors

Every error answer has this body (extra fields per error, as in §2):

```json
{"error": "<code>", "message": "<English, for logs only>"}
```

| Code | HTTP | When |
| --- | --- | --- |
| `bad_request` | 400 | Malformed body, manifest, nonce or state transition. |
| `incompatible_version` | 400 | Version header missing or unsupported (§2). |
| `bad_commit` | 403 | `nonce_s` does not match `commit`. |
| `not_found` | 404 | Unknown path or offer. |
| `busy` | 409 | Another incoming offer is pending. |
| `expired` | 410 | The offer expired. |
| `cancelled` | 410 | The offer was cancelled. |
| `declined` | 410 | The offer was declined. |
| `too_large` | 413 | Request body over 1 MiB. |
| `no_space` | 507 | The receiver's disk filled up during `PUT /file`; the offer is aborted. |
| `not_implemented` | 501 | The endpoint is not available in this build. |
| `internal` | 500 | Anything else. |

Clients also report these locally (they never cross the wire):
`fingerprint_mismatch` (§7), `unreachable` (connection or TLS failure),
`unavailable` (the feature cannot run on this install) and `history_failed`
(a save could not be copied into save history, so nothing was received). Applications translate
codes into messages; `message` is never shown to users.

## 12. Privacy and security notes

- The beacon and the TXT record carry only the identity of §3: no library
  data. Game titles and file names travel only inside TLS, and only to a
  device the user chose.
- Every size limit is checked **before** parsing: 1024 bytes for a beacon,
  1 MiB for a request body.
- Comparisons of fingerprints and commitments are constant-time.
- Known limits:
  - Networks with **client/AP isolation** (common on guest Wi-Fi) block both
    discovery and the session. The manual address does not help there.
  - A **firewall** on the receiver must allow TCP on the advertised port and
    UDP 53318 (plus mDNS, UDP 5353).
  - A device **name is self-declared**: anyone on the network can call itself
    "Living room PC". The verification code, not the name, is what proves who
    is on the other end.
  - TLS hides content, not the fact that two devices are talking.

## 13. Constants

| Name | Value |
| --- | --- |
| Protocol version (`v` / `vmin`) | 1 / 1 |
| Version header | `OpenEmux-Share-Version` |
| mDNS service type | `_openemux._tcp.local.` |
| Beacon group / port / TTL | `239.255.77.77` / `53318` / 1 |
| Beacon interval / peer expiry | 2 s / 7 s |
| Beacon size limit | 1024 bytes |
| HTTPS port | `53319` preferred; any free port if taken, always the one advertised |
| Request body limit | 1 MiB |
| Offer lifetime | 60 s |
| TLS | 1.3 only; 10 s connect/handshake (3 s for middle addresses, 16 s across a peer's addresses), 30 s idle |
| Manifest limits | 2000 items, names ≤ 255 bytes |
| Name limit | 64 characters |
| URI scheme | `openemux-share://` |
