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
pass that helper's executable identity check. At an idle maintenance window,
restart the service, compare `/proc/MAINPID/exe` with the selected release,
run `~/work/scottt-projects/codex-headless/pair-phone --status`, then open
an existing tt0R conversation on the edge machine. Paired Remote Control and
SSH are separate routes. To roll back the service, select the prior staged
Codex ID or remove this specific drop-in and reload to restore the base unit.
Service restarts can interrupt turns. Keep the original Homebrew installation
available until the old process has exited and the new pairing check passes.
