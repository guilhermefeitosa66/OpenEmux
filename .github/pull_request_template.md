<!--
Base this on `develop`, not `main`. `main` only ever moves through a release PR.
Give the PR title the shape of a commit message: [issue-<id>] <type>: <summary>
-->

## What this changes

<!-- What the change does and, more importantly, why. If it fixes a bug, say
     what the broken behavior was, so the diff can be read against it. -->

## Related issue

<!-- Reference it in prose: "Related to #123".

     Do NOT write "Closes #123", "Fixes #123" or "Resolves #123". Issues in
     this repository stay open after the merge so the change can be verified in
     review; a closing keyword skips that step. -->

Related to #

## How it was verified

<!-- What you actually ran or looked at. "CI is green" is not this section:
     the suite cannot build most GTK widgets, so a UI change has to have been
     seen running. `make devbox-app` starts it on its own X server without
     taking over your desktop. A visible change needs screenshots here,
     before and after (`make devbox-shot`), with the demo library. -->

## Checklist

- [ ] I read [docs/PRODUCT.md](https://github.com/guilhermefeitosa66/OpenEmux/blob/develop/docs/PRODUCT.md) and this change fits it.
- [ ] No ROM, BIOS, firmware, key, save, unlicensed art/font, secret or code under an incompatible licence (see "What never goes into a pull request" in CONTRIBUTING.md). New third-party pieces are credited in `THIRD_PARTY_NOTICES.md`.
- [ ] UI follows [docs/design/LOOKBOOK.md](https://github.com/guilhermefeitosa66/OpenEmux/blob/develop/docs/design/LOOKBOOK.md); new components were added to it; screenshots are attached. Or this PR changes nothing visible.
- [ ] Targets `develop`.
- [ ] Commits follow `[issue-<id>] <type>: <summary>`.
- [ ] `make test` and `make lint` pass locally.
- [ ] `tests/regression/TESTBOOK.md` is updated, or this PR changes no user-facing behavior.
- [ ] Documentation is updated, or none was affected.
- [ ] The person who reported or suggested this has a `Co-authored-by` trailer and an entry in `CONTRIBUTORS.md`, or this came from nobody but me.
