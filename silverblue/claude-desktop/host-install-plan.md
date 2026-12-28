# Run Claude Desktop on the host

Status: proposed 2026-12-29. Nothing here is deployed.

## Goal

Keep building Claude Desktop in a container, but run it on the host. Child
processes inherit the app's filesystem, so today its terminal, git, hooks and
MCP servers see Ubuntu. Installer commands, timers, `--from` and rollback keep
working. ChatGPT and Antigravity stay in containers.

## Evidence

The [host trial](README.md#host-trial) ran Claude 19.39161.7 on a Fedora 45
Silverblue desktop on 2026-12-29.

- All linked libraries were present. 20.3155.2 also passed on the build host.
- Sign-in worked, and the app's terminal found the same `git` as a host terminal.
- Chromium's renderer sandbox ran without the setuid helper.

Not yet tested on the host: dictation, Chinese input, notifications, MCP
servers, hooks and OpenCL. Phase 1 covers them.

## Design

The image stays the release artifact. Its ID remains the version in
`~/.local/state/dev-machine-setup/claude-desktop/images`, which already records
the active, previous and rejected releases. A new `app_runtime=host` setting in
`claude-desktop-install` selects different steps in the shared library:

| Step | Container today | Host install |
|---|---|---|
| Deploy | Record the image ID | Copy the app to `apps/<image ID>`, check libraries, then record the ID |
| Launch | `podman run` or `podman exec` | Start the active copy; Chromium passes links to a running instance |
| Is it running? | `podman inspect` | Find a process whose executable is under `apps/`; the path gives the image ID |
| Stop | Tray Quit, then `podman stop` | Tray Quit, then SIGTERM to the main process |
| Idle check | Processes in the container's cgroup | Main process's descendants, plus its cgroup |
| Rollback | Previous image | Previous copy, or a fresh copy from its image |

- **Profile:** use the existing `~/.config/Claude`, so sign-in and settings
  carry over. Never run the container and host copies on it together. Deploy
  must refuse while either is running.
- **Launcher:** the desktop entry keeps calling `claude-desktop-install
  --launch`, so its ID, icon and `claude://` handling don't change.
- **Failed library check:** keep the active release, record the new one as
  rejected so the timer doesn't retry it, and send a notification.
- **Don't track the app by systemd unit.** In the trial, GNOME moved the main
  process into its own scope, leaving helpers in the original unit.
- **Duet:** no separate work expected. Its patch is applied to `app.asar`
  during the image build, so the copy includes it. Untested.

## Phases

1. **Use the trial for a few days.** Check the untested items above, then
   suspend and resume, and a GPU-heavy page. Stop here if one fails and has no
   simple fix.
2. **Add the host runtime.** Move the copy and library check from
   `claude-host-trial` into `lib/`. Add the steps above behind
   `app_runtime=host`, with tests. Run the existing tests for all three apps.
3. **Switch one desktop**, the one that ran the trial. Deploy, launch, open a
   `claude://` link, update to a newer image, roll back, and let the timer
   update an idle app. Confirm the profile survives each step.
4. **Switch the remaining desktops**, including the one with Duet.
5. **Clean up** after two weeks without a rollback to the container. Remove the
   trial script, and Claude's font-cache, `libpulse0` and host-browser
   workarounds. Update `lib/README.md`, which gives library compatibility as a
   reason to run in a container.

Until phase 5, going back to the container means setting `app_runtime` back and
running `--deploy`. The profile is shared, so avoid going back across versions.

## Risks to settle in phase 2

- **Paths that change with each release.** The app writes its own path into the
  "run on startup" entry, and may do so for Chrome's native host. Those would
  point at a deleted copy after an update. Rewrite them on deploy, or keep the
  active copy at a fixed path.
- **Work that outlives the app.** Quitting the container app ends everything
  inside it. On the host, a `tmux` started in Claude's terminal may survive.
  That matches a normal install, but `--force` must not kill unrelated work.
- **Automatic updates may never find the app idle.** The signed-in trial kept
  `cowork-linux-helper` and `disclaimer` running, and the idle check treats
  unknown children as active work. Check whether the container has the same
  problem before changing the rule.
- **Disk space.** Each kept copy adds about 0.7 GB to a 1.9 GB image. Deploy
  must check free space first.
- **Support.** Anthropic doesn't support Fedora. The library check can't see
  every library loaded at run time, so rollback is the safety net.

## Decisions needed

1. **Slim the image in phase 5?** About 1.1 GB of it is Ubuntu libraries the
   host install doesn't use. Dropping them saves space and copy time, but ends
   rollback to the container. Recommendation: yes, after the two weeks.
2. **Keep the previous copy unpacked?** It makes rollback instant for 0.7 GB.
   Recommendation: no. Copying it from the image again took about 4 seconds.
