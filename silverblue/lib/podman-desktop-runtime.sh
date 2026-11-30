# shellcheck shell=bash
# Shared rootless Podman options for desktop apps. Source from a Bash launcher.

desktop_ssh_agent_options() {
	local runtime="$1" socket="${SSH_AUTH_SOCK:-}"
	if [[ ! -S "$socket" || ! -O "$socket" ]]; then
		# Launchers started outside the graphical session may lack its environment.
		socket="$(systemctl --user show-environment 2>/dev/null |
			sed -n 's/^SSH_AUTH_SOCK=//p')" || return 0
	fi
	[[ -S "$socket" && -O "$socket" ]] || return 0
	socket="$(realpath -e -- "$socket")" || return 0
	if [[ "$socket" != "$runtime/"* ]]; then
		# Forward the socket alone when the agent lives outside XDG_RUNTIME_DIR.
		[[ "$socket" != *,* ]] || return 0
		desktop_options+=(--mount "type=bind,src=$socket,dst=/run/devsetup-ssh-agent")
		socket=/run/devsetup-ssh-agent
	fi
	desktop_options+=(--env "SSH_AUTH_SOCK=$socket")
}

# Both Fedora and Ubuntu guests must see the host's index for the font tree
# mounted at /usr/share/fonts. Fontconfig handles individual format misses.
desktop_fontconfig_cache_options() {
	local source='' candidate destination
	for candidate in "$@"; do
		if [[ -r "$candidate" && -x "$candidate" ]] && compgen -G "$candidate/*.cache-*" >/dev/null; then
			source="$candidate"
			break
		fi
	done
	for destination in /usr/lib/fontconfig/cache /var/cache/fontconfig; do
		if [[ -n "$source" ]]; then
			desktop_options+=(--volume "$source:$destination:ro")
		else
			desktop_options+=(--tmpfs "$destination:ro,notmpcopyup")
		fi
	done
}

desktop_podman_options() {
	local home runtime workspaces="${1:-}" app="${2:-desktop}" path canonical cache
	home="$(realpath -e -- "$HOME")" || return
	runtime="$(realpath -e -- "${XDG_RUNTIME_DIR:-/run/user/$(id -u)}")" || return
	if [[ "$(stat -c %u -- "$home")" != "$(id -u)" ||
		"$(stat -c %u -- "$runtime")" != "$(id -u)" ]]; then
		printf '%s\n' 'Desktop home and runtime directory must belong to the logged-in user.' >&2
		return 1
	fi
	desktop_runtime_dir="$runtime"

	desktop_options=(
		--pull=never --userns=keep-id --network=host --pid=host --ipc=host
		--pids-limit=-1 --tz=local
		# Match Distrobox and Toolbx device visibility while retaining the
		# desktop user's host UID and supplementary groups.
		--privileged --group-add keep-groups --volume /dev:/dev:rslave
		--mount "type=bind,src=$home,dst=$home"
		--mount "type=bind,src=$runtime,dst=$runtime"
		--tmpfs "/tmp:rw,mode=1777"
		--workdir "$home" --env "HOME=$home" --env "XDG_RUNTIME_DIR=$runtime"
		--env "DBUS_SESSION_BUS_ADDRESS=${DBUS_SESSION_BUS_ADDRESS:-unix:path=$runtime/bus}"
		--env DEVSETUP_DIRECT_PODMAN=1
		# Fedora Mesa does not advertise these OpenCL devices by default.
		--env "RUSTICL_ENABLE=${RUSTICL_ENABLE-radeonsi,iris}"
		--env TZ --env LANG --env LANGUAGE --env LC_ALL
		--env LC_CTYPE --env LC_NUMERIC --env LC_TIME --env LC_COLLATE
		--env LC_MONETARY --env LC_MESSAGES --env LC_PAPER --env LC_NAME
		--env LC_ADDRESS --env LC_TELEPHONE --env LC_MEASUREMENT --env LC_IDENTIFICATION
		--env WAYLAND_DISPLAY --env DISPLAY --env XAUTHORITY
		--env XDG_CURRENT_DESKTOP --env XDG_SESSION_TYPE
	)
	desktop_ssh_agent_options "$runtime"
	# System fonts belong to the desktop host. An absent host directory must
	# also hide any distribution fonts installed there by the image.
	for path in /usr/share/fonts /usr/local/share/fonts; do
		if [[ -d "$path" ]]; then
			desktop_options+=(--volume "$path:$path:ro")
		else
			desktop_options+=(--tmpfs "$path:ro,notmpcopyup,mode=0555")
		fi
	done
	desktop_fontconfig_cache_options /usr/lib/fontconfig/cache /var/cache/fontconfig
	# Misses go into this container's private writable Fontconfig cache.
	cache="$home/.local/share/$app-gui-container-cache"
	mkdir -p -- "$cache/fontconfig" || return
	desktop_options+=(
		--tmpfs "$cache/fontconfig:rw,notmpcopyup,mode=1777"
		--env "XDG_CACHE_HOME=$cache"
	)
	if [[ -d "$home/.fontconfig" ]]; then
		# Older Fontconfig configurations also search this legacy user cache.
		desktop_options+=(--tmpfs "$home/.fontconfig:ro,notmpcopyup")
	fi
	if [[ -n "${DISPLAY:-}" && -d /tmp/.X11-unix ]]; then
		desktop_options+=(--mount "type=bind,src=/tmp/.X11-unix,dst=/tmp/.X11-unix,ro")
	fi
	if [[ -S /run/dbus/system_bus_socket ]]; then
		desktop_options+=(--mount "type=bind,src=/run/dbus/system_bus_socket,dst=/run/dbus/system_bus_socket,ro")
	fi
	if [[ -f "$workspaces" ]]; then
		while IFS= read -r path || [[ "$path" ]]; do
			[[ "$path" && "$path" != \#* ]] || continue
			if [[ "$path" != /* ]] || ! canonical="$(realpath -e -- "$path")" ||
				[[ ! -d "$canonical" || "$canonical" == *,* ]]; then
				printf 'Invalid desktop workspace: %s\n' "$path" >&2
				return 1
			fi
			[[ "$canonical" != "$home" && "$canonical" != "$home/"* ]] || continue
			if [[ "$(stat -c %u -- "$canonical")" != "$(id -u)" ||
				"$home/" == "$canonical/"* || "$runtime/" == "$canonical/"* ]]; then
				printf 'Desktop workspace must be user-owned and outside the session paths: %s\n' "$path" >&2
				return 1
			fi
			desktop_options+=(--mount "type=bind,src=$canonical,dst=$canonical")
		done < "$workspaces"
	fi
}
