# shellcheck shell=bash disable=SC2154 # app_* / image / container are set by the sourcing script
# Shared install / update flow for desktop apps baked into a locally built
# image. Apps with an app_entry are deployed without Distrobox: on the host with
# app_runtime=host, otherwise directly under Podman.
#
# The sourcing script sets:
#   app_name     human-readable name for messages and notifications ("Claude")
#   app_id       prefix for the install script and systemd units ("claude-desktop")
#   app_dir      directory holding Containerfile and distrobox.ini
#   app_icon     icon name for notifications
#   app_process  process name (comm) of the running app, matched with `pgrep -x`
#   image        local image tag
#   container    Distrobox container name
# and defines:
#   app_versions                 print "BUILD_ARG=VERSION" lines, one per pinned
#                                package, for the newest upstream versions
#   app_remove_stale_launchers   (optional) run after the container is recreated
# and optionally sets:
#   app_executable_path  executable path used to disambiguate matching process names
#   app_auto_stop        set to "yes" to let --if-newer stop the direct Podman
#                        app automatically when the desktop is locked/idle and
#                        all local sessions are idle (via desktop-app-idle.py)
#   app_runtime          set to "host" to copy the app out of the image and run
#                        it on the host. Then also set:
#     app_host_tree      the app's directory in the image
#     app_host_binary    its main executable, relative to app_host_tree
#     app_wayland_flags  (optional) array of arguments added in a Wayland session
#   app_can_auto_stop    (optional) override the auto-stop readiness check
#   app_timer_calendar   OnCalendar= of the update timer, e.g. "*-*-* 02:30:00
#                        Asia/Taipei" to run soon after upstream usually publishes.
#                        Default: daily, at a random time in the first hour.
#
# The pinned versions are passed to `podman build` as build args, which is what
# invalidates the layer cache when (and only when) upstream ships a new version.
# They are also recorded in the image label below, so an update check is a
# metadata fetch plus `podman image inspect`.

#
# With `--from HOST`, the image is instead copied over SSH from another machine
# that builds it (`ssh HOST podman save | podman load`), and "latest" means that
# machine's current image. HOST can restrict the key to this with
# lib/desktop-app-serve.

versions_label="dev-machine-setup.versions"
desktop_app_lib_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source_host="" # set by --from
source_unreachable=75 # EX_TEMPFAIL: the update service retries on this exit status
direct_podman=no
requested_runtime="" # set by --container, and by updates that keep a choice
# shellcheck source=desktop-host-runtime.sh
. "$desktop_app_lib_dir/desktop-host-runtime.sh"

usage() {
	local runtime="Distrobox"
	if [[ -n "${app_entry:-}" ]]; then
		runtime="desktop runtime"
	fi
	cat <<EOF
usage: $(basename "$0") [--build | --deploy | --check | --if-newer | --timer]
       [--from HOST] [--no-timer] [--force]

  (no option)  build the image with the newest upstream versions, deploy the
               '$container' $runtime, and install the ${app_id}-update.timer
  --build      only build the image (or copy it with --from); leave the container,
               launchers, and timer alone, even while $app_name is running
  --deploy     activate the existing local image and install its launcher;
               no image download, build, or timer changes
  --force      allow install or --deploy to close a running $app_name;
               without this flag, deployment refuses while the app is running
  --no-timer   combined install without installing the systemd user timer
  --timer      only (re)install the ${app_id}-update.timer
  --check      print installed and latest versions; exit 0 if up to date,
               100 if an update is available
  --if-newer   unattended update (what the timer runs): rebuild only if upstream
               changed; deploy when $app_name isn't running, or stop it first
               when the desktop is locked/idle and local sessions are idle;
               otherwise notify and retry on the next run
  --from HOST  copy the image from HOST over SSH instead of building it here;
               "latest" is HOST's current image, whether deployed there or not.
               Not valid with --deploy; use --build --from HOST first.
               An installed timer keeps using HOST.
EOF
	if [[ -n "${app_entry:-}" ]]; then
		cat <<EOF

  --rollback   restore the previous deployment from its local image
  --exec CMD   run a command in the active deployment's environment
  --podman     accepted for existing timers; deploying without Distrobox is
               already the default for this app
EOF
		if [[ "${app_runtime:-}" == host ]]; then
			cat <<EOF
  --container  with install, --deploy or --rollback: run $app_name in its
               container instead of on the host. Updates keep this choice until
               the next install or --deploy without it.
EOF
		fi
		if [[ "${app_bundled_chrome:-}" == yes ]]; then
			echo "  --launch-chrome  open bundled Chrome, starting $app_name if needed"
		fi
	fi
}

log() { printf '%s: %s\n' "$app_id" "$*" >&2; }

# rpm_repo_latest BASEURL PACKAGE: print VERSION-RELEASE of the newest PACKAGE
# in an rpm-md repo (dnf `NAME-VERSION-RELEASE` pin syntax). Fetches with curl:
# OpenAI's CDN rejects Python's urllib user agent with 403.
rpm_repo_latest() {
	local base="${1%/}" name="$2" primary
	primary="$(curl -fsSL "$base/repodata/repomd.xml" | python3 -I -c '
import sys, xml.etree.ElementTree as ET
ns = {"repo": "http://linux.duke.edu/metadata/repo"}
for data in ET.parse(sys.stdin).iterfind("repo:data", ns):
    if data.get("type") == "primary":
        print(data.find("repo:location", ns).get("href"))
')"
	local decoder
	case "$primary" in
	*.zst) decoder=zstd ;;
	*.gz) decoder=gzip ;;
	*) echo "Unsupported RPM metadata compression: $primary" >&2; return 1 ;;
	esac
	curl -fsSL "$base/$primary" | "$decoder" -dc | python3 -I -c '
import sys, xml.etree.ElementTree as ET
ns = {"c": "http://linux.duke.edu/metadata/common"}
for pkg in ET.parse(sys.stdin).iterfind("c:package", ns):
    if pkg.findtext("c:name", namespaces=ns) == sys.argv[1]:
        v = pkg.find("c:version", ns)
        print(v.get("ver") + "-" + v.get("rel"))
' "$name" | sort -V | tail -n 1
}

# apt_repo_latest PACKAGES_URL PACKAGE: print the newest Version of PACKAGE in
# an apt Packages index (apt `NAME=VERSION` pin syntax).
apt_repo_latest() {
	curl -fsSL "$1" | awk -v pkg="$2" '
		/^Package:/ { p = $2 }
		/^Version:/ && p == pkg { print $2 }' | sort -V | tail -n 1
}

latest_versions() {
	local out
	out="$(app_versions)" || return 1
	# Fail rather than build with an empty pin if a metadata fetch came back empty.
	if grep -qE '^[A-Z_]+=$' <<<"$out" || [ -z "$out" ]; then
		log "could not resolve upstream versions:"$'\n'"$out"
		return 1
	fi
	# DEPS_MONTH keys the Containerfiles' dependency layer, below the app
	# layers: it's rebuilt (with a full OS package upgrade) once a month, and
	# app releases in between reuse it.
	printf '%s\nDEPS_MONTH=%s\n' "$out" "$(date -u +%Y-%m)" | sort | paste -sd ' '
}

installed_versions() {
	podman image inspect --format "{{index .Labels \"$versions_label\"}}" "$image" 2>/dev/null || true
}

image_id() { podman image inspect --format '{{.Id}}' "$image" 2>/dev/null || true; }
container_image_id() { podman container inspect --format '{{.Image}}' "$container" 2>/dev/null || true; }

# Distrobox shares the host PID namespace, so the app's processes are visible here.
app_running() {
	if [ -z "${app_executable_path:-}" ]; then
		pgrep -x "$app_process" >/dev/null
		return
	fi
	local pid executable
	while IFS= read -r pid; do
		executable="$(readlink "/proc/$pid/exe")" || continue
		if [ "${executable% (deleted)}" = "$app_executable_path" ]; then
			return 0
		fi
	done < <(pgrep -x "$app_process")
	return 1
}

notify() {
	command -v notify-send >/dev/null || return 0
	notify-send --app-name="$app_name" --icon="$app_icon" "$@" 2>/dev/null || true
}

# Keep an external Buildah container pointing at an image ID so
# `podman image prune -a` and `podman system prune -a` do not remove it.
pin_image_container() {
	local pin_name="$1" target="${2#sha256:}" current=''
	command -v buildah >/dev/null || return 0
	if [[ -n "$target" && "$target" != - ]] && podman image exists "$target"; then
		current="$(buildah inspect --format '{{.FromImageID}}' "$pin_name" 2>/dev/null || true)"
		if [[ "${current#sha256:}" == "$target" ]]; then
			return 0
		fi
		buildah rm "$pin_name" >/dev/null 2>&1 || true
		buildah from --pull=never --name "$pin_name" "$target" >/dev/null
	else
		buildah rm "$pin_name" >/dev/null 2>&1 || true
	fi
}

# Remove an image we replaced, unless a container still uses it (rmi refuses).
remove_image() {
	local old="$1"
	if [[ "$direct_podman" == yes ]]; then
		desktop_cleanup "$old"
		return
	fi
	[ -n "$old" ] && [ "$old" != "$(image_id)" ] || return 0
	podman rmi "$old" >/dev/null 2>&1 || true
}

build_image() {
	local versions="$1" old_id args=() kv
	old_id="$(image_id)"
	for kv in $versions; do args+=(--build-arg "$kv"); done
	# A new DEPS_MONTH rebuilds everything anyway, so take that build as the
	# monthly chance to pick up OS updates from a fresh base image. Upgrading
	# packages inside a layer instead would store each upgraded file twice.
	local month="DEPS_MONTH=${versions##*DEPS_MONTH=}"
	month="${month%% *}"
	[[ " $(installed_versions) " == *" $month "* ]] || args+=(--pull=newer)
	podman build --build-context "desktop-tools=$app_dir/../lib" \
		--label "$versions_label=$versions" "${args[@]}" -t "$image" "$app_dir"
	pin_image_container "${app_id}-latest-pin" "$(image_id)"
	# A superseded build that never made it into the container is garbage now.
	[ "$old_id" = "$(container_image_id)" ] || remove_image "$old_id"
}

recreate_container() {
	local old_id
	old_id="$(container_image_id)"
	# (Re)create the Distrobox from the manifest and export the app to the host
	# launcher. --replace makes this idempotent.
	distrobox assemble create --replace --file "$app_dir/distrobox.ini"
	if declare -F app_remove_stale_launchers >/dev/null; then
		app_remove_stale_launchers
	fi
	remove_image "$old_id"
}

# The build/pull phase never needs to replace a container. Keep the running-app
# guard at the deployment boundary, including for the combined install mode.
deploy_image() {
	local force="$1"
	if [[ "$direct_podman" == yes ]]; then
		desktop_activate "$force"
		return
	fi
	if [ -z "$(image_id)" ]; then
		log "no local image $image; run ${app_id}-install --build first"
		return 1
	fi
	if app_running; then
		if [ "$force" != yes ]; then
			log "$app_name is running; image ready but not deployed. Quit it and run ${app_id}-install --deploy, or use --deploy --force to close it."
			return 1
		fi
		log "$app_name is running; forced deployment will close it"
	fi
	recreate_container
}

install_timer() {
	local units="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user" when backend=''
	if [[ "$direct_podman" == yes ]]; then
		backend=' --podman'
	fi
	if [ -n "${app_timer_calendar:-}" ]; then
		when="OnCalendar=$app_timer_calendar"
	else
		when=$'OnCalendar=daily\nRandomizedDelaySec=1h'
	fi
	mkdir -p "$units"
	cat >"$units/${app_id}-update.service" <<EOF
# Generated by $app_dir/${app_id}-install
[Unit]
Description=Update the $app_name Desktop image
StartLimitIntervalSec=0

[Service]
Type=oneshot
ExecStart="$app_dir/${app_id}-install" --if-newer$backend${source_host:+ --from "$source_host"}
Nice=10
IOSchedulingClass=idle
# The image source can't be reached yet, for example because the network or a
# VPN isn't up. Other failures wait for the next daily run.
RestartForceExitStatus=$source_unreachable
RestartSec=10min
EOF
	cat >"$units/${app_id}-update.timer" <<EOF
# Generated by $app_dir/${app_id}-install
[Unit]
Description=Check for $app_name Desktop updates

[Timer]
# Once a day. An update found while the app is open is applied on the first
# run after it's closed. Persistent: a run missed while the machine was off
# happens soon after it's back.
$when
Persistent=true

[Install]
WantedBy=timers.target
EOF
	systemctl --user daemon-reload
	systemctl --user enable --now "${app_id}-update.timer"
}

# Give up on a dead connection, such as a VPN that was turned off.
ssh_source() {
	ssh -o BatchMode=yes -o ConnectTimeout=15 -o ServerAliveInterval=15 "$source_host" "$@"
}

# Set `latest` (versions string) and, with --from, `latest_id` (HOST's image ID)
# and `latest_size` (bytes).
resolve_latest() {
	latest_id=""
	if [ -z "$source_host" ]; then
		latest="$(latest_versions)"
		return
	fi
	local metadata out status=0
	metadata="$(ssh_source podman image inspect "$image")" || status=$?
	if (( status )); then
		log "can't inspect $image on $source_host"
		# 255 is ssh's own failure, not the remote command's.
		(( status != 255 )) || return "$source_unreachable"
		return 1
	fi
	if ! out="$(python3 -I -c '
import json, sys
img = json.load(sys.stdin)[0]
print(img["Id"])
print(img.get("Size", 0))
print((img.get("Labels") or {}).get(sys.argv[1], ""))
' "$versions_label" <<< "$metadata")"; then
		log "can't read image metadata for $image from $source_host"
		return 1
	fi
	latest_id="${out%%$'\n'*}"
	out="${out#*$'\n'}"
	latest_size="${out%%$'\n'*}"
	latest="${out#*$'\n'}"
}

# With --from, compare image IDs: exact, and also catches a rebuild on HOST
# that didn't change versions (e.g. an edited Containerfile).
up_to_date() {
	if [ -n "$source_host" ]; then
		[ "$(image_id)" = "$latest_id" ]
	else
		[ "$(installed_versions)" = "$latest" ]
	fi
}

# podman load keeps the whole archive in a temporary file while it unpacks the
# layers, so a copy briefly needs twice the image's size.
check_copy_space() {
	local store temp needed available
	store="$(podman info --format '{{.Store.GraphRoot}}')" || return 1
	temp="${TMPDIR:-/var/tmp}"
	needed=$(( latest_size / 1048576 + 1024 ))
	if [[ "$(df --output=source -- "$store" | tail -n 1)" == "$(df --output=source -- "$temp" | tail -n 1)" ]]; then
		needed=$(( needed + latest_size / 1048576 ))
	else
		available="$(df --output=avail -m -- "$temp" | tail -n 1)"
		if (( available < needed )); then store="$temp"; fi
	fi
	available="$(df --output=avail -m -- "$store" | tail -n 1)"
	(( available < needed )) || return 0
	log "not enough disk space for the new image: $((needed)) MB needed in $store, $((available)) MB free"
	notify "$app_name update needs disk space" \
		"Free $((needed - available)) MB to let the next update check install it."
	return 1
}

# Stream HOST's image by ID (not tag, so a rebuild there mid-copy can't swap it),
# check the ID survived the trip, then tag it here.
copy_image() {
	local old_id status=(0)
	check_copy_space || return 1
	old_id="$(image_id)"
	log "copying $latest from $source_host"
	ssh_source podman save "$latest_id" | podman load --quiet >/dev/null || status=("${PIPESTATUS[@]}")
	if (( status[0] == 255 )); then
		log "lost the connection to $source_host"
		return "$source_unreachable"
	elif [[ "${status[*]}" != 0 ]]; then
		return 1
	fi
	if ! podman image exists "$latest_id"; then
		log "image $latest_id from $source_host didn't load"
		return 1
	fi
	podman tag "$latest_id" "$image"
	pin_image_container "${app_id}-latest-pin" "$latest_id"
	[ "$old_id" = "$(container_image_id)" ] || remove_image "$old_id"
}

obtain_image() {
	if [ -n "$source_host" ]; then
		copy_image
	else
		build_image "$latest"
	fi
}

do_check() {
	local installed latest latest_id
	resolve_latest
	if [[ "$direct_podman" == yes ]]; then
		local desktop_state
		desktop_state="$(desktop_state_dir)/images"
		desktop_read_state
		installed=''
		if [[ "$desktop_active" ]]; then
			installed="$(podman image inspect --format "{{index .Labels \"$versions_label\"}}" "$desktop_active")"
		fi
	else
		installed="$(installed_versions)"
	fi
	printf 'installed: %s\nlatest:    %s%s\n' "${installed:-(none)}" "$latest" \
		"${source_host:+ (on $source_host)}"
	if [[ "$direct_podman" == yes ]]; then
		if [[ "$source_host" ]]; then
			[[ "$desktop_active" && "$desktop_active" == "$latest_id" ]] || return 100
		else
			[[ "$desktop_active" && "$installed" == "$latest" ]] || return 100
		fi
	else
		up_to_date || return 100
	fi
}

do_build() {
	local latest latest_id
	resolve_latest
	# Building is always run: it's instant when cached, and picks up local
	# Containerfile edits that don't change any version.
	if [ -z "$source_host" ] || ! up_to_date; then
		obtain_image
	else
		pin_image_container "${app_id}-latest-pin" "$(image_id)"
	fi
	log "image ready: $image"
}

do_install() {
	local timer="$1" force="$2"
	do_build
	deploy_image "$force"
	[ "$timer" = no ] || install_timer
}

desktop_can_auto_stop() {
	local target=("${app_id}-gui")
	[[ "$direct_podman" == yes ]] || return 1
	if [[ -z "$(desktop_running_id)" ]]; then
		desktop_host_find || return 1
		[[ "$desktop_host_app_pid" ]] || return 1
		target=(--host-pid "$desktop_host_app_pid" --host-root "$(desktop_host_root)")
	fi
	if declare -F app_can_auto_stop >/dev/null; then
		app_can_auto_stop
		return
	fi
	[[ "${app_auto_stop:-no}" == yes ]] || return 1
	python3 -I "$desktop_app_lib_dir/desktop-app-idle.py" "$app_id" "${target[@]}"
}

do_if_newer() {
	local latest latest_id built=no
	resolve_latest
	if ! up_to_date; then
		log "updating to $latest"
		obtain_image
		built=yes
	else
		pin_image_container "${app_id}-latest-pin" "$(image_id)"
	fi
	requested_runtime="$(desktop_kept_runtime)"
	if [[ "$direct_podman" == yes ]] && declare -F desktop_refresh_pins >/dev/null; then
		desktop_refresh_pins
	fi
	# Covers both a fresh build and one left pending by an earlier run.
	if update_pending; then
		if app_running || { [[ "$direct_podman" == yes ]] && desktop_is_running; }; then
			if desktop_can_auto_stop; then
				log "stopping idle $app_name to install update"
				deploy_image yes
				log "installed $latest"
				notify "$app_name updated" \
					"Stopped idle $app_name, installed the update, and scheduled a relaunch."
			else
				log "$app_name is running; update pending until it's closed"
				[ "$built" = no ] || notify "$app_name update ready" \
					"Quit $app_name to let the next update check install it, or run ${app_id}-install --deploy --force."
			fi
		else
			deploy_image no
			log "installed $latest"
		fi
	fi
}

update_pending() {
	if [[ "$direct_podman" == yes ]]; then
		desktop_pending
	else
		[ "$(container_image_id)" != "$(image_id)" ]
	fi
}

desktop_app_main() {
	local mode=install timer=yes force=no
	if [[ -n "${app_entry:-}" ]]; then
		if [[ "${app_bundled_chrome:-}" == yes && $# == 1 && $1 == --launch-chrome ]]; then
			desktop_launch chrome
			return
		fi
		if [[ "${1:-}" == --launch ]]; then
			shift
			desktop_launch app "$@"
			return
		fi
		if [[ "${1:-}" == --exec ]]; then
			shift
			desktop_exec "$@"
			return
		fi
		direct_podman=yes
	fi
	while [ $# -gt 0 ]; do
		case "$1" in
		--build | --deploy | --check | --if-newer | --timer | --rollback)
			[ "$mode" = install ] || { log "choose only one mode"; return 2; }
			mode="${1#--}"
			;;
		--no-timer) timer=no ;;
		--container)
			[[ "${app_runtime:-}" == host ]] || { log "--container is only for apps that run on the host"; return 2; }
			requested_runtime=container
			;;
		--force) force=yes ;;
		--podman)
			[[ -n "${app_entry:-}" ]] || { log "direct Podman is unavailable for this app"; return 2; }
			direct_podman=yes
			;;
		--from)
			[ $# -ge 2 ] || { usage >&2; return 2; }
			source_host="$2"
			shift
			;;
		-h | --help) usage; return ;;
		*) usage >&2; return 2 ;;
		esac
		shift
	done
	if [[ "$mode" == deploy || "$mode" == rollback ]] && [ -n "$source_host" ]; then
		log "--$mode uses only local images"
		return 2
	fi
	if [ "$force" = yes ] && [ "$mode" != install ] && [ "$mode" != deploy ]; then
		log "--force only applies to install or --deploy"
		return 2
	fi
	if [ "$timer" = no ] && [ "$mode" != install ]; then
		log "--no-timer only applies to the combined install; --build and --deploy never change timers"
		return 2
	fi
	if [[ "$requested_runtime" && "$mode" != install && "$mode" != deploy && "$mode" != rollback ]]; then
		log "--container only applies to install, --deploy or --rollback"
		return 2
	fi
	case "$mode" in
	install) do_install "$timer" "$force" ;;
	build) do_build ;;
	deploy) deploy_image "$force" ;;
	rollback)
		[[ "$direct_podman" == yes ]] || { log "no direct Podman deployment"; return 2; }
		requested_runtime="${requested_runtime:-$(desktop_kept_runtime)}"
		desktop_activate no rollback
		;;
	check) do_check ;;
	if-newer) do_if_newer ;;
	timer) install_timer ;;
	esac
}
