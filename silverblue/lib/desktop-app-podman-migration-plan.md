# Migrate Silverblue desktop apps from Distrobox to Podman

## Goal

Replace Distrobox with a shared rootless Podman launcher for Antigravity,
ChatGPT, and Claude on Silverblue. Pilot Antigravity on `evox1` and prove
that its `message-peer` sidecar and MCP server can reach the host daemon.
Preserve each app's packaged userspace, the ability to build or copy an
image before deployment, and the existing installer commands and user
timers. Migrate ChatGPT and Claude after the Antigravity pilot passes.

Containers supply a compatible userspace and versioned releases. The
desktop apps are trusted with the user's host session. Keep the previous
release available for rollback and defer concurrent version support.

## Implementation

1. **Prove the mount layout on `evox1` (0.5–1 day).** Run Antigravity under
   rootless Podman with `keep-id` and host networking. Use container-owned
   ancestors and a root-owned sticky `/tmp` tmpfs. Bind the user's canonical
   home, runtime directory, and any external workspace paths in place. Check
   the actual state and socket paths, including symlink targets. Try both
   `message-peer` commands unchanged and preserve their ownership checks.
   [Incident brief](../antigravity-desktop/2026-11-29-distrobox-userns-message-peer-brief.md)
2. **Build the shared launcher (1–1.5 days).** Install the app launcher,
   icon, and URL handler directly on the host. Keep one running container
   per app and route sign-in callbacks to that instance. Use a standalone
   host-execution helper for the default browser. Pass through the desktop
   session and keep the app's font cache separate.
3. **Integrate deployment (0.5–1 day).** Reuse the shared installer and
   retain `--build`, `--deploy`, `--from`, and timer behavior. Record the
   active image by immutable ID and update that record atomically after
   validating the local candidate. Serialize launch and activation, defer
   automatic deployment while the app is open, and keep the previous image
   for rollback. Deployment and launch must work offline from a local image.
   [Shared installer](distrobox-app.sh)
4. **Verify Antigravity (1–1.5 days).** Check that `agy-dispatch` stays up,
   `live-mcp` completes a handshake, and a real handoff from `tt0` advances
   the counter. Exercise browser sign-in and its return to the running
   app, Wayland, audio, offline deployment, rollback, and a timer-driven
   update. Confirm the image omits standalone Chrome.
5. **Migrate ChatGPT and Claude (2–3 days).** Reuse the launcher and verify
   both apps' sign-in, keyring, audio, launcher, and update behavior. For
   ChatGPT, also verify Chrome integration and Remote Control pairing.
   Confirm all three apps can launch and update on a host without Distrobox.

If either `message-peer` command still needs host userspace, run it through
the host helper and repeat the Antigravity acceptance checks. Budget an
additional **0.5–1 day** to preserve working directory, stdio, exit status,
and termination. Forward `ANTIGRAVITY_LS_ADDRESS` and
`ANTIGRAVITY_CSRF_TOKEN` through the environment and keep the token out of
arguments and logs.

## Effort and completion

Budget **3–5 engineering days** for the Antigravity pilot and **2–3 more**
for ChatGPT and Claude. The total is **5–8 engineering days** before the
host-execution contingency. Record the acceptance results for each app and
document how to deploy and roll back from a local image.

## Candidate checks on tt0

These checks used separately tagged images and disposable containers. The
installed ChatGPT and Claude launchers and timers remained on Distrobox.

- **ChatGPT.** The Fedora image already supplies `flatpak-spawn`. Adding
  `libsecret` let the candidate reach the host Secret Service. The host
  browser helper returned Firefox. The bundled Chrome started headlessly
  and rendered a local page with an empty profile and networking disabled.
  The packaged icon is `/usr/share/pixmaps/chatgpt.png` at 1024 × 1024.
  Use the vendor's `codex` scheme for callbacks. The test account on
  `tt0` lacked read/write access to `/dev/tpmrm0`, so the Remote Control
  device and pairing checks still need a host with the existing TPM grant.
  Chrome extension integration still needs a signed-in app test.
- **Claude.** Ubuntu 24.04's `flatpak-xdg-utils` supplies the browser
  helper at `/usr/libexec/flatpak-xdg-utils/flatpak-spawn`. A symlink
  exposed it on `PATH` in the candidate. That helper returned Firefox,
  and Claude's packaged `libsecret` reached the host Secret Service.
  The packaged launcher advertises the `claude` scheme and MCP bundle
  and skill file associations. The packaged 256 × 256 icon is at
  `/usr/share/icons/hicolor/256x256/apps/claude-desktop.png`.

## Deployment on evox1

- **Antigravity:** The pilot passed, including the user's fresh browser
  sign-in, and the normal launcher runs under direct Podman.
  [Pilot evidence](../antigravity-desktop/podman-pilot.md)
- **Claude 6.28899.6:** The normal launcher started the image from
  `tt0-images` under direct Podman with a failing Distrobox command on
  the launch path. The registered `claude://` association points to
  the installed desktop entry and delivered a synthetic URI to the same
  running container. The running container found Firefox,
  Wayland, the host Secret Service, and a working host audio stream.
  The normal update service returned success with the running container
  unchanged. The incumbent Distrobox and its backed-up desktop entry
  remain available. The desktop user confirmed that signing out and
  signing back in through the browser worked in the direct Podman app.
- **ChatGPT 26.1120.50957-1:** The image built with Chrome
  158.0.8127.88 and the Remote Control renderer patch, then arrived
  on `evox1` through `tt0-images`. Its normal tray Quit action closed the
  incumbent, and the installed launcher started the direct container.
  The `codex://` association, keyring connection, audio and Wayland
  sockets, bundled Chrome executable, and normal update service passed
  their checks. A synthetic callback reached the existing container,
  which also opened a host audio playback stream without playing audio.
  The desktop user confirmed sign-out and fresh browser sign-in on the
  updated direct Podman deployment and completed the Chrome extension
  check in the bundled Chrome on `evox1`. Remote Control pairing was
  verified during the follow-up deployment after the desktop user granted
  TPM access.
  The browser opener also routes the packaged Chrome Web Store links to
  bundled Chrome on the next launch. Other external links keep using the
  host browser. The route was tested with and without bundled Chrome,
  including a similarly spelled host.

Separate rollback trials used each app's real package image and a second
local image ID, with isolated launcher and state directories. Both apps
activated offline, restored the previous ID, and kept the rejected ID out
of automatic activation. The live profiles stayed open during these tests.

Claude and ChatGPT each registered a GNOME tray menu before and after
their restart. Claude retained seven top-level rows and ChatGPT retained
26. Both now publish a host-readable tray icon in a private directory
under the user's shared runtime directory. The container's root-owned
sticky `/tmp` remains private. Antigravity gets the same compatibility
fix on its next launch.

The follow-up deployment on `evox1` activated Antigravity
`2.36.0-5596661662220288`, Claude `6.28899.6`, and ChatGPT
`26.1120.50957-1` with host PID, IPC and device visibility. See the
[runtime compatibility inventory](desktop-runtime-compatibility.md#rootless-device-access)
for GPU, tray, font and TPM verification.

All three installed update checks against `tt0-images` and command
invocations into the live containers passed with a host `PATH` that
excluded Distrobox. The launch tests ran on `evox1`, which still has
Distrobox installed for the retained legacy containers.

## Restore an evox1 launcher

After at least two successful direct activations, quit the app and run
its installer with `--rollback`. The timer holds the rejected image until
another candidate arrives or an explicit deployment overrides the hold.

To temporarily recover the original Distrobox after a first cutover, disable
its desktop update timer with `systemctl --user disable --now <app>-desktop-update.timer`
and check that its oneshot update service has finished. Quit the direct
app and move its `images` record aside from
`${XDG_STATE_HOME:-$HOME/.local/state}/dev-machine-setup/<app>-desktop/`.
Restore the corresponding saved entry to `~/.local/share/applications/`
under its original desktop ID, then run `update-desktop-database` on that
directory. Leave the timer disabled during recovery. To return to direct
Podman, quit the app, run `--deploy`, then `--timer --from tt0-images` on evox1.

| App | Saved desktop entry under home | Original desktop ID |
| --- | --- | --- |
| Antigravity | `.antigravity-podman-pilot.BqTHhr/legacy-desktop.BwwgEr` | `antigravity-antigravity-gui.desktop` |
| Claude | `.claude-podman-migration.dhCRB7/legacy.desktop` | `claude-claude-gui.desktop` |
| ChatGPT | `.chatgpt-podman-migration.slrmZP/legacy.desktop` | `chatgpt-chatgpt-gui.desktop` |

## tt0 cutover, 2026-12-01

Plain `--deploy` activated the existing local images for Antigravity
(`00cc5ec06a23`), ChatGPT (`a2d2f8ff617b`) and Claude (`29210fc0de29`)
with Distrobox installed. Each launcher mapped a window in a temporary GNOME
Wayland session using a disposable profile. Each running container's image ID
matched its deployment record, and each accepted a command through `--exec`.
The `antigravity`, `codex` and `claude` URI handlers kept their desktop IDs.

All three local-build timers are enabled and active with `--if-newer --podman`.
The previous Distrobox containers are stopped. Their launchers and update units
were saved under `~/.local/state/dev-machine-setup/tt0-pre-podman.eIghGFlw/`.
