# Desktop runtime compatibility on evox1

The follow-up audit inspected all three direct Podman containers and the
three retained Distrobox definitions. The retained Antigravity and ChatGPT
containers were running, so their effective mounts and user settings
were also checked. The retained Claude container was stopped. Its
creation settings and Distrobox initialization code are the baseline for
that comparison. The audit did not restart any app.

| Surface | Disposition | Evidence and remaining verification |
| --- | --- | --- |
| Runtime lifecycle | **Intentional.** Start the app directly as the desktop UID and remove its container on exit. Distrobox bootstraps and retains a separate container. Podman requires private PID for its `--init`, so host PID replaces that launch option. | All three apps passed tray Quit, captured process cleanup, and reopen after the namespace change. Local activation, rollback, and timer-driven updates were tested during the migration. |
| Host process visibility | **Matched by request.** Both use host PID. | Confirmed in all six container definitions and by namespace ID in the direct probes. Antigravity's two `message-peer` processes ran. Other plugins that enumerate host processes were outside that test. |
| IPC and shared memory | **Matched by request.** Both use host IPC. | Host IPC is set in all six definitions. Disposable direct runs used the host `/dev/shm` inode. |
| Resource limits | **Unaccepted drift.** Distrobox sets unlimited PIDs. Direct Podman inherits a 2,048 PID limit. | All three pairs showed this difference. The direct probes reported a 524288 open-file limit and 250535 max processes per user. The original comparison found matching rlimits. The cgroup PID cap is separate and still needs a decision or an explicit parity setting. |
| Rootless confinement, devices and groups | **Matched by request.** Both run rootless with privileged device visibility. Direct Podman seeds host supplementary groups explicitly. | All three live app PIDs had the host UID/GID and supplementary groups. Radeon Vulkan, AV1, OpenCL and TPM-backed ChatGPT pairing passed. Distrobox also has optional proprietary NVIDIA library integration. There is no direct equivalent configured, and NVIDIA was outside the Radeon test. |
| Home, workspace paths and `/tmp` | **Intentional.** Use the canonical shared home and runtime paths, an explicit list of external workspaces, and a private root-owned sticky `/tmp`. Distrobox shares host `/tmp` and exposes the host root at `/run/host`. | All three direct containers had UID 0 and mode 1777 on `/tmp`. The Antigravity trusted-path check and messaging handoff passed. The shared per-app `TMPDIR` supports the tray. Plugins and file pickers using external mounts need a workspaces or portal test for those paths. |
| User name, shell and working directory | **Mixed.** Direct launch deliberately starts in the canonical home. Distrobox can translate an external caller CWD through `/run/host`. The image's passwd name and shell are incidental. | All three app processes started in the host home. The host and both live legacy containers resolve the UID as `scottt` with Bash. Direct Fedora apps resolve `scottt` with `/bin/sh`, and direct Claude resolves `ubuntu` with Bash. Same UID and home are verified. Login-shell and app-spawned tool behavior still need an explicit parity decision. |
| Fonts | **Regression addressed in the launcher.** Direct launch now shares both host font directories read-only alongside image fonts and keeps the per-app Fontconfig cache. | Live direct containers were created before the change and lacked the new mounts. A disposable Antigravity run with the installed launcher options found coverage for Enter, Return, and Bopomofo glyphs. A visual check of the actual permission prompt remains open. |
| Themes, icons and cursors | **Unaccepted drift.** Distrobox maps host theme and icon directories. Direct launch has no equivalent mounts. | Confirmed in both running legacy containers and the direct mount checks. App tray assets work via the shared runtime directory. That only verifies each app's own tray icon. Host icon fallbacks, cursor themes, and custom GTK themes remain unverified. |
| SSH agent and environment forwarding | **Mixed.** The scoped environment and explicit sockets are intentional. Missing SSH agent access was a regression and was fixed. | All three direct containers expose an SSH agent socket. Live Antigravity connected to `tt0` using it. Distrobox reconstructs PATH and XDG search lists. Direct launch uses image PATH and standard search defaults unless configured. Both Fedora apps found Git and SSH. Direct Claude found SSH and lacked Git. No decision establishes that this tool or XDG gap is intended. |
| Locale, timezone, input and network settings | **Unaccepted drift.** Distrobox configures the host locale and integrates `/etc/localtime`. Direct launch does neither. | Host locale was `en_US.UTF-8` and timezone was Asia/Taipei. All three direct exec probes reported an unset `LANG`, POSIX categories, and UTC. Both running legacy containers reported Taipei time. The launchers have Wayland and IME support, but an actual input-method comparison is still open. Host proxy environment and trust-store equivalence were not tested. |
| Host helpers and UI integration | **Intentional replacement.** Use the app-specific desktop entry and a host browser helper instead of Distrobox export and its general host-exec wrapper. | The live host resolves `antigravity:`, `claude:`, and `codex:` to their packaged desktop entries. Restart and sign-in tests covered the live URI flow. Session bus, audio and keyring were checked previously. Arbitrary host file opening, portal behavior and dependencies on the generic Distrobox host-exec command remain unverified. |
| Other host integration | **Mixed.** Direct launch deliberately favors explicit mounts over importing the host root. Individual effects of omitted Distrobox init mounts have not all been accepted. | Distrobox init also includes machine identity and selected system paths for removable media, udev, libvirt, journald, and systemd state. The direct launcher shares the user runtime, system bus socket, and devices. Test affected workflows before treating these individual omissions as deliberate. |
| Hostname, networking, UTS, cgroups and root filesystem | **Matched on evox1.** | The original comparison found matching hostnames. The follow-up confirmed host networking, private UTS and cgroup namespaces, and writable root filesystems in all six definitions. |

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
