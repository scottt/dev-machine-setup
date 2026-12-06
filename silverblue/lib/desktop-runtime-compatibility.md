# Desktop runtime compatibility

The [desktop baseline](desktop-runtime-baselines/desktop.json) records all three
direct Podman apps and their Distrobox counterparts before retirement.
It includes live Distrobox exec observations for Antigravity and ChatGPT,
and creation settings and filesystem evidence for the stopped Claude container.

On 2026-12-01, after all three Distrobox containers were removed, a fresh
capture from the desktop's graphical user session passed `desktop-runtime-audit check`
against that baseline (exit 0). Antigravity, ChatGPT and Claude each passed
all 14 direct Podman capability checks, with zero observation drift and zero
incomplete checks. The audit recognized all three legacy containers as absent.

| Surface | Disposition | Evidence and remaining verification |
| --- | --- | --- |
| Runtime lifecycle | **Intentional.** Start the app directly as the desktop UID and remove its container on exit. Distrobox bootstraps and retains a separate container. Podman requires private PID for its `--init`, so host PID replaces that launch option. | All three apps passed tray Quit, captured process cleanup, and reopen after the namespace change. Local activation, rollback, and timer-driven updates were tested during the migration. |
| Host process visibility | **Matched by request.** Both use host PID. | Confirmed in all six container definitions and by namespace ID in the direct probes. Antigravity's two `message-peer` processes ran. Other plugins that enumerate host processes were outside that test. |
| IPC and shared memory | **Matched by request.** Both use host IPC. | Host IPC is set in all six definitions. Disposable direct runs used the host `/dev/shm` inode. |
| Resource limits | **Matched.** Set an unlimited container PID limit, subject to ancestor and kernel limits. | Every live direct container and both running legacy containers report `pids.max=max`. The previous direct cap was 2,048. |
| Rootless confinement, devices and groups | **Matched by request.** Both run rootless with privileged device visibility. Direct Podman seeds host supplementary groups explicitly. | All three live app PIDs had the host UID/GID and supplementary groups. Radeon Vulkan, AV1, OpenCL and TPM-backed ChatGPT pairing passed. Distrobox also has optional proprietary NVIDIA library integration. There is no direct equivalent configured, and NVIDIA was outside the Radeon test. |
| Home, workspace paths and `/tmp` | **Matched with Distrobox/Toolbx on `/tmp`, `/home` alias, `rslave` propagation, and `/media`/`/run/media`/`/mnt`; intentional on `/run/host`.** Bind canonical `$HOME`, host `/home/<user>` alias on OSTree, `$XDG_RUNTIME_DIR`, and host `/tmp` with `rslave` propagation; match Toolbx's `/media`, `/run/media`, `/mnt` (and `/var/mnt`) `:rslave` mounts; keep an explicit list for other external workspaces. Distrobox and Toolbx also expose the host root at `/run/host`. | Host `/tmp` is bind-mounted at `/tmp` so XDG portals (`OpenURI.OpenDirectory` / "Show in Filemanager") and `xdg-open` resolve hardcoded `/tmp` paths created in containers (`message-peer` no longer requires a root-owned `/tmp` for `my_euid`). Binding `/home/<user>` alongside `/var/home/<user>` resolves `/home/...` paths on Silverblue (matching Distrobox/Toolbx) while keeping `/home` container-owned `uid 0`. `rslave` propagation lets post-launch host submounts (e.g., GVFS/FUSE/removable media) appear inside running containers. The per-app `TMPDIR` under `$XDG_RUNTIME_DIR` stays host-readable and cleaned up on exit. All three candidate GTK file choosers selected a configured external workspace file on the desktop; the negative control hid the same file. |
| User name, shell and working directory | **Host account, canonical home CWD.** Resolve the mapped UID to the deployment user and carry the supported host shell. Distrobox can also translate a caller’s external CWD. | All three live apps resolve the host login name and Bash shell. The disposable shell and SSH child checks passed. See account qualification below. |
| Fonts | **Host is authoritative.** Bind both standard system font directories at their host paths when present and mask missing directories. Preserve app-bundled fonts and isolate Fontconfig caches. | Disposable runs from all three deployed app images matched the host’s system font file list and rendered the three glyph samples. The post-rollout baseline records all three live apps passing the font probes. The desktop user visually confirmed the Submit glyph in the updated Antigravity permission prompt on the desktop. |
| Themes, icons and cursors | **Host artwork plus packaged app assets.** Preserve lookup order and make host themes, icons and cursors available to the native toolkit. | All three images passed external GTK CSS, hicolor fallback, packaged icon and Xcursor selection checks. The live launchers carry the qualified mounts. |
| SSH agent and environment forwarding | **Scoped forwarding.** Share the host agent and desktop settings, retain image-native executables, and preserve configured XDG lookup order. | All three direct apps passed the agent protocol check. Antigravity restored its connection to the build host. Both Fedora apps have Git and SSH. Both Claude images lack Git in the inspected locations. The Claude package declares no Git dependency and the image provides OpenSSH. |
| Locale, timezone, input and network settings | **Use session regional settings, native Wayland input, host proxies and the host public TLS bundle.** | All three live checks matched en_US.UTF-8 and UTC+8 in winter and summer. The mixed locale, Chewing and loopback proxy/TLS exercises are recorded below. |
| Host helpers and UI integration | **Intentional replacement.** Use the app-specific desktop entry and a host browser helper instead of Distrobox export and its general host-exec wrapper. | The live host resolves `antigravity:`, `claude:`, and `codex:` to their packaged desktop entries. Restart and sign-in tests covered the live URI flow. Session bus, audio and keyring were checked previously. The candidate opener and the host OpenFile portal passed separate real-viewer tests. See the workspace qualification below. |
| Other host integration | **Explicit host resources.** Bind host identity, device metadata, media and log sockets. Use the host services for management. | The legacy and direct system-path policies, tests and hardware availability are itemized below. Both guest machine-ID paths in each live container resolve to the desktop’s file. |
| Hostname, networking, UTS, cgroups and root filesystem | **Matched on the desktop.** | The original comparison found matching hostnames. The follow-up confirmed host networking, private UTS and cgroup namespaces, and writable root filesystems in all six definitions. |

The published baseline and new captures use `$HOST_USER` for a UID lookup that
returns the host account name. A different image account or a failed lookup
remains visible to the comparison. Older captures are labelled when read.

## Activated deployment on the desktop, 2026-11-30

All three apps exited through tray Quit, restarted once through their normal
launcher, and registered their tray items again. Running, pinned and latest
image IDs agree with the build host: Antigravity `00cc5ec06a23`, ChatGPT `a2d2f8ff617b`
and Claude `29210fc0de29`. The installed runtime and shared opener match
this repository. The desktop’s Antigravity installer also retains its preexisting
legacy desktop-icon customization. All three user update timers are scheduled.

Two byte-identical captures from the graphical user manager passed all 14
required checks in each app. Against the preceding baseline there were 163
changed observations: 106 direct, 41 legacy and 16 host. The direct changes
cover the new read-only resources, media and artwork mounts, expanded
environment-name coverage, identity, UTF-8, timezone, PID limits and four
new checks. The host and retained legacy entries also gained named paths and
new reference results. The two running legacy exec contexts retained their
original CA sets and locale behavior. They share the host's system machine
ID but do not provide the two direct-style file binds. The stopped legacy
Claude supplied configured observations. [Reviewed live baseline](desktop-runtime-baselines/desktop.json)

After the machine-ID change, Claude reported a logged-in, authenticated
session. Antigravity restored its SSH connection to the build host and ChatGPT resumed
its SSH app-server session. The same runtime launcher also resolved
the build host’s own machine ID in a disposable test there.

ChatGPT rediscovered its one paired Remote Control host at startup with
auto-connect off. On November 30 the desktop user opened an existing
conversation over Remote Control on the desktop. The same paired route entered
`connecting` at 11:18:31 Taipei time, reported `connected` with no error
at 11:18:37, and logged a thread resume at 11:18:54. The user confirmed
the conversation loaded. This verifies the existing pairing survived the
switch to the host machine ID.

## Host proxy and public TLS trust

The desktop uses GNOME proxy mode `none` and has one administrator
CA in its Fedora trust store. The host TLS bundle contained 147 certificates.
The previously deployed Fedora guests had 118 and Ubuntu had 120. Both
running legacy Fedora guests also had a different bundle from the host.

On Silverblue, the launcher exposes the generated public CA store and its
native certificate directories read-only so Fedora and Ubuntu resolve their
normal bundle paths. Explicit session CA files for OpenSSL, curl, Requests
and Node can also live outside the shared home. The launcher preserves
Podman's proxy forwarding. On the desktop a loopback HTTP proxy received a request
for a reserved `.invalid` hostname, and the `no_proxy` control went direct.
Each candidate matched the host bundle, rejected an untrusted local HTTPS
server, then accepted it with the selected fixture certificate in both curl
and Python. The recurring audit compares the CA set actually loaded from
the standard bundle by OpenSSL. Application-specific trust databases,
Chromium policy and certificate pinning remain vendor behavior; this probe
covers system PEM consumers. [Controlled network test](test-desktop-runtime-network)

## Device metadata, media and host services

| Surface | Candidate policy and desktop evidence |
| --- | --- |
| udev | Bind `/run/udev/data` read-only so a plugin can identify devices already visible under `/dev`. All three guests read byte-identical metadata for the host Radeon render node. The host udev control socket stays with the host device manager. |
| Removable media and external mounts | Match Toolbx by sharing `/media`, `/run/media`, and `/mnt` (plus `/var/mnt` on OSTree where `/mnt -> var/mnt`) with `:rslave` host-to-guest mount propagation when present. This makes automounted volumes and host `/mnt` mounts available to workspace pickers with the desktop user's credentials. Configured external workspaces outside those trees passed a separate GTK read/write test. |
| Libvirt | Share `/run/libvirt` when present for clients of a system hypervisor. Session sockets in the shared user runtime are already visible. The desktop has no system libvirt runtime directory. A real VM connection requires a configured hypervisor. |
| Journal | Bind the syslog and native journal sockets. Each guest sent a distinctly tagged message through `/dev/log` and one through the native socket, and the host retrieved both. Keep log storage on the host; host log inspection can use the host helper. |
| systemd | The host owns service management. Plugins can contact the user manager over the shared user runtime; ChatGPT and Claude both returned active for its default target. Antigravity has no systemctl executable. The two running legacy containers and direct containers omit `/run/systemd/system`. The host system bus remains available, and system-level CLI operations can use the host helper. |

Both running legacy containers shared the host machine ID. In the deployed
direct runtimes the Antigravity file was empty, while ChatGPT and Claude
each saw a different ID from the host. The desktop user selected
the deployment host's stable ID for all three. The launcher reads the
first initialized ID from the launching host's standard system or legacy
D-Bus file and binds that file read-only at both guest lookup paths.
With no initialized host ID it leaves the image defaults in effect. On
the desktop, all three candidates passed the inode comparison and the native
libdbus lookup, including Ubuntu's distinct legacy file. The inventory
never records the ID. This policy takes effect when a container starts.

## Traditional Chinese composition

The GNOME desktop has both US and IBus/Chewing input sources. On an
isolated GNOME Wayland display on the build host, all three packaged applications
committed **奧** with the host Chewing engine in the user's Hsu keyboard
layout. The compositor delivered physical-key equivalents `w 9 6 j Return`.
Antigravity and ChatGPT used their normal Wayland IME flags. Their temporary
signed-out renderers reported Bopomofo preedit `ㄠ`, followed by a
`compositionend` event and the expected Unicode value. Claude ran its normal
launcher, without additional IME flags. Its welcome screen supports
**Ctrl+F**. A screenshot of the Find field and a clipboard equality check
verified the composed character. Every app used a disposable profile.

## External workspace, host viewer and portal

On the desktop, all three candidates hid the test file with an empty workspace
list. With the external directory configured, GTK 3 selected a filename
containing spaces. The guest updated it and the host helper read the same
bytes. The GTK widget ran without presenting a dialog on the user's desktop.
[Workspace capability test](test-desktop-runtime-workspace)

On the build host's headless GNOME session the old helper started the host command
in `/usr`, losing the guest CWD for relative files. The host Flatpak helper
also predated the graphical session and supplied no display or desktop
variables. The direct opener now resolves existing relative paths in the
guest and passes the selected display and desktop to the host command.
GNOME Image Viewer displayed the distinct workspace file from each image.
A separate `org.freedesktop.portal.OpenURI.OpenFile` request from the Fedora
guest passed a file descriptor to the real host portal. Its **Open With**
chooser displayed the filename, and selecting Image Viewer opened it.
These tests cover files visible in the shared home, runtime, `/tmp`, or configured
workspaces. Guest-private paths have no corresponding host pathname.

## Disposable profiles and image upgrades

On the build host's headless GNOME display, each production app entry point opened
its welcome or sign-in screen in a disposable home. After the test replaced
the container with the candidate image, a second screenshot showed the same
screen and Electron retained its original profile installation timestamp.
The image pairs were Antigravity `9295f4161e76 → 00cc5ec06a23`, ChatGPT
`629ba039a7cf → a2d2f8ff617b` and Claude `d4f36431b924 → 29210fc0de29`.
These are packaging upgrades of the same app releases. Previous fresh
sign-ins on the desktop covered the authenticated path. The headless run used
temporary profile paths and required no account credentials. Allow the
renderer to settle before reviewing the screenshot; the first mapped window
can still be blank. [Repeatable upgrade test](test-desktop-runtime-profile-upgrade)

## Account, command and artwork qualification

The desktop account has a canonical home under `/var/home` and uses
`/bin/bash`. Both running legacy accounts use the equivalent `/usr/bin/bash`.
With keep-id alone, the Fedora images synthesized `/bin/sh` and Ubuntu's
stock UID 1000 entry won the lookup, returning `ubuntu` and `/home/ubuntu`.
Specifying a Podman passwd entry alone reproduced the Ubuntu collision.

The deployed launcher makes the mapped user's login name, home, working directory
and shell consistent for NSS and environment lookups. Ubuntu's unused stock
UID 1000 owned only its skeleton home, so the image removes that account.
The launcher preserves Bash and sh login paths, using packaged Bash when the
host shell is outside that supported set. Each image keeps its own executable
PATH and native dependencies. All three candidates resolved the desktop
account and found SSH in a shell child. Antigravity's actual Electron binary
also spawned that shell and OpenSSH. The other two vendors disable Electron's
RunAsNode fuse; their shell tests used the desktop-UID probe.

The graphical manager's XDG data path includes Flatpak exports followed by
the system paths. The launcher preserves that order and puts read-only views
of each host icon/theme directory ahead of the corresponding image directory.
The image retains its schemas and application assets. It forwards XDG config
and per-user data settings. Ordinary config or data outside the shared home
and image requires an explicit workspace mount to be readable; selecting an
XDG path alone does not import an external tree. Cursor libraries receive a
separate XCURSOR_PATH with the corresponding host artwork.

On the desktop, GTK 3 loaded a distinctive CSS rule from an external host theme,
resolved an SVG through hicolor fallback, and found the packaged app icon.
LibXcursor loaded a uniquely named host cursor. All three images passed.
The first Ubuntu candidate lacked the GdkPixbuf SVG loader; adding native
`librsvg2-common` fixed the failed lookup. The deployed desktop uses Adwaita
for all three settings. [Repeatable toolkit test](test-desktop-runtime-assets)

## Regional settings and PID qualification

The graphical user manager on the desktop exported `LANG=en_US.UTF-8`. The two
Fedora images already contained the compiled locales. The deployed Ubuntu
Claude image provided only C, C.utf8 and POSIX. Both retained running
Distrobox containers reported UTC+8 and a local cgroup `pids.max` of `max`;
the three direct containers reported UTC and 2048.

The deployed launcher sets Podman's local timezone and unlimited container
PID limit, and passes the graphical session's locale variables, including
individual category overrides. Claude packages Ubuntu's native `locales-all`.
All three disposable candidates on the desktop matched the host's UTC+8 offsets
in January and July, resolved its locale with UTF-8 encoding, and reported
`max` at the root of their private cgroup namespaces. A separate command
successfully selected `zh_TW.UTF-8` for LC_TIME while retaining the session
language. Ancestor systemd and kernel process limits still apply.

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

Disposable shell probes using the three existing app images on the server
confirmed the host PID and IPC namespace IDs and the same `/dev/shm`
and TPM device inodes. The probes ran as UID 1000 and saw the same TPM
permission restriction. The same probes on the desktop confirmed shared PID,
IPC, and `/dev/shm`, plus read/write permission on `/dev/dri/renderD128`
and `/dev/kfd` in all three containers.

The rebuilt images were deployed on the desktop. A compute kernel ran on the
Radeon 890M from all three live app containers. Test images derived from
the rebuilt Fedora and Ubuntu images rendered Wayland frames through
RADV and encoded and decoded an AV1 clip through VA-API. Fedora's VA-API
driver did not advertise H.264 or HEVC on this test host. The three tray
items registered and the three update services reported success. Each app
exited through its tray Quit, Podman removed its container, and the
captured app processes exited. Each app then reopened. Antigravity used
the forwarded SSH agent to reconnect to the server, and both `message-peer`
processes were running. Fontconfig selected Noto Sans CJK TC for
Traditional Chinese in ChatGPT and Claude, and reported Bopomofo coverage
in both images.

After the user granted the desktop account TPM access, ChatGPT
opened `/dev/tpmrm0` read/write. The desktop user then confirmed fresh
Remote Control pairing from ChatGPT on the desktop to Codex on the server.

## Antigravity upstream desktop entry points

Inspected the three x64 Antigravity **App** packages for the deployed release
`2.36.0-5596661662220288`. Their respective Electron archives contained a
byte-identical `dist/main.js` (SHA-256
`e4dd0d71d96f7fdcb5af5b86395cebac8d2367812604fa331429570a442fed69`).
The IDE is a separate download. [Upstream release downloads](https://antigravity.google/download)

| Platform | Package evidence |
| --- | --- |
| macOS | The disk image's `Antigravity.app/Contents/Info.plist` names executable `Antigravity`, bundle ID `com.google.antigravity` and a single URL scheme, `antigravity`, with role Editor. The plist contains no document types, exported/imported types or Services declarations. The Electron main process handles macOS `open-url` and installs a **New Window** Dock menu item that calls an internal window-creation function. [Disk image](https://storage.googleapis.com/antigravity-public/antigravity-hub/2.36.0-5596661662220288/darwin-x64/Antigravity.dmg) |
| Windows | The NSIS installer header contains Antigravity executable, shortcut, Start-menu directory and uninstall metadata, including `Antigravity.lnk` and the desktop-shortcut opt-out. Inspection found no static URL Protocol, shell-open command or file-extension registration in the installer header. The packaged main process checks and requests default protocol-client registration at runtime. This is static installer and application evidence; a Windows registry snapshot was outside this inspection. [Windows installer](https://storage.googleapis.com/antigravity-public/antigravity-hub/2.36.0-5596661662220288/windows-x64/Antigravity-x64.exe) |
| Linux | The tarball has no desktop entry. The common code derives the URI scheme from the app name and looks for the scheme URL in both startup arguments and subsequent instance activations. It also accepts `--ssh-host=<host>`. This requires a caller-supplied host. A URI takes precedence. [Linux archive](https://storage.googleapis.com/antigravity-public/antigravity-hub/2.36.0-5596661662220288/linux-x64/Antigravity.tar.gz) |

Keep the existing Linux `x-scheme-handler/antigravity` association and URL
argument forwarding. Fresh browser sign-in already exercised this route on
the desktop. The Dock item has no equivalent public new-window argument in the
inspected main entry point. An ordinary second invocation focuses or shows
the app window. No additional file association or desktop action emerged
from this release. [Linux desktop entry](../antigravity-desktop/antigravity-gui.desktop)

## Pre-rollout desktop capture, 2026-11-30

Two independent captures from the graphical user manager were byte-identical.
The saved observation covers three running direct apps, two running legacy
containers with no matching Electron main process, and the stopped legacy
Claude container. Direct Antigravity was version 2.36.0 and its legacy
counterpart was 2.35.2. ChatGPT and Claude each had the same app release on
both backends. The pre-rollout snapshot is retained in Git at commit `55b27b9`.

| Direct capability | Antigravity | ChatGPT | Claude |
| --- | --- | --- | --- |
| Return symbols, Traditional Chinese and Bopomofo (three samples) | Failed all three | Passed all three | Passed all three |
| Timezone offsets match host | Failed | Failed | Failed |
| SSH agent, session bus, Wayland socket, private temporary storage, GPU and TPM access (six checks) | Passed all six | Passed all six | Passed all six |

The running containers predated the launcher font change. The test host had
`/usr/share/fonts` available as the system font source. With and without
that mount, disposable copies of the same Antigravity image reproduced the
pass and fail respectively for every font sample. The live timezone probes
reported UTC where the host reported UTC+8 at both sampled dates. The
exec character map was ASCII in all three direct containers and both running
legacy containers. The host character map was UTF-8.

The collector identified all three direct Electron main processes. Their
`/proc/PID/environ` files contained no recognizable assignments. The snapshot
therefore marks their environment as unobserved. Configured environment names
and exec environment names remain available independently.

## Post-rollout desktop baseline, 2026-11-30

Two independent captures were byte-identical. The running direct image IDs
were Antigravity `00cc5ec06a23`, ChatGPT `a2d2f8ff617b` and Claude
`d4f36431b924`. All three passed nine of the ten direct capability checks.
Timezone remained UTC at both sampled instants, against UTC+8 on the host.

Review against the pre-rollout baseline found 32 changed observations. Each
direct container gained the host font and cache mounts, private tmpfs mounts,
the cache environment setting, and the expected effective font mount points.
Antigravity's three direct rendering results changed from fail to pass. Five
legacy exec results also changed. Antigravity lost all three samples and
ChatGPT lost both Chinese samples. These are observations of the retained
containers' current exec context. The cause of the legacy change is unverified.
The legacy Claude container remained stopped. The earlier snapshot remains
the historical migration reference. Git commit `1635060` retains the ten-check snapshot.

## System font qualification

The first same-path Antigravity candidate exposed the right files, yet
Fontconfig listed only 43 faces against 546 on the host. Its Fedora image
index was keyed by the same directory path. Fontconfig accepted it against
the Silverblue directory with an epoch modification time. Fedora stores that
index in `/usr/lib/fontconfig/cache` and Ubuntu in `/var/cache/fontconfig`.
The launcher now binds the host's system cache read-only at both guest cache
paths. When the host cache is absent it masks the old image indexes with
empty tmpfs mounts. `notmpcopyup` keeps those mounts, missing host font
directories and the per-instance writable cache empty at container creation.

On the desktop, `/usr/share/fonts` existed and `/usr/local/share/fonts` was absent.
Disposable Antigravity, ChatGPT and Claude containers each enumerated the same
232 distinct system font files as the host and rendered Return symbols,
Traditional Chinese and Bopomofo. Removing the font mounts from the same
Antigravity image lost all three samples. The existing ChatGPT and Claude
images still contained enough fonts to pass the negative control. Their
build recipes now leave the additional CJK font packages to the host.

On the desktop, the installed launcher’s mounts were verified using disposable
containers from the three deployed images. All three saw both system cache
locations as read-only. Enumerating the same 232 host font files produced
one private index with the host cache and 30 when the test hid it. Asking
Fontconfig to index a new temporary directory produced an additional index
in the private writable cache in all three apps.

A subsequent build on the build host put each package install’s Fontconfig cache on a
temporary build mount. Inspection of every stored layer found zero Fontconfig
index files in all three rebuilt images. The previous images contained 6
(Antigravity), 11 (ChatGPT) and 6 (Claude). Each rebuilt image enumerated the
same 250 system font files as the build host and rendered all three glyph samples.

Matching files establishes font availability. Family selection and appearance
also depend on Fontconfig rules, language preferences and Electron rendering.

## Recreate a Distrobox for comparison

The legacy Antigravity, ChatGPT and Claude containers were removed from both the server
and the desktop on 2026-12-01. The [desktop baseline](desktop-runtime-baselines/desktop.json)
preserves the original observations. If a direct Podman app develops a bug,
recreate just its Distrobox on the affected host using the **same deployed
image**. This lets you compare the two runtimes at the same app version.

```bash
app=antigravity  # or chatgpt or claude
read -r active _ < "${XDG_STATE_HOME:-$HOME/.local/state}/dev-machine-setup/$app-desktop/images"
distrobox create --no-entry --name "$app" --image "localhost/$app-desktop:deployed-$active"
distrobox enter "$app" -- true
```

The short container name lets the audit below discover the comparison
container. This recipe skips the launchers exported by the original
`distrobox.ini` manifests, so the installed desktop entry and URI handler
keep pointing to direct Podman. For a GUI comparison, quit the direct app
before running `distrobox enter "$app" -- "/usr/local/bin/$app-gui"` from
the same desktop session. Both runtimes use the host user's profile.

## Running the compatibility checks

Run the audit on the desktop host after changing a launcher, image, Podman,
Distrobox or the desktop session. From the repository root on the desktop, use the
graphical user's systemd manager so an SSH shell and a local terminal supply
the same host reference environment.

```bash
lib="$PWD/silverblue/lib"
current=$(mktemp)
systemd-run --user --quiet --wait --pipe /usr/bin/python3 \
    "$lib/desktop-runtime-audit" capture --output "$current"
"$lib/desktop-runtime-audit" compare "$current"
"$lib/desktop-runtime-audit" check "$lib/desktop-runtime-baselines/desktop.json" "$current"
```

`compare` prints the Distrobox-to-direct differences from one capture.
`check` compares each backend to its own saved observations and evaluates
every direct capability even if the baseline already exhibited a failure.
Exit 0 means all required checks passed with no observation drift. Exit 1
means a capability failed, 2 means the audit could not run or read its
inputs, 3 means observations changed, and 4 means coverage was incomplete.
The report lists all categories when several apply.

The JSON records container creation settings, entrypoint and Electron process
observations where available, and a separate desktop-UID `podman exec` probe.
The latter exercises the configured container environment. Distrobox normally
adds session settings during `distrobox enter`; an exec result alone cannot
establish what a legacy GUI received. A stopped legacy container contributes
its creation settings. Keep the previous running evidence in Git when a
legacy container is retired. Container image IDs and available versions give
the context for comparing different releases.

The behavioral checks render sample glyphs through Pango/Cairo, query the SSH
agent for identities, contact the advertised Wayland socket, call the desktop
session bus, verify the direct app shares the host's sticky `/tmp`, and compare winter
and summer timezone offsets with the host. GPU and TPM checks open the device
nodes the desktop user can open on the host. These checks cover access, while
the graphics, compute and pairing exercises above cover end-to-end behavior.
The recurring checks also verify session locale categories, the cgroup PID
cap, system PEM roots and both machine-ID lookup paths. Separate toolkit,
workspace, network and headless-GUI tests above cover interactions that need
fixtures or a compositor.

Run the offline test suites with system Python. The live font control
accepts `antigravity` (default), `chatgpt`, or `claude`. It uses three disposable containers from the running
or selected deployment image. It checks the host font file list with the host
cache available and hidden, verifies a forced miss writes privately, and
renders all three samples with and without host fonts. Exit 77 means a
control could not demonstrate a cache hit or a glyph-coverage difference.
The output identifies which control was inconclusive.

```bash
/usr/bin/python3 "$lib/test-desktop-runtime-probe.py"
/usr/bin/python3 "$lib/test-desktop-runtime-audit.py"
systemd-run --user --quiet --wait --pipe "$lib/test-desktop-runtime-font-mounts"
```

Review a fresh capture and its differences before replacing the committed
baseline. Record the rationale for a deliberate change in the inventory above.
Keep unresolved differences marked as such. If a new capability matters to an
app or plugin, add a probe for its observable effect and exercise its failure
case before marking that surface verified.
