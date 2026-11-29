# Google Antigravity on Silverblue

Run Google's [Antigravity desktop app](https://antigravity.google/download) in
a Fedora Toolbox image managed by Distrobox and Podman. The installer selects
the official Linux tarball for x86-64 or ARM64 and pins its release in the image.

```bash
./antigravity-desktop-install
```

Open **Google Antigravity (on antigravity)** from the app grid. Deployment
removes the separate Distrobox shell shortcut (`antigravity.desktop`). Sign-in
opens in the host's default browser and returns through the exported
`antigravity://` handler.

The installer uses the [shared Distrobox update workflow](../lib/README.md).
It installs a daily `antigravity-desktop-update.timer` and defers deployment
while the app is open. Pass `--no-timer` to skip installing the timer.

```bash
./antigravity-desktop-install --check   # exit 100 if an update is available
./antigravity-desktop-install --build   # build the image while the app is open
./antigravity-desktop-install --deploy  # deploy the image after quitting the app
```

## Direct Podman pilot

Build the candidate normally, then opt into direct Podman deployment after
quitting Antigravity. The installer keeps the existing desktop launcher ID
for the sign-in URI and records the active image by immutable ID.

```bash
./antigravity-desktop-install --build
./antigravity-desktop-install --podman --deploy
./antigravity-desktop-install --rollback
```

After activation, the same installer and existing timer use direct Podman.
`--rollback` is available after a second successful direct deployment. It
restores the previous local image and holds the newer image out of automatic
activation until the candidate changes or you explicitly deploy it.

To add workspaces outside your home, list one absolute directory per line
in `${XDG_STATE_HOME:-$HOME/.local/state}/dev-machine-setup/antigravity-desktop/workspaces`.
The launcher binds each user-owned workspace at its canonical path. Home
and the desktop session runtime directory are already available.

[Pilot evidence on evox1](podman-pilot.md)
