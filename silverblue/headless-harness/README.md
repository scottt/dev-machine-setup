# OCI-delivered Codex, Claude and Antigravity CLIs

The scratch images carry upstream Linux x86-64 releases. Podman builds and
extracts them. The executables run as the desktop user on the host, with the
usual shell, worktrees, tools, plugins, session state and credentials.
The release image contains only the vendor payload. Codex includes its
code-mode host, exec server, ripgrep and resources.

## Migrating agy from Homebrew

Refresh the timer installation on the build host first, then on each client
as described below. Refresh the restricted SSH image server on the build
host as well if it uses an installed copy of `desktop-app-serve`.
Antigravity uses Google's Linux x86-64 release manifest and verifies the
archive with SHA-512. Qualification checks its version and print mode.
The launcher disables background self-updates.

After activation, run `hash -r`, confirm `command -v agy` resolves to
`~/.local/bin/agy`, and check `agy --version`. You can then retire the
Homebrew copy with `brew uninstall --cask antigravity-cli`.

## File watcher limits

The build-host and client timer installers, Claude service installer, and Codex
service selector check two kernel limits shared by processes under the same
user ID. Deployment requires at least 1,024 inotify instances and 524,288
watches. If either live value is low, the installer uses sudo to install the
corresponding Fedora sysctl policy in `/etc/sysctl.d`, apply it immediately,
and verify the result before continuing. Higher live limits are preserved.

Run `./ensure-inotify-limits` from this directory to apply the same check to
an existing installation without redeploying services.

## Scheduled packaging on the build host

Run `./install-update-timers` as the desktop user on the build host. It installs three
independent systemd user timers, enables them and runs all three preparation jobs
once. Each checks daily between 04:30 and 05:00 host time and catches up a
missed run. Codex follows the published GitHub release for the Linux x86-64
package. Claude follows Anthropic's `latest` channel, the channel used by
our former Homebrew cask. [Codex releases](https://github.com/openai/codex/releases)
· [Claude release channels](https://code.claude.com/docs/en/setup#release-channels)

The job obtains the upstream checksum, builds a missing OCI image, and stages
it by immutable image ID. It checks the local image labels against upstream
metadata even on a cache hit. With a disposable home it checks the Codex
protocol schema for the thread and relay methods we use, or the Claude CLI
for background launch, attachment and Remote Control. A successful run
publishes `candidate.json` with the version, source URL, checksum and image
ID, and pins the candidate image with a Buildah external container
(`headless-<app>-candidate-pin`) so `podman image prune -a` and
`podman system prune -a` preserve it for clients. A failure preserves the
previous candidate. The checked-in
`releases.json` remains the input for manual pinned builds.

```bash
systemctl --user list-timers 'headless-harness-update@*.timer'
journalctl --user -u headless-harness-update@codex.service
app=codex  # or claude / agy
candidate="${XDG_DATA_HOME:-$HOME/.local/share}/headless-harness/$app/candidate.json"
jq . "$candidate"
id=$(jq -er .imageId "$candidate")
./harness-release activate "$app" "$id"  # explicit promotion for new CLI launches
```

### Install the interactive CLIs on a client

The build host tags each qualified release as
`localhost/headless-<app>:candidate`. An edge machine can follow these tags
independently of the build host’s active shell and service releases. Use the
client’s restricted SSH alias for the build host (here, `image-source`).

```bash
./install-update-timers --from image-source
systemctl --user list-timers 'harness-cli-sync@*.timer'
journalctl --user -u harness-cli-sync@codex.service -u harness-cli-sync@claude.service
```

The installer runs all three sync jobs immediately. Each timer checks again
between 06:00 and 06:30 local time and catches up a missed run. It fetches
a missing image by immutable ID, stages the host payload and activates it for
new shell invocations through `~/.local/bin`. Put that directory first on
`PATH`. Existing processes continue with their selected release. The client
jobs only manage CLI releases. The build-host installation still uses
`./install-update-timers` without arguments.

For an immediate retry, run `systemctl --user start harness-cli-sync@codex.service`
or the equivalent Claude unit. If another installer owns `~/.local/bin/codex`
or `claude`, preserve its launcher before first activation. The job refuses
to overwrite an unrelated launcher. [SSH image host setup](../lib/README.md#setup-on-a-client)

If Codex's standalone installer keeps reclaiming `~/.local/bin/codex`, check
`~/.codex/app-server-daemon/app-server-updater.stderr.log` for scheduled
installer runs. On clients that take their CLI updates from the OCI timer,
set `updater.autoUpdateEnabled` to `false` in the daemon's `settings.json`,
preserving the other settings. Codex 0.172.0's running updater reads that
preference at its next scheduled check and exits. The expected CLI symlink
points to `~/.local/share/headless-harness/codex/launch`.
[Codex daemon update settings](https://github.com/openai/codex/blob/rust-v0.172.0/codex-rs/app-server-daemon/README.md)

### Desktop and headless version dependencies

The desktop and headless releases have separate version numbers. We found
feature-specific requirements, but no published requirement to update them
in lockstep. Build and stage independently. Coordinate promotion around the
connection that will actually use the executable.

For example, on 2026-11-30 the packaged ChatGPT RPM `26.1120.50957-1`
reported `codex-cli 0.171.0-alpha.13.2` from its bundled executable.
The paired server was running Codex `0.172.0`. Its existing conversation
had already resumed on the desktop. That pairing is evidence for this version
combination. [Desktop reconnect record](../lib/desktop-runtime-compatibility.md)

| Desktop connection | Executable on the agent host | What to verify when either end changes |
| --- | --- | --- |
| ChatGPT Desktop over SSH | Desktop starts the Codex app server using `codex` from the remote login shell's PATH. CLI activation affects the next launch. | Open a project over SSH and resume a conversation. [OpenAI SSH setup](https://learn.chatgpt.com/docs/remote-connections) |
| ChatGPT Desktop over paired Remote Control | The systemd unit pins a specific Codex release. Selecting a CLI for the shell and selecting this service release are separate operations. | Run the idle cutover below, then reopen an existing paired thread on the desktop. The schema check covers method availability. The actual client exercises feature and relay compatibility. [Codex app-server protocol](https://github.com/openai/codex/blob/rust-v0.172.0/codex-rs/app-server/README.md) |
| Claude Desktop over SSH | Desktop installs its own versioned helper and CLI in `~/.claude/remote/`. A Desktop update can replace the helper on reconnect and end a running task. | Schedule Desktop upgrades around long-running Desktop-owned SSH tasks. Reconnect to a disposable SSH task to check the new build. [Anthropic SSH lifecycle](https://code.claude.com/docs/en/desktop#limits-while-desktop-is-disconnected) |
| Claude Desktop controlling a remote CLI session | The packaged `claude` starts the background worker on the agent host. Both clients need support for the Remote Control features in use. | Start a disposable `--bg --remote-control` session, open it on the desktop and attach to the same worker on the agent host. Drain older workers before changing supervisors. [Remote Control requirements](https://code.claude.com/docs/en/remote-control#requirements) |

## Build, stage and activate

From this directory, run these steps separately for each app:

```bash
./harness-release build claude
./harness-release stage claude
id=$(podman image inspect --format '{{.Id}}' localhost/headless-claude:2.1.332)
./harness-release activate claude "$id"
```

Use `codex` and its version from [releases.json](releases.json) for the
other image. Build verifies the locked upstream checksum before creating the
image. Stage can also take an explicit local image reference after the app name,
for example one loaded with `podman load`. It copies the payload through a
stopped container, runs a version probe with a disposable home, and publishes
the verified directory atomically. Activation points new host launches at
that staged image ID via `~/.local/bin`. Put this directory first on PATH.
Claude's launcher disables its self-updater. Background supervisors already
in memory continue to own their existing workers.

To roll back, activate a previously staged image ID. Each release has a
separate directory under `~/.local/share/headless-harness/APP/releases`.
Retain releases while supervisors or workers can still open their helpers.
The standalone Codex workspace-dependency runtime keeps its independent
updater. Refresh the lock from an upstream versioned release before building
an update. [Codex releases](https://github.com/openai/codex/releases) ·
[Claude release manifest](https://downloads.claude.ai/claude-code-releases/2.1.332/manifest.json)

## The paired Codex App Server

The interactive launcher and systemd's server executable are separate
selections. The service selector expects releases under the default
`~/.local/share` directory. The existing `codex-headless.service` and its monitor come
from the separate `codex-headless` setup. Keep the same unit, account,
`~/.codex`, control socket and relay enrollment. After staging, run:

```bash
./select-codex-service "$id"   # use the Codex image ID
```

This installs a user-unit drop-in and reloads systemd's configuration. The
running server keeps its PID and executable. At its next start the adoption
helper will require the immutable staged executable. A shell wrapper cannot
pass that helper's executable identity check.

The preflight uses the client in `~/work/codex-headless/qualify.py`.
If the helper lives elsewhere, set `CODEX_HEADLESS_QUALIFY` to its absolute path.
Run the read-only preflight from a shell on the agent host. It reads the selected
release from the effective systemd unit, checks the existing relay enrollment
and lists any threads that would block a restart.

```bash
./cutover-codex-service
```

During an idle window, keep clients from starting new turns and run
`./cutover-codex-service --apply` from a terminal independent of the service
(an ordinary SSH shell works). The script repeats preflight before restarting.
The idle check is a snapshot, so a client could still start a turn between
the check and the restart. The script verifies the replacement process is
running the selected release and that the relay reconnects with the original
installation and environment IDs. Running it again skips the restart if the
selected executable is already serving.

When prompted, open an existing remote conversation in ChatGPT on the desktop
through its paired Remote Control entry and confirm its history loaded.
Exit status 3 means the server passed but desktop confirmation is pending,
including when running without an interactive terminal. A failed preflight
or server check exits 1. If startup or verification fails, inspect
`journalctl --user -u codex-headless.service` before retrying.
To roll back the service, select the prior staged Codex ID and use the same
idle cutover. On the agent host, the base unit also pins a packaged release (Codex
`0.172.0` when the Homebrew casks were retired). Removing the selector
drop-in and reloading systemd restores that base selection for the next start.
The standalone `qualify.py` test resolves the current packaged CLI to its
release executable and starts a separate user unit with an isolated Codex home.

After the Homebrew casks were removed on 2026-12-01, an isolated qualification
passed with the client disconnected for 150 seconds. Existing Codex threads
remained readable and Claude retained its supervisor and session IDs. ChatGPT
Desktop loaded an existing conversation through its original pairing.

## Claude background sessions and systemd

On the agent host, `claude-headless.service` runs `claude daemon run` as the login
user. After activating the packaged Claude CLI, install and start the unit:

```bash
./install-claude-service
systemctl --user status claude-headless.service
~/.local/bin/claude daemon status
```

The installer checks that Claude reports the unit's MainPID and a reachable
control socket. It can be rerun while the unit is serving jobs. If an
on-demand supervisor already owns the profile, drain its jobs before stopping
it and rerunning the installer. User lingering is enabled on the agent host, so the
enabled unit starts at boot and stays available after logout.

Start jobs with `claude --bg` as usual. Remote Control is enabled per session,
for example with `claude --bg --remote-control "remote project"`. Desktop-managed
SSH sessions use Desktop's own helper. The update timer stages candidates.
To upgrade the service, drain active jobs, activate the new CLI release and
run `systemctl --user restart claude-headless.service`. Every service start,
including crash recovery, uses the CLI release selected at that time. Retain
older releases while their workers are alive.

### Stopped workers and Claude Desktop

The supervisor keeps a worker running while it is working, waiting on a
permission prompt, attached, or pinned. A session that is finished or waiting
for input and unattached for about an hour has its process stopped. The
conversation stays on disk. Pinning (`Ctrl+T` in `claude agents`) is the only
documented way to keep an idle worker running. No setting changes the limit.
[Agent view](https://code.claude.com/docs/en/agent-view)

On 2026-12-07 we tested a disposable `claude --bg --remote-control` session
on the agent host with Claude Code 2.1.337, watching it from Claude Desktop
on another machine:

| Worker on the agent host | What Desktop shows | Can Desktop wake it? |
| --- | --- | --- |
| Running | Session in the sidebar, usable | Not applicable |
| Stopped with `claude stop <id>` | Session leaves the sidebar and is marked archived | No. Unarchive shows a "Remote Control disconnected" card and the supervisor starts nothing |
| Restarted with `claude respawn <id>` or `claude --bg --resume <full-id>` | The same conversation reconnects and the card clears | Not applicable |

A restart from the agent host keeps the Remote Control session ID, so
Desktop reopens the same conversation. The test stopped the worker
explicitly. An idle stop may display differently on Desktop (an older
session showed a prompt to run `claude remote-control`), but Desktop did
not revive that one either. Pinning is untested here, including whether a
pin survives a restart of the unit.

`claude remote-control` (the Remote Control server) does not fill this gap.
It serves one directory, restores only sessions it was serving itself for
about four hours after it stops, and its sessions are not documented as
attachable with `claude attach`.
[Remote Control](https://code.claude.com/docs/en/remote-control)

To use one session from both the agent host's terminal and Desktop, keep it
supervisor-owned: start it with `claude --bg`, join it locally with
`claude attach <id>`, and restart a stopped worker from the agent host. A
conversation started in a plain interactive terminal ends with that terminal.
Move it under the supervisor with `claude --bg --resume <full-id>`.

On 2026-11-30 the agent host ran the following test against staged Claude Code 2.1.332. Each case ran `claude daemon run` in a fresh systemd user unit with
`Restart=on-failure`, and started both a `claude --bg --exec` shell job
and a `claude --bg` agent. The agent held an in-flight model request on a
local fixture using a disposable home and synthetic key.

| User-unit KillMode | Supervisor event | Shell job | In-flight agent turn |
| --- | --- | --- | --- |
| `control-group` | SIGKILL of main PID, automatic restart | Killed | Killed |
| `control-group` | `systemctl --user restart` | Killed | Killed |
| `process` | SIGKILL of main PID, automatic restart | Adopted and finished | Adopted and finished |
| `process` | `systemctl --user restart` | Adopted and finished | Adopted and finished |

To repeat with a staged binary on a Linux host running a systemd user manager:

```bash
./test-claude-kill-mode ~/.local/share/headless-harness/claude/current/bin/claude
```

The test checks the replacement supervisor PID, original worker PIDs and
start times, roster session IDs, the shell completion marker and the agent's
persisted assistant response. The installed unit uses `KillMode=process`
and `Restart=on-failure` for same-version supervisor recovery.
A deliberate service stop can also leave workers running. Drain or explicitly
stop those jobs for a complete shutdown. Re-run the test for new releases.
These results cover same-version supervisor replacement on a running host.
