# shellcheck shell=bash disable=SC2154 # app_* and container come from the installer.
# Lifecycle for apps deployed from an image: on the host with app_runtime=host
# (see desktop-host-runtime.sh), or directly under rootless Podman.

desktop_state_dir() {
	printf '%s/%s\n' "${XDG_STATE_HOME:-$HOME/.local/state}/dev-machine-setup" "$app_id"
}

desktop_data_dir() {
	printf '%s\n' "${XDG_DATA_HOME:-$HOME/.local/share}"
}

desktop_read_state() {
	desktop_active=''
	desktop_previous=''
	desktop_rejected=''
	if [[ -f "$desktop_state" ]]; then
		IFS=' ' read -r desktop_active desktop_previous desktop_rejected < "$desktop_state"
	fi
}

desktop_write_state() {
	local staged
	staged="$(mktemp "$desktop_state.XXXXXX")" || return
	if ! printf '%s %s %s\n' "$1" "${2:--}" "${3:--}" > "$staged" ||
		! mv -fT -- "$staged" "$desktop_state"; then
		rm -f -- "$staged"
		return 1
	fi
}

desktop_pin() {
	printf 'localhost/%s:deployed-%s\n' "$app_id" "$1"
}

desktop_pin_state_images() {
	if declare -F pin_image_container >/dev/null; then
		pin_image_container "${app_id}-active-pin" "$1"
		pin_image_container "${app_id}-previous-pin" "$2"
	fi
}

desktop_refresh_pins() (
	local directory fd
	directory="$(desktop_state_dir)"
	[[ -f "$directory/images" ]] || return 0
	exec {fd}>"$directory/lock"
	flock -s "$fd"
	local desktop_state="$directory/images"
	desktop_read_state
	desktop_pin_state_images "$desktop_active" "$desktop_previous"
)

desktop_cleanup() (
	# A concurrent launch or activation may have made this image active.
	local old="$1" fd directory
	[[ "$old" && "$old" != - ]] || return 0
	directory="$(desktop_state_dir)"
	if [[ -d "$directory" ]]; then
		exec {fd}>"$directory/lock"
		flock -x "$fd"
		local desktop_state="$directory/images"
		desktop_read_state
		[[ "$old" != "$desktop_active" && "$old" != "$desktop_previous" ]] || return 0
	fi
	[[ "$old" != "$(image_id)" && "$old" != "$(container_image_id)" ]] || return 0
	podman untag "$old" "$(desktop_pin "$old")" 2>/dev/null || true
	if [[ "$(podman image inspect --format '{{len .RepoTags}}' "$old" 2>/dev/null)" == 0 ]]; then
		podman rmi "$old" >/dev/null 2>&1 || true
	fi
)

desktop_install_launcher() (
	local candidate="$1" data assets applications
	local script="$app_dir/$app_id-install"
	# Desktop Entry Exec uses its own quoting and field-code rules.
	if [[ "$script" == *['"\$`%']* || "$script" == *$'\n'* ]]; then
		log "unsupported character in the desktop launcher path"
		exit 1
	fi
	data="$(desktop_data_dir)"
	applications="$data/applications"
	assets="$data/icons/hicolor/${app_icon_size}x${app_icon_size}/apps"
	mkdir -p "$applications" "$assets"
	local new_entry='' new_icon=''
	trap 'rm -f -- "$new_entry" "$new_icon"' EXIT
	new_entry="$(mktemp "$applications/.$app_id.XXXXXX")"
	new_icon="$(mktemp "$assets/.$app_id.XXXXXX")"

	# Read the icon and check the executable in a disposable, offline container.
	podman run --rm --pull=never --network=none --log-driver=none --entrypoint /bin/sh "$candidate" \
		-ec 'test -x "$1" && ( '"${app_guest_check:-:}"' ) && cat -- "$2"' \
		sh "$app_entry" "$app_icon_path" > "$new_icon"
	test -s "$new_icon"
	while IFS= read -r line; do
		if [[ $line == Icon=* && ${app_absolute_launcher_icon:-no} == yes ]]; then
			line="Icon=$assets/$app_icon.png"
		fi
		case "$line" in
		Exec=*) printf 'Exec="%s" --launch %%U\n' "$script" ;;
		*) printf '%s\n' "$line" ;;
		esac
	done < "$app_dir/$app_desktop_template" > "$new_entry"
	if [[ "${app_bundled_chrome:-}" == yes ]]; then
		cat >> "$new_entry" <<EOF
Actions=Chrome;

[Desktop Action Chrome]
Name=Open Chrome for $app_name
Exec="$script" --launch-chrome
EOF
	fi
	chmod 644 "$new_entry" "$new_icon"
	mv -fT -- "$new_icon" "$assets/$app_icon.png"
	mv -fT -- "$new_entry" "$applications/$app_desktop_id.desktop"
	if command -v update-desktop-database >/dev/null; then
		update-desktop-database "$applications"
	fi
)

desktop_running_id() {
	podman container inspect --format '{{if .State.Running}}{{.Image}}{{end}}' "${app_id}-gui" 2>/dev/null || true
}

desktop_try_tray_quit() {
	python3 -I "$desktop_app_lib_dir/desktop-app-tray-quit.py" "${app_id}-gui"
}

# Any copy of the app, in a container or on the host, uses the same profile.
desktop_is_running() {
	app_running || [[ "$(desktop_running_id)" ]] || desktop_host_is_running
}

desktop_stop_container() {
	if ! desktop_try_tray_quit; then
		if [[ "$(desktop_running_id)" ]]; then
			podman stop -t 30 "${app_id}-gui" >/dev/null
		fi
	fi
	local tries=0
	while app_running && (( tries < 20 )); do
		sleep 0.25
		tries=$((tries + 1))
	done
}

desktop_schedule_relaunch() {
	local delay="${DESKTOP_RELAUNCH_DELAY:-5}"
	if ! command -v systemd-run >/dev/null; then
		log "systemd-run unavailable; reopen $app_name manually"
		return 0
	fi
	if systemd-run --user --quiet --collect \
		--on-active="${delay}s" --timer-property=AccuracySec=1s \
		--unit="${app_id}-relaunch-$(date +%s)-$$" \
		--description="Relaunch $app_name after update" \
		"$app_dir/${app_id}-install" --launch; then
		log "scheduled $app_name relaunch in ${delay}s"
	else
		log "failed to schedule $app_name relaunch; reopen it manually"
	fi
}

desktop_activate() {
	local force="$1" action="${2:-deploy}" directory fd candidate discarded='' was_running=no
	local runtime="${requested_runtime:-${app_runtime:-container}}" status=0
	directory="$(desktop_state_dir)"
	mkdir -p "$directory"
	(
		exec {fd}>"$directory/lock"
		flock -x "$fd"
		local desktop_state="$directory/images"
		desktop_read_state
		if [[ "$action" == rollback ]]; then
			candidate="$desktop_previous"
			if [[ ! "$candidate" || "$candidate" == - ]]; then
				log "no previous deployment to roll back to"
				return 1
			fi
		else
			candidate="$(image_id)"
		fi

		if [[ ! "$candidate" ]] || ! podman image exists "$candidate"; then
			log "no local image to activate"
			return 1
		fi
		if [[ "$force" != yes ]] && { [[ "$(desktop_running_id)" ]] || desktop_host_is_running; }; then
			log "$app_name is running. Quit it before changing the deployment."
			return 1
		fi
		# Copy and check before closing the app: it's slow, and can fail.
		if [[ "$runtime" == host ]]; then
			desktop_host_stage "$candidate" || status=$?
			if (( status )); then
				log "$app_name was not deployed; the current version is unchanged"
				if (( status == 3 )) && [[ "$action" == deploy && "$desktop_active" ]]; then
					# Stop the timer from trying this image again every day.
					desktop_write_state "$desktop_active" "$desktop_previous" "$candidate"
					notify "$app_name update not installed" \
						"This computer lacks libraries the new version needs. The current version is unchanged."
				fi
				return 1
			fi
		fi
		if [[ "$(desktop_running_id)" ]]; then
			was_running=yes
			desktop_stop_container
		elif desktop_host_is_running; then
			if [[ "$desktop_host_app_pid" ]]; then was_running=yes; fi
			desktop_host_stop
		fi
		if app_running || desktop_host_is_running; then
			log "quit the existing $app_name session before changing the deployment"
			return 1
		fi

		podman tag "$candidate" "$(desktop_pin "$candidate")"
		desktop_install_launcher "$candidate"
		if [[ "$runtime" == host ]]; then desktop_host_swap; fi
		if [[ "$action" == rollback ]]; then
			desktop_write_state "$candidate" "$desktop_active" "$desktop_active"
			desktop_pin_state_images "$candidate" "$desktop_active"
		elif [[ "$candidate" != "$desktop_active" ]]; then
			discarded="$desktop_previous"
			desktop_write_state "$candidate" "$desktop_active" ''
			desktop_pin_state_images "$candidate" "$desktop_active"
		else
			desktop_write_state "$candidate" "$desktop_previous" ''
			desktop_pin_state_images "$candidate" "$desktop_previous"
		fi
		if [[ "${app_runtime:-}" == host ]]; then
			printf '%s\n' "$runtime" > "$directory/runtime"
			if [[ "$runtime" == container ]]; then rm -rf -- "${directory:?}/host"; fi
		fi
		log "active image: $candidate"
		flock -u "$fd"
		desktop_cleanup "$discarded"
		if [[ "$was_running" == yes ]]; then
			desktop_schedule_relaunch
		fi
	)
}

desktop_pending() {
	local desktop_state
	desktop_state="$(desktop_state_dir)/images"
	desktop_read_state
	local candidate
	candidate="$(image_id)"
	[[ "$candidate" && "$candidate" != "$desktop_rejected" ]] || return 1
	# An image deployed in a container before this app moved to the host is
	# pending too.
	[[ "$candidate" != "$desktop_active" || "$(desktop_kept_runtime)" != "$(desktop_deployed_runtime)" ]]
}

desktop_remove_temp() {
	# Go module caches can contain read-only directories. Leave files and
	# symlink targets alone, since only directories need write permission.
	find "$1" -type d ! -perm -u+w -exec chmod u+w -- {} +
	rm -rf -- "$1"
}

desktop_launch() (
	local directory fd running desktop_temp target="$1"
	local chrome=(google-chrome-stable --no-default-browser-check)
	shift
	directory="$(desktop_state_dir)"
	if [[ ! -f "$directory/images" ]]; then
		log "run $app_id-install --deploy first"
		return 1
	fi
	exec {fd}>"$directory/lock"
	flock -x "$fd"
	local desktop_state="$directory/images"
	desktop_read_state
	if [[ "$(desktop_deployed_runtime)" == host ]]; then
		desktop_host_launch "$target" "$@"
		return
	fi
	running="$(desktop_running_id)"
	if [[ "$running" ]]; then
		if [[ "$target" == chrome ]]; then
			set -- "${chrome[@]}"
		else
			set -- "$app_entry" "$@"
		fi
		podman exec -d "${app_id}-gui" "$@" {fd}>&-
		return
	fi
	if app_running; then
		log "quit the existing $app_name session before starting it under Podman"
		return 1
	fi
	# Stale exec sessions can block --rm even after exit. Force cleanup
	# only for this disposable ID, filtering again by status at removal.
	local stale
	stale="$(podman container inspect --format \
		'{{if and .HostConfig.AutoRemove (or (eq .State.Status "stopped") (eq .State.Status "exited"))}}{{.Id}}{{end}}' \
		"${app_id}-gui" 2>/dev/null || true)"
	if [[ -n "$stale" ]]; then
		podman rm --force --filter "id=$stale" \
			--filter status=stopped --filter status=exited >/dev/null
	fi
	desktop_podman_options "$directory/workspaces" "${app_id%-desktop}"
	# Keep app-created temp files (including Chromium tray icons published over
	# D-Bus) in a host-readable per-instance directory cleaned up on exit.
	desktop_temp="$(mktemp -d -- "$desktop_runtime_dir/$app_id.XXXXXX")"
	trap 'if [[ ! "$(desktop_running_id)" ]]; then desktop_remove_temp "$desktop_temp"; fi' EXIT
	desktop_options+=(--env "TMPDIR=$desktop_temp")
	if [[ -n "${app_host_browser:-}" ]]; then
		local browser_opener="$app_dir/../lib/podman-desktop-xdg-open"
		desktop_options+=(--mount "type=bind,src=$browser_opener,dst=/usr/local/bin/xdg-open,ro")
	fi
	# Podman's --init requires a private PID namespace.
	podman run -d --rm --name "${app_id}-gui" "${desktop_options[@]}" \
		--entrypoint "$app_entry" "$desktop_active" "$@" >/dev/null {fd}>&-
	if [[ "$target" == chrome ]]; then
		podman exec -d "${app_id}-gui" "${chrome[@]}" {fd}>&-
	fi
	flock -u "$fd"
	# Desktop and systemd scopes may stop their children as soon as Exec exits.
	# Keep the first launcher alive while leaving the lock free for callbacks.
	podman wait "${app_id}-gui" >/dev/null {fd}>&-
)

desktop_exec() {
	local options=(-i)
	if (( $# == 0 )); then
		log "provide the command to run"
		return 2
	fi
	if [[ "$(desktop_deployed_runtime)" == host ]]; then
		local desktop_host_env
		desktop_host_environment "$(desktop_host_root)"
		exec "${desktop_host_env[@]}" "$@"
	fi
	if [[ ! "$(desktop_running_id)" ]]; then
		log "open $app_name before running a command in its container"
		return 1
	fi
	if [[ -t 0 && -t 1 ]]; then
		options+=(-t)
	fi
	podman exec "${options[@]}" "${app_id}-gui" "$@"
}
