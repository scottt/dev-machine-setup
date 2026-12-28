# shellcheck shell=bash disable=SC2154 # app_* and desktop_* come from the other files.
# Run an app on the host from a copy of the files in its image. The copy is
# always at the same path, because the apps write their own paths into settings
# such as ~/.codex/config.toml. Everything here runs under the deployment lock.
#
#   host/image-id   the image the copy came from
#   host/app/       the app
#   host/chrome/    Google Chrome, for apps with app_bundled_chrome=yes
#   host/bin/       commands put first in that app's PATH

# /proc/PID/exe shows real paths, and Silverblue's /home is a symlink.
desktop_host_root() { readlink -m -- "$(desktop_state_dir)/host"; }

# The runtime of the active deployment. Older deployments have no record.
desktop_deployed_runtime() {
	local file
	file="$(desktop_state_dir)/runtime"
	if [[ -f "$file" ]]; then cat -- "$file"; else echo container; fi
}

# The runtime for updates and rollbacks: the installer's, unless the user
# explicitly deployed with --container.
desktop_kept_runtime() {
	local file
	file="$(desktop_state_dir)/runtime"
	if [[ -f "$file" && "$(<"$file")" == container ]]; then
		echo container
	else
		printf '%s\n' "${app_runtime:-container}"
	fi
}

# Set desktop_host_app_pid and desktop_host_chrome_pid, empty if not running.
desktop_host_find() {
	local kind pid output
	desktop_host_app_pid=''
	desktop_host_chrome_pid=''
	[[ "${app_runtime:-}" == host ]] || return 0
	output="$(python3 -I "$desktop_app_lib_dir/desktop-app-host.py" running \
		"$(desktop_host_root)" "$app_host_binary")" || return
	while read -r kind pid; do
		case "$kind" in
		app) desktop_host_app_pid="$pid" ;;
		chrome) desktop_host_chrome_pid="$pid" ;;
		esac
	done <<< "$output"
}

desktop_host_is_running() {
	desktop_host_find || return 0 # Can't tell, so don't replace anything.
	[[ -n "$desktop_host_app_pid$desktop_host_chrome_pid" ]]
}

# Without --log-driver=none, Podman also writes the whole archive to the journal.
desktop_host_copy_tree() {
	mkdir -- "$3" || return 1
	podman run --rm --pull=never --network=none --log-driver=none --entrypoint tar "$1" \
		-C "$2" -cf - . | tar -C "$3" -xf - || return 1
}

# Copy the app out of an image and check it, leaving the installed copy alone.
# Returns 3 if this host can't run it.
desktop_host_stage() {
	local candidate="$1" root trees=("$app_host_tree") checked needed available
	root="$(desktop_host_root)" || return 1
	if [[ "${app_bundled_chrome:-}" == yes ]]; then trees+=(/opt/google/chrome); fi
	# Left behind by an interrupted deployment.
	rm -rf -- "${root:?}".staged.*
	needed="$(podman run --rm --pull=never --network=none --log-driver=none --entrypoint du "$candidate" \
		-sk "${trees[@]}" | awk '{ sum += $1 } END { print sum }')" || return 1
	available="$(df --output=avail -k -- "${root%/*}" | tail -n 1)" || return 1
	if (( available < needed + 1048576 )); then
		log "not enough disk space: the app needs $((needed / 1024)) MB, plus 1024 MB kept free"
		return 1
	fi
	desktop_host_staged="$(mktemp -d "$root.staged.XXXXXXXX")" || return 1
	trap 'rm -rf -- "${desktop_host_staged:?}"' EXIT
	log "copying the app out of image ${candidate:0:12}"
	desktop_host_copy_tree "$candidate" "$app_host_tree" "$desktop_host_staged/app" || return 1
	checked=("$desktop_host_staged/app")
	if [[ "${app_bundled_chrome:-}" == yes ]]; then
		desktop_host_copy_tree "$candidate" /opt/google/chrome "$desktop_host_staged/chrome" || return 1
		checked+=("$desktop_host_staged/chrome")
		mkdir -- "$desktop_host_staged/bin" || return 1
		ln -s ../chrome/google-chrome "$desktop_host_staged/bin/google-chrome" || return 1
		ln -s ../chrome/google-chrome "$desktop_host_staged/bin/google-chrome-stable" || return 1
		install -m 755 -- "$desktop_app_lib_dir/desktop-host-xdg-open" \
			"$desktop_host_staged/bin/xdg-open" || return 1
	fi
	# A setuid sandbox helper can't work when the user owns it. Chromium uses
	# unprivileged user namespaces for its sandbox instead.
	find "$desktop_host_staged" -type f -perm /6000 -exec chmod ug-s -- {} + || return 1
	if [[ ! -x "$desktop_host_staged/app/$app_host_binary" ]]; then
		log "the image has no $app_host_tree/$app_host_binary"
		return 1
	fi
	printf '%s\n' "$candidate" > "$desktop_host_staged/image-id" || return 1
	python3 -I "$desktop_app_lib_dir/desktop-app-host.py" check "${checked[@]}"
}

# Replace the installed copy with the staged one. If this is interrupted, the
# next launch copies the active image again.
desktop_host_swap() {
	local root
	root="$(desktop_host_root)"
	rm -rf -- "${root:?}.old"
	if [[ -e "$root" ]]; then mv -T -- "$root" "$root.old"; fi
	mv -T -- "$desktop_host_staged" "$root"
	rm -rf -- "${root:?}.old"
}

desktop_host_wait() {
	local pid="$1" tries="$2" status
	while (( tries-- > 0 )); do
		# An exited process stays listed as a zombie until its parent notices.
		status="$(cat -- "/proc/$pid/status" 2>/dev/null)" || return 0
		[[ "$status" != *$'\nState:\tZ'* ]] || return 0
		sleep 0.25
	done
	return 1
}

# Quit the app and the Chrome it drives. Never kills anything forcibly, or
# anything the app started: those may be the user's own programs.
desktop_host_stop() {
	desktop_host_find || return
	if [[ "$desktop_host_app_pid" ]] &&
		! python3 -I "$desktop_app_lib_dir/desktop-app-tray-quit.py" --host-pid "$desktop_host_app_pid"; then
		kill -TERM "$desktop_host_app_pid" 2>/dev/null || true
		desktop_host_wait "$desktop_host_app_pid" 120 || true
	fi
	if [[ "$desktop_host_chrome_pid" ]]; then
		kill -TERM "$desktop_host_chrome_pid" 2>/dev/null || true
		desktop_host_wait "$desktop_host_chrome_pid" 60 || true
	fi
	# Helper processes take a moment to follow the main one.
	local tries=0
	while app_running && (( tries++ < 20 )); do sleep 0.25; done
}

# Set desktop_host_env for programs that belong to the app.
desktop_host_environment() {
	local root="$1"
	desktop_host_env=(env -u ELECTRON_RUN_AS_NODE)
	if [[ "${app_bundled_chrome:-}" == yes ]]; then
		desktop_host_env+=("PATH=$root/bin:$PATH")
	fi
}

# Start the app, or pass the arguments to the running one: Chromium does that
# itself when its profile is in use. Replaces this shell. $fd is the lock.
desktop_host_launch() {
	local target="$1" root command
	shift
	root="$(desktop_host_root)"
	desktop_host_find
	if [[ ! "$desktop_host_app_pid$desktop_host_chrome_pid" ]] &&
		[[ "$(cat -- "$root/image-id" 2>/dev/null)" != "$desktop_active" ]]; then
		desktop_host_stage "$desktop_active" || { log "could not restore $app_name from its image"; return 1; }
		desktop_host_swap
	fi
	desktop_host_environment "$root"
	command=("$root/app/$app_host_binary")
	if [[ -n "${WAYLAND_DISPLAY:-}" ]] && declare -p app_wayland_flags >/dev/null 2>&1; then
		command+=("${app_wayland_flags[@]}")
	fi
	if [[ "$target" == chrome ]]; then
		if [[ ! "$desktop_host_app_pid" ]]; then
			"${desktop_host_env[@]}" "${command[@]}" {fd}>&- &
		fi
		command=("$root/bin/google-chrome-stable" --no-default-browser-check)
	fi
	exec "${desktop_host_env[@]}" "${command[@]}" "$@" {fd}>&-
}
