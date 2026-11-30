# Antigravity direct Podman pilot on the desktop

The pilot used the existing Antigravity profile and a separate
`localhost/antigravity-desktop:podman-pilot` image tag. The Distrobox
container and desktop launcher provided the return path during the trial.
The [current launcher and deployment commands](README.md) are documented
in the Antigravity README.

## Verified on November 29, 2026

- Podman 6.2.0 with `keep-id` reports UID 0 and mode `1777` on the private
  `/tmp`. All checked state and socket ancestors report UID 0 or the
  desktop user's UID 1000. The real daemon socket is visible.
- The unchanged `message-peer live-mcp` returned MCP protocol
  `2025-06-18` and listed its tools from the direct-Podman environment.
- The Antigravity 2.36.0 candidate passed the local image and host
  execution preflight. The old app quit through its tray menu. The
  candidate started with the user's live Wayland session and profile,
  and Antigravity started both `agy-dispatch` and `live-mcp` inside it.
  The new sidecar launch did not log the temp-root error.
- The edge handoff table advanced from zero to two accepted Antigravity
  handoffs. Both keys matched accepted offers on the server. One was sent
  through Codex and one through Antigravity, both from the enrolled
  server.
- Reopening the running app through `--open` returned successfully.
  The pilot reached the host's Firefox association through the
  host-execution helper, saw the session's Wayland socket, and opened
  a playback stream through the host audio service without sending
  audio. The image had no standalone Chrome or Chromium package.
- A separate deployment trial on the desktop used two local Podman images
  with different IDs. Both activated offline, the exported desktop file
  passed `desktop-file-validate`, and rollback restored the first ID.
  The update predicate skipped the rejected ID. The live profile and
  desktop launcher continued to use the running pilot during the trial.
- A temporary systemd user timer activated a staged image through
  `--if-newer` and its service exited successfully. A temporary GNOME
  desktop entry delivered a synthetic `antigravity://` URI to the running
  pilot.
- The installed desktop entry started the `antigravity-desktop-gui`
  container using the image copied through `image-source` and kept the
  existing `antigravity://` association. The launcher stays active while
  Podman runs so the launch scope does not stop the app.
- Opening a synthetic URI through the registered host association sent
  an exec to the existing container. The installed Antigravity update
  service completed successfully with the same container still running.
- The desktop user signed out and completed a fresh browser sign-in.
  Podman recorded a new container exec during the sign-in window and
  the same direct container stayed running.
- The initial direct launch omitted `SSH_AUTH_SOCK`. The launcher now
  supplies the desktop session's SSH agent, and a disposable container
  successfully queried that agent. The running app picks up the fix on
  its next launch.
