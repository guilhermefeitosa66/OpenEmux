#!/usr/bin/env bash
#
# Host-side driver for the OpenEmux devbox: one distrobox container on the
# current Ubuntu LTS, with an X server of its own, where the app runs from this
# checkout without taking over the developer's screen.
#
#   devbox/devbox.sh up               create, provision, start the session
#   devbox/devbox.sh app start        launch the app on the virtual display
#   devbox/devbox.sh shot /tmp/a.png  capture it
#   devbox/devbox.sh xdo key ctrl+f   drive it
#
# DEVBOX_WAYLAND=1 in the environment (`make ... WAYLAND=1`) aims every tool
# at the container's headless Wayland session instead of its X display.
#
# The Makefile wraps this: `make devbox`, `make devbox-shot`, ...
#
# This is NOT packaging/testenv/. That matrix installs *release artifacts* the
# way a user would, borrowing the developer's real display -- which is exactly
# what makes it unusable while somebody is working. This one runs the *source*,
# on a display nobody is looking at.
#
# Mounted in:
#   /openemux/devkit          this directory (read-only), holding the tools
#   <checkout>                at its real path, so edits are live
#
# The container gets a HOME of its own under DEVBOX_ROOT. That is the whole
# point: ~/.openemux in there is throwaway, and the developer's real config,
# library and playlists are never opened.

set -euo pipefail

SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
REPO_ROOT=$(cd -- "${SCRIPT_DIR}/.." && pwd)

# The current Ubuntu LTS, on purpose, and not the 24.04 the packages target:
# this container is where the app is developed, so it should be the newer GTK
# and libadwaita -- the floor is what packaging/testenv/ is for.
UBUNTU_IMAGE=ubuntu:26.04
IMAGE=${DEVBOX_IMAGE:-${UBUNTU_IMAGE}}
DATA_HOME=${XDG_DATA_HOME:-${HOME}/.local/share}
DEVBOX_GEOMETRY=${DEVBOX_GEOMETRY:-1600x1000}
#: A real ROM library to use instead of the synthetic one. Empty by default --
#: see devbox-seed for why a synthetic library is the better default.
DEVBOX_ROMS=${DEVBOX_ROMS:-}

info() { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m==> %s\033[0m\n' "$*" >&2; }
die()  { printf '\033[1;31m==> %s\033[0m\n' "$*" >&2; exit 1; }

# --- One devbox per agent (issue 1089) -------------------------------------
#
# A devbox is one X display and one app instance. Shared between agents, one
# agent's restart, clicks and resizes land in another's screenshots and
# recordings -- that happened, with a video being recorded at the time. So
# every agent gets a box of its own: a container, a home, a display and a VNC
# port that nobody else uses. Who "the agent" is, without anybody having to
# say so:
#
#   1. DEVBOX_AGENT, when set (`make devbox-app AGENT=x`). `shared` names the
#      maintainer's box of rule 4.
#   2. A git worktree (its .git is a file, as in every pipeline worktree): the
#      worktree's directory name. One worktree, one task, one box.
#   3. The main checkout inside a Claude Code session: that session.
#   4. Otherwise -- somebody at a terminal in the main checkout -- the shared
#      box: `openemux-devbox` on :77, the one `make devbox-view` has always
#      opened.
#
# An agent's box lives under AGENTS_DIR/<id>: its home, and agent.env, the
# record of its name, display, port and checkout. `devbox.sh down` removes the
# container and that whole directory.
AGENTS_DIR=${DEVBOX_AGENTS_DIR:-${DATA_HOME}/openemux-devbox-agents}
# Where X servers leave their lock files and sockets: /tmp, which distrobox
# shares with the host, so every display on the machine shows up here. Only
# the tests point it elsewhere.
X_LOCK_DIR=${DEVBOX_X_LOCK_DIR:-/tmp}
# The agents' displays: :100 to :163, far above anything a desktop or a nested
# session uses, with VNC on 16000 + n (loopback only, see lib.sh).
SLOT_FIRST=100
SLOT_LAST=163
VNC_PORT_BASE=${DEVBOX_VNC_PORT_BASE:-16000}
# The throwaway box the base image is built in (see build_base).
BASE_BUILD_NAME=openemux-devbox_base-build

# Lowercase letters, digits and dashes, at most 40: the id ends up in a
# container name and in a path. A longer name is cut and gets a hash of the
# whole of it, so two worktrees that differ only past the cut (…-wave-1,
# …-wave-2) do not end up sharing a box.
sanitize_id() {
	local id
	id=$(printf '%s' "$1" | tr '[:upper:]' '[:lower:]' | tr -c 'a-z0-9-' '-' \
		| tr -s '-' | sed 's/^-*//; s/-*$//')
	if [ "${#id}" -gt 40 ]; then
		id="$(printf '%s' "${id}" | cut -c1-31 | sed 's/-*$//')-$(printf '%s' "$1" | sha256sum | cut -c1-8)"
	fi
	printf '%s' "${id}"
}

resolve_agent() {
	if [ -n "${DEVBOX_AGENT:-}" ]; then
		AGENT=$(sanitize_id "${DEVBOX_AGENT}")
	elif [ -f "${REPO_ROOT}/.git" ]; then
		AGENT=$(sanitize_id "$(basename -- "${REPO_ROOT}")")
	elif [ -n "${CLAUDE_CODE_SESSION_ID:-}" ]; then
		AGENT=s-$(sanitize_id "${CLAUDE_CODE_SESSION_ID:0:8}")
	else
		AGENT=shared
	fi
	# Nothing usable left after sanitizing: never fall back to the shared box
	# for an agent that asked for one of its own.
	case "${AGENT}" in ''|s-) die "cannot derive a devbox id -- set DEVBOX_AGENT=<name>" ;; esac
	# Before 1089, a box of one's own was made by exporting DEVBOX_NAME (and
	# its root, display and port) by hand. Those boxes keep working as they
	# were: the explicit variables win, exactly as for the shared box.
	if [ -z "${DEVBOX_AGENT:-}" ] && [ -n "${DEVBOX_NAME:-}" ]; then
		AGENT=shared
	fi
}

# A display is taken when an X server holds its lock, when a socket for it
# exists with no lock to explain it, when another agent's record names it, or
# when something listens on its VNC port. A lock whose process is gone is what
# a killed container leaves behind: free (devbox-x clears it on start).
slot_taken() {
	local n=$1 rec listening holder
	if [ -e "${X_LOCK_DIR}/.X${n}-lock" ]; then
		holder=$(tr -d ' \n' <"${X_LOCK_DIR}/.X${n}-lock" 2>/dev/null || true)
		# /proc, not kill -0: that fails for a live server of another user too.
		[ -n "${holder}" ] && [ -d "/proc/${holder}" ] && return 0
	elif [ -e "${X_LOCK_DIR}/.X11-unix/X${n}" ]; then
		return 0
	fi
	for rec in "${AGENTS_DIR}"/*/agent.env; do
		[ -r "${rec}" ] || continue
		grep -qx "DEVBOX_DISPLAY=:${n}" "${rec}" && return 0
	done
	if command -v ss >/dev/null 2>&1; then
		listening=$(ss -ltnH "sport = :$((VNC_PORT_BASE + n))" 2>/dev/null || true)
		[ -n "${listening}" ] && return 0
	fi
	return 1
}

# The agent's display and port: the ones it was given before, or the first
# free pair, chosen under a lock so two agents starting at once cannot both
# take it. The container is created with them in its environment, so they
# never change for the life of that container.
allocate_slot() {
	local rec="${DEVBOX_ROOT}/agent.env" n
	if [ ! -r "${rec}" ]; then
		mkdir -p "${AGENTS_DIR}"
		exec 8>"${AGENTS_DIR}/slots.lock"
		flock -w 60 8 || die "could not take ${AGENTS_DIR}/slots.lock"
		if [ ! -r "${rec}" ]; then
			for n in $(seq "${SLOT_FIRST}" "${SLOT_LAST}"); do
				slot_taken "${n}" && continue
				mkdir -p "${DEVBOX_ROOT}"
				{
					printf 'DEVBOX_AGENT=%s\n' "${AGENT}"
					printf 'DEVBOX_NAME=%s\n' "${NAME}"
					printf 'DEVBOX_DISPLAY=:%s\n' "${n}"
					printf 'DEVBOX_VNC_PORT=%s\n' "$((VNC_PORT_BASE + n))"
					printf 'DEVBOX_CHECKOUT=%s\n' "${REPO_ROOT}"
					printf 'DEVBOX_CREATED=%s\n' "$(date +%s)"
				} >"${rec}.tmp"
				mv "${rec}.tmp" "${rec}"
				break
			done
		fi
		exec 8>&-
		[ -r "${rec}" ] || die "no free devbox display between :${SLOT_FIRST} and :${SLOT_LAST} -- see the boxes nobody removed: devbox.sh list"
	fi
	# Read, never sourced: it is a file on disk, and a value is all it holds.
	DEVBOX_DISPLAY=$(sed -n 's/^DEVBOX_DISPLAY=//p' "${rec}")
	DEVBOX_VNC_PORT=$(sed -n 's/^DEVBOX_VNC_PORT=//p' "${rec}")
}

# When the box was used last, and by which Claude Code process (none from a
# plain terminal): what the pipeline's reaper reads to tell a box in use from
# one its agent forgot (owner gone, idle for long).
mark_used() {
	[ "${AGENT}" = shared ] && return 0
	[ -d "${DEVBOX_ROOT}" ] || return 0
	printf '%s %s\n' "$(date +%s)" "${CLAUDE_PID:-}" >"${DEVBOX_ROOT}/last-used"
}

resolve_agent
if [ "${AGENT}" = shared ]; then
	NAME=${DEVBOX_NAME:-openemux-devbox}
	DEVBOX_ROOT=${DEVBOX_ROOT:-${DATA_HOME}/openemux-devbox}
	# See devbox/lib.sh for why :77 and why loopback.
	DEVBOX_DISPLAY=${DEVBOX_DISPLAY:-:77}
	DEVBOX_VNC_PORT=${DEVBOX_VNC_PORT:-5977}
else
	NAME=openemux-devbox-${AGENT}
	DEVBOX_ROOT=${AGENTS_DIR}/${AGENT}
	DEVBOX_DISPLAY=
	DEVBOX_VNC_PORT=
fi
BOX_HOME="${DEVBOX_ROOT}/home"

usage() {
	cat <<-EOF
	usage: devbox.sh <command> [args]

	  up                       create if needed, provision, start the session
	  enter                    open a shell inside it
	  exec <cmd...>            run a command inside it

	  app start|stop|restart|status|log     the app on the virtual display
	  seed [--wipe]            (re)build the throwaway config and library
	  shot [--win] [path]      screenshot
	  xdo <xdotool args...>    drive the app's window
	  res [WxH]                resize the virtual screen
	  rec start|stop|status    record it
	  tests [args...]          the unit suite, on a real display
	  verify                   is this container able to run the app?

	  view                     open a VNC viewer on the session
	  status                   container, session and app at a glance
	  x start|stop|restart     the virtual display itself
	  wl start|stop|status     the headless Wayland session itself
	  rm [--purge]             delete the container (--purge drops its home)

	  down                     the end of the work: remove this agent's box,
	                           its home and its display (the shared box: stop)
	  where                    this caller's box, as shell assignments
	  list                     every agent's box on this machine
	  base                     build the base image agents' boxes start from

	Each agent gets a box of its own (issue 1089): DEVBOX_AGENT=<id>, else the
	worktree's name, else the Claude Code session; a plain terminal in the main
	checkout gets the shared box on :77. See README.md, "One devbox per agent".

	DEVBOX_WAYLAND=1 aims app, shot, xdo and tests at the Wayland session.
	EOF
}

container_manager() {
	command -v podman 2>/dev/null || command -v docker 2>/dev/null || true
}

require_distrobox() {
	command -v distrobox >/dev/null 2>&1 || die \
		"distrobox not found. Install it with: make distrobox-install"
	[ -n "$(container_manager)" ] || die \
		"neither podman nor docker found -- distrobox needs one of them"
}

# The listing is captured, then matched. Piping it into `grep -q` works
# only while the output stays short enough for the producer to finish
# before grep exits: past that, SIGPIPE plus pipefail reports "no such
# container" for one that is right there.
container_exists() {
	local names
	names=$(distrobox list --no-color 2>/dev/null \
		| awk -F'|' 'NR>1 {gsub(/ /,"",$2); print $2}')
	grep -qx "${NAME}" <<<"${names}"
}

create_container() {
	case "${REPO_ROOT}${SCRIPT_DIR}" in
		*" "*) die "paths with spaces break distrobox --volume; move the checkout" ;;
	esac
	mkdir -p "${BOX_HOME}"

	# The checkout has to be reachable at its real path. When it lives under
	# the home, distrobox already mounts it there and a second --volume for the
	# same path is refused; when it does not, it has to be asked for.
	local -a extra=()
	case "${REPO_ROOT}/" in
		"${HOME}"/*) ;;
		*) extra+=(--volume "${REPO_ROOT}:${REPO_ROOT}:rw") ;;
	esac
	[ -n "${DEVBOX_ROMS}" ] && extra+=(--volume "${DEVBOX_ROMS}:/openemux/roms:rw")

	info "creating ${NAME} from ${IMAGE}"
	# distrobox on Docker prints "openat dev/ptmx: no such device" and exits
	# non-zero for some images while still creating a working container, so the
	# exit status is not the question -- whether the container exists is.
	distrobox create \
		--name "${NAME}" \
		--image "${IMAGE}" \
		--home "${BOX_HOME}" \
		--volume "${SCRIPT_DIR}:/openemux/devkit:ro" \
		"${extra[@]}" \
		--additional-flags "--env DEVBOX_REPO=${REPO_ROOT} \
			--env DEVBOX_DISPLAY=${DEVBOX_DISPLAY} \
			--env DEVBOX_VNC_PORT=${DEVBOX_VNC_PORT} \
			--env DEVBOX_GEOMETRY=${DEVBOX_GEOMETRY} \
			--env DEVBOX_ROMS=${DEVBOX_ROMS:+/openemux/roms}" \
		--yes || {
		container_exists || die "could not create ${NAME}"
		warn "create reported an error but ${NAME} exists -- continuing"
	}
}

start_and_wait() {
	local cm attempt=0 waited=0
	cm=$(container_manager)
	[ -n "${cm}" ] || return 0

	until "${cm}" start "${NAME}" >/dev/null 2>&1; do
		attempt=$((attempt + 1))
		[ "${attempt}" -lt 5 ] || die "could not start ${NAME}"
		warn "start failed, retrying (${attempt}/4)"
		sleep 2
	done

	# First boot installs the container's own base packages; distrobox-init
	# announces the end of that on stdout. Entering before it finishes fails
	# with "unable to find user", which looks like a broken image.
	local logs
	while [ "${waited}" -lt 900 ]; do
		logs=$("${cm}" logs "${NAME}" 2>&1 || true)
		if grep -q 'container_setup_done' <<<"${logs}"; then
			[ "${waited}" -gt 0 ] && printf '\n'
			return 0
		fi
		[ "${waited}" = 0 ] && printf '\033[1;34m==>\033[0m waiting for the container init (first boot)'
		printf '.'
		sleep 3
		waited=$((waited + 3))
	done
	printf '\n'
	die "${NAME} did not finish initialising -- see: $(container_manager) logs ${NAME}"
}

# Provisioned by the provision.sh it would run now: the marker holds the hash
# of the script that wrote it, and that is compared with the kit mounted in the
# container (the checkout it was created from), not with the checkout calling
# this -- a worktree with a different script would otherwise provision on every
# call. A container made before a package or a tool was added reads as not
# provisioned, and gets the new ones.
provisioned() {
	local cm out
	cm=$(container_manager)
	[ -n "${cm}" ] || return 1
	out=$("${cm}" exec "${NAME}" sh -c \
		'test -e /var/lib/openemux-devbox/provisioned || exit 1
		printf "%s\\n" "$(cat /var/lib/openemux-devbox/provisioned)"
		sha256sum /openemux/devkit/provision.sh
		grep -c sha256sum /openemux/devkit/provision.sh || true' \
		2>/dev/null) || return 1
	# A kit from before the hash (it only touches the marker) can never write a
	# matching one: provisioning again would run on every call, so for that kit
	# the marker existing is enough, as it always was.
	[ "$(sed -n 3p <<<"${out}")" != 0 ] || return 0
	[ "$(sed -n 1p <<<"${out}")" = "$(sed -n 2p <<<"${out}" | cut -d' ' -f1)" ]
}

container_running() {
	local cm state
	cm=$(container_manager)
	[ -n "${cm}" ] || return 1
	state=$("${cm}" inspect -f '{{.State.Running}}' "${NAME}" 2>/dev/null) || return 1
	[ "${state}" = true ]
}

provision() {
	if [ "${FORCE_PROVISION:-0}" != "1" ] && provisioned; then
		return 0
	fi
	info "provisioning ${NAME} (first run: installs the desktop bits it needs)"
	# One at a time: several pipeline seats can reach a stale container at once,
	# and parallel apt runs fail each other on the dpkg lock. The lock lives in
	# the container's /run (not /tmp, which is the host's); whoever waited
	# finds the work done and apt has nothing left to install.
	local run='flock /run/lock/openemux-devbox-provision bash /openemux/devkit/provision.sh'
	if ! distrobox enter --name "${NAME}" -- sh -c "${run}"; then
		warn "provisioning failed; restarting ${NAME} and retrying once"
		start_and_wait
		distrobox enter --name "${NAME}" -- sh -c "${run}"
	fi
}

# Everything that runs inside goes through here. --no-tty keeps the output
# clean enough to pipe: distrobox allocates a terminal otherwise, and the
# escape codes end up in whatever is capturing the result.
#
# DEVBOX_WAYLAND is handed over explicitly: distrobox does not carry the host's
# environment into `enter` reliably, and a mode that silently fell back to X11
# would report a Wayland pass that never touched Wayland.
inside() {
	distrobox enter --no-tty --name "${NAME}" -- env DEVBOX_WAYLAND="${DEVBOX_WAYLAND:-}" "$@"
}

# --- Memory ----------------------------------------------------------------
#
# A devbox holds ~2 GB while it runs, on a machine that runs many agents at
# once and has frozen when memory ran out. So a container is only created or
# started when that fits and still leaves the floor free; when it does not,
# the command waits (up to DEVBOX_MEM_WAIT seconds) rather than squeezing in.
# `memoria-livre` is the machine's own tool for exactly this question; without
# it (another machine), the same rule is read from /proc/meminfo.
DEVBOX_MEM_GB=${DEVBOX_MEM_GB:-2}
DEVBOX_MEM_WAIT=${DEVBOX_MEM_WAIT:-3600}

memory_fits() {
	if command -v memoria-livre >/dev/null 2>&1; then
		memoria-livre --precisa "${DEVBOX_MEM_GB}" >/dev/null 2>&1
		return
	fi
	awk -v n="${DEVBOX_MEM_GB}" -v floor="${MEMORIA_PISO_GB:-6}" \
		'/^MemAvailable:/ { exit !($2 / 1048576 - n >= floor) }' /proc/meminfo
}

need_memory() {
	[ "${DEVBOX_MEM_CHECK:-1}" = 0 ] && return 0
	memory_fits && return 0
	warn "not enough free memory for ${NAME} (needs ${DEVBOX_MEM_GB} GB above the floor) -- waiting up to $((DEVBOX_MEM_WAIT / 60)) min"
	local waited=0
	while [ "${waited}" -lt "${DEVBOX_MEM_WAIT}" ]; do
		sleep 30
		waited=$((waited + 30))
		memory_fits && { info "memory freed up after ${waited}s"; return 0; }
	done
	die "still not enough free memory for ${NAME} after $((DEVBOX_MEM_WAIT / 60)) min -- giving up"
}

# --- The base image --------------------------------------------------------
#
# Provisioning a box from a bare Ubuntu image takes minutes (see README, "One
# devbox per agent"), and every agent starting from zero would pay it on every
# task. So the provisioned system is committed once into an image named after
# the provision.sh that made it, and agents' boxes are created from that: the
# provisioned marker inside already matches, provision() has nothing to do,
# and the box is up in seconds. A provision.sh that changes (a branch adding a
# package) hashes differently and gets its own base on first use.
base_tag() {
	printf 'openemux-devbox-base:%s' "$(sha256sum "${SCRIPT_DIR}/provision.sh" | cut -c1-12)"
}

image_exists() {
	local cm; cm=$(container_manager)
	[ -n "${cm}" ] && "${cm}" image inspect "$1" >/dev/null 2>&1
}

build_base() {
	local tag=$1 cm old
	cm=$(container_manager)
	info "building the devbox base image ${tag} (once per provision.sh; a few minutes)"
	# A throwaway box, provisioned as usual, then committed. Done in a subshell
	# so the name, home and image it overrides stay there.
	# Every step is checked by hand: `set -e` is off inside a subshell whose
	# status is tested with `||`, and a half-provisioned box committed as the
	# base would be handed to every agent after it.
	(
		# An underscore: no agent id can produce this name (sanitize_id).
		NAME=${BASE_BUILD_NAME}
		BOX_HOME="${AGENTS_DIR}/.base-build-home"
		IMAGE=${UBUNTU_IMAGE}
		# It never starts a session: no display, no port to collide with.
		DEVBOX_DISPLAY= DEVBOX_VNC_PORT=
		# What an interrupted build left behind.
		distrobox rm --force "${NAME}" >/dev/null 2>&1 || true
		rm -rf "${BOX_HOME:?}"
		create_container || exit 1
		start_and_wait || exit 1
		provision || exit 1
		provisioned || exit 1
		"${cm}" stop "${NAME}" >/dev/null || exit 1
		"${cm}" commit "${NAME}" "${tag}" >/dev/null || exit 1
		distrobox rm --force "${NAME}" >/dev/null 2>&1 || true
		rm -rf "${BOX_HOME:?}"
	) || die "could not build ${tag} -- see the output above"
	image_exists "${tag}" || die "the build ended but ${tag} does not exist"
	# Older bases, made by an older provision.sh: the two newest stay (two
	# branches with different provision.sh files would otherwise keep deleting
	# each other's), the rest go. One still in use by a box is refused by the
	# container manager, which is the right answer. Listed newest first.
	local kept=0
	for old in $("${cm}" images --format '{{.Repository}}:{{.Tag}}' openemux-devbox-base 2>/dev/null); do
		[ "${old}" = "${tag}" ] && continue
		kept=$((kept + 1))
		[ "${kept}" -le 2 ] && continue
		"${cm}" rmi "${old}" >/dev/null 2>&1 || true
	done
}

# Sets IMAGE to the base, building it first when it does not exist yet. Under
# a lock: agents starting together wait for the first build, not race it.
use_base() {
	local tag; tag=$(base_tag)
	if ! image_exists "${tag}"; then
		mkdir -p "${AGENTS_DIR}"
		exec 7>"${AGENTS_DIR}/base.lock"
		if ! flock -n 7; then
			info "another agent is building the base image; waiting for it"
			flock -w 3600 7 || die "the base image build took over an hour -- see ${AGENTS_DIR}"
		fi
		image_exists "${tag}" || build_base "${tag}"
		exec 7>&-
	fi
	IMAGE=${tag}
}

cmd_up() {
	require_distrobox
	if ! container_exists; then
		need_memory
		# An agent's box comes from the base image unless an image was asked
		# for (DEVBOX_IMAGE) or the base is turned off (DEVBOX_BASE=0). The
		# shared box keeps provisioning in place, as it always has.
		if [ "${AGENT}" != shared ] && [ -z "${DEVBOX_IMAGE:-}" ] && [ "${DEVBOX_BASE:-1}" != 0 ]; then
			use_base
		fi
		create_container
	elif ! container_running; then
		need_memory
	fi
	start_and_wait
	provision
	inside devbox-x start
}

ensure_up() {
	require_distrobox
	if ! container_exists; then
		cmd_up
		return
	fi
	# Running but provisioned by an older provision.sh: catch up first. A
	# stopped container is checked on the next call, once `enter` has
	# started it -- starting it here just to ask would cost seconds every time.
	# To stderr: the tools' stdout is often captured (a screenshot path, a
	# window id), and apt's progress does not belong in it.
	if container_running; then
		provisioned || provision >&2
	else
		# `inside` starts a stopped container on its own; the memory question
		# comes first. To stderr, like the line above.
		need_memory >&2
	fi
}

cmd_view() {
	local addr="127.0.0.1:${DEVBOX_VNC_PORT}"
	local viewer
	for viewer in vncviewer xtightvncviewer gvncviewer remmina vinagre; do
		if command -v "${viewer}" >/dev/null 2>&1; then
			info "${viewer} ${addr}"
			case "${viewer}" in
				remmina) exec remmina -c "vnc://${addr}" ;;
				*) exec "${viewer}" "${addr}" ;;
			esac
		fi
	done
	warn "no VNC viewer on this host. The session is waiting at ${addr}:"
	printf '    sudo apt install tigervnc-viewer   # then: vncviewer %s\n' "${addr}" >&2
	printf '    or capture it instead:  make devbox-shot OUT=/tmp/devbox.png\n' >&2
	exit 1
}

cmd_status() {
	printf 'agent       %s\n' "${AGENT}"
	printf 'container   %s\n' "${NAME}"
	printf 'display     %s\n' "${DEVBOX_DISPLAY}"
	printf 'home        %s\n' "${BOX_HOME}"
	printf 'checkout    %s\n' "${REPO_ROOT}"
	printf 'captures    %s/devbox-out\n' "${BOX_HOME}"
	printf 'vnc         127.0.0.1:%s\n\n' "${DEVBOX_VNC_PORT}"
	if ! container_exists; then
		printf 'not created yet -- make devbox-up\n'
		return 0
	fi
	# Asked of the container manager rather than printed from `distrobox list`:
	# that table carries the image labels and the whole mount list, and one row
	# of it buries everything below in several screens of text.
	local cm; cm=$(container_manager)
	[ -n "${cm}" ] && printf 'state       %s\n\n' \
		"$("${cm}" ps -a --filter "name=^${NAME}$" --format '{{.Status}}' 2>/dev/null)"
	inside devbox-x status 2>/dev/null || printf 'session     down\n'
	inside devbox-wl status 2>/dev/null || true
	inside devbox-app status 2>/dev/null || true
}

cmd_rm() {
	local purge=0
	[ "${1:-}" = "--purge" ] && purge=1
	# An agent's box with its home gone is a box gone: the record goes too.
	if [ "${purge}" = 1 ] && [ "${AGENT}" != shared ]; then
		cmd_down
		return
	fi
	require_distrobox
	if container_exists; then
		inside devbox-x stop >/dev/null 2>&1 || true
		info "removing ${NAME}"
		distrobox rm --force "${NAME}" >/dev/null
	else
		warn "${NAME} does not exist"
	fi
	if [ "${purge}" = 1 ]; then
		info "purging ${BOX_HOME}"
		rm -rf "${BOX_HOME:?}"
	fi
}

# Where this caller's box is, as shell assignments (`eval "$(devbox.sh
# where)"`): what a skill or a person needs to find the app log, the captures
# or the display, now that the home is not one fixed path. Creates no
# container; an agent's display is reserved here if it had none yet.
cmd_where() {
	printf 'DEVBOX_AGENT=%q\n' "${AGENT}"
	printf 'DEVBOX_NAME=%q\n' "${NAME}"
	printf 'DEVBOX_HOME=%q\n' "${BOX_HOME}"
	printf 'DEVBOX_DISPLAY=%q\n' "${DEVBOX_DISPLAY}"
	printf 'DEVBOX_VNC_PORT=%q\n' "${DEVBOX_VNC_PORT}"
	printf 'DEVBOX_CHECKOUT=%q\n' "${REPO_ROOT}"
}

# Every agent box on this machine, from the records, with its container state.
cmd_list() {
	local cm rec id name disp checkout state used age
	cm=$(container_manager)
	printf '%-28s %-6s %-12s %-8s %s\n' AGENT DISPLAY STATE IDLE CHECKOUT
	for rec in "${AGENTS_DIR}"/*/agent.env; do
		[ -r "${rec}" ] || continue
		id=$(sed -n 's/^DEVBOX_AGENT=//p' "${rec}")
		name=$(sed -n 's/^DEVBOX_NAME=//p' "${rec}")
		disp=$(sed -n 's/^DEVBOX_DISPLAY=//p' "${rec}")
		checkout=$(sed -n 's/^DEVBOX_CHECKOUT=//p' "${rec}")
		state=absent
		if [ -n "${cm}" ]; then
			state=$("${cm}" inspect -f '{{.State.Status}}' "${name}" 2>/dev/null) || state=absent
		fi
		age=-
		if [ -r "$(dirname "${rec}")/last-used" ]; then
			used=$(cut -d' ' -f1 "$(dirname "${rec}")/last-used")
			age="$(( ($(date +%s) - used) / 60 ))m"
		fi
		[ -d "${checkout}" ] || checkout="${checkout} (gone)"
		printf '%-28s %-6s %-12s %-8s %s\n' "${id}" "${disp}" "${state}" "${age}" "${checkout}"
	done
}

# The end of an agent's work: its container, its Xvnc and its home, gone, and
# the display back in the pool. Never anyone else's: the name is the caller's
# own (or the DEVBOX_AGENT it names). The shared box is the maintainer's, so
# for it this only stops it -- `rm` still exists for that one.
cmd_down() {
	if [ "${AGENT}" = shared ]; then
		require_distrobox
		if container_running; then
			inside devbox-x stop >/dev/null 2>&1 || true
			distrobox stop -Y "${NAME}" >/dev/null 2>&1 || true
			info "stopped ${NAME} (the shared box is kept; recreate it with: make devbox-rm PURGE=1 && make devbox-up)"
		fi
		return 0
	fi
	# The container is asked about directly, and any doubt stops here: a
	# record removed while its container lives on would hand its display to
	# the next agent and leave a box no tool can find.
	local cm; cm=$(container_manager)
	[ -n "${cm}" ] || die "no podman or docker: cannot tell whether ${NAME} exists, so its record stays"
	"${cm}" info >/dev/null 2>&1 || die "${cm} is not answering: cannot tell whether ${NAME} exists, so its record stays"
	if "${cm}" inspect "${NAME}" >/dev/null 2>&1; then
		# The app and the session first, so they end cleanly; removing the
		# container would kill them anyway (they live in its cgroup).
		container_running && command -v distrobox >/dev/null 2>&1 \
			&& { inside devbox-x stop >/dev/null 2>&1 || true; }
		distrobox rm --force "${NAME}" >/dev/null 2>&1 || "${cm}" rm -f "${NAME}" >/dev/null 2>&1 || true
		! "${cm}" inspect "${NAME}" >/dev/null 2>&1 || die "could not remove ${NAME}; its record stays"
		info "removed ${NAME}"
	fi
	case "${DEVBOX_ROOT}" in
		"${AGENTS_DIR}"/?*)
			if [ -e "${DEVBOX_ROOT}" ]; then
				rm -rf "${DEVBOX_ROOT:?}"
				info "removed ${DEVBOX_ROOT}"
			fi
			;;
		*) die "refusing to remove ${DEVBOX_ROOT}: not under ${AGENTS_DIR}" ;;
	esac
}

main() {
	local cmd=${1:-}
	[ $# -gt 0 ] && shift || true
	# An agent's display is reserved the first time it needs one; the
	# commands that only read or remove never reserve it (they read the
	# record when there is one).
	case "${cmd}" in
		list|down|base|-h|--help|help|"") ;;
		status|view|rm)
			if [ "${AGENT}" != shared ] && [ -r "${DEVBOX_ROOT}/agent.env" ]; then
				allocate_slot
			fi
			;;
		*)
			if [ "${AGENT}" != shared ]; then
				allocate_slot
				mark_used
			fi
			;;
	esac
	case "${cmd}" in
		up)      cmd_up ;;
		enter)
			ensure_up
			distrobox enter --name "${NAME}" -- bash -lc \
				'devbox-x start >/dev/null; devbox-verify; exec bash'
			;;
		exec)    ensure_up; inside "$@" ;;

		# The tools, one for one. Each ensures the container is up first, so a
		# single command from a cold start does the right thing.
		app)     ensure_up; inside devbox-app "$@" ;;
		seed)    ensure_up; inside devbox-seed "$@" ;;
		shot)    ensure_up; inside devbox-shot "$@" ;;
		xdo)     ensure_up; inside devbox-xdo "$@" ;;
		res)     ensure_up; inside devbox-res "$@" ;;
		rec)     ensure_up; inside devbox-rec "$@" ;;
		# OPENEMUX_TESTS_PRIVATE_DISPLAY tells tests/gtk_display.py the display
		# is the box's own Xvnc, not somebody's desktop (issue #528). devbox-tests
		# sets it too, but the tools come from the checkout the container was
		# created from, and this driver is the one in the checkout being tested.
		# Only here: devbox-tests points DISPLAY at the Xvnc, while a bare
		# `exec` keeps the host's DISPLAY, where the marker would be a lie.
		tests)   ensure_up; inside env OPENEMUX_TESTS_PRIVATE_DISPLAY=1 devbox-tests "$@" ;;
		verify)  ensure_up; inside devbox-verify ;;
		x)       ensure_up; inside devbox-x "$@" ;;
		wl)      ensure_up; inside devbox-wl "$@" ;;

		view)    cmd_view ;;
		status)  cmd_status ;;
		rm)      cmd_rm "$@" ;;
		down)    cmd_down ;;
		where)   cmd_where ;;
		list)    cmd_list ;;
		base)    require_distrobox; use_base; info "base image ${IMAGE}" ;;
		-h|--help|help|"") usage ;;
		*) usage; exit 1 ;;
	esac
}

main "$@"
