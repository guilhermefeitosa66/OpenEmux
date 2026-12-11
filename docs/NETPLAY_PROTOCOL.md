# OpenEmux Play Together Check, protocol 2

What two OpenEmux apps say to each other **before** RetroArch connects them
for a game together: the host proves the joiner knows the one-time code,
tells it which game and which emulator it plays, and the joiner says whether
it has the very same file and core. Only then does the host start its game
and tell the joiner where to connect. It is the single reference for every
implementation: the desktop's is `src/openemux/core/netplay_check.py` and
`src/openemux/core/netplay.py`, the Android app's lives in the
`openemux-android` repository (issue 1285: `NetplayCheck.kt`, `CheckSides.kt`
and `OfferJudge.kt` under `pkg/android/openemux/src/main/java/com/openemux/mobile/netplay/`). Nothing here requires reading
either; the shared test vectors (section 12) pin it down byte for byte where
prose could be read two ways.

The key words MUST, MUST NOT, SHOULD, SHOULD NOT and MAY are to be read as in
RFC 2119.

## Contents

1. [Why a check](#1-why-a-check)
2. [Roles and transport](#2-roles-and-transport)
3. [Versioning](#3-versioning)
4. [The exchange](#4-the-exchange)
5. [The proof](#5-the-proof)
6. [The offer](#6-the-offer)
7. [Judging the offer](#7-judging-the-offer)
8. [Statuses and errors](#8-statuses-and-errors)
9. [Limits and timeouts](#9-limits-and-timeouts)
10. [After the check: the session](#10-after-the-check-the-session)
11. [Security notes](#11-security-notes)
12. [Test vectors](#12-test-vectors)
13. [Constants](#13-constants)
14. [The join link (QR code)](#14-the-join-link-qr-code)

## 1. Why a check

RetroArch only *warns* when the two players run different files or cores, and
a session on two different dumps starts and then desyncs. RetroArch's own
password, when the host sets one, makes a stock RetroArch client open its own
"Enter netplay server password" dialog. So OpenEmux checks the game, the core
and the code itself, on its own channel, and RetroArch runs with no password
and one connection (section 10).

## 2. Roles and transport

- The **host** offers a game and waits; the **joiner** typed the host's
  address and code.
- The channel is one **TCP** connection from the joiner to the host, on the
  **check port**: RetroArch's netplay port plus one (`55435 + 1 = 55436`). A
  host SHOULD listen on IPv6 and IPv4 where it can.
- The host listens **only while its "Play together" screen is open**, and
  stops once its game has started.
- Every message is **one JSON object on one line**: UTF-8, terminated by
  `\n`, at most `MAX_LINE` (8192) bytes without the terminator. Key order and
  whitespace inside the line do not matter. A line that is longer, not UTF-8,
  not JSON or not an object is a protocol error (`protocol_error`).
- Fields a receiver does not know MUST be ignored.
- The exchange does not depend on how the two ends got connected. Besides its
  listener, a host MAY run it over any connected byte stream, and a joiner
  likewise: a link through a relay for internet play (issue 1283) is one. The
  messages, the order and the limits are the same. The Android app speaks the
  relay too (issue 1278): its check runs over a relay link exactly as the
  desktop's does, and its invites follow `tests/fixtures/netplay/invite_vectors.json`.

## 3. Versioning

The host's first line carries the protocol version, `PROTOCOL`, today **2**.

- The joiner MUST NOT go on with a host of another version. When the host's
  `hello` names another version, the joiner SHOULD answer
  `{"error": "protocol", "protocol": <its own version>}` and then MUST hang
  up, and shows "update both" (`protocol_error`).
- A host that receives, instead of a proof, either
  `{"error": "protocol", ...}` or a line with `"t": "hello"` and a `v` field
  (the first line of the Android app's check before this protocol:
  `{"t": "hello", "v": 1, "n": ...}`) MUST treat it as a joiner of another
  version: it hangs up and MUST NOT count it as a wrong code. It reports
  `protocol` (section 8) **once** for as long as its screen is open: the
  report comes before any proof, so anyone on the network could otherwise
  repeat it. Any other line without a proof is a wrong code.
- The other way round, a host running the Android app's earlier check waits
  for the joiner to speak first and hangs up after 5 s of silence; the joiner
  sees the hang-up before its own first read times out (10 s) and shows
  `protocol_error`, never `unreachable`.
- `PROTOCOL` goes up whenever a peer on the current version would misread a
  message: a field that changes meaning or type, a step added or removed, a
  new required field. Optional fields a receiver ignores, and messages only
  ever sent to or recognised from peers of another version (the two above),
  do not bump it.
- History: **1** was the desktop before issue 1105, whose host still set a
  RetroArch password; **2** (issue 1105) sets none. The Android app's check
  before issue 1285 spoke a different exchange (the joiner first) under its own
  version 1 and is not compatible with either.

## 4. The exchange

`H` is the host, `J` the joiner. Each step waits for the previous one.

| # | From | Message | Notes |
|---|------|---------|-------|
| 1 | H | `{"hello": 2, "nonce": "<hex>"}` | A fresh nonce per connection: 16 random bytes as 32 lowercase hex digits. Or, when the code is locked (section 9), `{"error": "wrong_code"}` and hang up. |
| 2 | J | `{"proof": "<hex>"}` | Section 5. |
| 3 | H | `{"offer": {...}}` | Section 6. Or `{"error": "wrong_code"}` and hang up. |
| 4 | J | `{"status": "<status>", "nick": "<name>"}` | Section 7. Anything but `ready` ends the check; the joiner hangs up. |
| 5 | H | `{"go": <port>}` | Only after `ready`, once the host's game is running and RetroArch accepts connections on `<port>` (an integer, 1 to 65535). Or `{"error": "host_failed"}`. |

After step 5 both ends close the connection. On `go` the joiner starts its
own game, with RetroArch connecting to the host's address on `<port>`.

The host serves **one joiner at a time**, whichever way it came in; once its
game has started, it closes any further connection without a word.

A joiner hanging up at any step is only logged by the host, which keeps
waiting with the same code. A host hanging up before step 1 is
`protocol_error` for a joiner on a direct connection (the address answered
with something that is not this protocol); a link through a relay MAY call it
`unreachable`, since the relay closes a link whose session is gone.

## 5. The proof

```
code  = the typed code with every whitespace character (Unicode's, tabs and
        line breaks included) and every "-" removed, then upper-cased
proof = lowercase hex of HMAC-SHA256(key = UTF-8 bytes of code,
                                     message = ASCII bytes of the nonce)
```

The code is six characters of `23456789ABCDEFGHJKMNPQRSTUVWXYZ` (no `0`, `O`,
`1`, `I`, `L`), shown as two groups of three (`K7M-Q2P`). A code field SHOULD
only let those characters in, so in practice the rule above only removes the
dash and the spaces of a pasted code; the vectors include a tab and lower case. The host compares the
proof in constant time. A proof that is not a string of 64 lowercase hex digits
is a wrong proof, refused before the comparison (issue 1314). A wrong proof is answered with
`{"error": "wrong_code"}`, before any word about the game, and counts one
failure (section 9).

## 6. The offer

```json
{
  "offer": {
    "game": {"title": "Placeholder Quest", "console": "SFC",
             "sha256": "<64 lowercase hex>", "size": 524288},
    "core": {"filename": "snes9x_libretro.so", "name": "Snes9x",
             "version": "1.62.3"},
    "nick": "living-room-pc"
  }
}
```

| Field | Type | Meaning |
|---|---|---|
| `game.title` | string, MAY be empty | The host's name for the game; only used to tell "another version of the same game" from "no such game". |
| `game.console` | string | The console id (section 7.2). |
| `game.sha256` | string, 64 hex digits | SHA-256 of the game file exactly as it is on disk. |
| `game.size` | integer ≥ 0 | Its size in bytes. |
| `core.filename` | string | The host's core file, **as the host's platform names it** (section 7.1). |
| `core.name` | string, MAY be empty | The core's `corename` from its `.info` file. |
| `core.version` | string, MAY be empty | The core's `display_version` from its `.info` file. |
| `nick` | string | The host's player name, as RetroArch will show it. |

A joiner MUST reject an offer where a required field is missing or of the
wrong type (`protocol_error`). A received `nick` is made safe before it is
shown: control characters removed, trimmed, at most 31 characters (RetroArch's
nickname field holds 32 bytes with the terminator).

## 7. Judging the offer

The joiner answers `ready` only when **all** of these hold, checked in this
order; the first that fails gives the status.

1. **The file.** Among the joiner's games of that console, one has exactly
   `game.size` bytes and `game.sha256` (only files of that size are hashed).
   None: `different_game` when a game of the same title is there (titles
   compared on their letters and digits only, case-insensitively, against the
   game's name and its file name), `missing_game` otherwise.
2. **The game it started from.** The joiner opened "Play together" from a game
   of its library. When the matching file is another entry than that one, the
   status is `other_game`. When the game it started from is of the host's
   console, it is searched first, so another copy of the same file elsewhere
   does not count against it.
3. **The core.** The host's core, mapped to the joiner's own file of the same
   core (7.1), is allowed for the console (7.3) and installed: otherwise
   `core_missing`.
4. **The core's identity.** The joiner's `.info` `corename` and
   `display_version` of that core equal `core.name` and `core.version`, an
   unknown value counting as the empty string (so unknown on both sides is
   the same): otherwise `core_version`.

### 7.1 Core identity across platforms

A core is the same core on every platform when its **stem** is the same. The
stem of a filename is its last path component with:

1. the extension removed: `.so`, `.dll` or `.dylib`;
2. then, when what is left ends in `_libretro_android`, the `_android` removed.

| File | Platform | Stem |
|---|---|---|
| `snes9x_libretro.so` | Linux | `snes9x_libretro` |
| `snes9x_libretro.dll` | Windows | `snes9x_libretro` |
| `snes9x_libretro.dylib` | macOS | `snes9x_libretro` |
| `snes9x_libretro_android.so` | Android | `snes9x_libretro` |

A receiver maps the offer's file to its own: `<stem>.so` on Linux, `.dll` on
Windows, `.dylib` on macOS, `<stem>_android.so` on Android. The Android app's
core ids are the stem without `_libretro` (`snes9x`, `genesis_plus_gx`).

The same core built for two architectures (x86_64 and arm64) is assumed to
stay in sync. Should a core be found not to, a later version will add a
per-core "same platform only" rule, which adds a field to the offer and bumps
`PROTOCOL`.

### 7.2 Console ids

The offer names the console by its canonical id. The consoles that play
together, the only ones a host offers:

| Id | Console |
|---|---|
| `FC` | NES / Famicom |
| `SFC` | Super Nintendo / Super Famicom |
| `MD` | Mega Drive / Genesis |
| `SMS` | Master System |

A receiver SHOULD also resolve its own aliases (`NES`, `SNES`, `Genesis`...) to
these ids before judging; a console it does not allow is judged like a game it
does not have (`missing_game`).

### 7.3 The allowed cores

Only consoles and cores seen staying in sync in a real session play together
(the study in issue 830), and both apps use the same table. By stem:

| Console | Cores |
|---|---|
| `FC` | `nestopia_libretro`, `fceumm_libretro`, `mesen_libretro` |
| `SFC` | `snes9x_libretro` |
| `MD` | `genesis_plus_gx_libretro`, `picodrive_libretro` |
| `SMS` | `genesis_plus_gx_libretro`, `gearsystem_libretro` |

A host MUST NOT offer a game whose console or core is not in this table; a
joiner treats an offer of a core outside it as `core_missing`.

## 8. Statuses and errors

The joiner's statuses (step 4) and what each side shows:

| Status | Joiner shows | Host shows, and keeps waiting |
|---|---|---|
| `ready` | "Starting the game…" | "Starting the game for you and *name*…" |
| `missing_game` | You don't have *game* | *name* doesn't have this game |
| `different_game` | You don't have the same version of *game* | *name* doesn't have the same version |
| `other_game` | The other side plays *game*; join from it | *name* opened another game |
| `core_missing` | You don't have the emulator *core*, and where to install it | *name* doesn't have the emulator *core* |
| `core_version` | Your *core* is another version; update both | *name* has another version of *core* |

A status not in this table is a protocol error for the host.

The joiner's errors, besides the statuses above:

| Error | When | Joiner shows |
|---|---|---|
| `unreachable` | Could not connect, or the host went quiet past a timeout. | Couldn't reach *address* |
| `wrong_code` | `{"error": "wrong_code"}` at step 1 or 3. | That code doesn't match |
| `host_failed` | `{"error": "host_failed"}` at step 5. | The game didn't start on the other side |
| `protocol_error` | Anything else: another version (section 3), a malformed line or offer, a hang-up before step 1. | The other side answered something OpenEmux doesn't understand; update both |

The host's report of a joiner on another version is `protocol`: "Someone
tried to join with another version of OpenEmux. Update OpenEmux on both
devices."

Wording is each app's own; the meaning of each row is not.

## 9. Limits and timeouts

| What | Value |
|---|---|
| Longest line (`MAX_LINE`) | 8192 bytes |
| Any read or write, unless below (`IO_TIMEOUT`) | 10 s |
| Host waiting for step 4; joiner judging (`JUDGE_TIMEOUT`) | 120 s (the joiner may hash a few files) |
| Joiner waiting for step 5 (`GO_TIMEOUT`) | 200 s: it MUST outlast the host's own start (up to 120 s) plus its wait for RetroArch to accept connections (30 to 60 s) |
| Wrong codes before the host locks the code (`MAX_FAILED_PROOFS`) | 20, for as long as the host's screen is open |

Once locked, the host answers every connection with
`{"error": "wrong_code"}` at step 1. A joiner of another version (section 3)
counts as no failure.

## 10. After the check: the session

On `go`, RetroArch takes over: the host's RetroArch listens on the netplay
port, the joiner's connects to it with `--connect <host address> --port <go>`.
Both apps MUST force RetroArch onto these settings for the session:

| Setting | Value | Why |
|---|---|---|
| `netplay_public_announce` | `false` | Never listed on the public lobby. |
| `netplay_use_mitm_server`, `netplay_nat_traversal` | `false` | No third party; internet play goes through OpenEmux's own relay (issue 1283). |
| `netplay_max_connections` | `1` | Two players, one slot. |
| `netplay_allow_slaves`, `netplay_start_as_spectator` | `false` | |
| `netplay_password`, `netplay_spectate_password` | empty | The check is the gate (section 1). |
| `netplay_allow_pausing` | `false` | |
| `rewind_enable`, `cheevos_enable`, `savestate_auto_load` | `false` | Each breaks or desyncs a session. |

The actions that break a session (pause, fast-forward, slow motion, rewind,
and on the joiner loading a state) are unbound for the session.

**The end of a session is RetroArch's.** When either player leaves, or the
connection is lost, RetroArch drops the other side, and each app learns it from
RetroArch (on the desktop, its log lines `... has disconnected` /
`Netplay disconnected`) and tells its player that the other one left. The
Android app's engine also logs `[Netplay] Stalled out` where RetroArch drops a
peer gone silent, so the phone can say the connection was lost; that is local
to the app and nothing on the wire. The
check's connection is not kept for the game and carries no end-of-session
message. A later version MAY add one (a goodbye with a reason, which a relay
link would carry like the rest), and that bumps `PROTOCOL`.

On the host, a player joining RetroArch under another name than the `nick` the
check let through is someone else who reached the open port first; the host
SHOULD end the session.

## 11. Security notes

- The code is never sent as such. It is no secret from someone recording the
  network, though: six characters can be found from a nonce and its proof by
  trying them all. That is accepted for a session on one's own network, whose
  only slot is taken by the first player in; a relay link for internet play
  adds its own session id.
- A wrong code learns nothing about the game: the offer comes only after a
  good proof.
- Everything received is data: lines are bounded, names cleaned, ports range
  checked, and nothing received is ever run, opened as a path or fetched.

## 12. Test vectors

`tests/fixtures/netplay/check_vectors.json` in the desktop repository is the
machine-readable half of this document: our own synthetic data (made-up
titles, paths and hashes), MIT, meant to be copied as is into any other
implementation's tests. The desktop's `tests/test_netplay_vectors.py` replays
it. It holds:

- `protocol`, `ports` and `allowed_cores`: the constants and the table of
  section 7.3;
- `proofs`: codes as typed, nonces and the expected proof;
- `core_ids`: filenames of every platform, their stem and the consoles that
  allow them;
- `transcripts`: whole exchanges with a fixed code and nonce, each line marked
  `host` or `joiner`, the joiner's verdict, the expected result on the joiner
  (`{"go": port}` or `{"error": code}`), what the host reports (`[status,
  nick]` pairs), its wrong-code count before and after, and which `sides` an
  implementation can be replayed as (a transcript whose other end is not
  protocol 2 only makes sense from one side);
- `judging`: an offer, the joiner's library (path, size, SHA-256), its
  installed cores by stem with their name and version, the game it started
  from, and the expected status.

`tests/fixtures/netplay/link_vectors.json` does the same for the join link
(section 14): links to write from given values, links to read with what they
carry, and links to refuse with the reason. The desktop's
`tests/test_netplay_link.py` replays it.

## 13. Constants

| Name | Value |
|---|---|
| `PROTOCOL` | 2 |
| Netplay port (RetroArch) | 55435 |
| Check port | 55436 |
| `MAX_LINE` | 8192 |
| `IO_TIMEOUT` | 10 s |
| `JUDGE_TIMEOUT` | 120 s |
| `GO_TIMEOUT` | 200 s |
| `MAX_FAILED_PROOFS` | 20 |
| Code alphabet | `23456789ABCDEFGHJKMNPQRSTUVWXYZ` |
| Code length | 6 |
| Nickname | 31 characters |

## 14. The join link (QR code)

A host shows what the joiner types, the address and the code or the invite,
also as a QR code (issue 1354), so a phone joins by scanning it. The QR code
carries one **join link**, a URI:

```
openemux://play?v=1&address=<address>&code=<code>      same network
openemux://play?v=1&invite=<invite>                     over the internet
```

- **Writing.** `v` is the link's version, today **1**, and comes first. On
  the same network, `address` is the host's address the joiner connects to
  (an IPv4 address or a host name; a host with several gives the one it lists
  first, the address its default route leaves from) and `code` the one-time
  code without its dash (`K7P4QX`). Over the internet, `invite` is the invite
  as the host shows it (`1-MADRID-K7P-4QX-...`), and there is no link until
  the relay opened a session. Values are URL-encoded (`application/x-www-form-urlencoded`).
  There is no port: the check port is fixed (section 2).
- **Reading.** The scheme (`openemux`) and the host (`play`) are compared
  case-insensitively; the path is empty or `/`. A reader MUST refuse:
  - a link whose `v` is missing or empty, or with `v`, `address`, `code` or
    `invite` given twice, as **invalid** (a parameter it does not know is
    ignored however often it comes);
  - a link whose `v` is not `1` as **another version** ("update OpenEmux"),
    by name, rather than misreading it;
  - a link with both an `invite` and an `address` or a `code`, or with
    neither a whole `address`+`code` pair nor an `invite`, as **invalid**.

  The code is read like a typed code (section 5: case, dashes and spaces do
  not matter) and MUST then be six characters of the code's alphabet. The
  invite is read with the invite's own rules
  (`tests/fixtures/netplay/invite_vectors.json`): an invite of a newer format
  makes the link **another version**, any other bad invite **invalid**. An
  address is at most 253 characters of letters, digits and `.:-[]%_`.
  Parameters a reader does not know MUST be ignored, so an optional field can
  be added without a new version; a field a reader must understand bumps `v`.
- **What a reader does with it.** It fills the join screen (the address and
  the code, or the invite) and the player still confirms with Join: a link
  never starts a game by itself, and the check (sections 4 and 5) runs as if
  the values had been typed. Everything in it is data (section 11).
- **The QR code.** Error correction M, a quiet zone of four modules, dark
  modules on white whatever the app's theme. A link is short (under 100
  characters), so the code stays small enough for a phone's camera at arm's
  length on a computer screen and across a room on a television.
- A link names the `openemux` scheme so a phone's own camera app can hand it
  to an OpenEmux that registered it (the Android app, issue 1355). The
  desktop shows links and does not read them.
