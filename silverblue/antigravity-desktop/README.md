# Google Antigravity on Silverblue

Run Google's [Antigravity desktop app](https://antigravity.google/download) in
on the host, from a copy taken out of a Fedora Toolbox image. See
[Host runtime](../lib/README.md#host-runtime). The installer selects
the official Linux tarball for x86-64 or ARM64 and pins its release in the image.
The build renames the `antigravity-app` executable shipped in 2.42.0 to
`antigravity` so the launcher and idle checks use the same path as older releases.
Electron still declares `antigravity-app.desktop`, so the launcher uses
`StartupWMClass=antigravity-app` to match the running window in GNOME.
The image build fails if either value is missing or the IDs differ. On a rename,
check the new desktop ID and update the launcher and its deployment test.

```bash
./antigravity-desktop-install
```

Open **Google Antigravity** from the app grid. Sign-in
opens in the host's default browser and returns through the exported
`antigravity://` handler.

The installer uses the [shared desktop update workflow](../lib/README.md).
It installs a daily `antigravity-desktop-update.timer`. When an update is ready
while Antigravity is running, it stops the app automatically and reopens it
only if the desktop is screen-locked or idle for 30+ minutes and every local
`ConversationService` conversation (including recent child conversations) is
idle; otherwise it defers deployment. Pass `--no-timer` to skip installing the
timer.

```bash
./antigravity-desktop-install --check   # exit 100 if an update is available
./antigravity-desktop-install --build   # build the image while the app is open
./antigravity-desktop-install --deploy  # deploy the image after quitting the app
```

## Deployment and rollback

Deploy the local image after quitting Antigravity. The installer keeps the existing desktop launcher ID
for the sign-in URI and records the active image by immutable ID.

```bash
./antigravity-desktop-install --build
./antigravity-desktop-install --deploy
./antigravity-desktop-install --rollback
```

Add `--container` to `--deploy` or `--rollback` to run Antigravity in its
container instead. `--rollback` is available after a second deployment. It
restores the previous local image and holds the newer image out of automatic
activation until the candidate changes or you explicitly deploy it.

With `--container`, to add workspaces outside your home, list one absolute directory per line
in `${XDG_STATE_HOME:-$HOME/.local/state}/dev-machine-setup/antigravity-desktop/workspaces`.
The launcher binds each user-owned workspace at its canonical path. Home
and the desktop session runtime directory are already available.

[Pilot evidence on the desktop](podman-pilot.md)
