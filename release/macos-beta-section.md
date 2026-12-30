<!--
The macOS section every release's notes carry while macOS is a beta (issue 1110).
Copy it into release/RELEASE_NOTES_v<X.Y.Z>.md, after the Linux/Windows
downloads, with <X.Y.Z> filled in. The .dmg files are attached by
.github/workflows/macos.yml, dispatched at release step 8.
-->
## macOS (beta)

macOS is a **beta**, tested by the community: the maintainer has no Mac. Two disk images, each with RetroArch inside:

- **Apple Silicon** (M1 and later): `OpenEmux-<X.Y.Z>-macos-arm64.dmg`, macOS 15 Sequoia or newer.
- **Intel**: `OpenEmux-<X.Y.Z>-macos-x86_64.dmg`, macOS 15 Sequoia or newer. Nobody has tested this one yet.

The app is **not signed with an Apple Developer ID**. Drag OpenEmux to Applications, try to open it once, then go to **System Settings → Privacy & Security** and click **Open Anyway**. The RetroArch inside is OpenEmux's own build (RetroArch 1.22.2 with OpenEmux patches), signed the same way: if games do not start, look there for a message about RetroArch and click **Open Anyway** for it too.

Found a problem on your Mac? [Open an issue](https://github.com/guilhermefeitosa66/OpenEmux/issues/new) with your Mac model and macOS version.
