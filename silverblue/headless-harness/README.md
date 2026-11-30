# OCI-delivered headless harnesses on tt0

The two scratch images carry upstream Linux x86-64 releases. Podman builds and
extracts them. The executables run as the desktop user on the host, with the
usual shell, worktrees, tools, plugins, session state and credentials.
The release image contains only the vendor payload. Codex includes its
code-mode host, exec server, ripgrep and resources.

## Build, stage and activate

From this directory, run these steps separately for each app:

```bash
./harness-release build claude
./harness-release stage claude
id=$(podman image inspect --format '{{.Id}}' localhost/headless-claude:2.1.332)
./harness-release activate claude "$id"
```

Use `codex` and its version from [releases.json](releases.json) for the
other image. Build verifies the locked upstream SHA-256 before creating the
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
selections. The tt0 service selector expects releases under the default
`~/.local/share` directory. The existing `codex-headless.service` and its monitor come
from `~/work/scottt-projects/codex-headless`. Keep the same unit, account,
`~/.codex`, control socket and relay enrollment. After staging, run:

```bash
./select-codex-service "$id"   # use the Codex image ID
```

This installs a user-unit drop-in and reloads systemd's configuration. The
running server keeps its PID and executable. At its next start the adoption
helper will require the immutable staged executable. A shell wrapper cannot
pass that helper's executable identity check.

Run the read-only preflight from a shell on tt0. It reads the selected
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

When prompted, open an existing **tt0R** conversation in ChatGPT on evox1
through its paired Remote Control entry and confirm its history loaded.
Exit status 3 means the server passed but desktop confirmation is pending,
including when running without an interactive terminal. A failed preflight
or server check exits 1. If startup or verification fails, inspect
`journalctl --user -u codex-headless.service` before retrying.
To roll back the service, select the prior staged
Codex ID or remove this specific drop-in and reload to restore the base unit.
Service restarts can interrupt turns. Keep the original Homebrew installation
available until the old process has exited and the new pairing check passes.

## Claude background sessions and systemd

On tt0, keep Claude's on-demand supervisor. Selecting a release prepares
the executable for new invocations. An existing supervisor can still receive
new jobs. To move those jobs to a new release, drain the old supervisor and
verify the next supervisor's executable. Keep the old release while it owns
live workers.

On 2026-11-30, the following test ran against the staged Claude Code 2.1.332
on tt0. Each case ran `claude daemon run` in a fresh systemd user unit with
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
persisted assistant response. If you install a permanent user service and
need live jobs to survive supervisor restarts, use `KillMode=process`.
A deliberate service stop can also leave workers running. Drain or explicitly
stop those jobs for a complete shutdown. Re-run the test for new releases.
These results cover same-version supervisor replacement on a running host.
