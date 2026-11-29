# Desktop runtime compatibility on evox1

This inventory compares the retained Distrobox containers with the running
direct Podman ChatGPT and Claude containers on November 29, 2026.
Antigravity's legacy configuration was inspected too. Its direct container
was stopped, so the launcher and earlier pilot evidence cover that side.
The comparison uses Podman inspect, the installed Distrobox create, init
and enter scripts, and the direct launcher. Inspect records creation
settings. It misses mounts and environment set later by Distrobox.

| Surface | Observed difference | Disposition and verification |
| --- | --- | --- |
| Runtime lifecycle | Distrobox bootstraps a persistent container from a root entrypoint, creates a named desktop user, and enters as that user. Direct Podman starts the app as the desktop user and removes the container on exit. | Normal launches, tray Quit, deployment and rollback passed before the namespace change. Podman's `--init` requires private PID and was removed. Recheck tray Quit and child cleanup, and verify named user, supplementary groups, shell, working directory, and tool lookup from app-spawned processes. |
| Host process visibility | Distrobox shares host PID. The original direct launcher used a private PID namespace. | Direct Podman now defaults to `--pid=host`, matching Distrobox and Toolbx. Verify process discovery, child cleanup, and host-process management plugins. |
| IPC, shared memory and limits | Distrobox shares host IPC and sets unlimited PIDs. The original direct launcher used private IPC and 512 MiB of shared memory. Both inspected configurations report the same open-file and process rlimits. | Direct Podman now shares host IPC and `/dev/shm`, matching Distrobox and Toolbx. The observed direct Podman PID limit of 2048 still needs a workload decision. |
| Rootless confinement and devices | Distrobox and Toolbx run rootless Podman with `--privileged` and share host `/dev`. The original direct launcher passed selected devices. | Direct Podman now uses the same broad device visibility with `--privileged` and `/dev:/dev:rslave`, and keeps supplementary groups. Verify effective groups, device access, GPU workloads, and ChatGPT TPM pairing. |
| Host paths and temp files | Distrobox exposes the host root and host temp directory. Direct Podman shares home and user runtime, plus selected sockets and configured workspaces. | Intentional. The trusted-path check and real messaging handoff passed. The tray fix supplies a host-readable user-owned TMPDIR while leaving the root-owned sticky /tmp private. |
| Fonts, themes and icons | Distrobox init mounts host fonts, themes and icons under /usr/local/share. Direct Podman now mounts host system and site fonts read-only under /usr/local/share/fonts and uses each app's separate Fontconfig cache. | On evox1 the host fonts supplied Enter and Return symbols and Bopomofo glyphs missing from the Antigravity image. Verify the permission prompt visually after restart. Themes, icon fallback and cursors still need review. |
| Environment and session services | Distrobox forwards environment during enter and constructs PATH and XDG search paths. Direct Podman forwards selected variables and binds the desktop session sockets. | The missing SSH agent was an unintended regression. Agent enumeration passed after the fix. Verify a real SSH reconnect, XDG search paths, input methods, locale and timezone, and any proxy or certificate settings required by the user. |
| Host helpers and OS setup | Distrobox supplies host-exec, export, and an init-time integration layer. Direct Podman uses a separate browser opener and installs desktop entries that declare URL scheme handlers through `MimeType=x-scheme-handler/<scheme>;`. | Intentional replacement. URL delivery to the running app, session bus, audio and keyring are verified. Review host file opening, desktop portal interactions and any tools previously supplied by Distrobox init. |
| Hostname, network and resource defaults | Both use host networking. Both inspected ChatGPT and Claude containers show the same hostname, private UTS and cgroup namespaces, and writable root filesystems. | No observed difference on this host for these settings. Keep these in the baseline so a future Podman default change is visible. |

## Rootless device access

Rootless Podman runs under the desktop user's host credentials.
`--privileged` relaxes Podman's capability restrictions, default kernel
path masks and read-only paths, seccomp, SELinux and AppArmor confinement,
and its usual device restrictions. The kernel still applies the desktop
user's credentials and device ACLs. PID and IPC sharing are separate
options. The launcher keeps the user namespace and supplementary groups.

Sharing `/dev` exposes GPU nodes and `/dev/tpmrm0` where present. The
images include Mesa Vulkan, VA-API and OpenCL components. The launcher
defaults `RUSTICL_ENABLE` to `radeonsi,iris` and accepts a host override.
Fedora Mesa needed the override to advertise the Radeon OpenCL device.
Proprietary NVIDIA driver integration needs matching userspace libraries,
such as those injected through NVIDIA CDI. A specific device bind is
sufficient for TPM access when the host permissions already allow it.

Disposable shell probes using the three existing app images on `tt0`
confirmed the host PID and IPC namespace IDs and the same `/dev/shm`
and TPM device inodes. The probes ran as UID 1000 and saw the same TPM
permission restriction. The same probes on `evox1` confirmed shared PID,
IPC, and `/dev/shm`, plus read/write permission on `/dev/dri/renderD128`
and `/dev/kfd` in all three containers.

The rebuilt images were deployed on `evox1`. A compute kernel ran on the
Radeon 890M from all three live app containers. Test images derived from
the rebuilt Fedora and Ubuntu images rendered Wayland frames through
RADV and encoded and decoded an AV1 clip through VA-API. Fedora's VA-API
driver did not advertise H.264 or HEVC on this test host. The three tray
items registered and the three update services reported success. Each app
exited through its tray Quit, Podman removed its container, and the
captured app processes exited. Each app then reopened. Antigravity used
the forwarded SSH agent to reconnect to `tt0`, and both `message-peer`
processes were running. Fontconfig selected Noto Sans CJK TC for
Traditional Chinese in ChatGPT and Claude, and reported Bopomofo coverage
in both images.

After the desktop user granted the host TPM ACL on `evox1`, live ChatGPT
opened `/dev/tpmrm0` read/write. The desktop user then confirmed fresh
Remote Control pairing from ChatGPT on `evox1` to Codex on `tt0`.

## Antigravity upstream desktop integration follow-up

The inspected Antigravity 2.34.0 Linux tarball ships without a desktop
entry. Inspect the equivalent upstream integration on macOS and Windows
for the same release. On macOS, check the app bundle's `Info.plist` and
installer metadata. On Windows, check installer registrations, shortcuts,
and registry declarations. Inventory URI schemes, file associations,
launch arguments, and app actions, then trace each to its Electron entry
point where applicable. Check which entry points the Linux build supports
and which ones our desktop entry or launcher should expose. Verify each
proposed addition on Linux before adopting it.

## Proposed regression strategy

1. **Capture two baselines per app.** Compare the created container and an
   actual app child after startup. Collect normalized inspect data,
   effective mount information, namespace modes, UID/GID and groups,
   limits, device access, and environment names. Test socket usability
   and lookup results without persisting environment values or secrets.
   Use the same app release and host session for both runs when possible.
2. **Review differences against the use cases.** Record an owner decision
   for each difference as preserve, change deliberately, or pending.
   A launcher default is not evidence of intent. Make new differences
   visible in review and require evidence before acceptance. Keep the
   legacy launcher available until the required probes pass.
3. **Automate behavior where users feel it.** Use a disposable app-child
   probe for glyph coverage and a rendered Traditional Chinese sample,
   SSH agent signing with a test key, desktop bus and tray assets,
   URL scheme registration and delivery, PipeWire, keyring, working directory, and device
   access. Use fixture workspaces to exercise plugins across the mount
   and process boundaries. Keep authenticated sign-in, extension
   approval, and Remote Control pairing as explicit user-run checks.
4. **Run the probes on clean profiles and upgrades.** A clean profile
   catches dependencies on state previously created by Distrobox.
   An upgrade catches missing launcher and URL scheme associations. Run the
   baseline diff and probes again after launcher, image base, Podman or
   desktop session changes. Record the app and runtime versions with
   the results.
