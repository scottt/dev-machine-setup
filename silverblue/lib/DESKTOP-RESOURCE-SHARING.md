# Desktop resource sharing in Distrobox

Observed on Fedora Silverblue on 2026-11-28 with Distrobox 1.8.2.5
and Podman 6.2.0. The inspected containers were `chatgpt`, `claude`, and
`antigravity`. ChatGPT and Antigravity use Fedora images. Claude uses Ubuntu 24.04.

This report records the Distrobox deployment before migration. For the
subsequent Podman decisions and live checks, see the [desktop runtime inventory](desktop-runtime-compatibility.md).

## Resources shared by all three

| Resource | How it reaches the app |
| --- | --- |
| Home and profiles | Podman bind-mounts the entire host home at the same absolute path. This gives the apps access to their existing profiles, project files, and user-installed fonts and themes under home. Distrobox creates or adapts the container user for the host UID. |
| Wayland and session D-Bus | Podman bind-mounts the entire host `/run/user/1000` at the same path. The Wayland socket `wayland-0` and session bus socket `bus` were visible in all three. This supplies the transport for desktop portals and Secret Service, where the host exposes those services. |
| X11 | The host `/tmp` is mounted at `/tmp`, and `/tmp/.X11-unix` was visible in all three. An X11 launch also depends on the session's display and authentication settings. |
| Audio | The same runtime-directory bind exposes `pulse/native` and `pipewire-0`. All three containers now resolve `libpulse.so.0` from their own library paths. The host runs the audio server and handles device routing. Socket and library presence were checked without exercising playback or recording. |
| System fonts, icons, and themes | At initialization, Distrobox bind-mounts `/run/host/usr/share/{fonts,icons,themes}` onto `/usr/local/share/{fonts,icons,themes}`. All nine live mounts were observed. The app launchers use separate `XDG_CACHE_HOME` directories to avoid sharing fontconfig caches with the host. |
| Graphics and other devices | Distrobox binds host `/dev` and `/sys`. The render node `/dev/dri/renderD128` and TPM node `/dev/tpmrm0` were visible in all three. Actual device access depends on the user's permissions. |
| Network and process integration | Podman reports host network, PID, and IPC namespaces for all three. Host resolver and hostname files are bound separately. The current updater relies on host process visibility for the running-app check. |
| Host filesystem and helper scripts | Claude mounts the host root at `/run/host/`. ChatGPT and Antigravity use individual top-level mounts under `/run/host`; their `/run/host/sysroot` mount is read-only. All three mount Distrobox's init, export, and host-exec scripts into the container. |

The containers are rootless Podman containers configured with Distrobox's
`--privileged` settings and SELinux labeling disabled. The mount list reflects
Distrobox defaults and includes resources whose use by the apps was not tested.

## App-specific integration

| App | Desktop integration to preserve |
| --- | --- |
| ChatGPT | The exported launcher enters the container and runs `chatgpt-gui`, which selects native Wayland and IME flags. Browser control uses the Chrome extension in Chrome installed alongside ChatGPT. Remote Control requires access to the host's `/dev/tpmrm0` with the appropriate ACL. |
| Claude | The exported launcher runs `claude-gui` and keeps the separate font cache. Code-tab dictation needs the host PulseAudio socket and Ubuntu's `libpulse0`. Quick Entry on native Wayland depends on the host GlobalShortcuts portal. |
| Antigravity | The exported launcher preserves the `antigravity:` scheme handler and forwards the URI to `antigravity-gui`. Its container-side `xdg-open` calls `distrobox-host-exec` to open sign-in links in the host browser. The installed Distrobox host-exec script uses host-spawn with the host session bus. |

## Deployment finding

At inspection time, the ChatGPT and Antigravity desktop entries and helper
binds pointed at a deleted temporary directory used for the mount-syntax
workaround. Both containers were subsequently redeployed with Distrobox
from upstream tag `1.8.2.6` (`75eb465`), installed under `~/.local`.
Their desktop entries and helper binds now use `~/.local/bin`, and both
containers restarted successfully. Claude's existing paths use `/usr/bin`.
All three systemd user update services now put `~/.local/bin` first in
`PATH`.

## Implications for a direct Podman launcher

Start with the host UID, persistent profile and project paths, Wayland
and audio sockets, the session bus where needed, and explicit font mounts.
Keep the app-local font caches and package the audio client libraries in the
images. Supply the render node and ChatGPT's TPM device where the app needs
them. Preserve the Antigravity callback and use a stable host launcher path.
Test portal access, credentials, IME, audio, external links, and ChatGPT's
companion Chrome before changing the update services. Broad host mounts and
shared namespaces should be added only where an app feature requires them.

## Inspection sources

- `podman inspect chatgpt claude antigravity` for configured bind mounts and namespaces.
- `podman exec` with `findmnt`, socket checks, and `ldconfig -p` for live resources.
- Installed `/usr/bin/distrobox-create`, `distrobox-init`, and
  `distrobox-host-exec` for mount construction and host integration.
- Host desktop entries under `~/.local/share/applications` for exported launch commands.
- [ChatGPT packaging](../chatgpt-desktop/README.md),
  [Claude dictation](../claude-desktop/DICTATION-NOTES.md), and
  [Antigravity packaging](../antigravity-desktop/README.md) for app-specific behavior.
