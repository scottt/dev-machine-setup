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

# Layer host artwork into toolkit search paths while keeping packaged schemas,
# desktop entries and the app's own hicolor icons available from the image.
desktop_asset_options() {
	local home="$1" source destination asset prefix i
	local -a sources search=() cursors=()
	local -A icon_mounts=()
	IFS=: read -r -a sources <<< "${XDG_DATA_DIRS:-/usr/local/share:/usr/share}"
	for i in "${!sources[@]}"; do
		source=${sources[i]%/}
		[[ "$source" == /* ]] || continue
		destination="/run/devsetup-desktop-assets/data-$i"
		prefix=''
		for asset in icons themes; do
			if [[ -d "$source/$asset" && "$source/" != "$home/"* ]]; then
				desktop_options+=(--volume "$source/$asset:$destination/$asset:ro")
				prefix="$destination"
				if [[ "$asset" == icons ]]; then icon_mounts["$source/icons"]="$destination/icons"; fi
			fi
		done
		if [[ -n "$prefix" ]]; then search+=("$prefix"); fi
		search+=("$source")
	done
	# libXcursor uses its own path, independent of XDG_DATA_DIRS.
	IFS=: read -r -a sources <<< "${XCURSOR_PATH:-${XDG_DATA_HOME:-$home/.local/share}/icons:$home/.icons:/usr/share/icons:/usr/share/pixmaps}"
	for i in "${!sources[@]}"; do
		source=${sources[i]%/}
		source=${source/#\~\//$home/}
		[[ "$source" == /* ]] || continue
		if [[ -n "${icon_mounts[$source]:-}" ]]; then
			cursors+=("${icon_mounts[$source]}")
		elif [[ -d "$source" && "$source/" != "$home/"* ]]; then
			destination="/run/devsetup-desktop-assets/cursor-$i"
			desktop_options+=(--volume "$source:$destination:ro")
			cursors+=("$destination")
		fi
		cursors+=("$source")
	done
	local IFS=:
	desktop_options+=(--env "XDG_DATA_DIRS=${search[*]}" --env "XCURSOR_PATH=${cursors[*]}"
		--env XDG_CONFIG_DIRS --env XDG_DATA_HOME --env XDG_CONFIG_HOME
		--env GTK_THEME --env XCURSOR_THEME --env XCURSOR_SIZE)
}

# Silverblue's compatibility bundle and hashed directories link into its
# generated system trust store. Keep those links valid in both guest distros.
desktop_trust_options() {
	local path variable file
	if [[ -r /etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem ]]; then
		for path in /etc/pki/ca-trust/extracted /etc/pki/tls/certs /etc/ssl/certs; do
			if [[ -d "$path" ]]; then desktop_options+=(--volume "$path:$path:ro"); fi
		done
	fi
	# A desktop session can explicitly select a different CA file. Its path
	# may live outside the shared home and workspace mounts.
	for variable in SSL_CERT_FILE CURL_CA_BUNDLE REQUESTS_CA_BUNDLE NODE_EXTRA_CA_CERTS; do
		file=${!variable:-}
		if [[ -f "$file" && -r "$file" && "$file" != *,* ]]; then
			path="/run/devsetup-ca/$variable"
			desktop_options+=(--mount "type=bind,src=$(realpath -e -- "$file"),dst=$path,ro" --env "$variable=$path")
		elif [[ -v $variable ]]; then
			desktop_options+=(--env "$variable")
		fi
	done
}

desktop_machine_id_options() {
	local source destination identity
	for source in "$@"; do
		[[ -r "$source" ]] || continue
		identity=$(<"$source")
		[[ $identity =~ ^[0-9a-f]{32}$ && $identity != 00000000000000000000000000000000 ]] || continue
		# libdbus can prefer its legacy path over /etc/machine-id on Ubuntu.
		for destination in /etc/machine-id /var/lib/dbus/machine-id; do
			desktop_options+=(--volume "$source:$destination:ro")
		done
		return 0
	done
}

desktop_podman_options() {
	local home home_alias runtime workspaces="${1:-}" app="${2:-desktop}" path canonical cache login shell
	local -A mounted_media=()
	home="$(realpath -e -- "$HOME")" || return
	runtime="$(realpath -e -- "${XDG_RUNTIME_DIR:-/run/user/$(id -u)}")" || return
	if [[ "$(stat -c %u -- "$home")" != "$(id -u)" ||
		"$(stat -c %u -- "$runtime")" != "$(id -u)" ]]; then
		printf '%s\n' 'Desktop home and runtime directory must belong to the logged-in user.' >&2
		return 1
	fi
	desktop_runtime_dir="$runtime"
	login="$(id -un)" || return
	shell="$(getent passwd "$(id -u)" | cut -d: -f7)" || return
	# These Bourne shells are present in all three packaged userspaces.
	case "$shell" in
		/bin/bash|/usr/bin/bash|/bin/sh|/usr/bin/sh) ;;
		*) shell=/bin/bash ;;
	esac

	desktop_options=(
		--pull=never --http-proxy=true --userns=keep-id --network=host --pid=host --ipc=host
		--pids-limit=-1 --tz=local
		--passwd-entry "$login:x:\$UID:\$GID::$home:$shell"
		--env "USER=$login" --env "LOGNAME=$login" --env "SHELL=$shell"
		# Match Distrobox and Toolbx device visibility while retaining the
		# desktop user's host UID and supplementary groups.
		--privileged --group-add keep-groups --volume /dev:/dev:rslave
		--mount "type=bind,src=$home,dst=$home,bind-propagation=rslave"
		--mount "type=bind,src=$runtime,dst=$runtime,bind-propagation=rslave"
		--mount "type=bind,src=/tmp,dst=/tmp,bind-propagation=rslave"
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
	# On OSTree systems like Silverblue, /home symlinks to /var/home while
	# container images keep /home as a separate directory. Bind the canonical
	# home at the host's /home alias too so /home/<user> paths resolve.
	home_alias="/home/$login"
	if [[ "$home" != "$home_alias" && -d "$home_alias" ]] &&
		[[ "$(realpath -e -- "$home_alias" 2>/dev/null || true)" == "$home" ]]; then
		desktop_options+=(--mount "type=bind,src=$home,dst=$home_alias,bind-propagation=rslave")
	fi
	desktop_ssh_agent_options "$runtime"
	desktop_asset_options "$home"
	desktop_trust_options
	desktop_machine_id_options /etc/machine-id /var/lib/dbus/machine-id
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
	for path in /run/dbus/system_bus_socket /run/systemd/journal/socket /run/systemd/journal/dev-log; do
		if [[ -S "$path" ]]; then desktop_options+=(--volume "$path:$path:ro"); fi
	done
	if [[ -d /run/udev/data ]]; then
		desktop_options+=(--volume /run/udev/data:/run/udev/data:ro)
	fi
	# Match Toolbx removable-media and external mount visibility with
	# host-to-guest mount propagation, preserving OSTree's /media -> /run/media
	# and /mnt -> /var/mnt aliases.
	for path in /media /run/media /mnt; do
		[[ -d "$path" ]] || continue
		canonical="$(realpath -e -- "$path")" || continue
		if [[ -z "${mounted_media[$path]:-}" ]]; then
			desktop_options+=(--volume "$canonical:$path:rslave")
			mounted_media["$path"]=1
		fi
		if [[ "$canonical" != "$path" && -z "${mounted_media[$canonical]:-}" ]]; then
			desktop_options+=(--volume "$canonical:$canonical:rslave")
			mounted_media["$canonical"]=1
		fi
	done
	if [[ -d /run/libvirt ]]; then
		desktop_options+=(--volume /run/libvirt:/run/libvirt:ro)
	fi
	if [[ -f "$workspaces" ]]; then
		while IFS= read -r path || [[ "$path" ]]; do
			[[ "$path" && "$path" != \#* ]] || continue
			if [[ "$path" != /* ]] || ! canonical="$(realpath -e -- "$path")" ||
				[[ ! -d "$canonical" || "$canonical" == *,* ]]; then
				printf 'Invalid desktop workspace: %s\n' "$path" >&2
				return 1
			fi
			[[ "$canonical" != "$home" && "$canonical" != "$home/"* &&
				"$canonical" != /tmp && "$canonical" != /tmp/* ]] || continue
			if [[ "$(stat -c %u -- "$canonical")" != "$(id -u)" ||
				"$home/" == "$canonical/"* || "$runtime/" == "$canonical/"* || "/tmp/" == "$canonical/"* ]]; then
				printf 'Desktop workspace must be user-owned and outside the session paths: %s\n' "$path" >&2
				return 1
			fi
			desktop_options+=(--mount "type=bind,src=$canonical,dst=$canonical")
		done < "$workspaces"
	fi
}
