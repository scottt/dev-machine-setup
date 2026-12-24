# ChatGPT Desktop on Silverblue

See [Linux CLI and workspace runtime experiments](RUNTIME-TRACKS.md) for the desktop-selected and Homebrew release tracks.

OpenAI ships the official ChatGPT desktop app for Linux as an RPM from a signed
dnf repo:

    https://persistent.oaistatic.com/codex-app-prod/linux/rpm/$basearch

(The RPM is also published at a fixed "latest" URL, `…/linux/rpm/latest/chatgpt.x86_64.rpm`,
and installs the repo file itself.)

On an immutable Silverblue host we don't want to `rpm-ostree` layer a ~1.3 GiB
Electron app that has no repo behind it — every update would mean a new deployment
and a reboot.

We package the app as an OCI image and launch it with rootless Podman.

- **`Containerfile`** builds a `fedora-toolbox` image with exact versions of the
  `chatgpt` package and Google Chrome (see [Browser control](#browser-control))
  baked into layers. This is the reproducible, cacheable artifact — the app
  version is pinned to the image build, not to live network state.
- **`RPM-GPG-KEY-chatgpt.asc`** is the repo signing key (fingerprint
  `3BFA 0E4A E8B8 CC16 A2D9 BA68 4A3B 4A56 6C46 60E4`). OpenAI only publishes it
  inside the RPM; this copy was extracted from it and checked against the repo's
  `repomd.xml.asc` and the RPM's own signature.
- The installer registers the GNOME launcher and its URI scheme handler.
  The launcher reuses a running container. If a stopped container from an
  earlier launch still holds the name, the launcher removes it only if it
  was marked for automatic removal, then starts the deployed image.

This keeps the host immutable, needs no rebase or layering, and makes the setup
declarative and repeatable. Building the image (vs. an assemble-only manifest
with `init_hooks`) means recreating the container reuses cached layers instead
of re-downloading the RPM every time.

`chatgpt-desktop-install` and its update timer are thin wrappers around the
shared [`../lib/desktop-app.sh`](../lib/desktop-app.sh), also used by
[`../claude-desktop`](../claude-desktop).

## Install

```bash
./chatgpt-desktop-install
```

Open **ChatGPT** from the app grid or run `./chatgpt-desktop-install --launch`.

To build now without touching the running app, then deploy later:

```bash
./chatgpt-desktop-install --build
./chatgpt-desktop-install --deploy  # after closing ChatGPT
```

Deployment refuses while ChatGPT is running unless you pass `--force`.
`--deploy` uses the local image without downloading or rebuilding it. Neither mode
changes timers; existing update timers can still deploy when the app is closed.
See [the shared tooling docs](../lib/README.md#build-and-deploy-separately).

### Wayland and input methods

`chatgpt-gui` launches ChatGPT with `--ozone-platform=wayland`,
`--enable-wayland-ime`, and `--wayland-text-input-version=3`. This uses GNOME's
native Wayland input path and supports the host's IBus/Chewing Taiwanese Mandarin
input method. The app's default XWayland backend did not support that input in
this container, which lacks the IBus GTK module.

Verified on 2026-11-16 with ChatGPT RPM **26.1111.21308-1**: the default launch
used X11/XWayland, and IBus/Chewing worked after relaunching with the three flags
above. In comparison, [Claude Desktop](../claude-desktop/README.md#wayland-and-input-methods)
**5.11492.5** selected native Wayland automatically and supported IBus/Chewing
without explicit Wayland or IME flags in our launcher.

Launch from a Wayland desktop session using the exported app entry or
`chatgpt-gui` so these settings are applied. Running `/usr/bin/chatgpt` directly
bypasses the wrapper.

The desktop entry uses `StartupWMClass=chatgpt`, matching the app's observed
Wayland app ID (ChatGPT RPM **26.1111.21308-1**, verified on 2026-11-16).
This match is case-sensitive: `Chatgpt` leaves GNOME unable to associate the
running window with the exported launcher, causing a generic taskbar icon even
when the exported `chatgpt.png` icon is present.
The build checks `desktopName` in the main `app.asar` against the launcher's
`StartupWMClass` plus `.desktop`. Missing or mismatched IDs fail the build.

After changing the launcher in `Containerfile`, run
`./chatgpt-desktop-install --build` even if upstream app versions have not
changed, then `./chatgpt-desktop-install --deploy` after closing ChatGPT.
Use `--deploy --force` to explicitly close it during deployment.

## Update

The build host needs `zstd` and `gzip` to read the ChatGPT and Chrome RPM
repository indexes.

Updates are automatic. Install also enables a systemd user timer,
`chatgpt-desktop-update.timer`, that runs `chatgpt-desktop-install --if-newer`
daily at 02:30 CST (Asia/Taipei), shortly after OpenAI usually publishes. The
time is `app_timer_calendar` in `chatgpt-desktop-install`; after changing it,
run `./chatgpt-desktop-install --timer` to regenerate the timer:

1. Reads the newest `chatgpt` and `google-chrome-stable` versions from the two
   repos' metadata (a few KB) and hashes the Remote Control patch. It compares
   those values with the image label `dev-machine-setup.versions`.
2. When a version or patch changes, it rebuilds the image with the new pins.
   The Chrome layer can be reused when only ChatGPT or its patch changes.
3. Activates the new image — immediately if ChatGPT isn't running, or after
   stopping ChatGPT automatically when the desktop is screen-locked (or idle
   for 30+ minutes), bundled Chrome isn't running, and any queryable local
   Codex `app-server` threads are idle (a non-queryable `stdio://` local server
   fails closed). Otherwise it sends a desktop notification and retries on the
   next run. After an automatic stop and update, ChatGPT stays stopped until
   you reopen it.

Manually:

```bash
./chatgpt-desktop-install --check      # installed vs. latest; exit 100 if outdated
./chatgpt-desktop-install --if-newer   # what the timer runs
./chatgpt-desktop-install --build     # build only; safe while ChatGPT is running
./chatgpt-desktop-install --deploy    # deploy the local image after closing ChatGPT
./chatgpt-desktop-install --deploy --force # deploy and close ChatGPT if running
./chatgpt-desktop-install             # build + deploy + timer; refuses if running
systemctl --user list-timers chatgpt-desktop-update.timer
journalctl --user -u chatgpt-desktop-update.service
```

Use `./chatgpt-desktop-install --no-timer` to install without the timer. The
timer runs the script from this checkout, so re-run the install if you move it.

### Direct Podman deployment

Build or copy the image as usual. After quitting ChatGPT, activate it with
`./chatgpt-desktop-install --deploy`. Deployment and unattended updates use
direct Podman even on hosts with Distrobox installed. After two direct activations,
`./chatgpt-desktop-install --rollback` restores the previous local image.

Launch the bundled Chrome in the same running container with
`./chatgpt-desktop-install --exec google-chrome-stable`. Direct Podman
passes through the host's `/dev/tpmrm0` when the device exists. Host
permissions still determine whether ChatGPT can open it.

### Control other devices

The image build installs the signed ChatGPT RPM and applies
`patch-remote-control.py` to its renderer in the same layer. The patch exposes
**Settings → Connections → Control other devices**. The app still uses normal
ChatGPT account verification, TPM-backed enrollment, and the other device's
8-digit pairing PIN.

The patcher follows the availability helper’s named fields across minifier
renames and preserves its service availability and access checks. It requires
a complete set of matches for one of three renderer layouts. Earlier releases
have separate page and search checks. Releases `26.1209.21055-1` and
`26.1209.21633-1` use two bundled copies of a shared tab list. In
`26.1215.41732-1` the same list uses the shorter binding `K` in place of `K0`.
Release `26.1218.51550-1` bundles the tab list three times and shares one
availability helper across the renderer instead of bundling six copies.

Earlier tested RPMs include `26.1117.31558-1`, `26.1120.50957-1`, and
`26.1201.41126-1`, which moved the renderer into `webview.asar`. If an upstream
release changes the renderer so the patch no longer matches, the build stops
before tagging or deploying a new image. Review the changed renderer and update
the patch before retrying. The timer sees patch changes even on the same RPM
version.

Remote Control pairing can work by running `codex remote-control pair` on
the computer running the headless Codex app server.
The command generates the pairing code, and the desktop app accepted it.

#### How ChatGPT uses the TPM

In the surveyed Linux build (`26.1117.31558-1`), the Remote Control client
opens `/dev/tpmrm0` and creates an ECDSA P-256 device key with the TPM.
ChatGPT verifies the account during enrollment and registers the public key.
The client uses the TPM to sign enrollment and connection challenges, so
the service can verify that it is talking to the enrolled device. The PIN
pairs that client with the computer you want to control.

Run [`chatgpt-tpm-grant`](./chatgpt-tpm-grant) on the **host** if the app
cannot open the TPM device. It adds a read/write ACL for your current user.
Pass a username to grant access to another user. The ACL applies to
processes running under that user and lasts until it is removed or the
device node is recreated. Save the current ACL if you want to restore it
after testing:

```bash
tpm_acl="$(mktemp)"
getfacl -p /dev/tpmrm0 > "$tpm_acl" && ./chatgpt-tpm-grant
```

On the device you want to control, generate a PIN under **Settings →
Connections → Control this Mac or PC → Add**. Enter that PIN under **Control
other devices → Add** on Linux. When finished, restore the original TPM ACL:

```bash
sudo setfacl --restore=- < "$tpm_acl" && rm -f "$tpm_acl"
```

### Image layers

Layers are ordered so an update rebuilds as little as possible. Each layer is
rebuilt along with everything above it, so the most frequently changing layer
goes on top:

| Layer | Size | Rebuilt when |
|---|---|---|
| `fedora-toolbox:44` base | 1.1 GB | monthly |
| Dependencies of both apps | 0.6 GB | monthly (`DEPS_MONTH`) |
| Google Chrome | 0.5 GB | Chrome release (~weekly) |
| ChatGPT | 1.9 GB | ChatGPT release (several a week) |

A ChatGPT release rebuilds 1.9 GB; a Chrome release 2.4 GB. On the first
update of each month, the install script also passes `--pull=newer`, which
brings in a fresh `fedora-toolbox` base for OS updates and rebuilds everything.
(OS packages aren't upgraded inside a layer: that would store every upgraded
file twice.) To get OS updates sooner, `podman pull` the base and re-run the
install.

The ChatGPT app's own updater can't replace an RPM-installed package, so
rebuilding the image is the update path.

## Browser control

The app's built-in browser tab has no functional browser control bridge on Linux,
so it can't drive that tab itself. Instead, Google Chrome is installed in the
container and ChatGPT controls it through the ChatGPT Chrome extension:

<https://learn.chatgpt.com/docs/chrome-extension>

Right-click **ChatGPT** in the app grid and choose **Open Chrome for ChatGPT**
or run `./chatgpt-desktop-install --launch-chrome`. This starts ChatGPT if
needed and opens Chrome in the same Podman container. On older installations,
the command works immediately from this checkout. The menu action appears
after the next deployment.

Install the extension once in that browser and keep it open during browser
tasks. **Installed** in preferences does not mean Chrome is connected.
The host Chrome Flatpak uses a separate profile. If only the in-app browser
appears, reopen bundled Chrome with the action above. Close it after use
to allow unattended updates.

For a Distrobox installation, run `distrobox enter chatgpt` and then
`google-chrome-stable`.

The direct launcher opens Chrome Web Store links in the bundled browser and
uses your host's default browser for other external links.

## Font cache

`/usr/local/bin/chatgpt-gui` wraps the real `/usr/bin/chatgpt` and points
`XDG_CACHE_HOME` at `~/.local/share/chatgpt-gui-container-cache`. It is named
`chatgpt-gui` so it can't collide with the binary and `chatgpt.desktop` entry the
RPM ships — the install script un-exports those by name. Sharing `~/.cache/fontconfig`
between the container and the host corrupts font availability for host apps —
Chrome and Electron apps like VSCode on the host stop seeing system fonts.
See [distrobox#358](https://github.com/89luca89/distrobox/issues/358).

## Other machines on the LAN

Other machines can copy the image from the build host over SSH instead of building it:
`./chatgpt-desktop-install --from image-source`. See
[`../lib/README.md`](../lib/README.md#copying-the-images-to-other-machines-on-the-lan)
for the one-time SSH key setup.
Only the built image must exist on the build host; it does not need to be deployed there.
Use `--build --from image-source` to copy without deploying locally, then
`--deploy` when ready.

## Alternative to watch: Universal Blue Homebrew cask

As of 2026-11-04, the Universal Blue (Bluefin / Aurora / Bazzite) project packages
ChatGPT Desktop as a Linux Homebrew cask, `chatgpt-linux`, in its **experimental**
tap:

- Cask: <https://github.com/ublue-os/experimental-tap/blob/main/Casks/chatgpt-linux.rb>
- Production tap (not there yet): <https://github.com/ublue-os/homebrew-tap>

```bash
brew tap ublue-os/experimental-tap
brew install --cask chatgpt-linux
```

The cask extracts OpenAI's RPM into the Homebrew prefix and runs it **on the host**
— no container. Running on the host would also make two parts of this setup
unnecessary: the container's own Chrome (the app could drive the host's Chrome) and
the [font cache](#font-cache) workaround. For now we're staying with the container image:

- It's experimental (the tap's own README calls it in progress; the cask got a
  "allow normal brew upgrades" fix on 2026-10-31).
- The cask only checks a sha256 that the tap's bot recorded, not OpenAI's repo or
  RPM signatures.
- Bot version bumps come every few days. On 2026-11-04 the cask was at
  26.1027.51404 while the repo had 26.1029.61003.

Homebrew's own `chatgpt` cask is macOS-only.

**Monitor:** revisit when the cask moves to `ublue-os/homebrew-tap` (or into
homebrew-cask upstream). ChatGPT is the first one to switch, because a host install
removes the most special handling.
