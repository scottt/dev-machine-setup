# Silverblue desktop app packaging

We build each app as an OCI image, copy it out, and run it on the host. See
[Host runtime](#host-runtime). The images serve three purposes.

1. Unpack each vendor's package with its own distribution's tools, and patch and check the result, without layering packages on Silverblue.
2. Download apps and build images separately from deployment. A desktop can activate a tested image by immutable ID without rebuilding it or fetching the app again.
3. Keep versioned images for rollback and potential side-by-side use. Today each app runs one active version.

These are trusted desktop applications with access to the user's host session.
Security isolation from that user is outside the purpose of this packaging.
For desktop integration, the reference behavior is the app installed on the
same host. See the [original migration goals](desktop-app-podman-migration-plan.md#goal).

## Host runtime

The apps used to run inside their images. Everything an app starts inherits its
filesystem, so their terminals, git, hooks and MCP servers saw Ubuntu or Fedora
Toolbox instead of the host. With `app_runtime=host`, `--deploy` copies the app
to `~/.local/state/dev-machine-setup/<app>/host` and runs it from there.

- **The path never changes.** Apps write their own location into settings such
  as `~/.codex/config.toml`, so an update replaces the copy in place.
- **Checks come first.** Before closing a running app, `--deploy` copies the new
  version next to the old one, keeping 1 GB of disk free, and checks that this
  host has every library its files are linked against. If it doesn't, the
  current version stays, and the timer sends a notification and doesn't retry
  that image. The check can't see libraries an app opens on demand.
- **The image is still needed.** `--rollback` copies the previous version out of
  its image. A launch does the same if the copy is missing or was interrupted.
- **Profiles are shared** with the container version, so sign-ins carry over.
  Deployment refuses while either one runs.
- **`--force` and automatic updates** quit the app from its tray menu, or send
  SIGTERM to its main process and bundled Chrome. They don't stop programs the
  app started, so a `tmux` from its terminal can outlive it.
- Chromium's sandbox uses user namespaces, because a setuid helper can't work
  in a copy the user owns.

The first `--if-newer` run after this change moves an existing container
deployment to the host, even if there is no new release. To go back, run
`<app>-install --deploy --container`. Updates keep that choice until the next
`--deploy` or install without `--container`. The sections below on fonts and on
workspaces outside the home directory apply only to the container.

`python3 test-desktop-app-host.py` tests this without images.

## Electron launcher identity

The installers pass this directory to Podman as a named build context.
For manual builds from an app directory, include
`--build-context desktop-tools=../lib` so the Containerfile can copy
`check-electron-launcher.py`. It compares the main archive's `desktopName`
with the launcher's `StartupWMClass` plus `.desktop`, including case.
If the check fails, verify the new Wayland app ID before updating the
launcher and tests. Run `python3 ../lib/test-check-electron-launcher.py`
from the app directory to test the check without building images.

## Fonts

The host supplies system fonts. Install shared fonts on the host. Bind
`/usr/share/fonts` and `/usr/local/share/fonts` read-only at their original
paths. If either directory is absent on the host, expose an empty read-only
directory there. Standard per-user fonts are visible through the shared home.

Preserve fonts shipped as app assets in the upstream bundle. If an upstream
package installs an app-specific font into a system font directory, preserve it
in an app-owned resource directory and register it for that app as needed.
Add a packaging-supplied font only for a documented app requirement, in a
directory separate from the system fonts.

Package installs run with the system Fontconfig cache directory on a temporary
build mount. This lets RPM and Debian package hooks generate indexes without
storing them in an application layer. The upstream Fedora Toolbox 44 and Ubuntu
24.04 base images checked on the build host contained no indexes. Check the base again
when changing it, since a later build mount cannot remove data from a base layer.

At launch, Fontconfig uses the image's libraries and matching rules with the
host fonts. The launcher looks for host system indexes in
`/usr/lib/fontconfig/cache` and then `/var/cache/fontconfig`. It binds the
first readable directory containing indexes read-only at both guest locations,
so Fedora and Ubuntu can each use their native cache path. Without a host
index directory, empty mounts hide any old image indexes. Each app instance
has a private writable Fontconfig cache for missing, stale or incompatible
entries. Other data in the app's cache persists between launches.
The [runtime inventory](desktop-runtime-compatibility.md#system-font-qualification)
records the same-path and rendering tests.

## Shared installer tooling

- **`desktop-app.sh`** — install / update logic behind
  [Antigravity](../antigravity-desktop), [ChatGPT](../chatgpt-desktop) and
  [`../claude-desktop/claude-desktop-install`](../claude-desktop): version-pinned
  image builds, separate `--build` / `--deploy` modes, the `--check` / `--if-newer`
  modes, the update timer, and `--from`.
- **`desktop-host-runtime.sh`** and **`desktop-app-host.py`** — copy, check, start
  and stop apps on the host. `podman-desktop-deploy.sh` activates and rolls back
  images for both runtimes.
- **`desktop-app-serve`** — SSH forced command that lets other machines copy
  the images from this one (below).
- **`desktop-app-idle.py`** — fail-closed auto-stop check used by `--if-newer`:
  requires the GNOME desktop session to be screen-locked or idle for at least
  30 minutes, plus an app-specific local-work check (Antigravity local
  `ConversationService` conversations idle, ChatGPT/Codex loaded threads idle
  with no bundled Chrome open, or Claude having no local child processes).
  After stopping an idle app and deploying, the timer reopens it and sends a
  notification. On the host, the check covers the app's child processes, its
  cgroup, and anything running from its own directory.

The [desktop runtime compatibility inventory](desktop-runtime-compatibility.md#running-the-compatibility-checks) describes how to compare Distrobox and direct Podman and run the desktop-user capability tests.

## Build and deploy separately

All three installers support the same two phases:

```bash
./chatgpt-desktop/chatgpt-desktop-install --build
./claude-desktop/claude-desktop-install --build

# Later, after closing each app:
./chatgpt-desktop/chatgpt-desktop-install --deploy
./claude-desktop/claude-desktop-install --deploy
```

`--build` produces the tagged image without replacing a container, exporting
launchers, or changing timers. It works while the app is running and on a build
host with no app container. Build, copy, and activation also keep Buildah
external anchor containers (`<app>-latest-pin`, `<app>-active-pin`,
`<app>-previous-pin`) pointing at the retained image IDs so `podman image prune -a`
and `podman system prune -a` do not delete packaged or rollback images while apps
are closed. `--deploy` uses the existing local image without
fetching metadata or building anything, and exports the launcher. It leaves
timers alone and fails before replacing anything if the image is missing or
the app is running. Use `--deploy --force` to explicitly close a running app.
Deployment and updates don't use Distrobox even when it is installed.
On a Distrobox host, `--deploy` replaces the desktop entry under its existing
ID and leaves the old container in place. Use `--timer` to refresh the unit,
including the original `--from HOST` if this machine copies its images.

With no mode, the installer still builds and deploys, then installs the update
timer. This combined mode also requires `--force` to close a running app.
`--no-timer` skips timer installation for the combined mode.

Existing timers still run `--if-newer`: build/copy if needed, then deploy when
the app is closed (or stop an idle direct Podman app first when the desktop is
locked or idle for 30+ minutes and local work is idle). A manual `--build` does
not disable those timers. To keep the build host strictly build-only, disable
any previously installed timers there:

```bash
systemctl --user disable --now chatgpt-desktop-update.timer claude-desktop-update.timer
```

## Copying the images to other machines on the LAN

One machine builds the images; the others copy them from it over SSH
instead of building their own:

    ssh image-source podman save <image-id> | podman load

On the build host, run the two `--build` commands above. Clients read the tagged image,
not the deployed container: the build host can keep running an older image or have no
container at all. A successful build is immediately available to clients.

There's no registry or TLS to set up, and nothing is published anywhere: the
images contain proprietary apps (Claude Desktop, ChatGPT, Google Chrome) and
must stay on our own machines.

The image is requested by ID rather than tag, so a rebuild on the build host can't swap it
mid-copy, and the client checks the ID it loaded. The ID is a digest of the
image config, which in turn pins every layer's digest.

On the build host, `desktop-app-serve` runs `podman save --format oci-archive`
so clients can load images under Podman policies that reject Docker archives.

The client's update timer runs `<app>-install --if-newer --from <host>` once a
day. It compares its image ID with the build host’s (one `podman image inspect` over SSH),
copies on a mismatch, and installs the new image like a local build would —
deferred while the app is running. The build host’s timer picks up upstream releases on
the same daily schedule, so a client can be up to ~2 days behind upstream.

### Setup on a client

The timer runs unattended, so it needs a key without a passphrase. Use a
dedicated one that the build host restricts to `desktop-app-serve`. That key can then
inspect the three desktop image tags and the two qualified harness CLI
candidate tags, and download images matching their current IDs.

1. On the client, create a key and an SSH alias. Substitute the build host’s address and login account in the example.

   ```bash
   ssh-keygen -t ed25519 -N '' -C "$(hostname) desktop-app images" \
       -f ~/.ssh/id_ed25519_image_source
   cat >>~/.ssh/config <<'EOF'

   Host image-source
       HostName builder.example.net
       User YOUR_BUILD_ACCOUNT
       IdentityFile ~/.ssh/id_ed25519_image_source
       IdentitiesOnly yes
   EOF
   ```

2. On the build host, append the public key to `~/.ssh/authorized_keys`. Set the forced command to the absolute path of the script in your checkout.

   ```
   restrict,command="/absolute/path/to/dev-machine-setup/silverblue/lib/desktop-app-serve" ssh-ed25519 AAAA... <client> desktop-app images
   ```

3. On the client, connect once interactively to accept the build host’s SSH key (the
   timer uses `BatchMode`, so it can't answer that prompt), then install:

   ```bash
   ssh image-source podman image inspect localhost/claude-desktop:latest >/dev/null
   ./claude-desktop/claude-desktop-install --from image-source
   ./chatgpt-desktop/chatgpt-desktop-install --from image-source
   ```

`--from` works with `--build`, `--check`, `--if-newer`, the combined install
(including `--no-timer`), and `--timer`. The generated timer keeps it. To copy
now and deploy later on a client:

```bash
./chatgpt-desktop/chatgpt-desktop-install --build --from image-source
./chatgpt-desktop/chatgpt-desktop-install --deploy
```

`--deploy` accepts no `--from` because it uses only the local image. To switch a
client back to building locally, re-run the combined install or `--timer`
without `--from`.

If the build host can't be reached, for example because the network or a VPN
isn't up yet, the update service tries again every 10 minutes until it can.
Re-run the installer with `--timer --from HOST` to add this to an older service.

If a timer keeps reporting that SSH cannot resolve the image source, check the
`HostName` for its `--from` alias in `~/.ssh/config`. After correcting the
address or DNS, verify access with the SSH image inspection command above and
rerun `scripts/update-ai-harnesses` from the repository root.

A full copy is the whole image (Claude ~1.3 GB, ChatGPT ~4.1 GB uncompressed);
`podman save` doesn't skip layers the client already has. That's under a minute
on gigabit Ethernet. While copying, Podman briefly needs twice that space. The
installer refuses to start a copy that would leave less than 1 GB free, and the
timer sends a notification.
