# Claude Desktop on Silverblue

Anthropic ships the official Claude Desktop for Linux (beta) **only as a
Debian/Ubuntu `.deb`** from their apt repo. Fedora and RHEL are not supported,
and there is no rpm, Flatpak. On an immutable Silverblue host we
don't want to `rpm-ostree` layer a foreign `.deb` either.

We package the app as an OCI image and launch it with rootless Podman.

- **`Containerfile`** builds an Ubuntu 24.04 OCI image with an exact version of
  the `claude-desktop` package baked into a layer. This is the reproducible, cacheable artifact —
  the app version is pinned to the image build, not to live network state.
- The build checks that Electron declares `com.anthropic.Claude.desktop`
  for the launcher's `StartupWMClass=com.anthropic.Claude`. Missing or
  mismatched IDs fail the build before deployment.
- The installer registers the GNOME launcher and its URI scheme handler.
  The launcher starts a container from the deployed image.

This keeps the host immutable, needs no rebase or layering, and makes the setup
declarative and repeatable. Building the image (vs. an assemble-only manifest
with `init_hooks`) means recreating the container reuses cached layers instead
of re-hitting the apt repo every time.

`claude-desktop-install` and its update timer are thin wrappers around the
shared [`../lib/desktop-app.sh`](../lib/desktop-app.sh), also used by
[`../chatgpt-desktop`](../chatgpt-desktop).

## Install

```bash
./claude-desktop-install
```

Open **Claude** from the app grid or run `./claude-desktop-install --launch`.

To build now without touching the running app, then deploy later:

```bash
./claude-desktop-install --build
./claude-desktop-install --deploy  # after closing Claude
```

Deployment refuses while Claude is running unless you pass `--force`.
`--deploy` uses the local image without downloading or rebuilding it. Neither mode
changes timers; existing update timers can still deploy when the app is closed.
See [the shared tooling docs](../lib/README.md#build-and-deploy-separately).

### Wayland and input methods

Verified on 2026-11-16 with Claude Desktop **5.11492.5**: the app selected native
Wayland automatically in the host GNOME Wayland session, and the host's
IBus/Chewing Taiwanese Mandarin input worked. Our `claude-gui` launcher passes
no explicit Wayland or Wayland IME flags.

In comparison, ChatGPT RPM **26.1111.21308-1** defaulted to X11/XWayland and
needed `--ozone-platform=wayland`, `--enable-wayland-ime`, and
`--wayland-text-input-version=3` for IBus/Chewing to work in its container. Those
flags are now part of [our ChatGPT launcher](../chatgpt-desktop/README.md#wayland-and-input-methods).

## Update

Claude Desktop does not self-update on Linux, so updates come from rebuilding the
image. This is automatic: install also enables a systemd user timer,
`claude-desktop-update.timer`, that once a day runs
`claude-desktop-install --if-newer`:

1. Reads the newest `claude-desktop` version from the apt repo's `Packages` index
   and compares it with the version recorded in the image label
   `dev-machine-setup.versions`. If they match, it's done.
2. Otherwise rebuilds the image with `CLAUDE_VERSION` as a build arg, which
   invalidates the cached `apt-get install` layer. (A plain `podman build`
   would reuse that cached layer and never pick up a new release.)
3. Activates the new image — immediately if Claude isn't running, or after
   stopping Claude automatically when the desktop is screen-locked (or idle
   for 30+ minutes) and Claude has no local child processes. Otherwise it sends
   a desktop notification and retries on the next run. After an automatic stop
   and update, Claude stays stopped until you reopen it.

Manually:

```bash
./claude-desktop-install --check      # installed vs. latest; exit 100 if outdated
./claude-desktop-install --if-newer   # what the timer runs
./claude-desktop-install --build     # build only; safe while Claude is running
./claude-desktop-install --deploy    # deploy the local image after closing Claude
./claude-desktop-install --deploy --force # deploy and close Claude if running
./claude-desktop-install             # build + deploy + timer; refuses if running
systemctl --user list-timers claude-desktop-update.timer
journalctl --user -u claude-desktop-update.service
```

Use `./claude-desktop-install --no-timer` to install without the timer. The
timer runs the script from this checkout, so re-run the install if you move it.

The apt repo keeps old releases. To pin one, disable the update timer first
and set `version` to the desired release. From this directory, run

```bash
podman build --build-context desktop-tools=../lib \
    --build-arg DEPS_MONTH="$(date -u +%Y-%m)" --build-arg CLAUDE_VERSION="$version" \
    -t localhost/claude-desktop:latest .
```

### Direct Podman deployment

Build or copy the image as usual. After quitting Claude, activate it with
`./claude-desktop-install --deploy`. Deployment and unattended updates use
direct Podman even on hosts with Distrobox installed. After two direct activations,
`./claude-desktop-install --rollback` restores the previous local image.

### Image layers

The app's dependencies (0.5 GB) are in their own layer below the app (0.65 GB),
so a release rebuilds only the app layer. The dependency layer is rebuilt
monthly (`DEPS_MONTH`). On the first update of each month, the install script
also passes `--pull=newer`, which brings in a fresh `ubuntu:24.04` base for OS
updates. To get OS updates sooner, `podman pull` the base and re-run the
install.

## Beta limitations

- Computer Use (app/screen control) is not available on Linux.
- Anthropic's docs say dictation / voice input is not available, but the Code
  tab has a dictation button. In our container it needs `libpulse0`, which the
  Containerfile installs. See [DICTATION-NOTES.md](DICTATION-NOTES.md).
- Quick Entry global hotkey works on X11; on native Wayland it needs the
  desktop's GlobalShortcuts portal.

## Proposed SSH actions for Remote Control sessions

Three possible Claude Desktop mods would let us work from the desktop while Claude
runs on the build host. Revisit each proposal when Anthropic ships an equivalent action.

1. **Start a CLI-attachable session over SSH.** From Desktop, choose an SSH
   host and project directory. Launch `claude --bg --remote-control "session name"`
   there using the [packaged host CLI](../headless-harness/README.md), then open
   that conversation in Desktop. The remote CLI supervisor keeps the session
   running after SSH disconnects. Keep the returned session ID so a terminal
   on the host can join the same worker with `claude attach <id>`.
2. **Open an SSH shell from a Remote Control conversation.** From the open
   conversation in Desktop, open a terminal on the desktop connected to the session's
   host, with the shell in its project directory or active worktree. For
   sessions started outside Desktop, an open design question is how to map
   the conversation to the user's SSH host alias and remote directory.
3. **Wake a stopped session over SSH.** When a conversation shows the
   "Remote Control disconnected" card, run `claude respawn <id>` on its host.
   Desktop cannot restart a stopped worker itself, and a restart from the
   host reconnects the same conversation.
   [Test record](../headless-harness/README.md#stopped-workers-and-claude-desktop)

## Host trial

`claude-host-trial` runs the app from the existing image directly on the host.
In the container, everything Claude starts (its terminal, git, hooks and MCP
servers) inherits Ubuntu's filesystem. This trial tests building in a container
but running on the host. From a host terminal such as WezTerm:

```bash
./claude-host-trial check     # copy the app out (0.7 GB), check libraries
./claude-host-trial run       # start it with a separate profile
./claude-host-trial sign-in   # in a second terminal, before signing in
./claude-host-trial remove    # delete the copy and the trial profile
```

It can run beside the deployed app. Browser sign-in returns through a
`claude://` link, which normally opens the deployed app. `sign-in` sends those
links to the trial until you press Enter, then restores the previous handler.

To compare, run `which git` in the app's terminal, then try dictation, input
methods, notifications and an MCP server.

Over SSH, `run` opens the app on that machine's logged-in GNOME desktop.

- Fedora is still unsupported by Anthropic. The library check covers linked
  libraries, not every library the app may load later.
- The trial shares `~/.claude`, as the container does. It also writes the
  constant `os-entry-points.json` in `~/.config/Claude`.
- Leave "run on startup" off in the trial. It would add a login entry
  pointing at the copy.

Run `python3 test-claude-host-trial.py` to test the script without an image.

If the trial holds up, see the [host install plan](host-install-plan.md).

## Other machines on the LAN

Other machines can copy the image from the build host over SSH instead of building it:
`./claude-desktop-install --from image-source`. See
[`../lib/README.md`](../lib/README.md#copying-the-images-to-other-machines-on-the-lan)
for the one-time SSH key setup.
Only the built image must exist on the build host; it does not need to be deployed there.
Use `--build --from image-source` to copy without deploying locally, then
`--deploy` when ready.

## Alternative to watch: Universal Blue Homebrew cask

As of 2026-11-04, the Universal Blue (Bluefin / Aurora / Bazzite) project packages
Claude Desktop as a Linux Homebrew cask, `claude-desktop-linux`, in its
**experimental** tap:

- Cask: <https://github.com/ublue-os/experimental-tap/blob/main/Casks/claude-desktop-linux.rb>
- Production tap (not there yet): <https://github.com/ublue-os/homebrew-tap>

```bash
brew tap ublue-os/experimental-tap
brew install --cask claude-desktop-linux
```

The cask extracts Anthropic's `.deb` into the Homebrew prefix and runs it **on the
host** — no container. It's simpler than this setup, but for now we're staying with
the container image:

- It's experimental (the tap's own README calls it in progress).
- The Ubuntu-built app runs against Fedora's libraries, which Anthropic doesn't
  support. The container gives it Ubuntu 24.04.
- The cask only checks a sha256 that the tap's bot recorded, not the signature
  on Anthropic's apt repo.
- Bot version bumps come every few days. On 2026-11-04 the cask was at 4.4212.0
  while the apt repo had 4.16336.0.

Homebrew's own `claude` cask is macOS-only.

**Monitor:** revisit when the cask moves to `ublue-os/homebrew-tap` (or into
homebrew-cask upstream). Switching would replace this directory's Containerfile,
install script and update timer with `brew install --cask` + `brew upgrade`.
